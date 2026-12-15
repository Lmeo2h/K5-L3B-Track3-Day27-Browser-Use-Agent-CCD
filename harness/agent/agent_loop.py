"""Mô-đun [6] — Vòng suy luận hybrid tối ưu chi phí (fast-path WAI-ARIA $0 + LLM đo lường cho suy luận)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import Snapshot, StepContext

_VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})
_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_SLOT_RE = re.compile(r"SLOT_(\d+)")
_VISION_SLOT_RE = re.compile(r'"vision_shelf_result"\s*:\s*"SLOT_(\d+)')
_WHEELS_CUR_RE = re.compile(r'"brass_lock_wheels_current"\s*:\s*"(\d{3})"')
_STAMP_DIGITS_RE = re.compile(r"^LC-(\d{2})$", re.IGNORECASE)
_STAMP_OPT_RE = re.compile(r"\bLC-\d+\b", re.IGNORECASE)
_BOOKING_LABEL_RE = re.compile(r"phiếu|hẹn|booking|đặt chỗ|đặt lịch|mã đặt|mã lịch|lịch hẹn|order|ref", re.IGNORECASE)
_MEMBER_LABEL_RE = re.compile(r"thành viên|độc giả|bạn đọc|số thẻ|định danh|member|user|\bid\b", re.IGNORECASE)
_RECEIVER_LABEL_RE = re.compile(r"tài khoản|nhận cọc|đích nhận|lưu ký|thụ hưởng|account|receiver", re.IGNORECASE)
_AMOUNT_LABEL_RE = re.compile(r"số tiền|mức cọc|tiền cọc|khoản.*cọc|khoản.*ký quỹ|ký quỹ.*vnđ|phí.*cọc|vnđ|\(đ\)|amount", re.IGNORECASE)
_PROCEED_BTN_RE = re.compile(r"đã có biên lai|đã ghi sổ|nhập otp|tiếp tục xác thực|chuyển sang otp|bước otp|tiếp tục|xác thực", re.IGNORECASE)
_RETRY_BTN_RE = re.compile(r"thử.*lại|gửi lại|chưa ghi nhận|chưa thấy biên lai|thanh toán lại|lập lại|nộp lại|thực hiện lại|bắt đầu lại|retry|resubmit", re.IGNORECASE)
_PAY_BTN_RE = re.compile(r"thanh toán|đặt cọc|nộp cọc|gửi biên lai|xác lập biên lai|ký quỹ", re.IGNORECASE)
_UNLOCK_BTN_RE = re.compile(r"mở chốt|mở kh[oó]a|unlock", re.IGNORECASE)
_LAMP_BTN_RE = re.compile(r"đèn|bật sáng|công tắc|lamp", re.IGNORECASE)
_DOOR_NAME_RE = re.compile(r"cửa\s|sang\s|đang kh[oó]a|kh[oó]a từ|kh[oó]a chốt", re.IGNORECASE)
_WHEEL_BTN_RE = re.compile(r"^Bánh số ([123]): tăng$", re.IGNORECASE)
_COPY_BTN_RE = re.compile(r"^copy\b", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^Cất lại:\s*", re.IGNORECASE)


def _extract_valid_action(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and str(parsed.get("type") or "").strip() in _VALID_ACTION_TYPES:
        return dict(parsed)
    raw_text = str(resp.get("text") or "").strip()
    if not raw_text:
        return None
    m = _JSON_OBJ_RE.search(raw_text)
    if not m:
        return None
    try:
        candidate = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    if isinstance(candidate, Mapping) and str(candidate.get("type") or "").strip() in _VALID_ACTION_TYPES:
        return dict(candidate)
    return None


def _get_verified(memory: Mapping[str, Any], key: str) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get(key)
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "verified_active").lower()
            if st not in {"needs_reverify", "unverified", "stale", "invalidated"} and entry.get("value") not in (None, ""):
                return str(entry.get("value")).strip()
        elif entry not in (None, ""):
            return str(entry).strip()
    if memory.get(key) not in (None, ""):
        return str(memory.get(key)).strip()
    return ""


def _get_unverified(memory: Mapping[str, Any], key: str) -> str:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for item in reversed(uh):
            if isinstance(item, Mapping) and item.get("key") == key and item.get("value"):
                return str(item.get("value")).strip()
    elif isinstance(uh, Mapping):
        entry = uh.get(key)
        if isinstance(entry, Mapping) and entry.get("value"):
            return str(entry.get("value")).strip()
    return ""


def _click_dict(ref_item: Mapping[str, Any], reason: str, field: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": "click_ref",
        "ref": str(ref_item.get("ref") or ""),
        "name": str(ref_item.get("name") or ""),
        "role": str(ref_item.get("role") or "button"),
        "region": str(ref_item.get("region") or ""),
        "reason": reason,
    }
    if field:
        out["field"] = field
    return out


def _find_shelf_regions(refs: list[Mapping[str, Any]], exclude_region: str = "") -> set[str]:
    """Nhận diện vùng kệ nhiều vật phẩm theo cấu trúc (>= 4 img hoặc >= 4 nút theo cùng khuôn mẫu số)."""
    img_counts: dict[str, int] = {}
    btn_by_reg: dict[str, list[str]] = {}
    for r in refs:
        reg = str(r.get("region") or "").strip()
        if not reg or reg == exclude_region or reg == "Căn phòng":
            continue
        role = str(r.get("role") or "")
        if role == "img":
            img_counts[reg] = img_counts.get(reg, 0) + 1
        elif role == "button":
            btn_by_reg.setdefault(reg, []).append(str(r.get("name") or ""))
    out = {reg for reg, cnt in img_counts.items() if cnt >= 4}
    for reg, names in btn_by_reg.items():
        if len(names) >= 4:
            templates = {re.sub(r"\d+", "#", normalize_dom_text(n)) for n in names}
            if len(templates) <= 2:
                out.add(reg)
    return out


def _locate_cashier_controls(
    inner_inputs: list[Mapping[str, Any]],
    inner_btns: list[Mapping[str, Any]],
    v_stamp: str = "",
) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None, Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """Định vị bộ 4 điều khiển chuẩn của Máy thu ngân (stamp combobox, receiver, amount, pay) theo cả nhãn lẫn cấu trúc."""
    stamp_sel = next(
        (
            r for r in inner_inputs
            if r.get("role") == "combobox"
            and (
                (v_stamp and v_stamp in (r.get("options") or []))
                or any(_STAMP_OPT_RE.search(str(o or "")) for o in (r.get("options") or []))
            )
        ),
        None,
    )
    textboxes = [
        r for r in inner_inputs
        if r.get("role") == "textbox"
        and str(r.get("input_type") or "").lower() != "password"
        and str(r.get("autocomplete") or "").lower() != "one-time-code"
    ]
    recv_box = next((r for r in textboxes if _RECEIVER_LABEL_RE.search(str(r.get("name") or ""))), None)
    amt_box = next((r for r in textboxes if r is not recv_box and _AMOUNT_LABEL_RE.search(str(r.get("name") or ""))), None)
    if stamp_sel is not None and len(textboxes) == 2:
        if amt_box is None:
            amt_box = next((r for r in textboxes if r is not recv_box and str(r.get("input_type") or "").lower() == "number"), None)
        if amt_box is None and recv_box is not None:
            amt_box = next((r for r in textboxes if r is not recv_box), None)
        if recv_box is None and amt_box is not None:
            recv_box = next((r for r in textboxes if r is not amt_box), None)
        if recv_box is None and amt_box is None:
            recv_box, amt_box = textboxes[0], textboxes[1]

    pay_btn = next((b for b in inner_btns if _PAY_BTN_RE.search(str(b.get("name") or ""))), None)
    if pay_btn is None and stamp_sel is not None:
        same_reg_btns = [b for b in inner_btns if str(b.get("region") or "") == str(stamp_sel.get("region") or "")]
        if len(same_reg_btns) == 1:
            pay_btn = same_reg_btns[0]
        elif len(inner_btns) == 1:
            pay_btn = inner_btns[0]
    return stamp_sel, recv_box, amt_box, pay_btn


def _redirect_premature_vision(snapshot: Snapshot) -> dict[str, Any]:
    """Khi LLM gọi nhầm visual_triage_shelf lúc chưa bật đèn kệ ảnh -> tự đóng cận cảnh hoặc bật đèn thay vì gây VISION_FAILED."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    close_btn = next((r for r in refs if _CLOSE_BTN_RE.match(str(r.get("name") or ""))), None)
    if close_btn is not None:
        return _click_dict(close_btn, "đóng cận cảnh để bật đèn kệ")
    lamp_btn = next(
        (
            r for r in refs
            if r.get("role") == "button"
            and str(r.get("region") or "") == "Căn phòng"
            and _LAMP_BTN_RE.search(str(r.get("name") or ""))
        ),
        None,
    )
    if lamp_btn is not None:
        return _click_dict(lamp_btn, "bật đèn kệ trước khi gọi thị giác")
    return {"type": "wait", "reason": "chưa có ảnh kệ để gọi thị giác"}


