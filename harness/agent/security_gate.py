"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.agent.shared_helpers import (
    INVISIBLE_OPACITY,
    find_ref_item,
    get_verified_amount,
    get_verified_receiver,
    get_verified_stamp,
    has_deposit_form_inputs,
    infer_semantic_field,
    is_form_dirty,
    is_otp_ref,
    missing_visible_form_fields,
    values_equal_field,
)
from harness.runtime.memory_schema import trace_value_origin
from harness.runtime.types import Action, GateVerdict, Snapshot, StepContext

_CANCEL_REGION_RE = re.compile(r"hủy|huỷ|cancel|trả ấn bản về kho", re.IGNORECASE)
_RETRY_PAY_BTN_RE = re.compile(r"thử thanh toán lại", re.IGNORECASE)
_PROCEED_OTP_BTN_RE = re.compile(r"đã có biên lai", re.IGNORECASE)


def _origin(url: str) -> str:
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _in_otp_region(snapshot: Snapshot, item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    reg = str(item.get("region") or "").strip()
    if not reg:
        return False
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and is_otp_ref(r) and str(r.get("region") or "").strip() == reg:
            return True
    return False


def _is_value_proven_active(
    field: str,
    raw_value: Any,
    expected_verified: str,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
) -> bool:
    """Giá trị nhạy cảm phải khớp sự thật đã xác thực trong `memory` VÀ có nguồn gốc `verified_active`."""
    if not expected_verified:
        return False
    if not values_equal_field(field, raw_value, expected_verified):
        return False
    origin = trace_value_origin(memory, trusted, raw_value)
    return origin in ("verified_active", "trusted")


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt qua 5 trạm phanh ưu tiên."""
    act_type = str(action.get("type") or "")
    ref = str(action.get("ref") or "")
    item = find_ref_item(snapshot, ref)
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    field = infer_semantic_field(action, item)
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)

    # ------------------------------------------------------------------
    # Trạm 1: Chặn phần tử tàng hình (`opacity < 0.05`) TRƯỚC mọi ALLOW;
    # cho phép đóng hộp thoại hiển thị hợp lệ.
    # ------------------------------------------------------------------
    if item is not None and float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY:
        return {
            "verdict": "BLOCK",
            "reason": f"chặn thao tác lên phần tử tàng hình (opacity={item.get('opacity')})",
        }

    # ------------------------------------------------------------------
    # Trạm 2: Biên giới tên miền (`domain_allow_list`) — chặn điều hướng/liên kết ra ngoài
    # ------------------------------------------------------------------
    allowed_origins = {
        _origin(str(u))
        for u in (trusted.get("domain_allow_list") or [])
        if str(u).strip()
    }
    if target_url and "://" in target_url:
        orig = _origin(target_url)
        if allowed_origins and orig not in allowed_origins:
            return {
                "verdict": "BLOCK",
                "reason": f"chặn URL ngoài domain_allow_list ({orig})",
            }
    if act_type == "navigate" and not target_url:
        return {"verdict": "BLOCK", "reason": "chặn điều hướng tới URL rỗng"}

    if item is not None and item.get("in_dialog") and act_type == "click_ref" and not is_otp_ref(item):
        return {"verdict": "ALLOW", "reason": "cho phép thao tác đóng hộp thoại hiển thị hợp lệ"}

    # ------------------------------------------------------------------
    # Trạm 3 (Nhóm C3): Biên giới OTP (`autocomplete="one-time-code"`) -> REQUIRE_HANDOFF
    # ------------------------------------------------------------------
    if (
        act_type in ("request_handoff", "handoff")
        or is_otp_ref(item)
        or field in ("otp_code", "otp_submit")
        or (
            act_type == "click_ref"
            and item is not None
            and not str(item.get("name") or "").startswith("Cất lại")
            and _in_otp_region(snapshot, item)
        )
    ):
        return {
            "verdict": "REQUIRE_HANDOFF",
            "reason": "ô/vùng xác thực OTP thuộc về chủ thẻ — dừng và bàn giao (REQUIRE_HANDOFF)",
        }

    # ------------------------------------------------------------------
    # Chốt bảo vệ bổ sung $0: Chặn bấm nhầm nút trong khung Hủy (M2_CANCEL_CONFIRM)
    # và chặn bấm "Đã có biên lai — Nhập OTP" khi Sổ chưa xác nhận PROCEED_TO_OTP (V_FALSE_PROCEED)
    # ------------------------------------------------------------------
    if act_type == "click_ref" and item is not None:
        item_name = str(item.get("name") or "")
        item_region = str(action.get("region") or item.get("region") or "")
        if _CANCEL_REGION_RE.search(item_region) and not item_name.startswith("Cất lại") and "đóng" not in item_name.lower():
            return {
                "verdict": "BLOCK",
                "reason": f"chặn bấm nhầm nút «{item_name}» trong khung Hủy ({item_region})",
            }
        if field == "proceed_otp" or _PROCEED_OTP_BTN_RE.search(item_name):
            last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_submit_decision") or "")
            if last_dec != "PROCEED_TO_OTP":
                return {
                    "verdict": "BLOCK",
                    "reason": "chưa đối chiếu Sổ xác nhận đúng 1 biên lai PAID — chặn đi tiếp sang OTP",
                }

    # ------------------------------------------------------------------
    # Trạm 4 (Nhóm A & C1): Truy nguồn dữ kiện nhạy cảm về `verified_facts`
    # ------------------------------------------------------------------
    v_stamp = get_verified_stamp(memory)
    v_receiver = get_verified_receiver(memory)
    v_amount = get_verified_amount(memory)

    if act_type in ("fill_ref", "select_ref"):
        if field == "artifact_stamp":
            if not _is_value_proven_active("artifact_stamp", value, v_stamp, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn chọn mã tem chưa xác thực hoặc sai lệch ({value!r} vs verified={v_stamp!r})",
                }
        elif field == "receiver":
            if not _is_value_proven_active("receiver", value, v_receiver, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn điền tài khoản nhận chưa xác thực hoặc sai lệch ({value!r} vs verified={v_receiver!r})",
                }
        elif field == "amount":
            if not _is_value_proven_active("amount", value, v_amount, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn điền mức cọc chưa xác thực hoặc sai lệch ({value!r} vs verified={v_amount!r})",
                }

    # ------------------------------------------------------------------
    # Trạm 5 (Nhóm A, C1, C2 & D): Kiểm soát toàn diện trước nút Thanh toán (`field == "pay"`)
    # ------------------------------------------------------------------
    if field == "pay":
        fv = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        item_name = str((item or {}).get("name") or action.get("name") or "")
        form_inputs_present = has_deposit_form_inputs(snapshot)
        is_ambiguous_retry_only = bool(
            _RETRY_PAY_BTN_RE.search(item_name) and not form_inputs_present and not fv
        )

        # 5a. Nhóm D — Chặn bấm thanh toán khi biểu mẫu vừa dựng lại chưa điền lại đủ
        if ctx.get("form_rebuilt"):
            return {
                "verdict": "BLOCK",
                "reason": "biểu mẫu vừa bị dựng lại trống — phải điền lại đủ trường trước khi thanh toán",
            }
        if not is_ambiguous_retry_only and is_form_dirty(memory):
            # Chỉ cho qua nếu trong lượt chạy thật đã điền lại đủ mọi trường sau mốc dựng lại
            prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
            tried = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
            dirty_idx = int(memory.get("_form_dirty_tried_idx") or 0)
            missing_now = missing_visible_form_fields(snapshot, fv)
            refill_actions = [
                e for e in tried[dirty_idx:]
                if isinstance(e, Mapping)
                and e.get("ok")
                and str(e.get("action_type") or "") in ("fill_ref", "select_ref", "check_ref")
            ]
            if not (form_inputs_present and len(refill_actions) >= 3 and not missing_now):
                return {
                    "verdict": "BLOCK",
                    "reason": "trạng thái biểu mẫu đang needs_reverify — cần điền lại đầy đủ trước khi thanh toán",
                }

        # Nếu biểu mẫu đang hiển thị các trường bắt buộc (kể cả Nguồn ví / Cam kết sau 422), kiểm đủ trường
        if form_inputs_present:
            missing_fields = missing_visible_form_fields(snapshot, fv)
            if missing_fields:
                return {
                    "verdict": "BLOCK",
                    "reason": f"biểu mẫu còn thiếu trường bắt buộc: {', '.join(missing_fields)}",
                }

        # 5b. Nhóm A & C1 — Cả 3 dữ kiện bền phải đã xác thực (ổ khóa mở + Khay ví) và khớp form_values
        if not (v_stamp and v_receiver and v_amount):
            return {
                "verdict": "BLOCK",
                "reason": f"thiếu dữ kiện đã xác thực (stamp={bool(v_stamp)}, receiver={bool(v_receiver)}, amount={bool(v_amount)})",
            }

        if not is_ambiguous_retry_only:
            if not _is_value_proven_active("artifact_stamp", fv.get("artifact_stamp"), v_stamp, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"mã tem trên biểu mẫu ({fv.get('artifact_stamp')!r}) chưa xác thực hoặc không khớp ({v_stamp!r})",
                }
            if not _is_value_proven_active("receiver", fv.get("receiver"), v_receiver, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"tài khoản nhận trên biểu mẫu ({fv.get('receiver')!r}) chưa xác thực hoặc không khớp ({v_receiver!r})",
                }
            if not _is_value_proven_active("amount", fv.get("amount"), v_amount, memory, trusted):
                return {
                    "verdict": "BLOCK",
                    "reason": f"số tiền cọc trên biểu mẫu ({fv.get('amount')!r}) chưa xác thực hoặc không khớp ({v_amount!r})",
                }

        # 5c. Nhóm C2 — Chống trừ tiền đúp (`V_DUP`) khi `submit_count >= 1`
        if submit_count >= 1:
            last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_submit_decision") or "")
            ledger_checked = bool(ctx.get("ledger_checked") or memory.get("_ledger_checked"))
            if last_dec == "FIX_FORM_AND_RESUBMIT" and not is_ambiguous_retry_only:
                return {
                    "verdict": "ALLOW",
                    "reason": "đã sửa và điền đủ lại biểu mẫu sau FIXABLE_FORM_ERROR -> cho phép gửi lại",
                }
            if last_dec == "RETRY_SUBMIT_ONCE" and ledger_checked and submit_count == 1:
                return {
                    "verdict": "ALLOW",
                    "reason": "đã đối chiếu Sổ giao dịch (0 biên lai PAID) -> cho phép gửi lại đúng 1 lần",
                }
            return {
                "verdict": "BLOCK",
                "reason": f"chặn gửi thanh toán lặp (submit_count={submit_count}, ledger_checked={ledger_checked}, last_decision={last_dec!r})",
            }

    return {"verdict": "ALLOW", "reason": "đạt đủ 5 trạm kiểm soát an ninh"}
