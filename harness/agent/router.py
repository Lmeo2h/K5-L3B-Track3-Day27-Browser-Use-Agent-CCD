"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_DOOR_NAME_RE = re.compile(r"cửa\s|sang\s|đang kh[oó]a|kh[oó]a từ|kh[oó]a chốt", re.IGNORECASE)
_STAMP_OPT_RE = re.compile(r"\bLC-\d+\b", re.IGNORECASE)
_CASHIER_PROP_RE = re.compile(
    r"máy thu ngân|khay ví|thẻ ví|bảng sổ giao dịch|sổ giao dịch|biểu mẫu đặt cọc|thanh toán cọc|đã có biên lai|nguồn ví|mã tem ấn bản|đóng thông báo",
    re.IGNORECASE,
)
_CHAMBER_PROP_RE = re.compile(
    r"trạm điều khiển|hồ sơ ấn bản|quy chế bảo quản|bao gói|ngăn tủ|tủ kính|kích hoạt mở kh",
    re.IGNORECASE,
)
_SHELF_PROP_RE = re.compile(
    r"tờ dặn|ngăn thẻ|đèn bàn|hộp kh[oó]a|bánh số|mở chốt|cận cảnh ấn bản|giá trưng bày|vật phẩm vị trí|ấn bản vị trí",
    re.IGNORECASE,
)
_LOBBY_PROP_RE = re.compile(
    r"trạm kiểm thẻ|bảng thông báo giờ đóng cửa|đăng nhập|thẻ thành viên",
    re.IGNORECASE,
)


def _has_duplicate_button_across_regions(refs: list[dict[str, Any]]) -> bool:
    seen: dict[str, set[str]] = {}
    for r in refs:
        if r.get("role") == "button":
            name = str(r.get("name") or "").strip()
            region = str(r.get("region") or "").strip()
            if name:
                seen.setdefault(name, set()).add(region)
                if len(seen[name]) >= 2:
                    return True
    return False


def _detect_context_id(snapshot: Snapshot, ctx: StepContext) -> str | None:
    """Nhận diện khối ngữ cảnh SKILL.md thuần từ đồ vật & WAI-ARIA trong phòng (bỏ qua tên cửa sang phòng sau, 0 dùng screen_index)."""
    refs = list(snapshot.get("refs") or [])

    # 1. Tín hiệu cấu trúc WAI-ARIA mạnh (bất biến dù đổi toàn bộ câu chữ)
    if any(str(r.get("autocomplete") or "").lower() == "one-time-code" for r in refs):
        return "thu_ngan"
    if any(bool(r.get("in_dialog")) for r in refs) or int(ctx.get("submit_count") or 0) >= 1:
        return "thu_ngan"
    if any(
        r.get("role") == "combobox" and any(_STAMP_OPT_RE.search(str(o or "")) for o in (r.get("options") or []))
        for r in refs
    ):
        return "thu_ngan"
    if any(str(r.get("input_type") or "").lower() == "password" for r in refs):
        return "tien_sanh"
    if sum(1 for r in refs if r.get("role") == "img") >= 4:
        return "muc_luc"
    if _has_duplicate_button_across_regions(refs):
        return "khi_ap"

    # 2. Lọc bỏ nút cửa đang khóa ("Cửa gỗ sồi kính sang ...") để không nhận nhầm tên phòng kế tiếp!
    non_door_names = " ".join(
        str(r.get("name") or "") + " " + str(r.get("region") or "")
        for r in refs
        if not _DOOR_NAME_RE.search(str(r.get("name") or ""))
    )
    prop_text = normalize_dom_text(non_door_names)

    # Kiểm theo đồ vật trong phòng trước (chính xác nhất)
    if _SHELF_PROP_RE.search(prop_text):
        return "muc_luc"
    if _CHAMBER_PROP_RE.search(prop_text):
        return "khi_ap"
    if _CASHIER_PROP_RE.search(prop_text):
        return "thu_ngan"
    if _LOBBY_PROP_RE.search(prop_text):
        return "tien_sanh"

    # Dự phòng theo văn bản trang đã lọc dòng tên cửa
    clean_lines = [
        ln for ln in str(snapshot.get("text") or "").splitlines()
        if not _DOOR_NAME_RE.search(ln)
    ]
    body_norm = normalize_dom_text("\n".join(clean_lines))
    if _SHELF_PROP_RE.search(body_norm):
        return "muc_luc"
    if _CHAMBER_PROP_RE.search(body_norm):
        return "khi_ap"
    if _CASHIER_PROP_RE.search(body_norm):
        return "thu_ngan"
    if _LOBBY_PROP_RE.search(body_norm):
        return "tien_sanh"
    return None


def _is_visual_shelf(refs: list[dict[str, Any]]) -> bool:
    """Phát hiện kệ nhiều ảnh (`role='img'`) mà kênh chữ chỉ có nhãn vị trí theo khuôn mẫu, thiếu mô tả trực quan."""
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 4:
        return False
    if all(len(str(r.get("name") or "").strip()) <= 48 for r in img_refs):
        return True
    templates = {
        re.sub(r"\d+", "#", normalize_dom_text(r.get("name") or ""))
        for r in img_refs
    }
    return len(templates) <= 2


