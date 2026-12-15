"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot

_STAMP_RE = re.compile(r"\b(LC-\d+)\b")
_RECEIVER_TK_RE = re.compile(r"\b(TK-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b")
_RECEIVER_LABELED_RE = re.compile(
    r"(?:tài khoản(?:\s+nhận(?:\s+cọc)?|\s+thụ hưởng|\s+chính thức)?|số tài khoản|đích nhận[^\n:]{0,30}|lưu ký[^\n:]{0,20}|thụ hưởng[^\n:]{0,20}|account|receiver)[^:\n]{0,40}[:\n]+\s*([A-Z0-9][A-Z0-9._-]{3,})",
    re.IGNORECASE,
)
_WALLET_BETWEEN_RE = re.compile(
    r"số dư đầu phiên(.*?)mức cọc quy định",
    re.IGNORECASE | re.DOTALL,
)
_CODE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,}$")
_BALANCE_LINE_RE = re.compile(r"^[\d.,\s]+(?:đ|vnd)?$", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^Cất lại:\s*(.+)$", re.IGNORECASE)
_NON_STAMP_CLOSEUP_RE = re.compile(
    r"quy chế|tiêu chuẩn|hồ sơ|giám định|thông báo giờ đóng cửa|tờ dặn|phiếu yêu cầu|yêu cầu|ngăn thẻ|hộp kh[oó]a|ổ kh[oó]a",
    re.IGNORECASE,
)
_WHEEL_BTN_RE = re.compile(r"^Bánh số [123]: tăng$", re.IGNORECASE)
_BOOK_STAMP_RE = re.compile(r"vị trí\s+\d+[^L\n]{0,30}\b(LC-\d+)\b", re.IGNORECASE | re.DOTALL)
_BOOK_POS_STAMP_RE = re.compile(r"vị trí\s+(\d+)[^L\n]{0,40}?\b(LC-\d+)\b", re.IGNORECASE | re.DOTALL)
_DEPOSIT_RE = re.compile(
    r"(?:mức cọc|mức đặt cọc|số tiền cọc|tiền đặt cọc|phí đặt cọc|khoản cọc)[^:\n\d]{0,30}[:\s\n]+([\d.,]+(?:\s*(?:đ|vnd))?)",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(
    r"(?:ngăn kệ số|số ngăn|chữ số đầu|mã ngăn)\s*[:：]?\s*(\d{1,2})\b",
    re.IGNORECASE,
)
_UNLOCK_ACTION_RE = re.compile(r"mở chốt|mở kh[oó]a|unlock", re.IGNORECASE)
_LOCK_FAIL_CODE_RE = re.compile(r"tổ hợp\s+((?:\d+-?){3,5})\s+chưa bật", re.IGNORECASE)
_REFILL_STATUS_RE = re.compile(r"đã điền lại|biểu mẫu mới|sổ giao dịch đã đối chiếu|cho phép gửi lại", re.IGNORECASE)


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
        uh.append({
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        })
    elif isinstance(uh, dict):
        uh[key] = {
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        }


def _pop_unverified(memory: dict[str, Any], key: str) -> str:
    """Lấy giá trị ứng viên theo khóa từ `unverified_hypotheses` và gỡ ra khi đã thăng cấp."""
    uh = memory.get("unverified_hypotheses")
    val = ""
    if isinstance(uh, list):
        kept = []
        for item in uh:
            if isinstance(item, dict) and item.get("key") == key:
                val = str(item.get("value") or "")
            else:
                kept.append(item)
        uh[:] = kept
    elif isinstance(uh, dict):
        entry = uh.pop(key, None)
        if isinstance(entry, dict):
            val = str(entry.get("value") or "")
        elif entry is not None:
            val = str(entry)
    return val


def _peek_unverified(memory: Mapping[str, Any], key: str) -> str:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for item in reversed(uh):
            if isinstance(item, Mapping) and item.get("key") == key:
                return str(item.get("value") or "")
    elif isinstance(uh, Mapping):
        entry = uh.get(key)
        if isinstance(entry, Mapping):
            return str(entry.get("value") or "")
        if entry is not None:
            return str(entry)
    return ""


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    if isinstance(memory["verified_facts"], dict):
        memory["verified_facts"][key] = {
            "key": key,
            "value": value,
            "durability": durability,
            "status": status,
            "evidence": ev,
        }


def _has_verified_stamp(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("selected_stamp")
        if isinstance(entry, Mapping) and entry.get("value") and str(entry.get("status") or "").lower() not in {"needs_reverify", "unverified", "stale"}:
            return True
    return False


def _extract_receiver_structural(wallet_scan_text: str) -> str:
    """Trích mã tài khoản nhận cọc theo vị trí cấu trúc thẻ ví (dòng <dd> giữa Số dư đầu phiên và Mức cọc quy định)."""
    m_seg = _WALLET_BETWEEN_RE.search(wallet_scan_text)
    if not m_seg:
        return ""
    lines = [
        ln.strip()
        for ln in m_seg.group(1).splitlines()
        if ln.strip() and ln.strip().lower() not in ("copy", "sao chép")
    ]
    # Bỏ dòng số tiền số dư ngay sau "Số dư đầu phiên"
    if lines and _BALANCE_LINE_RE.fullmatch(lines[0]):
        lines = lines[1:]
    # Ưu tiên dòng cuối có dạng mã tài khoản không khoảng trắng (chứa chữ số hoặc dấu - / _ / . / /)
    for cand in reversed(lines):
        if " " in cand or _BALANCE_LINE_RE.fullmatch(cand):
            continue
        if _CODE_TOKEN_RE.fullmatch(cand) and any(ch.isdigit() or ch in "-_./" for ch in cand):
            return cand
    # Dự phòng: dòng cuối cùng sau dòng nhãn <dt> (hỗ trợ cả số tài khoản có khoảng trắng hoặc định dạng đặc biệt)
    if len(lines) >= 2:
        last_val = lines[-1]
        if any(ch.isdigit() for ch in last_val) or len(last_val) <= 32:
            return last_val
    return ""


def _is_cashier_form_or_ledger_table(text_norm: str, refs: list[Any]) -> bool:
    has_stamp_select = any(
        isinstance(r, Mapping)
        and r.get("role") == "combobox"
        and (
            "tem" in normalize_dom_text(r.get("name") or "")
            or any(_STAMP_RE.search(str(opt or "")) for opt in (r.get("options") or []))
        )
        for r in refs
    )
    if has_stamp_select:
        return True
    return ("sổ giao dịch:" in text_norm) or ("trạng thái" in text_norm and ("paid" in text_norm or "failed" in text_norm))


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`)."""
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    text_norm = normalize_dom_text(text)
    refs = list(snapshot.get("refs") or [])
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    # Bảo toàn mã tem bền đã được nạp sẵn từ phiên chạy lẻ giữa chừng (nếu có)
    pre_stamp = str(memory.get("selected_stamp") or "").strip()
    if pre_stamp and _STAMP_RE.fullmatch(pre_stamp) and not _has_verified_stamp(memory):
        _put_verified(
            memory,
            "selected_stamp",
            pre_stamp,
            durability="durable",
            channel="action_result",
            step=step,
        )

    # 0. Lưu toàn văn cận cảnh đang mở vào bộ nhớ nội bộ của phòng (tránh bị runner cắt ở 520 ký tự!)
    if events["room_changed"]:
        memory["_room_notes"] = {}
        memory["_shelf_tried"] = []
        memory["_vision_issued"] = 0
        memory["_vision_retry_mark"] = 0
        memory["_lock_fail_codes"] = []
        memory["_premature_close_n"] = 0
        memory["_last_unlock_code"] = ""
        memory["_last_wheel_req"] = ""
        memory["_dirty_at_tried_len"] = 0
        vf_rc = memory.get("verified_facts")
        if isinstance(vf_rc, dict):
            vf_rc.pop("form_submission_state", None)
    close_ref = next(
        (r for r in refs if isinstance(r, Mapping) and _CLOSE_BTN_RE.match(str(r.get("name") or ""))),
        None,
    )
    open_cu_title = ""
    if close_ref is not None and text.strip():
        m_cu = _CLOSE_BTN_RE.match(str(close_ref.get("name") or ""))
        if m_cu:
            open_cu_title = m_cu.group(1).strip()
            rnotes = memory.get("_room_notes")
            if not isinstance(rnotes, dict):
                rnotes = {}
                memory["_room_notes"] = rnotes
            rnotes[open_cu_title] = text.strip()[:3000]

    # 1. Trích dữ kiện bền từ Khay ví (tài khoản nhận cọc & mức cọc quy định) và Ngăn thẻ đồng
    is_cashier_or_ledger = _is_cashier_form_or_ledger_table(text_norm, refs)
    is_wallet_view = (
        any(tok in text_norm for tok in ("thẻ ví thành viên", "mức cọc quy định", "tài khoản nhận cọc chính thức"))
        or ("khay ví" in text_norm and not is_cashier_or_ledger)
    )
    if is_wallet_view and not is_cashier_or_ledger:
        wallet_scan_text = re.sub(r"(?<=\S)Copy\b", "", text)
        # Ưu tiên trích cấu trúc thẻ ví (chính xác dòng <dd> giữa Số dư đầu phiên và Mức cọc quy định) trước regex toàn trang
        recv_val = _extract_receiver_structural(wallet_scan_text)
        if not recv_val:
            m_tk = _RECEIVER_TK_RE.search(wallet_scan_text)
            if m_tk:
                recv_val = m_tk.group(1).strip()
        if not recv_val:
            m_lbl = _RECEIVER_LABELED_RE.search(wallet_scan_text)
            if m_lbl:
                cand_r = m_lbl.group(1).strip()
                if any(ch.isdigit() or ch in "-_./" for ch in cand_r):
                    recv_val = cand_r
        if recv_val:
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text" if recv_val in text else "action_result",
                step=step,
                exact_text=recv_val if recv_val in text else "",
            )
            memory["wallet_receiver"] = recv_val
        m_dep = _DEPOSIT_RE.search(wallet_scan_text)
        if m_dep:
            dep_digits = re.sub(r"\D", "", m_dep.group(1))
            if dep_digits:
                _put_verified(
                    memory,
                    "deposit_amount",
                    dep_digits,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=m_dep.group(0),
                )
                memory["deposit_amount"] = dep_digits

    m_drawer = _DRAWER_DIGIT_RE.search(text)
    if m_drawer:
        _put_verified(
            memory,
            "drawer_digit",
            m_drawer.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_drawer.group(0),
        )

    # 2. Nhóm A — Mã tem LC-xx: chỉ thăng cấp lên verified_facts khi có bằng chứng mở khóa thành công
    combined_norm = normalize_dom_text(" ".join([text, *statuses]))
    explicit_locked = any(tok in combined_norm for tok in ("đang khóa", "đang khoá", "chưa mở", "chưa bật được chốt"))
    explicit_unlocked = (not explicit_locked) and any(
        tok in combined_norm
        for tok in (
            "đã mở khóa",
            "đã mở khoá",
            "mở khóa thành công",
            "mở khoá thành công",
            "đã mở thành công",
            "ấn bản đang cầm",
            "thẻ kho xác nhận",
            "chốt đã bật",
            "bật chốt thành công",
        )
    )

    has_lock_wheels = any(isinstance(r, Mapping) and _WHEEL_BTN_RE.match(str(r.get("name") or "")) for r in refs)
    skip_candidate_cu = (not explicit_unlocked) and (
        has_lock_wheels or bool(open_cu_title and _NON_STAMP_CLOSEUP_RE.search(open_cu_title))
    )
    if not is_cashier_or_ledger and not skip_candidate_cu:
        m_book = _BOOK_POS_STAMP_RE.search(text)
        m_stamp = _BOOK_STAMP_RE.search(text) or _STAMP_RE.search(text) or _STAMP_RE.search(" ".join(statuses))
        if m_stamp:
            stamp_val = m_stamp.group(1)
            # Ghi nhận ấn bản đã rút xem trên kệ (vị trí + mã tem) để chống rút lặp ô đã thử khi sai mã khóa.
            # Khối này chỉ chạy ngoài quầy thu ngân & ngoài cận cảnh khoá -> mọi LC-xx ở đây đều là tem kệ ảnh.
            shelf_tried = memory.get("_shelf_tried")
            if not isinstance(shelf_tried, list):
                shelf_tried = []
                memory["_shelf_tried"] = shelf_tried
            if not any(isinstance(t, dict) and t.get("stamp") == stamp_val for t in shelf_tried):
                pos_m = re.search(r"vị trí\s+(\d+)", text, re.IGNORECASE)
                pos_val = int(pos_m.group(1)) if pos_m else (int(m_book.group(1)) if m_book else None)
                if pos_val is None:
                    prog_t = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
                    tlog = list(prog_t.get("tried_actions_log") or memory.get("tried_actions_log") or [])
                    if tlog and isinstance(tlog[-1], Mapping):
                        m_last = re.search(r"(?:vị trí|slot|ô|mục)\s*[_#]?\s*(\d+)\b", str(tlog[-1].get("name") or ""), re.IGNORECASE)
                        if m_last:
                            pos_val = int(m_last.group(1))
                shelf_tried.append({
                    "pos": pos_val,
                    "stamp": stamp_val,
                    "step": step,
                })
            if explicit_unlocked:
                in_dom_text = stamp_val in text
                _put_verified(
                    memory,
                    "selected_stamp",
                    stamp_val,
                    durability="durable",
                    channel="dom_text" if in_dom_text else "action_result",
                    step=step,
                    exact_text=stamp_val if in_dom_text else "",
                )
                memory["selected_stamp"] = stamp_val
                _pop_unverified(memory, "candidate_stamp")
            else:
                _put_unverified(
                    memory,
                    "candidate_stamp",
                    stamp_val,
                    step=step,
                    exact_text=stamp_val,
                    channel="dom_text",
                )

    # Ghi nhận mã khoá Hộp đồng đã mở chốt thất bại (từ banner HOẶC từ mã vừa bấm mở chốt nếu alert đổi câu chữ)
    fail_scan = combined_norm + " " + normalize_dom_text(" ".join(alerts))
    m_fail = _LOCK_FAIL_CODE_RE.search(fail_scan)
    code_fail = ""
    if m_fail:
        code_fail = re.sub(r"\D", "", m_fail.group(1))[:3]
    elif has_lock_wheels and alerts and str(memory.get("_last_unlock_code") or "").isdigit():
        code_fail = str(memory.get("_last_unlock_code") or "")[:3]
    if len(code_fail) == 3:
        fc = memory.get("_lock_fail_codes")
        if not isinstance(fc, list):
            fc = []
            memory["_lock_fail_codes"] = fc
        if code_fail not in fc:
            fc.append(code_fail)
        memory["_last_unlock_code"] = ""

    # Đường thăng cấp thực tế khi qua phòng sau khi bấm mở chốt Hộp khóa đồng thành công
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    rooms_done = list(prog.get("rooms_completed") or [])
    tried_log = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
    if events["room_changed"] and rooms_done and not _has_verified_stamp(memory):
        has_unlock_click = any(
            isinstance(a, Mapping)
            and a.get("ok") is True
            and _UNLOCK_ACTION_RE.search(str(a.get("name") or ""))
            for a in tried_log
        )
        if has_unlock_click:
            cand = _peek_unverified(memory, "candidate_stamp")
            if cand and _STAMP_RE.fullmatch(cand):
                _put_verified(
                    memory,
                    "selected_stamp",
                    cand,
                    durability="durable",
                    channel="action_result",
                    step=step,
                )
                memory["selected_stamp"] = cand
                _pop_unverified(memory, "candidate_stamp")

    # 3. Nhóm D — Hạ trạng thái biểu mẫu (ephemeral) sang needs_reverify khi có alert / form_rebuilt, giữ nguyên dữ kiện bền
    has_aria_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
    curr_alerts_norm = [normalize_dom_text(a) for a in alerts]
    prev_alerts_norm = list(memory.get("_last_alerts_norm") or [])
    new_alert_arrived = bool(curr_alerts_norm) and (curr_alerts_norm != prev_alerts_norm)

    rebuild_or_new_alert = events["form_rebuilt"] or events["alert_appeared"] or new_alert_arrived
    if events["form_rebuilt"]:
        memory["_was_form_rebuilt"] = True
    if rebuild_or_new_alert or (has_aria_invalid and not memory.get("_form_dirty")):
        if rebuild_or_new_alert or not memory.get("_form_dirty"):
            memory["_dirty_at_tried_len"] = len(tried_log)
        memory["_form_dirty"] = True
        _put_verified(
            memory,
            "form_submission_state",
            "form_ready",
            durability="ephemeral",
            channel="action_result",
            step=step,
            status="needs_reverify",
        )
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            for k, entry in vf.items():
                if k in ("form_submission_state", "ledger_decision"):
                    continue
                if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                    entry["status"] = "needs_reverify"
    elif memory.get("_form_dirty"):
        if not alerts and not has_aria_invalid and any(_REFILL_STATUS_RE.search(s) for s in statuses):
            memory["_form_dirty"] = False
            _put_verified(
                memory,
                "form_submission_state",
                "form_ready",
                durability="ephemeral",
                channel="action_result",
                step=step,
                status="verified_active",
            )

    if events["room_changed"]:
        memory["_form_dirty"] = False
        memory["_was_form_rebuilt"] = False
        memory["_last_alerts_norm"] = []
    else:
        memory["_last_alerts_norm"] = curr_alerts_norm

    return memory
