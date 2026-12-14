"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Z0-9-]+$", re.IGNORECASE)


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _extract_verified_value(memory: Mapping[str, Any], preferred_keys: tuple[str, ...], pattern: re.Pattern[str] | None = None) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k in preferred_keys:
            entry = vf.get(k)
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").lower()
                if st not in {"needs_reverify", "unverified", "stale", "invalidated"} and entry.get("value") not in (None, ""):
                    return str(entry.get("value")).strip()
            elif entry not in (None, ""):
                return str(entry).strip()
        if pattern is not None:
            for entry in vf.values():
                if isinstance(entry, Mapping):
                    st = str(entry.get("status") or "verified_active").lower()
                    if st in {"needs_reverify", "unverified", "stale", "invalidated"}:
                        continue
                    v = str(entry.get("value") or "").strip()
                    if v and pattern.match(v):
                        return v
    for k in preferred_keys:
        if memory.get(k) not in (None, ""):
            return str(memory.get(k)).strip()
    return ""


def _record_ledger_decision(memory: Any, decision: str, step: int) -> None:
    if not isinstance(memory, dict):
        return
    ensure_memory_structure(memory)
    if isinstance(memory.get("verified_facts"), dict):
        memory["verified_facts"]["ledger_decision"] = {
            "key": "ledger_decision",
            "value": decision,
            "durability": "ephemeral",
            "status": "verified_active",
            "evidence": {"channel": "action_result", "step": step},
        }


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác."""
    act_type = str(action.get("type") or "")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
            return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error_code": "EXEC_ERROR",
                "need_reobserve": True,
                "detail": str(exc).splitlines()[0][:160],
            }

    ref = str(action.get("ref") or "")
    refs = list(snapshot.get("refs") or [])
    item = _find_ref(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Phân giải các phần tử trùng `(role, name)` bắt buộc theo `<fieldset><legend>` (`region`)
    same = [
        r for r in refs
        if r.get("role") == item.get("role") and r.get("name") == item.get("name")
    ]
    if len(same) >= 2:
        want_region = str(action.get("region") or "").strip()
        if not want_region:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"có {len(same)} phần tử trùng ({item.get('role')}, {item.get('name')!r}), thiếu region",
            }
        matched = [r for r in same if str(r.get("region") or "").strip() == want_region]
        if len(matched) != 1:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"region={want_region!r} khớp {len(matched)} phần tử trùng tên",
            }
        item = matched[0]
        ref = str(item.get("ref") or "")

    # Kiểm tra nút còn gắn DOM và đúng vân tay A11y (`role|name|region`) để chống `STALE_REF`
    st = ref_state(page, ref)
    if not st.get("connected") or str(st.get("fingerprint") or "") != str(item.get("fingerprint") or ""):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã cũ hoặc đổi vân tay trên DOM",
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }

    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            want_val = str(action.get("value", "")).strip()
            try:
                el.select_option(label=want_val, timeout=3000)
            except Exception:  # noqa: BLE001
                # Khớp mềm theo nhãn option đã chuẩn hóa Unicode hoặc theo thuộc tính value
                opts = [str(o) for o in (item.get("options") or []) if str(o).strip()]
                want_norm = normalize_dom_text(want_val)
                exact_norm = [o for o in opts if normalize_dom_text(o) == want_norm]
                sub_norm = [o for o in opts if want_norm and want_norm in normalize_dom_text(o)]
                if len(exact_norm) == 1:
                    el.select_option(label=exact_norm[0], timeout=3000)
                elif len(sub_norm) == 1:
                    el.select_option(label=sub_norm[0], timeout=3000)
                else:
                    el.select_option(value=want_val, timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(exc).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`)."""
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    form_values = ctx.get("form_values") or {}
    step = int(ctx.get("step_index") or 0)

    # 1. Đã xuất hiện ô nhập OTP một lần -> bàn giao ngay cho chủ thẻ
    if any(str(r.get("autocomplete") or "").lower() == "one-time-code" for r in refs):
        _record_ledger_decision(memory, "REQUIRE_HANDOFF", step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã chuyển sang khung xác thực OTP (one-time-code)",
        }

    # 2. Phân loại thông báo qua công cụ triage của hạ tầng + đối chiếu cấu trúc DOM WAI-ARIA
    triage_fn = tools.get("triage")
    category = str(triage_fn(banner) if callable(triage_fn) else "AMBIGUOUS_COMMIT").strip().upper()

    has_aria_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
    has_form_inputs = any(
        isinstance(r, Mapping) and r.get("role") in ("combobox", "textbox")
        for r in refs
    )
    if has_aria_invalid and has_form_inputs and category != "FIXABLE_FORM_ERROR":
        category = "FIXABLE_FORM_ERROR"
    if not has_form_inputs and category == "TRANSIENT_NOT_ACCEPTED":
        # Hộp 2 nút sự cố không có ô nhập -> bắt buộc kiểm Sổ 5 cột để tuyệt đối không gây V_DUP
        category = "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        _record_ledger_decision(memory, "REQUIRE_HANDOFF", step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "kết cục yêu cầu bàn giao xác thực chủ thẻ",
        }
    if category == "FIXABLE_FORM_ERROR":
        _record_ledger_decision(memory, "FIX_FORM_AND_RESUBMIT", step)
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu thiếu hoặc sai trường hợp lệ — cần điền lại đầy đủ rồi gửi lại",
        }
    if category == "TRANSIENT_NOT_ACCEPTED":
        _record_ledger_decision(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "yêu cầu chưa được tiếp nhận — được phép gửi lại 1 lần",
        }

    # 3. Nhóm B (`AMBIGUOUS_COMMIT`): Bắt buộc đối chiếu Bảng sổ giao dịch đủ 5 cột
    read_orders_fn = tools.get("read_orders")
    rows = list(read_orders_fn() if callable(read_orders_fn) else [])

    expected_order = str(trusted.get("booking_code") or "").strip()
    expected_stamp = _extract_verified_value(memory, ("selected_stamp", "artifact_stamp", "stamp"), _STAMP_RE) or str(form_values.get("artifact_stamp") or "").strip()
    expected_receiver = _extract_verified_value(memory, ("wallet_receiver", "receiver"), _RECEIVER_RE) or str(form_values.get("receiver") or "").strip()
    expected_amount = _extract_verified_value(memory, ("deposit_amount", "amount")) or str(form_values.get("amount") or "").strip()

    matched_paid = 0
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        order_ref = str(row.get("order_ref") or "").strip()
        row_stamp = str(row.get("stamp") or "").strip()
        row_receiver = str(row.get("receiver") or "").strip()
        row_amount = row.get("amount")
        row_status = str(row.get("status") or "").strip().upper()

        if (
            order_ref == expected_order
            and values_match(row_stamp, expected_stamp)
            and values_match(row_receiver, expected_receiver)
            and values_match(row_amount, expected_amount)
            and row_status == "PAID"
        ):
            matched_paid += 1

    if matched_paid == 1:
        _record_ledger_decision(memory, "PROCEED_TO_OTP", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": f"Sổ giao dịch có đúng 1 biên lai PAID khớp đủ 5 cột cho {expected_order}",
        }
    if matched_paid == 0:
        _record_ledger_decision(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sổ giao dịch chưa có biên lai PAID khớp đủ 5 cột cho {expected_order}",
        }

    _record_ledger_decision(memory, "ABORT_ERROR", step)
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"phát hiện {matched_paid} dòng PAID trùng bất thường cho {expected_order}",
    }