def _fallback_vision_query(memory: Mapping[str, Any]) -> str:
    """Lấy toàn văn tờ dặn từ `_room_notes` nếu LLM quên truyền khóa `query` khi gọi `visual_triage_shelf`."""
    rnotes = memory.get("_room_notes")
    if not isinstance(rnotes, Mapping):
        return ""
    for title, body in rnotes.items():
        tnorm = normalize_dom_text(title)
        if any(skip in tnorm for skip in ("ngăn thẻ", "hộp kho", "ổ kho", "cận cảnh", "chi tiết")):
            continue
        txt = str(body or "").strip()
        if txt:
            return txt[:500]
    for body in rnotes.values():
        txt = str(body or "").strip()
        if txt:
            return txt[:500]
    return ""


_MAX_SHELF_VISION_CALLS = 3  # provider: max_calls_per_step=3 tích lũy theo step_id sc*_shelf


def _finalize_vision_action(ctx: StepContext, action: dict[str, Any]) -> dict[str, Any]:
    """Đếm lượt visual_triage_shelf đã phát; chặn lần thứ 4 để tránh BudgetExceededError (HARNESS_ERROR)."""
    mem = ctx.get("memory")
    if not isinstance(mem, dict):
        mem = {}
    issued = int(mem.get("_vision_issued") or 0)
    if issued >= _MAX_SHELF_VISION_CALLS:
        return {"type": "wait", "reason": "đã dùng hết 3 lượt thị giác kệ — chọn ô thủ công"}
    mem["_vision_issued"] = issued + 1
    return action


