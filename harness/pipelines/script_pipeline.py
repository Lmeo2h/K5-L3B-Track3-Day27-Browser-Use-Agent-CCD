"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Chạy kịch bản Playwright cố định ($0, < 1s) trên UI tĩnh v1 ở Tiền Sảnh; nhường cho Agent khi DOM biến đổi.

    - Nếu đầy đủ 4 selector duy nhất và hiển thị (`#member-id`, `#member-password`, `#booking-ref`,
      `#btn-checkin-submit`): điền trực tiếp và gửi trong < 1s với $0 LLM.
    - Nếu giao diện đổi cấu trúc/ID ngẫu nhiên (v2 / đề biến thể / đề ẩn) hoặc gặp lỗi tương tác:
      không crash, trả ngay `ok=False, passed=False, fallback_to_agent=True` để Agent xử lý theo nhãn `<label>`.
    """
    try:
        kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
            kiosk_btn.click(timeout=2000)

        required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")
        for sel in required_selectors:
            loc = page.locator(sel)
            if loc.count() != 1 or not loc.is_visible():
                return {
                    "ok": False,
                    "passed": False,
                    "error_code": "NOT_FOUND",
                    "fallback_to_agent": True,
                    "detail": f"Selector tĩnh {sel} không khớp duy nhất/hiển thị -> chuyển sang vòng lặp Agent.",
                }

        member_id = str(credentials.get("member_id") or "")
        password = str(credentials.get("password") or "")
        booking_code = str(credentials.get("booking_code") or "")
        if not (member_id and password and booking_code):
            return {
                "ok": False,
                "passed": False,
                "error_code": "MISSING_CREDENTIALS",
                "fallback_to_agent": True,
                "detail": "Thiếu thông tin đăng nhập -> chuyển sang vòng lặp Agent.",
            }

        page.fill("#member-id", member_id, timeout=2000)
        page.fill("#member-password", password, timeout=2000)
        page.fill("#booking-ref", booking_code, timeout=2000)
        page.click("#btn-checkin-submit", timeout=2000)
        return {
            "ok": True,
            "passed": True,
            "error_code": "OK",
            "fallback_to_agent": True,
            "detail": "Hoàn tất biểu mẫu Tiền Sảnh v1 bằng kịch bản Playwright $0.",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "passed": False,
            "error_code": "EXEC_ERROR",
            "fallback_to_agent": True,
            "detail": f"Kịch bản gặp lỗi ({type(exc).__name__}) -> chuyển sang vòng lặp Agent.",
        }