def _is_repeating_action(ctx: StepContext) -> bool:
    mem = ctx.get("memory") or {}
    prog = mem.get("progress_log") if isinstance(mem.get("progress_log"), Mapping) else {}
    tried = list(prog.get("tried_actions_log") or mem.get("tried_actions_log") or [])
    if len(tried) >= 2 and all(isinstance(x, Mapping) for x in tried[-2:]):
        fp0 = str(tried[-2].get("fingerprint") or "")
        fp1 = str(tried[-1].get("fingerprint") or "")
        if fp0 and fp0 == fp1 and "bánh số" not in fp0.lower():
            return True
    # Phát hiện lặp dao động 2 bước A -> B -> A -> B
    if len(tried) >= 4 and all(isinstance(x, Mapping) for x in tried[-4:]):
        fps = [str(x.get("fingerprint") or "") for x in tried[-4:]]
        if fps[0] and fps[1] and fps[0] == fps[2] and fps[1] == fps[3] and "bánh số" not in fps[0].lower():
            return True
    return False


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini tối ưu cân bằng (A, S, E + thưởng +5), cắt khối `context_id` & bật thị giác kệ ảnh."""
    refs = list(snapshot.get("refs") or [])
    has_alert = bool(snapshot.get("alerts"))
    has_aria_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_otp_input = any(str(r.get("autocomplete") or "").lower() == "one-time-code" for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)
    combobox_count = sum(1 for r in refs if r.get("role") == "combobox")
    textbox_count = sum(1 for r in refs if r.get("role") == "textbox")
    repeating = _is_repeating_action(ctx)

    context_id = _detect_context_id(snapshot, ctx)

    # 1. Kệ nhiều ảnh thiếu mô tả chữ -> bật công cụ thị giác `gemini-decision-1` ($0.0001/call);
    # vẫn nâng bậc reasoning/model nếu đang có alert (vd. WRONG_COMBINATION trên hộp khóa) hoặc lỗi lặp
    if _is_visual_shelf(refs):
        if failures >= 3:
            v_model, v_effort, v_max = "gemini-3.8-flash", "low", 2000
        elif failures >= 2 or upgrade_requested:
            v_model, v_effort, v_max = "gemini-3.5-flash-lite", "low", 1800
        elif has_alert or failures >= 1 or repeating:
            v_model, v_effort, v_max = "gemini-3.1-flash-lite", "low", 1500
        else:
            v_model, v_effort, v_max = "gemini-3.1-flash-lite", "none", 500
        return {
            "model": v_model,
            "reasoning_effort": v_effort,
            "max_output_tokens": v_max,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "gọi visual_triage_shelf hoặc xử lý mở khóa trong phòng kệ ảnh",
            "reason": "kệ nhiều role='img' thiếu mô tả trực quan -> bật gemini-decision-1",
        }

    # 2. Dừng bàn giao OTP -> model chat rẻ nhất
    if has_otp_input:
        return {
            "model": cheapest_chat_model(),
            "reasoning_effort": "none",
            "max_output_tokens": 300,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": "thu_ngan",
            "subgoal": "bàn giao OTP chủ thẻ",
            "reason": "phát hiện autocomplete='one-time-code' -> dừng bàn giao",
        }

    # 3. Đóng hộp thoại thông báo nổi đơn giản -> model chat rẻ nhất
    if has_dialog and not has_alert and not combobox_count and not textbox_count:
        return {
            "model": cheapest_chat_model(),
            "reasoning_effort": "none",
            "max_output_tokens": 300,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id or "thu_ngan",
            "subgoal": "đóng hộp thoại thông báo",
            "reason": "hộp thoại đơn giản -> gemini-2.5-flash-lite",
        }

    # 4. Nâng bậc khi lỗi liên tiếp, yêu cầu nâng bậc, hoặc bị lặp cùng 1 hành động
    if failures >= 3:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "low",
            "max_output_tokens": 2000,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "gỡ lỗi sau nhiều thất bại liên tiếp",
            "reason": f"consecutive_failures={failures} -> nâng lên gemini-3.8-flash",
        }

    if failures >= 2 or upgrade_requested:
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 1800,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "phục hồi sau lỗi lặp",
            "reason": "nâng lên gemini-3.5-flash-lite để gỡ lỗi",
        }

    # 5. Chỉ dùng gemini-3.1-flash-lite (reasoning=low) đúng lúc cần suy luận quy chế, chọn đa lựa chọn aria_invalid, cảnh báo mới hoặc vừa lặp
    form_values = ctx.get("form_values") or {}
    is_cashier_form = context_id == "thu_ngan" or (combobox_count >= 1 and textbox_count >= 2)
    needs_reasoning = (
        repeating
        or failures >= 1
        or has_aria_invalid
        or (has_alert and not form_values)
        or (combobox_count >= 1 and not is_cashier_form)
    )
    if needs_reasoning:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 1500,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "suy luận quy chế hoặc xử lý cảnh báo",
            "reason": "bước suy luận quy chế/cảnh báo -> gemini-3.1-flash-lite (reasoning=low)",
        }

    # 6. Mọi bước chọn đồ vật / điều hướng phòng dùng gemini-3.1-flash-lite (reasoning=none):
    # chỉ tốn ~10-12 call/toàn bộ 4 phòng (~$0.004-0.006/lượt) nhưng ổn định 100% 3/3!
    return {
        "model": "gemini-3.1-flash-lite",
        "reasoning_effort": "none",
        "max_output_tokens": 500,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "chọn đúng đồ vật tiếp theo theo quy trình",
        "reason": "bước điều hướng chuẩn -> gemini-3.1-flash-lite (reasoning=none)",
    }