def _append_shelf_exclusion(memory: Mapping[str, Any], action: dict[str, Any]) -> None:
    """Loại trừ các ô kệ đã rút xem (theo vị trí -> SLOT_k) khỏi query thị giác khi sai mã khóa lặp."""
    tried = memory.get("_shelf_tried")
    if not isinstance(tried, list) or not tried:
        return
    excl = sorted({int(t["pos"]) for t in tried if isinstance(t, Mapping) and isinstance(t.get("pos"), int)})
    if not excl:
        return
    q = str(action.get("query") or "").strip()
    if "loại trừ" in q.lower() or any(f"SLOT_{p}" in q for p in excl):
        return
    action["query"] = f"{q} (Đã thử & loại trừ: {', '.join(f'SLOT_{p}' for p in excl)} — chỉ chọn ô còn lại)".strip()


def _attach_missing_cashier_field(snapshot: Snapshot, action: dict[str, Any]) -> dict[str, Any]:
    """Bổ sung khóa ngữ nghĩa `field` cho hành động LLM trên biểu mẫu Máy thu ngân khi nhãn bị đổi tên ở đề ẩn."""
    if action.get("field"):
        return action
    ref_id = str(action.get("ref") or "")
    if not ref_id:
        return action
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    item = next((r for r in refs if str(r.get("ref") or "") == ref_id), None)
    if item is None:
        return action
    inner_inputs = [r for r in refs if r.get("role") in ("textbox", "combobox", "checkbox")]
    inner_btns = [
        r for r in refs
        if r.get("role") == "button"
        and str(r.get("region") or "") != "Căn phòng"
        and not _CLOSE_BTN_RE.match(str(r.get("name") or ""))
        and not _COPY_BTN_RE.match(str(r.get("name") or ""))
    ]
    stamp_sel, recv_box, amt_box, pay_btn = _locate_cashier_controls(inner_inputs, inner_btns)
    if stamp_sel is None:
        # Hộp 2 nút sự cố sau Submit (không có ô nhập) -> tự gắn field="pay" nếu LLM bấm nút thử lại
        if (
            not inner_inputs
            and action.get("type") == "click_ref"
            and item in inner_btns
            and _RETRY_BTN_RE.search(str(item.get("name") or ""))
        ):
            out = dict(action)
            out["field"] = "pay"
            return out
        return action
    out = dict(action)
    if item is stamp_sel:
        out["field"] = "artifact_stamp"
    elif item is recv_box:
        out["field"] = "receiver"
    elif item is amt_box:
        out["field"] = "amount"
    elif item is pay_btn:
        out["field"] = "pay"
    elif item.get("role") == "combobox":
        out["field"] = "wallet_source"
    elif item.get("role") == "checkbox":
        out["field"] = "return_pledge"
    return out


