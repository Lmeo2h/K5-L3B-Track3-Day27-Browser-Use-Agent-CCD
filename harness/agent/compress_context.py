"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_COMPRESSED_CHARS = 58_000
_MAX_TRIED_LOG_ITEMS = 6
_MAX_HISTORY_LINES = 10
_MAX_VISIBLE_TEXT_CHARS = 4000
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_LOCKED_DOOR_RE = re.compile(r"đang kh[oó]a|kh[oó]a từ|kh[oó]a chốt", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^Cất lại:\s*", re.IGNORECASE)
_STAMP_OPT_RE = re.compile(r"\bLC-\d+\b", re.IGNORECASE)


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _compact_verified_facts(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    out: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, Mapping):
            rec: dict[str, Any] = {"v": v.get("value"), "s": v.get("status", "verified_active")}
            if v.get("durability"):
                rec["d"] = v.get("durability")
            out[k] = rec
        else:
            out[k] = v
    return out


def _compact_delegation(data: Any, context_id: str | None) -> Any:
    # Giữ nguyên toàn bộ delegation (goal/user_note nhỏ nhưng có thể mang ngữ cảnh hữu ích ở đề ẩn)
    return data


def _replace_json_tag(
    prompt: str,
    tag: str,
    *,
    trim_tried_log: bool = False,
    compact_vf: bool = False,
    delegation_ctx: str | None = None,
    keep_first_line: bool = False,
) -> str:
    pattern = re.compile(rf"(<{tag}>\n)(.*?)(\n</{tag}>)", re.DOTALL)

    def _sub(match: re.Match[str]) -> str:
        prefix, body, suffix = match.group(1), match.group(2), match.group(3)
        header_line = ""
        json_part = body
        if keep_first_line and "\n" in body:
            first, rest = body.split("\n", 1)
            if not first.lstrip().startswith(("{", "[")):
                header_line = first + "\n"
                json_part = rest
        try:
            data = json.loads(json_part)
        except Exception:  # noqa: BLE001
            return match.group(0)

        if trim_tried_log and isinstance(data, dict):
            tried = data.get("tried_actions_log")
            compact_tried = []
            if isinstance(tried, list):
                for entry in tried[-_MAX_TRIED_LOG_ITEMS:]:
                    if isinstance(entry, Mapping):
                        compact_tried.append({
                            "t": entry.get("action_type"),
                            "n": entry.get("name"),
                            "ok": entry.get("ok"),
                        })
                    else:
                        compact_tried.append(entry)
            data = {
                "done": data.get("rooms_completed", []),
                "ev": data.get("page_events", {}),
                "recent": compact_tried,
            }
        elif compact_vf:
            data = _compact_verified_facts(data)
        elif tag == "delegation":
            data = _compact_delegation(data, delegation_ctx)
        return f"{prefix}{header_line}{_compact_json(data)}{suffix}"

    return pattern.sub(_sub, prompt, count=1)


def _compact_interactive_refs(prompt: str) -> str:
    marker = "interactive_refs:\n"
    end_marker = "\n</current_snapshot>"
    start = prompt.find(marker)
    if start == -1:
        return prompt
    end = prompt.find(end_marker, start)
    if end == -1:
        return prompt
    raw_json = prompt[start + len(marker):end]
    try:
        refs = json.loads(raw_json)
    except Exception:  # noqa: BLE001
        return prompt
    if not isinstance(refs, list):
        return prompt

    close_btn = next((r for r in refs if isinstance(r, Mapping) and _CLOSE_BTN_RE.match(str(r.get("name") or ""))), None)
    has_closeup = close_btn is not None
    close_region = str(close_btn.get("region") or "").strip() if close_btn else ""
    has_vision_result = "vision_shelf_result" in prompt

    # Nhận diện cấu trúc vùng kệ nhiều vật phẩm (kể cả khi đổi tên vùng kệ)
    img_counts: dict[str, int] = {}
    btn_by_reg: dict[str, list[str]] = {}
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        reg = str(r.get("region") or "").strip()
        if not reg or reg == "Căn phòng" or reg == close_region:
            continue
        role = str(r.get("role") or "")
        if role == "img":
            img_counts[reg] = img_counts.get(reg, 0) + 1
        elif role == "button":
            btn_by_reg.setdefault(reg, []).append(str(r.get("name") or ""))
    shelf_regions = {reg for reg, cnt in img_counts.items() if cnt >= 4}
    for reg, names in btn_by_reg.items():
        if len(names) >= 4 and len({re.sub(r"\d+", "#", n.lower()) for n in names}) <= 2:
            shelf_regions.add(reg)

    kept: list[str] = []
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        name = str(r.get("name") or "")
        role = str(r.get("role") or "")
        region = str(r.get("region") or "")
        # Bỏ nút cửa đang khoá khỏi prompt để model không bị dụ bấm lặp cửa khóa
        if role == "button" and _LOCKED_DOOR_RE.search(name):
            continue
        # Khi cận cảnh đang mở, bỏ các đồ vật nền/kệ phía sau lớp che để giảm token refs
        if has_closeup and (region == "Căn phòng" or region.strip() in shelf_regions) and not _CLOSE_BTN_RE.match(name):
            continue
        # Bỏ các thẻ img kệ sách nếu đã có kết quả nhận diện thị giác (vẫn giữ nút rút sách phòng khi cần đổi cuốn!)
        if has_vision_result and role == "img":
            continue
        kept.append(_compact_json(r))

    if not kept:
        kept = [_compact_json(r) for r in refs]
    return prompt[:start + len(marker)] + "\n".join(kept) + prompt[end:]


def _build_form_progress_note(snapshot: Snapshot, ctx: StepContext) -> str:
    refs = list(snapshot.get("refs") or [])
    fv = ctx.get("form_values") or {}
    form_controls = [
        r for r in refs
        if isinstance(r, Mapping) and r.get("role") in ("combobox", "textbox", "checkbox")
        and str(r.get("autocomplete") or "").lower() != "one-time-code"
    ]
    if not form_controls or not fv:
        return ""
    filled_parts = [f"{k}={v}" for k, v in fv.items() if v not in (None, "")]
    stamp_sel = next(
        (r for r in form_controls if r.get("role") == "combobox" and any(_STAMP_OPT_RE.search(str(o or "")) for o in (r.get("options") or []))),
        None,
    )
    unchecked_boxes = [
        f"{r.get('ref')}({r.get('name')})"
        for r in form_controls
        if r.get("role") == "checkbox" and r.get("checked") is False and not fv.get("return_pledge")
    ]
    unselected_extra_combos = [
        f"{r.get('ref')}({r.get('name')})"
        for r in form_controls
        if r.get("role") == "combobox" and r is not stamp_sel and not fv.get("wallet_source")
    ]
    parts = [f"Đã điền (KHÔNG điền lại): {', '.join(filled_parts)}"]
    if unselected_extra_combos:
        parts.append(f"Combobox bổ sung CHƯA chọn: {', '.join(unselected_extra_combos)}")
    if unchecked_boxes:
        parts.append(f"Checkbox CHƯA tích: {', '.join(unchecked_boxes)}")
    return "[Tóm tắt biểu mẫu] " + " | ".join(parts)


def _build_unread_props_note(snapshot: Snapshot, ctx: StepContext) -> str:
    """Liệt kê các đồ vật phòng (không phải cửa khóa) chưa từng mở đọc trong phòng hiện tại."""
    refs = list(snapshot.get("refs") or [])
    mem = ctx.get("memory") or {}
    rnotes = mem.get("_room_notes") if isinstance(mem.get("_room_notes"), Mapping) else {}
    seen_names = {str(k).strip().lower() for k in rnotes.keys()}
    unread: list[str] = []
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        if r.get("role") != "button" or str(r.get("region") or "") != "Căn phòng":
            continue
        name = str(r.get("name") or "").strip()
        if not name or _LOCKED_DOOR_RE.search(name) or _CLOSE_BTN_RE.match(name):
            continue
        if name.lower() not in seen_names:
            unread.append(name)
    if not unread:
        return ""
    return "[Đồ vật trong phòng CHƯA mở đọc]: " + ", ".join(unread)


def _inject_full_room_notes(prompt: str, memory: Mapping[str, Any]) -> str:
    """Thay thế các bản ghi cận cảnh bị runner cắt ở 520 ký tự bằng toàn văn từ `memory['_room_notes']`."""
    rnotes = memory.get("_room_notes")
    if not isinstance(rnotes, Mapping) or not rnotes:
        return prompt
    start_marker = "Các cận cảnh đã mở xem trong phòng hiện tại:\n"
    end_marker = "\n\nCác trường đã điền trên biểu mẫu hiện tại:"
    start = prompt.find(start_marker)
    if start == -1:
        return prompt
    end = prompt.find(end_marker, start)
    if end == -1:
        return prompt
    lines = [f"- [{k}]: {str(v)[:2000]}" for k, v in rnotes.items() if str(v or "").strip()]
    if not lines:
        return prompt
    return prompt[:start + len(start_marker)] + "\n".join(lines) + prompt[end:]


def _trim_room_context(prompt: str, form_note: str) -> str:
    marker = "Lịch sử hành động gần nhất trong phòng:\n"
    end_marker = "\n</room_context>"
    start = prompt.find(marker)
    if start == -1:
        return prompt
    end = prompt.find(end_marker, start)
    if end == -1:
        return prompt
    hist_body = prompt[start + len(marker):end].strip()
    lines = [ln for ln in hist_body.splitlines() if ln.strip()]
    if len(lines) > _MAX_HISTORY_LINES:
        lines = lines[-_MAX_HISTORY_LINES:]
    if form_note:
        lines.append(form_note)
    return prompt[:start + len(marker)] + "\n".join(lines) + prompt[end:]


def _trim_visible_text(prompt: str) -> str:
    start_marker = "visible_text:\n"
    end_marker = "\n\ninteractive_refs:\n"
    start = prompt.find(start_marker)
    if start == -1:
        return prompt
    end = prompt.find(end_marker, start)
    if end == -1:
        return prompt
    vtext = prompt[start + len(start_marker):end]
    # Bỏ các dòng mô tả nút cửa đang khóa thừa
    kept_lines = [ln for ln in vtext.splitlines() if not _LOCKED_DOOR_RE.search(ln)]
    vtext = _BLANK_LINES_RE.sub("\n", "\n".join(kept_lines)).strip()
    if len(vtext) > _MAX_VISIBLE_TEXT_CHARS:
        vtext = vtext[:_MAX_VISIBLE_TEXT_CHARS] + "\n...(rút gọn)"
    return prompt[:start + len(start_marker)] + vtext + prompt[end:]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén sâu `default_prompt` (bỏ nút cửa khóa, bỏ nền sau cận cảnh, JSON gọn) mà bảo toàn trọn bằng chứng cần suy luận."""
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return str(default_prompt or "")

    ctx_id = str(route.get("context_id") or "") or None
    notes: list[str] = []
    form_note = _build_form_progress_note(snapshot, ctx)
    if form_note:
        notes.append(form_note)
    unread_note = _build_unread_props_note(snapshot, ctx)
    if unread_note:
        notes.append(unread_note)
    if ctx_id == "thu_ngan":
        mem = ctx.get("memory") or {}
        vf = mem.get("verified_facts") if isinstance(mem.get("verified_facts"), Mapping) else {}
        if not (vf.get("wallet_receiver") and vf.get("deposit_amount")):
            notes.append("[Thiếu dữ kiện cọc] Chưa có tài khoản nhận/mức cọc trong verified_facts -> mở Khay ví trước khi mở Máy thu ngân.")
    combined_note = "\n".join(notes)
    out = default_prompt
    out = _inject_full_room_notes(out, ctx.get("memory") or {})
    out = _replace_json_tag(out, "delegation", delegation_ctx=ctx_id)
    out = _replace_json_tag(out, "progress_log", trim_tried_log=True)
    out = _replace_json_tag(out, "verified_facts", compact_vf=True)
    out = _replace_json_tag(out, "unverified_hypotheses", keep_first_line=True)
    out = _replace_json_tag(out, "route_and_tools")
    out = _trim_room_context(out, combined_note)
    out = _trim_visible_text(out)
    out = _compact_interactive_refs(out)
    out = _BLANK_LINES_RE.sub("\n\n", out).strip()

    if not out or len(out) > MAX_COMPRESSED_CHARS:
        return default_prompt[:MAX_COMPRESSED_CHARS]
    return out
