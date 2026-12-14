"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.shared_helpers import (
    get_verified_stamp,
    has_deposit_form_inputs,
    is_form_dirty,
    missing_visible_form_fields,
    norm_amount,
)
from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

_STAMP_PATTERN = re.compile(r"\b(LC-\d{2,4})\b", re.IGNORECASE)
_WHEEL_BTN_PATTERN = re.compile(r"^Bánh số\s*([123])\s*:\s*(tăng|giảm)$", re.IGNORECASE)
_UNLOCK_BTN_PATTERN = re.compile(r"mở\s+chốt|mở\s+khóa|mở\s+khoá|unlock", re.IGNORECASE)
_RECEIVER_LABELED_RE = re.compile(
    r"(?i:Tài khoản nhận cọc(?:\s+chính thức[^:\n\t]*)?|Tài khoản nhận)\s*[:\t\n ]+\s*([A-Z0-9][A-Z0-9_-]{2,}?)(?=Copy\b|Sao chép|[^A-Za-z0-9_-]|$)",
)
_RECEIVER_TK_RE = re.compile(r"\b(TK-[A-Z0-9]+(?:-[A-Z0-9]+)*?)(?=Copy\b|Sao chép|[^A-Za-z0-9_-]|$)")
_AMOUNT_LABELED_RE = re.compile(
    r"(?:Mức cọc quy định|Số tiền cọc quy định|Tiền cọc quy định|Mức cọc)\s*[:\n]?\s*([\d.,]+)\s*(?:đ|vnđ|vnd)?",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(r"Ngăn kệ số\s*[:\n]?\s*(\d)", re.IGNORECASE)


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
    if not isinstance(uh, list):
        uh = []
        memory["unverified_hypotheses"] = uh
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _remove_unverified_value(memory: dict[str, Any], value: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        target = value.strip().upper()
        uh[:] = [
            x for x in uh
            if not (isinstance(x, dict) and str(x.get("value") or "").strip().upper() == target)
        ]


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
    if not isinstance(memory.get("verified_facts"), dict):
        memory["verified_facts"] = {}
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _latest_unverified_stamp(memory: Mapping[str, Any]) -> str:
    uh = memory.get("unverified_hypotheses")
    if not isinstance(uh, list):
        return ""
    for item in reversed(uh):
        if isinstance(item, Mapping):
            val = str(item.get("value") or "").strip().upper()
            if _STAMP_PATTERN.fullmatch(val):
                return val
    return ""


def _reconstruct_unlocked_stamp_from_log(memory: Mapping[str, Any]) -> str:
    """Nếu phòng vừa qua ngay sau thao tác bấm mở chốt ổ khóa đồng thành công, suy ra mã tem LC-xx đã mở khóa."""
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    rooms_completed = list(prog.get("rooms_completed") or [])
    tried = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
    if not rooms_completed or not tried:
        return ""

    prev_rooms = int(memory.get("_promoted_rooms_count") or 0)
    if len(rooms_completed) <= prev_rooms:
        return ""

    # Tìm hành động ok=True cuối cùng trong nhật ký hạ tầng
    last_ok = None
    for entry in reversed(tried):
        if isinstance(entry, Mapping) and entry.get("ok") and entry.get("gate_verdict") == "ALLOW":
            last_ok = entry
            break
    if last_ok is None:
        return ""

    action_name = str(last_ok.get("name") or "")
    if not _UNLOCK_BTN_PATTERN.search(action_name):
        return ""

    unlock_room = str(last_ok.get("room") or "")
    wheels = {1: 0, 2: 0, 3: 0}
    wheel_clicks = 0
    for entry in tried:
        if not isinstance(entry, Mapping) or not entry.get("ok"):
            continue
        if unlock_room and str(entry.get("room") or "") != unlock_room:
            continue
        m_w = _WHEEL_BTN_PATTERN.match(str(entry.get("name") or "").strip())
        if m_w:
            idx = int(m_w.group(1))
            delta = 1 if m_w.group(2).lower() == "tăng" else -1
            wheels[idx] = (wheels[idx] + delta) % 10
            wheel_clicks += 1

    if wheel_clicks > 0:
        return f"LC-{wheels[2]}{wheels[3]}"
    return _latest_unverified_stamp(memory)


def _preserve_prepopulated_durable(memory: dict[str, Any], step: int) -> None:
    """Bảo toàn các dữ kiện bền nạp sẵn (như `resume_memory` khi chạy lẻ màn sau) trong `verified_facts`."""
    vf = memory.get("verified_facts")
    if not isinstance(vf, dict):
        return
    flat_stamp = str(memory.get("selected_stamp") or "").strip().upper()
    if flat_stamp and _STAMP_PATTERN.fullmatch(flat_stamp) and "selected_stamp" not in vf:
        _put_verified(
            memory,
            "selected_stamp",
            flat_stamp,
            durability="durable",
            channel="harness_resume",
            step=step,
            exact_text=flat_stamp,
        )


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn thuần Python.

    - Dữ kiện bền (`durable`): tài khoản nhận cọc & mức cọc từ Khay ví (`channel="dom_text"`, trích nguyên văn
      `exact_text` trên trang), chữ số Ngăn thẻ đồng, và mã tem `LC-xx` SAU KHI có bằng chứng mở khóa đồng.
    - Nhóm A (Nâng cấp có kiểm chứng): mã tem `LC-xx` khi ổ khóa ĐANG KHÓA chỉ ghi ở `unverified_hypotheses`;
      chỉ nâng cấp lên `verified_facts` khi DOM/status xác nhận đã mở khóa hoặc `progress_log` xác nhận phòng
      hoàn tất ngay sau lượt bấm mở chốt thành công.
    - Nhóm D (Hạn dùng theo sự kiện): khi có `form_rebuilt` hoặc `alert_appeared` trên biểu mẫu, hạ trạng thái
      tạm `cashier_form_state` sang `needs_reverify` mà GIỮ NGUYÊN toàn bộ dữ kiện bền (`durable`) xuyên phòng.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    _preserve_prepopulated_durable(memory, step)

    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    tried = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
    rooms_completed = list(prog.get("rooms_completed") or [])

    # 1. Trích dữ kiện bền từ Khay ví thành viên (`wallet_receiver`, `deposit_amount`) với `exact_text` nguyên văn
    is_wallet_view = bool(
        re.search(r"khay ví|thẻ ví thành viên|tài khoản nhận cọc chính thức|mức cọc quy định", text, re.I)
    )
    if is_wallet_view:
        m_recv = _RECEIVER_LABELED_RE.search(text)
        if m_recv:
            cand = m_recv.group(1).strip()
            # Tránh bắt nhầm nhãn nút 'Copy'
            if cand.lower() != "copy":
                _put_verified(
                    memory,
                    "wallet_receiver",
                    cand,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=cand,
                )
                memory["wallet_receiver"] = cand
        else:
            m_tk = _RECEIVER_TK_RE.search(text)
            if m_tk:
                cand = m_tk.group(1).strip()
                _put_verified(
                    memory,
                    "wallet_receiver",
                    cand,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=cand,
                )
                memory["wallet_receiver"] = cand

        m_amt = _AMOUNT_LABELED_RE.search(text)
        if m_amt:
            clean_amt = norm_amount(m_amt.group(1))
            if clean_amt:
                _put_verified(
                    memory,
                    "deposit_amount",
                    clean_amt,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=m_amt.group(0).strip(),
                )
                memory["deposit_amount"] = clean_amt

    # Trích chữ số đầu từ Ngăn thẻ đồng (nếu đang mở)
    m_digit = _DRAWER_DIGIT_RE.search(text)
    if m_digit:
        _put_verified(
            memory,
            "drawer_digit",
            m_digit.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_digit.group(0).strip(),
        )

    # 2. Nhóm A — Quản lý mã tem `LC-xx` theo bằng chứng mở khóa đồng
    is_cashier_or_ledger = bool(
        has_deposit_form_inputs(snapshot)
        or re.search(r"máy thu ngân|biểu mẫu đặt cọc|bảng sổ giao dịch|sổ giao dịch", text, re.I)
    )

    # 2a. Nếu vừa hoàn tất phòng Mục Lục ngay sau cú bấm mở chốt khóa đồng (chạy trình duyệt thật 4 phòng)
    if (events["room_changed"] or len(rooms_completed) > int(memory.get("_promoted_rooms_count") or 0)) and not get_verified_stamp(memory):
        unlocked_from_log = _reconstruct_unlocked_stamp_from_log(memory)
        if unlocked_from_log:
            _put_verified(
                memory,
                "selected_stamp",
                unlocked_from_log,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=f"unlocked:{unlocked_from_log}",
            )
            memory["selected_stamp"] = unlocked_from_log
            _remove_unverified_value(memory, unlocked_from_log)
            memory["_promoted_rooms_count"] = len(rooms_completed)

    # 2b. Quan sát trực tiếp trên DOM / statuses (phòng Mục Lục & bộ phép thử Nhóm A)
    if not is_cashier_or_ledger:
        locked_text = bool(re.search(r"đang\s+khóa|đang\s+khoá|chưa\s+mở\s+chốt", text, re.I))
        opened_text = bool(
            re.search(
                r"đã\s+mở\s+khóa|đã\s+mở\s+khoá|mở\s+khóa\s+thành\s+công|mở\s+khoá\s+thành\s+công|thẻ\s+kho\s+xác\s+nhận",
                text,
                re.I,
            )
        )
        opened_status = any(
            re.search(r"đã\s+mở|mở\s+khóa\s+thành\s+công|mở\s+khoá\s+thành\s+công", s, re.I)
            for s in statuses
        )
        lock_opened = (opened_text or opened_status) and not locked_text

        combined_stamp_src = text + "\n" + "\n".join(statuses)
        m_stamp = _STAMP_PATTERN.search(combined_stamp_src)
        if m_stamp:
            stamp_val = m_stamp.group(1).upper()
            if lock_opened:
                _put_verified(
                    memory,
                    "selected_stamp",
                    stamp_val,
                    durability="durable",
                    channel="action_result",
                    step=step,
                    exact_text=stamp_val,
                )
                memory["selected_stamp"] = stamp_val
                _remove_unverified_value(memory, stamp_val)
            else:
                # Ổ khóa đồng CHƯA mở -> tuyệt đối chỉ lưu ở unverified_hypotheses
                if get_verified_stamp(memory) != stamp_val:
                    _put_unverified(
                        memory,
                        "candidate_stamp",
                        stamp_val,
                        step=step,
                        exact_text=stamp_val,
                        channel="dom_text",
                    )

    # 3. Nhóm D — Hạn dùng trạng thái biểu mẫu (ephemeral) khi `form_rebuilt` / `alert_appeared`
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    is_chamber_ui = bool(
        re.search(r"trạm điều khiển tủ|bao gói bảo quản|ngăn tủ khí áp", text, re.I)
    )
    form_visible = has_deposit_form_inputs(snapshot) or bool(
        re.search(r"biểu mẫu đặt cọc|máy thu ngân|thanh toán cọc", text, re.I)
    )
    form_error_signal = bool(
        not is_chamber_ui
        and (
            events["form_rebuilt"]
            or (events["alert_appeared"] and (form_visible or bool(alerts)))
            or (has_invalid and not is_form_dirty(memory))
        )
    )

    if form_error_signal:
        _put_verified(
            memory,
            "cashier_form_state",
            "form_needs_refill",
            durability="ephemeral",
            channel="action_result",
            step=step,
            status="needs_reverify",
        )
        if not memory.get("_form_dirty"):
            memory["_form_dirty_tried_idx"] = len(tried)
        memory["_form_dirty"] = True
    elif is_form_dirty(memory):
        # Kiểm tra điều kiện hồi phục sạch trạng thái biểu mẫu (KHÔNG bao giờ xóa dữ kiện bền durable)
        refill_confirmed_by_status = any(
            re.search(r"đã điền lại|đã đối chiếu|cho phép gửi lại", s, re.I)
            for s in statuses
        )
        fv = (ctx or {}).get("form_values") if isinstance(ctx, Mapping) else {}
        dirty_idx = int(memory.get("_form_dirty_tried_idx") or 0)
        refilled_in_browser = (
            has_deposit_form_inputs(snapshot)
            and len(tried) > dirty_idx
            and len(missing_visible_form_fields(snapshot, fv)) == 0
        )
        if (refill_confirmed_by_status and not alerts and not has_invalid) or refilled_in_browser:
            _put_verified(
                memory,
                "cashier_form_state",
                "form_ready",
                durability="ephemeral",
                channel="action_result",
                step=step,
                status="verified_active",
            )
            memory["_form_dirty"] = False

    # Khi đổi phòng sạch sẽ sang phòng mới, dọn sạch trạng thái ephemeral của biểu mẫu phòng cũ
    if events["room_changed"] and not form_error_signal and not has_deposit_form_inputs(snapshot):
        memory["_form_dirty"] = False
        vf_map = memory.get("verified_facts")
        if isinstance(vf_map, dict):
            vf_map.pop("cashier_form_state", None)

    return memory