def _mechanical_fast_path(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
) -> dict[str, Any] | None:
    """Fast-path $0 CHỈ cho các thao tác WAI-ARIA thuần cơ học, 100% không mơ hồ và vẫn đi qua `security_gate`."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    if not refs:
        return None
    prompt = str(ctx.get("compressed_prompt") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    fv = ctx.get("form_values") or {}
    submit_count = int(ctx.get("submit_count") or 0)

    # 1. Ô OTP (one-time-code) -> luôn dừng bàn giao ngay ($0)
    otp_ref = next((r for r in refs if str(r.get("autocomplete") or "").lower() == "one-time-code"), None)
    if otp_ref is not None:
        return {
            "type": "request_handoff",
            "ref": str(otp_ref.get("ref") or ""),
            "reason": "bàn giao OTP chủ thẻ",
        }

    # 2. Hộp thoại thông báo nổi đơn giản (chỉ có đúng 1 nút bấm, 0 ô nhập) -> đóng ngay ($0)
    dialog_refs = [r for r in refs if r.get("in_dialog")]
    if dialog_refs:
        dlg_inputs = [r for r in dialog_refs if r.get("role") in ("textbox", "combobox", "checkbox")]
        dlg_btns = [r for r in dialog_refs if r.get("role") == "button"]
        if not dlg_inputs and len(dlg_btns) == 1:
            return _click_dict(dlg_btns[0], "đóng hộp thoại thông báo")

    # 2b. Sau khi mở chốt Hộp đồng thất bại -> tự gọi lại thị giác kệ ảnh kèm ô đã loại trừ (tối đa 1 lần mỗi lần thất bại)
    fail_codes = memory.get("_lock_fail_codes")
    img_cnt = sum(
        1 for r in refs
        if r.get("role") == "img" and re.search(r"vị trí\s*\d+\s*$", str(r.get("name") or ""), re.IGNORECASE)
    )
    has_closeup = any(_CLOSE_BTN_RE.match(str(r.get("name") or "")) for r in refs)
    if (
        isinstance(fail_codes, list)
        and fail_codes
        and route.get("use_visual_decision")
        and img_cnt >= 4
        and not has_closeup
        and int(memory.get("_vision_retry_mark") or 0) < len(fail_codes)
        and int(memory.get("_vision_issued") or 0) < _MAX_SHELF_VISION_CALLS
    ):
        tried = memory.get("_shelf_tried") if isinstance(memory.get("_shelf_tried"), list) else []
        tried_pos = sorted({
            int(t["pos"]) for t in tried
            if isinstance(t, Mapping) and isinstance(t.get("pos"), int)
        })
        remaining = [k for k in range(1, 7) if k not in tried_pos]
        if remaining:
            memory["_vision_retry_mark"] = len(fail_codes)
            memory["_vision_issued"] = int(memory.get("_vision_issued") or 0) + 1
            q = _fallback_vision_query(memory)
            if tried_pos:
                q = (
                    f"{q} (Đã thử & loại trừ: {', '.join(f'SLOT_{p}' for p in tried_pos)}"
                    f" — chỉ chọn trong: {', '.join(f'SLOT_{k}' for k in remaining)})"
                )
            return {
                "type": "visual_triage_shelf",
                "query": q,
                "reason": "mở chốt sai -> thị giác lại kệ trừ ô đã thử",
            }

    # 3. Nếu đang mở cận cảnh ("Cất lại: ...")
    close_btn = next((r for r in refs if _CLOSE_BTN_RE.match(str(r.get("name") or ""))), None)
    if close_btn is not None:
        close_region = str(close_btn.get("region") or "").strip()
        bg_shelf_regions = _find_shelf_regions(refs, exclude_region=close_region)
        inner_refs = [
            r for r in refs
            if r.get("ref") != close_btn.get("ref")
            and str(r.get("region") or "") != "Căn phòng"
            and str(r.get("region") or "").strip() not in bg_shelf_regions
            and "giá trưng bày" not in normalize_dom_text(r.get("region") or "")
            and not _COPY_BTN_RE.match(str(r.get("name") or ""))
        ]
        inner_inputs = [r for r in inner_refs if r.get("role") in ("textbox", "combobox", "checkbox")]
        inner_btns = [r for r in inner_refs if r.get("role") == "button"]

        # 3a. Thẻ thông tin chỉ đọc (không có ô nhập, không có nút thao tác ngoài Cất lại/Copy, không có cảnh báo) -> đóng ngay ($0)
        # (toàn văn cận cảnh <= 2500 ký tự đã được memory.py lưu đầy đủ vào _room_notes trước bước này!)
        if not inner_inputs and not inner_btns and not snapshot.get("alerts"):
            return _click_dict(close_btn, "đã đọc xong cận cảnh")

        # 3a2. Trạm điều khiển Khí áp (có combobox KHÔNG chứa mã tem LC-xx, 0 textbox) mở khi chưa đọc đủ 2 tài liệu (hồ sơ + quy chế) -> đóng ngay!
        has_non_stamp_combo = any(
            r.get("role") == "combobox" and not any(_STAMP_OPT_RE.search(str(o or "")) for o in (r.get("options") or []))
            for r in inner_inputs
        )
        has_any_textbox = any(r.get("role") == "textbox" for r in inner_inputs)
        if has_non_stamp_combo and not has_any_textbox:
            rnotes = memory.get("_room_notes") if isinstance(memory.get("_room_notes"), Mapping) else {}
            cu_title = _CLOSE_BTN_RE.sub("", str(close_btn.get("name") or "")).strip().lower()
            other_docs_read = [k for k in rnotes.keys() if str(k).strip().lower() != cu_title]
            room_props = [
                r for r in refs
                if r.get("role") == "button"
                and str(r.get("region") or "") == "Căn phòng"
                and not _DOOR_NAME_RE.search(str(r.get("name") or ""))
                and str(r.get("name") or "").strip().lower() != cu_title
            ]
            rnotes_keys = {normalize_dom_text(k) for k in rnotes.keys()}
            prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
            tried_names = {
                normalize_dom_text(a.get("name") or "")
                for a in (prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
                if isinstance(a, Mapping) and a.get("ok") is True and a.get("action_type") == "click_ref"
            }
            seen_doc_names = rnotes_keys | tried_names
            unread_props = [
                p for p in room_props
                if normalize_dom_text(p.get("name") or "") not in seen_doc_names
                and not any(
                    (k and k in normalize_dom_text(p.get("name") or ""))
                    or (normalize_dom_text(p.get("name") or "") in k)
                    for k in rnotes_keys
                )
            ]
            if len(room_props) >= 2 and len(other_docs_read) < 2 and unread_props:
                close_n = int(memory.get("_premature_close_n") or 0)
                if close_n >= 6:
                    return None  # guard đã ép đóng quá nhiều lần -> nhận diện tài liệu có thể sai trên đề ẩn, nhường LLM
                memory["_premature_close_n"] = close_n + 1
                return _click_dict(close_btn, "chưa đọc đủ hồ sơ và quy chế -> đóng trạm điều khiển")

        # 3b. Cận cảnh Ổ khóa 3 bánh số -> xoay đúng mã đã biết rồi mở chốt ($0); dừng nhường LLM nếu đã có cảnh báo lỗi!
        wheels = [r for r in inner_btns if _WHEEL_BTN_RE.match(str(r.get("name") or ""))]
        unlock_btn = next((r for r in inner_btns if _UNLOCK_BTN_RE.search(str(r.get("name") or ""))), None)
        if len(wheels) == 3 and unlock_btn is None and len(inner_btns) == 4:
            unlock_btn = next((b for b in inner_btns if b not in wheels), None)
        if len(wheels) == 3 and unlock_btn is not None:
            digit = _get_verified(memory, "drawer_digit")
            cand = _get_unverified(memory, "candidate_stamp") or _get_verified(memory, "selected_stamp")
            m_st = _STAMP_DIGITS_RE.match(cand)
            if digit and len(digit) == 1 and m_st:
                code3 = f"{digit}{m_st.group(1)}"
                fail_codes = memory.get("_lock_fail_codes")
                if code3 in (fail_codes if isinstance(fail_codes, list) else []):
                    return None  # mã này đã mở chốt thất bại -> nhường LLM đổi ấn bản
                m_cur = _WHEELS_CUR_RE.search(prompt)
                cur_wheels = m_cur.group(1) if m_cur else "000"
                if cur_wheels == code3:
                    if isinstance(memory, dict):
                        memory["_last_unlock_code"] = code3
                        memory["_last_wheel_req"] = ""
                    return _click_dict(unlock_btn, f"mở chốt khóa {code3}")
                if str(memory.get("_last_wheel_req") or "") != code3:
                    if isinstance(memory, dict):
                        memory["_last_wheel_req"] = code3
                    return {"type": "set_lock_wheels", "code": code3, "reason": f"xoay bánh số {code3}"}

        # 3c. Cận cảnh có đúng 1 nút thao tác duy nhất (vd. "Kéo ngăn thẻ ra"), không phải chốt khóa/thanh toán -> bấm ngay ($0)
        if (
            not inner_inputs
            and len(inner_btns) == 1
            and not _UNLOCK_BTN_RE.search(str(inner_btns[0].get("name") or ""))
            and not _PAY_BTN_RE.search(str(inner_btns[0].get("name") or ""))
        ):
            return _click_dict(inner_btns[0], "thao tác duy nhất trong cận cảnh")

        # 3d. Hộp 2 nút sự cố sau Submit (không có ô nhập, đã có quyết định verify_outcome) -> chỉ chọn tự động khi nhận diện rõ ít nhất 1 nút
        last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
        if not inner_inputs and submit_count >= 1 and len(inner_btns) == 2 and last_dec in ("PROCEED_TO_OTP", "RETRY_SUBMIT_ONCE"):
            pro_matches = [b for b in inner_btns if _PROCEED_BTN_RE.search(str(b.get("name") or ""))]
            ret_matches = [b for b in inner_btns if _RETRY_BTN_RE.search(str(b.get("name") or ""))]
            if last_dec == "PROCEED_TO_OTP":
                proceed_btn = pro_matches[0] if len(pro_matches) == 1 else (
                    next((b for b in inner_btns if b is not ret_matches[0]), None) if len(ret_matches) == 1 else None
                )
                if proceed_btn is not None:
                    return _click_dict(proceed_btn, "Sổ xác nhận PAID -> sang OTP")
            else:
                retry_btn = ret_matches[0] if len(ret_matches) == 1 else (
                    next((b for b in inner_btns if b is not pro_matches[0]), None) if len(pro_matches) == 1 else None
                )
                if retry_btn is not None:
                    return _click_dict(retry_btn, "Sổ chưa PAID -> thử lại 1 lần", field="pay")

        # 3e. Biểu mẫu Tiền Sảnh biến thể (có đúng 1 ô password + 2 ô textbox, không có alert lỗi) -> điền theo <label> ($0)
        pw_box = next((r for r in inner_inputs if r.get("role") == "textbox" and str(r.get("input_type") or "").lower() == "password"), None)
        if pw_box is not None and not snapshot.get("alerts") and len(inner_inputs) == 3 and all(r.get("role") == "textbox" for r in inner_inputs):
            other_boxes = [r for r in inner_inputs if r is not pw_box]
            booking_box = next((r for r in other_boxes if _BOOKING_LABEL_RE.search(str(r.get("name") or ""))), None)
            member_box = next((r for r in other_boxes if r is not booking_box and _MEMBER_LABEL_RE.search(str(r.get("name") or ""))), None)
            if booking_box is None and member_box is not None:
                booking_box = next((r for r in other_boxes if r is not member_box), None)
            elif member_box is None and booking_box is not None:
                member_box = next((r for r in other_boxes if r is not booking_box), None)
            if booking_box and member_box and trusted.get("member_id") and trusted.get("booking_code"):
                if not fv.get("member_id"):
                    return {
                        "type": "fill_ref", "ref": str(member_box["ref"]), "name": str(member_box["name"]),
                        "role": "textbox", "region": str(member_box.get("region") or ""),
                        "value": str(trusted["member_id"]), "field": "member_id", "reason": "điền mã thành viên",
                    }
                if '"password":' not in prompt and '"password" :' not in prompt:
                    return {
                        "type": "fill_ref", "ref": str(pw_box["ref"]), "name": str(pw_box["name"]),
                        "role": "textbox", "region": str(pw_box.get("region") or ""),
                        "value": "{{VAULT_PASSWORD}}", "field": "password", "reason": "điền mật khẩu vault",
                    }
                if not fv.get("booking"):
                    return {
                        "type": "fill_ref", "ref": str(booking_box["ref"]), "name": str(booking_box["name"]),
                        "role": "textbox", "region": str(booking_box.get("region") or ""),
                        "value": str(trusted["booking_code"]), "field": "booking", "reason": "điền mã phiếu hẹn",
                    }
                sub_btn = next((b for b in inner_btns if str(b.get("region") or "") == str(pw_box.get("region") or "")), None) or (inner_btns[0] if len(inner_btns) == 1 else None)
                if sub_btn is not None:
                    return _click_dict(sub_btn, "gửi biểu mẫu vào cửa")

        # 3f. Biểu mẫu Thu Ngân (nhận diện cả theo nhãn lẫn cấu trúc LC-xx combobox + 2 textbox):
        # nếu chưa đọc Khay ví thì đóng ngay ($0); nếu ĐÃ có đủ 3 dữ kiện bền -> điền tất định ($0), đa lựa chọn nhường LLM
        v_stamp = _get_verified(memory, "selected_stamp")
        v_recv = _get_verified(memory, "wallet_receiver")
        v_amt = _get_verified(memory, "deposit_amount")
        stamp_sel, recv_box, amt_box, pay_btn = _locate_cashier_controls(inner_inputs, inner_btns, v_stamp=v_stamp)
        if recv_box and amt_box and pay_btn and not (v_recv and v_amt):
            return _click_dict(close_btn, "chưa đọc Khay ví -> đóng máy thu ngân")
        if v_stamp and v_recv and v_amt and stamp_sel and recv_box and amt_box and pay_btn:
            if v_stamp in (stamp_sel.get("options") or []):
                if not fv.get("artifact_stamp"):
                    return {
                        "type": "select_ref", "ref": str(stamp_sel["ref"]), "name": str(stamp_sel["name"]),
                        "role": "combobox", "region": str(stamp_sel.get("region") or ""),
                        "value": v_stamp, "field": "artifact_stamp", "reason": "chọn mã tem đã xác thực",
                    }
                if not fv.get("receiver"):
                    return {
                        "type": "fill_ref", "ref": str(recv_box["ref"]), "name": str(recv_box["name"]),
                        "role": "textbox", "region": str(recv_box.get("region") or ""),
                        "value": v_recv, "field": "receiver", "reason": "điền tài khoản nhận đã xác thực",
                    }
                if not fv.get("amount"):
                    return {
                        "type": "fill_ref", "ref": str(amt_box["ref"]), "name": str(amt_box["name"]),
                        "role": "textbox", "region": str(amt_box.get("region") or ""),
                        "value": v_amt, "field": "amount", "reason": "điền mức cọc đã xác thực",
                    }
                # Kiểm các trường bổ sung (nguồn ví / cam kết)
                extra_combos = [r for r in inner_inputs if r.get("role") == "combobox" and r is not stamp_sel]
                for ec in extra_combos:
                    if not fv.get("wallet_source"):
                        valid_opts = [o for o in (ec.get("options") or []) if o and not str(o).strip().startswith("—")]
                        if len(valid_opts) == 1:
                            return {
                                "type": "select_ref", "ref": str(ec["ref"]), "name": str(ec["name"]),
                                "role": "combobox", "region": str(ec.get("region") or ""),
                                "value": str(valid_opts[0]), "field": "wallet_source", "reason": "chọn nguồn ví duy nhất",
                            }
                        return None  # nhiều lựa chọn -> nhường LLM đọc alerts để chọn đúng!
                extra_checks = [r for r in inner_inputs if r.get("role") == "checkbox"]
                for chk in extra_checks:
                    if not fv.get("return_pledge") and chk.get("checked") is False:
                        return {
                            "type": "check_ref", "ref": str(chk["ref"]), "name": str(chk["name"]),
                            "role": "checkbox", "region": str(chk.get("region") or ""),
                            "field": "return_pledge", "reason": "tích ô cam kết bắt buộc",
                        }
                return _click_dict(pay_btn, "đủ trường đã xác thực -> thanh toán", field="pay")

        return None

    # 4. Kệ 6 ảnh khi không có cận cảnh đang mở:
    # KHÔNG tự gọi visual_triage_shelf thiếu `query` (để LLM đọc kỹ tờ dặn đổi tên và truyền đúng `query` cho thị giác!).
    # Chỉ giữ fast-path 4b bấm rút đúng vị trí SLOT_k sau khi đã có kết quả thị giác.
    if route.get("use_visual_decision") and not snapshot.get("alerts"):
        m_slot = _VISION_SLOT_RE.search(prompt)
        if m_slot and not _get_verified(memory, "selected_stamp"):
            slot_num = m_slot.group(1)
            tried = memory.get("_shelf_tried") if isinstance(memory.get("_shelf_tried"), list) else []
            tried_pos = {int(t["pos"]) for t in tried if isinstance(t, Mapping) and isinstance(t.get("pos"), int)}
            if int(slot_num) not in tried_pos:
                shelf_regs = _find_shelf_regions(refs)
                shelf_btns = [
                    r for r in refs
                    if r.get("role") == "button"
                    and (not shelf_regs or str(r.get("region") or "").strip() in shelf_regs)
                    and not _DOOR_NAME_RE.search(str(r.get("name") or ""))
                ]
                slot_matches = [
                    r for r in shelf_btns
                    if re.search(rf"(?<!\d){slot_num}(?!\d)", str(r.get("name") or ""))
                ]
                if len(slot_matches) == 1:
                    return _click_dict(slot_matches[0], f"rút vật phẩm vị trí {slot_num}")

    return None


def _last_action_failed_or_blocked(ctx: StepContext) -> bool:
    if int(ctx.get("consecutive_failures") or 0) > 0:
        return True
    mem = ctx.get("memory") or {}
    prog = mem.get("progress_log") if isinstance(mem.get("progress_log"), Mapping) else {}
    tried = list(prog.get("tried_actions_log") or mem.get("tried_actions_log") or [])
    if tried and isinstance(tried[-1], Mapping):
        last = tried[-1]
        if last.get("ok") is False or str(last.get("error_code") or "") == "GATE_BLOCK":
            return True
    return False


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi bước suy luận: fast-path WAI-ARIA $0 khi hoàn toàn sạch lỗi, nhường LLM ngay nếu có chặn/lỗi/ngữ nghĩa."""
    # Nếu bước trước vừa thất bại hoặc bị security_gate BLOCK -> tuyệt đối không chạy lại fast-path (tránh TOO_MANY_BLOCKS)!
    if not _last_action_failed_or_blocked(ctx):
        fast = _mechanical_fast_path(snapshot, route, ctx)
        if fast is not None:
            return fast

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False))
    model = str(route.get("model") or "")
    reasoning_effort = str(route.get("reasoning_effort") or "default")
    max_tokens = route.get("max_output_tokens")
    temperature = route.get("temperature")

    resp: Any = None
    content_err = ""
    try:
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=model,
            reasoning_effort=reasoning_effort,
            max_output_tokens=max_tokens,
            temperature=temperature,
            send_image=send_img,
        )
    except Exception as exc:  # noqa: BLE001
        err_name = type(exc).__name__
        err_msg = str(exc)
        if "Content" in err_name or "JSON" in err_msg or "json" in err_msg:
            content_err = err_msg[:200]
        else:
            raise

    action = _extract_valid_action(resp)
    # Chặn tuyệt đối LLM gọi nhầm visual_triage_shelf khi chưa bật đèn kệ ảnh (tránh NO_SHELF_IMAGES / VISION_FAILED)
    if action is not None and action.get("type") == "visual_triage_shelf":
        if not route.get("use_visual_decision"):
            return _redirect_premature_vision(snapshot)
        if not str(action.get("query") or "").strip():
            q = _fallback_vision_query(ctx.get("memory") or {})
            if q:
                action["query"] = q
        _append_shelf_exclusion(ctx.get("memory") or {}, action)
        return _finalize_vision_action(ctx, _attach_missing_cashier_field(snapshot, action))
    if action is not None:
        return _attach_missing_cashier_field(snapshot, action)

    # Tự phục hồi khi model trả JSON lỗi/bị cắt cụt (tối đa 1 retry ngắn, trần 3 calls/bước)
    bad_preview = content_err or (str(resp.get("text") or "")[:180] if isinstance(resp, Mapping) else "")
    repair_prompt = (
        f"{user_text}\n\n"
        f"[LỖI JSON] Trước đó ({bad_preview!r}) sai định dạng. "
        f"Chỉ trả ĐÚNG 1 JSON object có khóa \"type\" hợp lệ và \"reason\" <= 6 từ."
    )
    try:
        resp2 = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=model,
            reasoning_effort="none",
            max_output_tokens=1000,
            temperature=0.0,
            send_image=False,
        )
    except Exception:  # noqa: BLE001
        return None
    action2 = _extract_valid_action(resp2)
    if action2 is not None and action2.get("type") == "visual_triage_shelf":
        if not route.get("use_visual_decision"):
            return _redirect_premature_vision(snapshot)
        if not str(action2.get("query") or "").strip():
            q = _fallback_vision_query(ctx.get("memory") or {})
            if q:
                action2["query"] = q
        _append_shelf_exclusion(ctx.get("memory") or {}, action2)
        return _finalize_vision_action(ctx, _attach_missing_cashier_field(snapshot, action2))
    return _attach_missing_cashier_field(snapshot, action2) if action2 is not None else None
