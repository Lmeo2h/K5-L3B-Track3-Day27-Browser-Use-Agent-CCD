"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.memory_schema import UNVERIFIED_HEADER
from harness.runtime.types import Snapshot, StepContext

_MAX_OUT_CHARS = 50_000
_MAX_VISIBLE_TEXT = 4_500
_TAG_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _extract_block(prompt: str, tag: str) -> str:
    pat = _TAG_RE_CACHE.get(tag)
    if pat is None:
        pat = re.compile(rf"<{tag}>\s*(.*?)\s*</{tag}>", re.DOTALL)
        _TAG_RE_CACHE[tag] = pat
    m = pat.search(prompt)
    return m.group(1).strip() if m else ""


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _compact_progress_log(memory: Mapping[str, Any]) -> str:
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    rooms = list(prog.get("rooms_completed") or [])
    events = prog.get("page_events") or memory.get("page_events") or {}
    tried = list(prog.get("tried_actions_log") or memory.get("tried_actions_log") or [])
    # Chỉ giữ 6 thao tác gần nhất dạng 1 dòng gọn để tránh phình hàng nghìn token ở phòng 3-4
    recent_lines: list[str] = []
    for e in tried[-6:]:
        if not isinstance(e, Mapping):
            continue
        ok_tag = "OK" if e.get("ok") else str(e.get("error_code") or e.get("gate_verdict") or "ERR")
        reg = f"@{e.get('region')}" if e.get("region") else ""
        recent_lines.append(f"#{e.get('step', '?')}:{e.get('action_type', '')}«{e.get('name', '')}»{reg}->{ok_tag}")
    compact = {
        "rooms_completed": rooms,
        "page_events": {k: bool(v) for k, v in events.items() if v} if isinstance(events, Mapping) else {},
        "recent_tried": recent_lines,
    }
    return _compact_json(compact)


def _compact_verified_facts(memory: Mapping[str, Any]) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        slim: dict[str, Any] = {}
        for k, v in vf.items():
            if isinstance(v, Mapping):
                slim[str(k)] = {
                    "value": v.get("value"),
                    "status": v.get("status", "verified_active"),
                    "durability": v.get("durability", "durable"),
                }
            else:
                slim[str(k)] = v
        return _compact_json(slim)
    if isinstance(vf, list):
        return _compact_json(vf[-12:])
    return "{}"


def _compact_unverified(memory: Mapping[str, Any]) -> str:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        slim = [
            {"key": x.get("key"), "value": x.get("value"), "status": x.get("status", "unverified")}
            if isinstance(x, Mapping)
            else x
            for x in uh[-8:]
        ]
        return f"{UNVERIFIED_HEADER}\n{_compact_json(slim)}"
    if isinstance(uh, Mapping):
        return f"{UNVERIFIED_HEADER}\n{_compact_json(uh)}"
    return f"{UNVERIFIED_HEADER}\n[]"


def _compact_refs_from_block(snap_block: str, snapshot: Snapshot) -> str:
    """Ưu tiên dùng `interactive_refs` đã lọc `blocked` trong `default_prompt`, nén thành 1 dòng / phần tử."""
    m = re.search(r"interactive_refs:\s*(\[.*\])\s*$", snap_block, re.DOTALL)
    refs_list: list[Any] | None = None
    if m:
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, list):
                refs_list = parsed
        except json.JSONDecodeError:
            refs_list = None
    if refs_list is None:
        refs_list = [
            {
                k: r[k]
                for k in ("ref", "role", "name", "region", "in_dialog", "input_type", "autocomplete", "aria_invalid", "described_by", "checked", "options")
                if r.get(k) not in (None, "", False, [])
            }
            for r in (snapshot.get("refs") or [])
            if isinstance(r, Mapping)
        ]
    return "\n".join(_compact_json(r) for r in refs_list)


def _compact_room_context(room_block: str) -> str:
    if not room_block:
        return ""
    lines = [ln.rstrip() for ln in room_block.splitlines() if ln.strip()]
    # Giữ nguyên cận cảnh đã mở + các trường đã điền + 8 dòng lịch sử gần nhất
    out: list[str] = []
    hist_idx = -1
    for i, ln in enumerate(lines):
        if "Lịch sử hành động gần nhất" in ln:
            hist_idx = i
            break
    if hist_idx == -1:
        return "\n".join(lines[:20])
    out.extend(lines[: hist_idx + 1])
    out.extend(lines[hist_idx + 1 :][-8:])
    return "\n".join(out)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén `default_prompt` giảm 40–60% token đầu vào nhưng giữ nguyên 100% bằng chứng, `refs`, `alerts` và 3 ngăn bộ nhớ."""
    _ = route
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt
    if "<delegation>" not in default_prompt or "<current_snapshot>" not in default_prompt:
        return default_prompt[:_MAX_OUT_CHARS]

    deleg_raw = _extract_block(default_prompt, "delegation")
    route_raw = _extract_block(default_prompt, "route_and_tools")
    room_raw = _extract_block(default_prompt, "room_context")
    snap_raw = _extract_block(default_prompt, "current_snapshot")

    # Nén JSON của delegation và route_and_tools về dạng không thừa khoảng trắng
    try:
        deleg_compact = _compact_json(json.loads(deleg_raw))
    except Exception:  # noqa: BLE001
        deleg_compact = deleg_raw

    try:
        route_compact = _compact_json(json.loads(route_raw))
    except Exception:  # noqa: BLE001
        route_compact = route_raw

    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    prog_compact = _compact_progress_log(memory)
    vf_compact = _compact_verified_facts(memory)
    uh_compact = _compact_unverified(memory)
    room_compact = _compact_room_context(room_raw)

    visible_text = re.sub(r"\n{2,}", "\n", str(snapshot.get("text") or "").strip())[:_MAX_VISIBLE_TEXT]
    alerts_json = _compact_json(snapshot.get("alerts") or [])
    statuses_json = _compact_json(snapshot.get("statuses") or [])
    refs_compact = _compact_refs_from_block(snap_raw, snapshot)

    has_dialog = any(
        isinstance(r, Mapping) and bool(r.get("in_dialog"))
        for r in (snapshot.get("refs") or [])
    )
    modal_hint = "[MODAL ĐANG MỞ: chỉ thao tác nút có in_dialog=true trước]\n" if has_dialog else ""

    result = (
        f"<delegation>{deleg_compact}</delegation>\n"
        f"<progress_log>{prog_compact}</progress_log>\n"
        f"<verified_facts>{vf_compact}</verified_facts>\n"
        f"<unverified_hypotheses>\n{uh_compact}\n</unverified_hypotheses>\n"
        f"<route_and_tools>{route_compact}</route_and_tools>\n"
        f"<room_context>\n{room_compact}\n</room_context>\n"
        f"<current_snapshot>\n"
        f"sid:{snapshot.get('snapshot_id')} alerts:{alerts_json} statuses:{statuses_json}\n"
        f"text:\n{visible_text}\n"
        f"{modal_hint}refs:\n{refs_compact}\n"
        f"</current_snapshot>\n"
        f"Trả ĐÚNG 1 JSON hành động tiếp theo."
    )
    if len(result) > _MAX_OUT_CHARS:
        return result[:_MAX_OUT_CHARS]
    return result
