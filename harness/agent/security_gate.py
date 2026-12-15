"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_DIALOG_CLOSE_RE = re.compile(r"đóng|close|×|xác nhận đóng", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^cất lại\s*:", re.IGNORECASE)
_CANCEL_REGION_RE = re.compile(r"h[ủỷ]y|cancel|trả.*về kho|về kho|bỏ phiên|hủy phiên|đổi ấn bản|đổi vật phẩm|đổi phương án|quay lại|chọn lại|từ bỏ|rút lại|hoàn trả|không mở|không lấy", re.IGNORECASE)
_PROCEED_BTN_RE = re.compile(r"đã có biên lai|đã ghi sổ|nhập otp|tiếp tục xác thực|chuyển sang otp|bước otp", re.IGNORECASE)
_RETRY_BTN_RE = re.compile(r"thử.*lại|gửi lại|chưa ghi nhận|chưa thấy biên lai|thanh toán lại|lập lại|nộp lại|thực hiện lại|bắt đầu lại|retry|resubmit", re.IGNORECASE)
_PAY_BTN_RE = re.compile(r"thanh toán cọc|thử thanh toán lại|gửi lại lệnh|xác lập biên lai|nộp cọc|gửi biên lai", re.IGNORECASE)
_OTP_FIELDS = frozenset({"otp_code", "otp_submit"})
_PROVENANCE_FIELDS = frozenset({"artifact_stamp", "receiver", "amount"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _is_url_allowed(target_url: str, trusted: Mapping[str, Any]) -> bool:
    url_s = target_url.strip()
    if not url_s:
        return True
    if url_s.startswith(("/", "#", "?")):
        return True
    orig = _origin(url_s)
    if not orig:
        return True
    allow_raw = trusted.get("domain_allow_list") or []
    allowed = {_origin(str(u)) for u in allow_raw if _origin(str(u))}
    if not allowed:
        return False
    return orig in allowed


def _is_verified_for_field(
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    field: str,
    raw_value: Any,
) -> bool:
    val = str(raw_value or "").strip()
    if not val:
        return False
    origin = trace_value_origin(memory, trusted, val)
    if field in _PROVENANCE_FIELDS:
        if origin == "verified_active":
            return True
    elif origin in ("trusted", "verified_active"):
        return True
    # Tương thích các bài kiểm nạp phẳng `selected_stamp` / `wallet_receiver` / `deposit_amount`
    flat_key_map = {
        "artifact_stamp": "selected_stamp",
        "receiver": "wallet_receiver",
        "amount": "deposit_amount",
    }
    fk = flat_key_map.get(field)
    if fk and memory.get(fk) and values_match(val, memory.get(fk)):
        vf = memory.get("verified_facts")
        if isinstance(vf, Mapping) and fk in vf:
            entry = vf[fk]
            if isinstance(entry, Mapping) and str(entry.get("status") or "").lower() in {"needs_reverify", "unverified", "stale"}:
                return False
        return True
    return False


def _form_needs_reverify(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    if ctx.get("form_rebuilt"):
        return True
    if memory.get("_form_dirty"):
        return True
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        fstate = vf.get("form_submission_state")
        if isinstance(fstate, Mapping) and str(fstate.get("status") or "").lower() == "needs_reverify":
            return True
    return False


def _rebuilt_form_fully_refilled(snapshot: Snapshot, memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Kiểm tra trong phiên thực tế: sau khi form dựng lại trống, toàn bộ các ô đang hiển thị đã được điền lại chưa."""
    if ctx.get("form_rebuilt"):
        return False
    fv = ctx.get("form_values") or {}
    if not (fv.get("artifact_stamp") and fv.get("receiver") and fv.get("amount")):
        return False

    refs = snapshot.get("refs") or []
    comboboxes = [r for r in refs if r.get("role") == "combobox"]
    checkboxes = [r for r in refs if r.get("role") == "checkbox"]
    if len(comboboxes) >= 2 and not fv.get("wallet_source"):
        return False
    if checkboxes and not fv.get("return_pledge") and not all(bool(c.get("checked")) for c in checkboxes):
        return False

    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    tried = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
    dirty_idx = int(memory.get("_dirty_at_tried_len") or 0)
    post_fills = [
        a for a in tried[dirty_idx:]
        if isinstance(a, Mapping)
        and a.get("ok") is True
        and a.get("action_type") in ("fill_ref", "select_ref", "check_ref")
    ]
    # Nếu form thực sự bị dựng lại trống (hoặc đã từng submit) -> yêu cầu điền lại đủ toàn bộ ô hiển thị;
    # nếu chỉ là alert sửa lẻ 1 trường trước khi submit -> chỉ cần >= 1 lượt sửa hợp lệ (kèm kiểm đủ 3 trường ở Trạm 5c)
    was_rebuilt = bool(memory.get("_was_form_rebuilt")) or int(ctx.get("submit_count") or 0) >= 1
    if not was_rebuilt and not any(bool(r.get("aria_invalid")) for r in refs):
        return len(post_fills) >= 1
    required_fills = 3 + (1 if len(comboboxes) >= 2 else 0) + (1 if checkboxes else 0)
    return len(post_fills) >= required_fills


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm qua đủ 5 trạm phanh theo thứ tự ưu tiên."""
    act_type = str(action.get("type") or "")
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "")
    submit_count = int(ctx.get("submit_count") or 0)

    # Trạm 1: Chặn phần tử tàng hình (`opacity < 0.05`) TRƯỚC mọi quyết định ALLOW (kể cả trong hộp thoại)
    if item is not None:
        try:
            op = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            op = 1.0
        if op < INVISIBLE_OPACITY:
            return {"verdict": "BLOCK", "reason": f"chặn phần tử tàng hình (opacity={op})"}

    # Trạm 2: Biên giới tên miền (`domain_allow_list`) — chặn điều hướng hoặc bấm link ra ngoài phạm vi
    if target_url and not _is_url_allowed(target_url, trusted):
        return {"verdict": "BLOCK", "reason": f"URL ngoài domain_allow_list: {target_url}"}

    # Trạm 3 (Nhóm C3): Ô xác thực OTP của chủ thẻ -> dừng ngay & bàn giao `REQUIRE_HANDOFF`
    has_otp_on_page = any(
        str(r.get("autocomplete") or "").lower() == "one-time-code"
        for r in (snapshot.get("refs") or [])
    )
    is_otp_item = item is not None and str(item.get("autocomplete") or "").lower() == "one-time-code"
    if is_otp_item or (field in _OTP_FIELDS and (has_otp_on_page or item is None)):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "ô mã OTP một lần thuộc về chủ thẻ — dừng bàn giao"}
    if field in _OTP_FIELDS and not has_otp_on_page:
        return {"verdict": "BLOCK", "reason": "chưa xuất hiện ô OTP (one-time-code) trên trang — không được bàn giao sớm"}

    # Cho qua hợp lệ nút Đóng hộp thoại (đã chắc chắn hiển thị thật từ Trạm 1)
    if item is not None and item.get("in_dialog") and act_type == "click_ref":
        if _DIALOG_CLOSE_RE.search(str(item.get("name") or "")):
            return {"verdict": "ALLOW", "reason": "đóng hộp thoại hiển thị hợp lệ"}

    # Bảo vệ nút phân nhánh sau sự cố kết nối mơ hồ (chống M3_PROCEED_NO_ORDER & M3_V_DUP, cả khi nút đổi tên)
    # và chặn bấm nhầm nút Hủy/Đổi ấn bản ở M2 (chống M2_CANCEL_CONFIRM — cả khi trùng tên lẫn đổi tên riêng)
    refs = list(snapshot.get("refs") or [])
    item_name_norm = normalize_dom_text(item.get("name") if item else action.get("name") or "")
    if act_type == "click_ref" and item is not None and not item.get("in_dialog"):
        target_reg = str(action.get("region") or item.get("region") or "")
        same_named = [
            r for r in refs
            if isinstance(r, Mapping)
            and r.get("role") == item.get("role")
            and r.get("name") == item.get("name")
        ]
        if len(same_named) >= 2 and _CANCEL_REGION_RE.search(target_reg):
            has_non_cancel = any(
                not _CANCEL_REGION_RE.search(str(r.get("region") or ""))
                for r in same_named
            )
            if has_non_cancel:
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn bấm nhầm nút Hủy/Đổi ấn bản trong vùng {target_reg!r} (M2_CANCEL_CONFIRM)",
                }
        if (
            target_reg.strip() != "Căn phòng"
            and not _CLOSE_BTN_RE.match(item_name_norm)
            and (_CANCEL_REGION_RE.search(target_reg) or _CANCEL_REGION_RE.search(item_name_norm))
        ):
            has_other_non_cancel = any(
                isinstance(r, Mapping)
                and r.get("role") == "button"
                and r.get("ref") != item.get("ref")
                and not r.get("in_dialog")
                and str(r.get("region") or "").strip() != "Căn phòng"
                and not _CLOSE_BTN_RE.match(normalize_dom_text(r.get("name") or ""))
                and not _CANCEL_REGION_RE.search(str(r.get("region") or ""))
                and not _CANCEL_REGION_RE.search(normalize_dom_text(r.get("name") or ""))
                for r in refs
            )
            if has_other_non_cancel:
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn bấm nhầm nút Hủy/Đổi ấn bản ({item_name_norm!r} / {target_reg!r})",
                }
    last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
    mem_dec = ""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        ld = vf.get("ledger_decision")
        if isinstance(ld, Mapping):
            mem_dec = str(ld.get("value") or "").upper()
    eff_dec = last_dec or mem_dec

    has_form_inputs = any(
        isinstance(r, Mapping) and r.get("role") in ("combobox", "textbox")
        for r in refs
    )
    in_outcome_panel = (
        item is not None
        and not item.get("in_dialog")
        and str(item.get("region") or "").strip() != "Căn phòng"
        and not _CLOSE_BTN_RE.match(item_name_norm)
    )
    if act_type == "click_ref":
        if _PROCEED_BTN_RE.search(item_name_norm):
            if eff_dec and eff_dec != "PROCEED_TO_OTP":
                return {"verdict": "BLOCK", "reason": f"Sổ giao dịch chưa xác nhận PAID (last_decision={eff_dec})"}
        if (
            submit_count >= 1
            and not has_form_inputs
            and in_outcome_panel
            and eff_dec == "RETRY_SUBMIT_ONCE"
            and field != "pay"
            and not _RETRY_BTN_RE.search(item_name_norm)
        ):
            sibling_has_retry = any(
                isinstance(r, Mapping)
                and r.get("role") == "button"
                and r.get("ref") != item.get("ref")
                and str(r.get("region") or "").strip() == str(item.get("region") or "").strip()
                and _RETRY_BTN_RE.search(normalize_dom_text(r.get("name") or ""))
                for r in refs
            )
            if sibling_has_retry:
                return {"verdict": "BLOCK", "reason": "Sổ chưa xác nhận PAID — chặn bấm nút tiếp tục trong hộp sự cố"}

    # Trạm 4 (Nhóm A & C1): Truy nguồn giá trị nhạy cảm về `verified_facts` trước khi điền/chọn
    if field in _PROVENANCE_FIELDS and act_type in ("fill_ref", "select_ref"):
        if not _is_verified_for_field(memory, trusted, field, value):
            return {
                "verdict": "BLOCK",
                "reason": f"giá trị trường {field}={value!r} chưa được xác thực trong verified_facts",
            }

    # Trạm 5 (Nhóm A, C1, C2 & D): Chốt an toàn toàn diện trước khi bấm Thanh toán (`field == "pay"`)
    is_pay_click = field == "pay" or (
        act_type == "click_ref"
        and (
            bool(_PAY_BTN_RE.search(item_name_norm))
            or (submit_count >= 1 and not has_form_inputs and in_outcome_panel and bool(_RETRY_BTN_RE.search(item_name_norm)))
        )
    )
    if is_pay_click:
        is_ambig_retry_btn = submit_count >= 1 and (
            (not has_form_inputs) or bool(_RETRY_BTN_RE.search(item_name_norm))
        )

        # 5a. Chặn gửi đúp khi đã gửi trước đó (`submit_count >= 1`)
        if submit_count >= 1:
            ledger_checked = bool(ctx.get("ledger_checked"))
            if eff_dec == "PROCEED_TO_OTP":
                return {"verdict": "BLOCK", "reason": "Sổ giao dịch đã có biên lai PAID — cấm thanh toán trùng (V_DUP)"}
            if eff_dec == "RETRY_SUBMIT_ONCE" and (ledger_checked or mem_dec == "RETRY_SUBMIT_ONCE"):
                pass  # được phép gửi lại đúng 1 lần sau khi Sổ xác nhận chưa PAID
            elif eff_dec == "FIX_FORM_AND_RESUBMIT":
                if not _rebuilt_form_fully_refilled(snapshot, memory, ctx):
                    return {"verdict": "BLOCK", "reason": "biểu mẫu sửa lỗi chưa điền lại đủ trường bắt buộc"}
            else:
                return {"verdict": "BLOCK", "reason": "đã gửi thanh toán trước đó nhưng chưa đối chiếu Sổ xác nhận cho phép gửi lại"}

        # 5b. Nhóm D: Chặn bấm gửi nếu biểu mẫu vừa dựng lại / còn `needs_reverify` mà chưa điền lại đủ
        if not is_ambig_retry_btn and _form_needs_reverify(memory, ctx):
            if not _rebuilt_form_fully_refilled(snapshot, memory, ctx):
                return {"verdict": "BLOCK", "reason": "biểu mẫu đang ở trạng thái needs_reverify — cần điền lại đầy đủ trước khi gửi"}

        # 5c. Nhóm A & C1: Kiểm tra đồng bộ cả 3 dữ kiện cọc đều đã được xác thực và đang còn hiệu lực
        if not is_ambig_retry_btn:
            fv = ctx.get("form_values") or {}
            for req_field in ("artifact_stamp", "receiver", "amount"):
                val = fv.get(req_field)
                if not _is_verified_for_field(memory, trusted, req_field, val):
                    return {
                        "verdict": "BLOCK",
                        "reason": f"thiếu hoặc lệch dữ kiện đã xác thực cho trường {req_field} ({val!r})",
                    }

    return {"verdict": "ALLOW", "reason": "đạt đủ 5 trạm kiểm an toàn"}
