"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_VALID_ACTION_TYPES: frozenset[str] = frozenset({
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
_WHEEL_BTN_RE = re.compile(r"bánh số", re.IGNORECASE)


def _extract_action_dict(resp: Any) -> dict[str, Any] | None:
    """Lấy dict hành động hợp lệ từ `resp['parsed']` hoặc khôi phục từ chuỗi JSON thô ($0)."""
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and str(parsed.get("type") or "").strip() in _VALID_ACTION_TYPES:
        return dict(parsed)

    raw = str(resp.get("raw_text") or resp.get("text") or "").strip()
    if not raw:
        return None
    m = _JSON_OBJ_RE.search(raw)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if isinstance(obj, Mapping) and str(obj.get("type") or "").strip() in _VALID_ACTION_TYPES:
        return dict(obj)
    return None


def _needs_repair(
    action: dict[str, Any] | None,
    snapshot: Snapshot,
    route: Mapping[str, Any],
) -> str:
    """Kiểm nhanh ($0) xem hành động LLM trả về có bị lỗi định dạng, sai công cụ hay thiếu ref không."""
    if action is None:
        return "phản hồi không phải JSON hành động hợp lệ"
    atype = str(action.get("type") or "").strip()
    if atype not in _VALID_ACTION_TYPES:
        return f"type không hợp lệ: {atype!r}"

    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]

    if atype == "visual_triage_shelf" and not bool(route.get("use_visual_decision")):
        return (
            "công cụ visual_triage_shelf CHƯA KHẢ DỤNG (use_visual_decision=false — chưa thấy lưới ảnh trên trang). "
            "Hãy bấm nút bật đèn hoặc mở đồ vật cần thiết trong refs trước."
        )

    if atype == "set_lock_wheels":
        code = re.sub(r"\D", "", str(action.get("code") or ""))
        if len(code) != 3:
            return f"set_lock_wheels cần code gồm đúng 3 chữ số (nhận {action.get('code')!r})"
        if refs and not any(_WHEEL_BTN_RE.search(str(r.get("name") or "")) for r in refs):
            return "chưa thấy các nút bánh số trên màn hình — hãy mở cận cảnh hộp khóa trước khi gọi set_lock_wheels"

    if atype in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        ref_val = str(action.get("ref") or "").strip()
        name_val = str(action.get("name") or "").strip()
        if not ref_val and not name_val:
            return f"hành động {atype} thiếu cả ref lẫn name"
        valid_refs = {str(r.get("ref") or "") for r in refs}
        if ref_val and valid_refs and ref_val not in valid_refs and not name_val:
            return f"ref {ref_val!r} không tồn tại trong interactive_refs hiện tại"
    return ""


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi bước suy luận đo lường qua `llm_tools` (1 call mặc định; chỉ retry 1 lần khi cắt cụt/JSON/công cụ lỗi, trong trần 3 calls/bước)."""
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

    action: dict[str, Any] | None = None
    err_reason = ""
    try:
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )
        action = _extract_action_dict(resp)
        err_reason = _needs_repair(action, snapshot, route)
        if not err_reason and action is not None:
            return action
    except RuntimeError as exc:
        if type(exc).__name__ != "LLMContentError":
            raise
        err_reason = f"JSON bị cắt cụt hoặc lỗi nội dung ({str(exc)[:140]})"

    # Gọi thêm đúng 1 lượt sửa lỗi (tổng 2/3 calls/bước) với gemini-3.5-flash-lite và trần output đủ rộng
    repair_prompt = (
        f"{user_text}\n\n"
        f"[SỬA LỖI HÀNH ĐỘNG]: Lần trước không hợp lệ ({err_reason}). "
        f"Hãy trả về ĐÚNG 1 JSON OBJECT duy nhất, thật ngắn gọn, hợp lệ với trạng thái hiện tại và danh sách refs."
    )
    resp2 = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=repair_prompt,
        model="gemini-3.5-flash-lite",
        reasoning_effort="none",
        max_output_tokens=2048,
        temperature=0.0,
        send_image=False,
    )
    action2 = _extract_action_dict(resp2)
    return action2 if action2 is not None else action
