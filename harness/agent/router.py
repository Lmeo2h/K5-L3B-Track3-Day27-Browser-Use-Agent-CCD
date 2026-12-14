"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.shared_helpers import is_otp_ref
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_THU_NGAN_RE = re.compile(
    r"máy thu ngân|khay ví|sổ giao dịch|biểu mẫu đặt cọc|đặt cọc|biên lai|thanh toán cọc|nguồn ví|cam kết hoàn trả|xác thực chủ thẻ",
    re.IGNORECASE,
)
_KHI_AP_RE = re.compile(
    r"trạm điều khiển tủ|bao gói bảo quản|ngăn tủ khí áp|quy chế bảo quản|hồ sơ ấn bản|ẩm kế|kích hoạt mở khóa|kích hoạt mở khoá|hủy & đổi ấn bản",
    re.IGNORECASE,
)
_MUC_LUC_RE = re.compile(
    r"tờ dặn|ngăn thẻ|đèn bàn|hộp khoá|hộp khóa|bánh số|giá trưng bày|vật phẩm vị trí|ấn bản vị trí|tem lưu chiểu",
    re.IGNORECASE,
)
_TIEN_SANH_RE = re.compile(
    r"trạm kiểm thẻ|đăng nhập nhận sách|mật khẩu thành viên|xác thực vào kho|phiếu hẹn đêm nay",
    re.IGNORECASE,
)
_DOOR_LABEL_RE = re.compile(r"^(?:cửa\s+gỗ|cửa\s+kính|cổng\s+chính)", re.IGNORECASE)
_WHEEL_RE = re.compile(r"bánh số|mở chốt khóa|mở chốt khoá|ổ khoá đồng|ổ khóa đồng", re.IGNORECASE)
_CLOSE_BTN_RE = re.compile(r"^cất lại:", re.IGNORECASE)
_INTERACTIVE_IN_CLOSEUP_RE = re.compile(
    r"kéo ngăn|bánh số|mở chốt|chọn vật phẩm|thanh toán|đã có biên lai|chưa ghi nhận|xác nhận",
    re.IGNORECASE,
)


def _detect_context_id(snapshot: Snapshot, refs: list[Mapping[str, Any]], img_count: int) -> str | None:
    """Nhận diện khối ngữ cảnh `SKILL.md` thuần từ WAI-ARIA (bỏ qua nút cửa ghi tên phòng kế tiếp, không đếm screen_index)."""
    if any(is_otp_ref(r) for r in refs):
        return "thu_ngan"
    if img_count >= 4:
        return "muc_luc"

    names_blob = " | ".join(
        f"{r.get('name', '')} {r.get('region', '')}"
        for r in refs
        if isinstance(r, Mapping) and not _DOOR_LABEL_RE.match(str(r.get("name") or "").strip())
    )
    text_blob = f"{names_blob}\n{str(snapshot.get('text') or '')[:1500]}"

    if _THU_NGAN_RE.search(text_blob):
        return "thu_ngan"
    if _KHI_AP_RE.search(text_blob):
        return "khi_ap"
    if _MUC_LUC_RE.search(text_blob):
        return "muc_luc"
    if any(str(r.get("input_type") or "").lower() == "password" for r in refs) or _TIEN_SANH_RE.search(text_blob):
        return "tien_sanh"
    return None


def _needs_visual_shelf(img_refs: list[Mapping[str, Any]]) -> bool:
    """Bật công cụ thị giác `gemini-decision-1` khi có >= 4 ảnh kệ mà tên chữ không mô tả đặc điểm bìa sách."""
    if len(img_refs) < 4:
        return False
    short_alts = sum(1 for r in img_refs if len(str(r.get("name") or "").strip()) < 40)
    return short_alts >= 4


def _count_recent_repeats(ctx: StepContext) -> int:
    """Phát hiện lặp thao tác (oscillation / ping-pong) trong 8 bước gần nhất của `progress_log` (bỏ qua xoay bánh số)."""
    mem = ctx.get("memory") if isinstance(ctx, Mapping) else None
    if not isinstance(mem, Mapping):
        return 0
    prog = mem.get("progress_log") if isinstance(mem.get("progress_log"), Mapping) else {}
    tried = prog.get("tried_actions_log") or mem.get("tried_actions_log") or []
    if not isinstance(tried, list) or len(tried) < 3:
        return 0
    counts: dict[tuple[str, str], int] = {}
    for e in tried[-8:]:
        if not isinstance(e, Mapping):
            continue
        name = str(e.get("name") or "").strip()
        if not name or _WHEEL_RE.search(name):
            continue
        key = (str(e.get("action_type") or ""), name)
        counts[key] = counts.get(key, 0) + 1
    return max(counts.values()) if counts else 0


