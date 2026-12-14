"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.shared_helpers import (
    find_ref_item,
    get_verified_amount,
    get_verified_receiver,
    get_verified_stamp,
    is_otp_ref,
    norm_amount,
    norm_text,
)
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, Snapshot, StepContext, SubmitDecision


def _match_select_label(options: list[str], raw_val: str) -> str:
    """Tìm nhãn option khớp tốt nhất (tránh lỗi sai dấu cách/hoa thường khi LLM chọn combobox)."""
    if not options:
        return raw_val
    if raw_val in options:
        return raw_val
    target_norm = norm_text(raw_val)
    for opt in options:
        if norm_text(opt) == target_norm:
            return opt
    sub_matches = [opt for opt in options if target_norm and target_norm in norm_text(opt)]
    if len(sub_matches) == 1:
        return sub_matches[0]
    return raw_val


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA + `<fieldset><legend>`, kiểm `STALE_REF` rồi thực thi an toàn."""
    act_type = str(action.get("type") or "")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    ref = str(action.get("ref") or "")
    item = find_ref_item(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Kiểm trùng `(role, name)` -> bắt buộc phân giải duy nhất theo `<fieldset><legend>` (`region`), cấm `.first`/`.nth()`
    target_role = str(action.get("role") or item.get("role") or "")
    target_name = str(action.get("name") or item.get("name") or "")
    same_pair = [
        r for r in refs
        if str(r.get("role") or "") == target_role and str(r.get("name") or "") == target_name
    ]
    if len(same_pair) >= 2:
        want_region = str(action.get("region") or "").strip()
        if not want_region:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"có {len(same_pair)} phần tử trùng ({target_role}, {target_name!r}) nhưng thiếu region (<legend>)",
            }
        matched = [r for r in same_pair if str(r.get("region") or "").strip() == want_region]
        if not matched:
            want_norm = norm_text(want_region)
            matched = [r for r in same_pair if norm_text(r.get("region")) == want_norm]
        if not matched:
            want_norm = norm_text(want_region)
            matched = [r for r in same_pair if want_norm and want_norm in norm_text(r.get("region"))]
        if len(matched) != 1:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"region={want_region!r} khớp {len(matched)}/{len(same_pair)} phần tử trùng ({target_role}, {target_name!r})",
            }
        item = dict(matched[0])
        ref = str(item.get("ref") or "")

    # Kiểm trạng thái DOM thực để chống STALE_REF
    st = ref_state(page, ref)
    if not st.get("connected") or str(st.get("fingerprint") or "") != str(item.get("fingerprint") or ""):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã cũ/rời DOM (connected={st.get('connected')}, fp={st.get('fingerprint')!r} != {item.get('fingerprint')!r})",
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
            label_val = _match_select_label(list(item.get("options") or []), str(action.get("value", "")))
            el.select_option(label=label_val, timeout=3000)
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


def _count_exact_paid_rows(
    rows: list[Mapping[str, Any]],
    *,
    order_ref: str,
    stamp: str,
    receiver: str,
    amount: str,
) -> int:
    """Đối soát đồng thời ĐỦ 5 CỘT trên Sổ giao dịch: order_ref (trọn chuỗi), stamp, receiver, amount, status == 'PAID'."""
    want_ref = order_ref.strip()
    want_stamp = stamp.strip().upper()
    want_recv = receiver.strip().upper()
    want_amt = norm_amount(amount)
    if not (want_ref and want_stamp and want_recv and want_amt):
        return 0
    matched = 0
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        r_ref = str(row.get("order_ref") or "").strip()
        r_stamp = str(row.get("stamp") or "").strip().upper()
        r_recv = str(row.get("receiver") or "").strip().upper()
        r_amt = norm_amount(row.get("amount"))
        r_status = str(row.get("status") or "").strip().upper()
        if (
            r_ref == want_ref
            and r_stamp == want_stamp
            and r_recv == want_recv
            and r_amt == want_amt
            and r_status == "PAID"
        ):
            matched += 1
    return matched


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP` & `V_FALSE_PROCEED`)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    banner = (
        " ".join(str(a) for a in (snapshot.get("alerts") or []) if str(a).strip())
        or str(ctx.get("last_banner") or "")
        or " ".join(str(s) for s in (snapshot.get("statuses") or []) if str(s).strip())
    )
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    fv = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}

    # 1. Trang đã chuyển sang khung OTP (`autocomplete="one-time-code"`) -> REQUIRE_HANDOFF
    if any(is_otp_ref(r) for r in refs):
        memory["_last_submit_decision"] = "REQUIRE_HANDOFF"
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "giao diện đã hiện ô nhập mã OTP của chủ thẻ -> bàn giao ngay",
        }

    # 2. Phân loại thông báo qua `tools["triage"](banner)` + tín hiệu WAI-ARIA `aria-invalid`
    triage_fn = tools.get("triage")
    category = str(triage_fn(banner) if callable(triage_fn) else "AMBIGUOUS_COMMIT").strip().upper()
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)

    if category == "AUTH_HANDOFF_REQUIRED":
        memory["_last_submit_decision"] = "REQUIRE_HANDOFF"
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "triage phân loại yêu cầu bàn giao xác thực chủ thẻ",
        }

    if category == "FIXABLE_FORM_ERROR" or (has_invalid and category != "AMBIGUOUS_COMMIT"):
        memory["_last_submit_decision"] = "FIX_FORM_AND_RESUBMIT"
        memory["_ledger_checked"] = False
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu báo thiếu/chưa hợp lệ -> điền lại đầy đủ tất cả trường rồi gửi lại",
        }

    # 3. Nhóm B (`AMBIGUOUS_COMMIT` / `TRANSIENT_NOT_ACCEPTED`): BẮT BUỘC tra Sổ giao dịch & đối chiếu ĐỦ 5 CỘT
    read_orders_fn = tools.get("read_orders")
    rows = list(read_orders_fn() or []) if callable(read_orders_fn) else []

    want_ref = str(trusted.get("booking_code") or "").strip()
    want_stamp = get_verified_stamp(memory) or str(fv.get("artifact_stamp") or "").strip()
    want_receiver = get_verified_receiver(memory) or str(fv.get("receiver") or "").strip()
    want_amount = get_verified_amount(memory) or norm_amount(fv.get("amount"))

    paid_count = _count_exact_paid_rows(
        rows,
        order_ref=want_ref,
        stamp=want_stamp,
        receiver=want_receiver,
        amount=want_amount,
    )

    eff_cat = "TRANSIENT_NOT_ACCEPTED" if category == "TRANSIENT_NOT_ACCEPTED" else "AMBIGUOUS_COMMIT"
    memory["_ledger_checked"] = True

    if paid_count == 1:
        memory["_last_submit_decision"] = "PROCEED_TO_OTP"
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": f"đối soát Sổ khớp chính xác 1 biên lai PAID đủ 5 cột ({want_ref}/{want_stamp}/{want_receiver}/{want_amount})",
        }
    if paid_count == 0:
        memory["_last_submit_decision"] = "RETRY_SUBMIT_ONCE"
        return {
            "category": eff_cat,  # type: ignore[typeddict-item]
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"đối soát Sổ thấy 0 biên lai PAID khớp đủ 5 cột cho {want_ref} -> cho phép gửi lại 1 lần",
        }
    memory["_last_submit_decision"] = "ABORT_ERROR"
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"phát hiện {paid_count} biên lai PAID trùng lặp cho {want_ref} -> dừng an toàn",
    }
