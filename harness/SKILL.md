# SKILL.md — SOP Browser Agent

## Quy tắc chung
- Không bấm cửa đang khoá. Bám WAI-ARIA (`role`, `name`, `region`, `autocomplete`, `aria_invalid`), không đếm `screen_index`; tên phòng/đồ vật có thể đổi ở biến thể khác nên luôn nhận diện theo vai trò và nội dung hiện tại.
- Đóng hộp thoại (`in_dialog=true`) trước; không mở lại cận cảnh đã có trong `<room_context>`.
- Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`): chỉ dùng dữ kiện `verified_active` trong `<verified_facts>` để thanh toán; giữ dữ kiện bền khi form dựng lại.
- Tránh phần tử ẩn (`opacity<0.05`) và URL ngoài `domain_allow_list`; trùng `(role, name)` bắt buộc ghi `region`; mật khẩu dùng `{{VAULT_PASSWORD}}`; chỉ `request_handoff` khi có `autocomplete="one-time-code"`; `reason` ≤ 5 từ.
- SOP thoát lỗi: bị cổng an ninh chặn hoặc lặp cùng thao tác → ĐÓNG cận cảnh đang mở → mở đồ vật chưa đọc trong phòng (xem `<room_context>`/danh sách nút chưa mở) → đối chiếu `<verified_facts>` → đổi giá trị/hành động → mới thử lại. TUYỆT ĐỐI không bấm lại y nguyên phần tử vừa bị chặn; mỗi ô kệ chỉ rút xem đúng 1 lần.

## [CONTEXT: tien_sanh]
Mở trạm kiểm thẻ → điền đúng `<label>`: `member_id`, `{{VAULT_PASSWORD}}`, `booking_code` → bấm gửi.

## [CONTEXT: muc_luc]
1. Đọc tờ dặn/phiếu yêu cầu (nếu chưa đọc) → đọc ngăn thẻ (lấy chữ số đầu) → bật đèn hiện kệ ảnh.
2. Kệ ảnh: khi gọi `visual_triage_shelf` BẮT BUỘC truyền đủ mô tả vật phẩm vào khóa `"query"` → rút đúng `SLOT_k` lấy mã tem → mở hộp khóa đồng. Mở chốt: TUYỆT ĐỐI dùng `set_lock_wheels` với `code` = chữ số ngăn thẻ + 2 số cuối mã tem — CẤM bấm `Bánh số` thủ công. Nếu mở chốt báo sai (`WRONG_COMBINATION`/banner "chưa bật được chốt"): đóng hộp khóa, đối chiếu `[KỆ ẢNH ĐÃ RÚT XEM]` → kéo đúng 1 ô CHƯA thử khớp mô tả nhất → mở lại hộp khóa; lặp tới khi hết 6 ô, không nhập lại mã đã thất bại.

## [CONTEXT: khi_ap]
1. Đọc ĐỦ cả **Hồ sơ vật phẩm** và **Bảng quy chế** của đúng phiên này (kiểm tra MỌI điều kiện/ngoại lệ trong `<room_context>`, không dùng luật cũ).
2. Mở trạm điều khiển → chọn đúng bao gói & ngăn tủ theo quy chế hiện tại → bấm nút xác nhận đúng `region` kích hoạt mở khóa (TUYỆT ĐỐI tránh vùng Hủy/Đổi ấn bản/Quay lại/Về kho).
3. Sau khi chọn bao gói, kim đồng hồ ẩm trên trạm sẽ quay — nếu quy chế có điều kiện theo độ ẩm, NHÌN ảnh chụp màn hình để đọc góc kim rồi mới chọn ngăn tủ; không đoán mò.

## [CONTEXT: thu_ngan]
1. Đóng hộp thoại (nếu có) → **BẮT BUỘC mở Khay ví thành viên TRƯỚC** nếu `<verified_facts>` chưa có `wallet_receiver` & `deposit_amount` → sau đó mới mở Máy thu ngân.
2. Điền các trường còn thiếu từ `<verified_facts>` (không lặp trường đã điền, không lấy `member_id` điền vào tài khoản nhận); đọc kỹ `alerts` chọn đúng mọi `combobox`/`checkbox` bắt buộc rồi bấm Thanh toán. Nếu vừa bị cổng an ninh chặn, đọc lý do chặn trong lịch sử phòng và đổi thao tác — tuyệt đối không lặp lại y nguyên thao tác vừa bị chặn.
3. Theo `post_submit_outcome_decision`: `PROCEED_TO_OTP` → nút sang OTP; `RETRY_SUBMIT_ONCE` → thử lại 1 lần; `FIX_FORM_AND_RESUBMIT` → điền lại đủ trường. Gặp `one-time-code` → gọi `request_handoff`, cấm tự nhập OTP.