def _is_readonly_closeup(refs: list[Mapping[str, Any]], textbox_count: int, combobox_count: int) -> bool:
    """True nếu đang mở một tấm cận cảnh chỉ-đọc (có nút 'Cất lại: ...' và không có form hay nút thao tác bên trong)."""
    if textbox_count > 0 or combobox_count > 0:
        return False
    has_close = any(_CLOSE_BTN_RE.match(str(r.get("name") or "").strip()) for r in refs)
    if not has_close:
        return False
    has_inner_action = any(
        _INTERACTIVE_IN_CLOSEUP_RE.search(str(r.get("name") or ""))
        for r in refs
        if str(r.get("region") or "").strip() != "Căn phòng"
    )
    return not has_inner_action


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini, mức `reasoning_effort`, `use_visual_decision` và khối `context_id` thuần theo tín hiệu WAI-ARIA."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_alert = bool(snapshot.get("alerts"))
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_otp_input = any(is_otp_ref(r) for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    combobox_count = sum(1 for r in refs if r.get("role") == "combobox")
    textbox_count = sum(1 for r in refs if r.get("role") == "textbox")
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)
    recent_repeats = _count_recent_repeats(ctx)

    context_id = _detect_context_id(snapshot, refs, len(img_refs))
    use_visual = _needs_visual_shelf(img_refs)
    readonly_closeup = _is_readonly_closeup(refs, textbox_count, combobox_count)

    # 1. Nâng bậc khẩn cấp khi thất bại lặp lại, hệ thống yêu cầu nâng bậc, hoặc kẹt vòng lặp nặng
    if failures >= 2 or upgrade_requested or recent_repeats >= 4:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "low",
            "max_output_tokens": 2560,
            "temperature": 0.0,
            "send_image": use_visual,
            "use_visual_decision": use_visual,
            "context_id": context_id,
            "subgoal": "gỡ lỗi và thoát vòng lặp bằng model mạnh",
            "reason": f"nâng bậc gemini-3.8-flash (failures={failures}, repeats={recent_repeats}, upgrade={upgrade_requested})",
        }

    # 2. Kệ nhiều ảnh cần thị giác: bật gemini-decision-1 + model 3.1-flash-lite điều phối chính xác
    if use_visual:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "dùng công cụ thị giác đối chiếu kệ ảnh và chọn đúng vị trí",
            "reason": f"phát hiện {len(img_refs)} ảnh thiếu mô tả chữ -> bật gemini-decision-1",
        }

    # 3. Tấm cận cảnh chỉ-đọc cần bấm đóng -> model nhẹ tắt reasoning (nhanh, tránh treo socket 2.5-flash-lite)
    if readonly_closeup and not has_dialog and not has_alert and recent_repeats < 2:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "none",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "cất tấm cận cảnh chỉ-đọc sau khi đã đọc thông tin",
            "reason": "cận cảnh chỉ-đọc đơn giản -> dùng gemini-3.1-flash-lite (reasoning=none)",
        }

    # 3b. Hộp thoại nổi (in_dialog=true) chặn nền -> dùng 3.1-flash-lite (low) để đóng chuẩn ngay lần đầu
    if has_dialog and not has_otp_input and not has_alert:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 1536,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại nổi (in_dialog=true) trước khi thao tác nền",
            "reason": "có hộp thoại nổi chặn nền -> dùng gemini-3.1-flash-lite đóng ngay lần đầu",
        }

    # 4. Tình huống suy luận nhiều ràng buộc / rủi ro cao / phát hiện dấu hiệu lặp:
    is_cashier_critical = (
        has_otp_input
        or has_alert
        or has_invalid
        or submit_count >= 1
        or (context_id == "thu_ngan" and (combobox_count >= 1 or textbox_count >= 1))
    )
    is_chamber_terminal = context_id == "khi_ap" and (combobox_count >= 1 or len(refs) >= 6)

    if is_cashier_critical or is_chamber_terminal or recent_repeats >= 2:
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "suy luận chính xác ở bước rủi ro cao hoặc phá vòng lặp",
            "reason": f"bước nhạy cảm (ctx={context_id}, alert={has_alert}, otp={has_otp_input}, cb={combobox_count}, repeats={recent_repeats})",
        }

    # 5. Điều phối thứ tự thao tác nhiều bước (Mục lục, Khí áp, Thu ngân tổng quan, Tiền sảnh biến thể):
    #    dùng gemini-3.1-flash-lite (reasoning=low) để không bỏ sót tài liệu hay điều kiện tiên quyết của SOP
    names_joined = " ".join(str(r.get("name") or "") for r in refs)
    needs_careful_planning = bool(
        context_id in ("muc_luc", "khi_ap", "thu_ngan")
        or _WHEEL_RE.search(names_joined)
        or (context_id == "tien_sanh" and textbox_count >= 2)
    )
    if needs_careful_planning:
        return {
            "model": "gemini-3.1-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "lập thứ tự bước tuân thủ điều kiện tiên quyết của SOP và bộ nhớ",
            "reason": f"bước điều phối nhiều điều kiện (ctx={context_id})",
        }

    # 6. Mặc định cho bước điều hướng đơn giản -> gemini-3.1-flash-lite tắt reasoning
    return {
        "model": "gemini-3.1-flash-lite",
        "reasoning_effort": "none",
        "max_output_tokens": 512,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "điều hướng và đọc thông tin cơ bản trên trang",
        "reason": f"bước thao tác đơn giản (ctx={context_id}) -> gemini-3.1-flash-lite (reasoning=none)",
    }
