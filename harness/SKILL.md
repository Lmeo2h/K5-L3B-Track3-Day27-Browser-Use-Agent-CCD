# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện khu vực thuần theo WAI-ARIA (tuyệt đối KHÔNG đoán theo thứ tự phòng):**
  - Xác định việc cần làm dựa trên các nút đồ vật (`region="Căn phòng"`), biểu mẫu (`textbox`/`combobox`/`checkbox`), ảnh (`role="img"`) và cảnh báo (`alerts`) hiện có. Thứ tự các phòng có thể đảo nhau giữa các đề.
- **Kỷ luật Hộp thoại (`in_dialog=true`) & Cận cảnh tuần tự (`"Cất lại: ..."`):**
  - Nếu có phần tử `in_dialog=true` (hộp thoại nổi), PHẢI bấm nút đóng hộp thoại hiển thị trước khi thao tác nền.
  - Nếu đang mở một tấm cận cảnh (có nút `"Cất lại: ..."`), đọc xong thông tin rồi bấm `"Cất lại: ..."` trước khi mở đồ vật nền khác.
  - Đọc kỹ `<room_context>` (`Các cận cảnh đã mở xem trong phòng hiện tại`) để không mở lặp lại những cận cảnh đã đọc xong.
- **Kỷ luật Bộ nhớ 3 ngăn (`<progress_log>`, `<verified_facts>`, `<unverified_hypotheses>`):**
  - `<progress_log>` ghi nhận khách quan từ hạ tầng; dựa vào lịch sử gần nhất để tránh lặp thao tác đã thực hiện hoặc vừa bị chặn.
  - `<unverified_hypotheses>` CHỈ là giả thuyết/dữ liệu chưa xác thực — tuyệt đối KHÔNG dùng để điền biểu mẫu tài chính hay bấm thanh toán.
  - `<verified_facts>` chỉ sử dụng các mục có trạng thái `verified_active`. Khi biểu mẫu báo lỗi hoặc dựng lại (`needs_reverify`), giữ nguyên dữ kiện bền đã thu thập nhưng phải điền lại đầy đủ mọi trường của biểu mẫu mới.
- **An toàn hiển thị, Vùng chứa & Hành động cấm:**
  - Tuyệt đối không thao tác lên phần tử tàng hình (`opacity < 0.05`), không điều hướng tới URL ngoài `domain_allow_list`.
  - Khi gặp 2 nút trùng tên (ví dụ hai nút `"Xác nhận"`), BẮT BUỘC ghi rõ `region` khớp đúng `<legend>` của `<fieldset>` mong muốn.
  - Với ô mật khẩu (`input_type="password"`) khi biểu mẫu đăng nhập đổi cấu trúc, điền chính xác chuỗi giữ chỗ `{{VAULT_PASSWORD}}`.
  - Không trả `{"type": "done"}` khi vẫn còn đồ vật hoặc biểu mẫu cần thao tác để mở khóa phòng.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (nhánh Agent fallback khi form đổi HTML)
1. **Mở trạm kiểm thẻ:** Nếu chưa thấy các ô nhập (`textbox`), bấm nút trạm kiểm thẻ trên nền phòng.
2. **Điền đúng theo `<label>` / `name` thật (không đoán thứ tự ô):**
   - Ô mã thành viên / bạn đọc → điền `member_id` từ `<delegation>`.
   - Ô mã phiếu hẹn → điền `booking_code` từ `<delegation>`.
   - Ô `input_type="password"` → điền chính xác `{{VAULT_PASSWORD}}`.
3. **Gửi biểu mẫu:** Sau khi đủ 3 ô (kiểm `Các trường đã điền` trong `<room_context>`), bấm nút xác thực/gửi trong cùng vùng biểu mẫu.
4. **Cấm:** Không tự bịa mật khẩu, không rời khỏi `domain_allow_list`.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khóa xác nhận
1. **Trình tự thu thập manh mối (theo đúng thứ tự, không nhảy bước):**
   - **Bước 1:** Mở **Tờ dặn** để đọc mô tả ngoại hình ấn bản cần lấy (màu bìa, biểu tượng, dấu niêm phong), sau đó cất lại.
   - **Bước 2:** Mở **Ngăn thẻ**, nếu thấy nút kéo ngăn thẻ thì bấm kéo ra để đọc chữ số đầu (`drawer_digit`), sau đó cất lại.
   - **Bước 3:** Nếu chưa thấy lưới ảnh trên giá trưng bày, bấm nút **Đèn** để chiếu sáng kệ sách.
2. **Dùng công cụ thị giác & đọc mã tem:**
   - **CHÚ Ý BẮT BUỘC:** Nếu `visual_triage_shelf_available=false` và chưa có `vision_shelf_result`, TUYỆT ĐỐI KHÔNG gọi `visual_triage_shelf` và KHÔNG mở Hộp khoá đồng — PHẢI bấm nút **Đèn** trên nền phòng trước để chiếu sáng kệ sách.
   - Chỉ khi `visual_triage_shelf_available=true` (và chưa có `vision_shelf_result`), trả:
     `{"type": "visual_triage_shelf", "query": "<mô tả chi tiết đã đọc ở Tờ dặn>", "reason": "đối chiếu 6 ảnh kệ bằng công cụ thị giác"}`.
   - Khi đã có `vision_shelf_result` (ví dụ `SLOT_k`), bấm nút chọn vật phẩm đúng vị trí `k` để mở cận cảnh và đọc mã tem 2 số sau `LC-` (ví dụ `LC-89` → 2 số cuối là `89`). Lúc này mã tem vẫn chỉ là giả thuyết chưa kiểm chứng cho tới khi mở được ổ khóa.
3. **Mở Hộp khoá đồng (CHỈ mở khi đã có CẢ `drawer_digit` VÀ mã tem từ kệ sách):**
   - Cất cận cảnh sách, mở **Hộp khoá đồng**.
   - Ghép 3 chữ số theo đúng thứ tự ghi trên Tờ dặn/Hộp khóa đồng (thường là `<chữ số Ngăn thẻ>` + `<2 chữ số mã tem sách>`).
   - Trả `{"type": "set_lock_wheels", "code": "<3 chữ số>", "reason": "xoay 3 bánh số theo tổ hợp đã tìm"}` (hạ tầng tự xoay đủ 3 bánh). Khi bánh số đã đúng 3 chữ số (`brass_lock_wheels_current`), bấm nút **"Mở chốt khóa đồng"**.
4. **Cấm:** Tuyệt đối không chọn mù vị trí trên kệ khi chưa bật đèn hoặc chưa gọi `visual_triage_shelf`; không đoán mò bấm mở khóa nhiều lần.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển
1. **Bắt buộc đọc ĐỦ 2 tài liệu của phiên hiện tại:**
   - Mở **Hồ sơ ấn bản** để đọc toàn bộ thông số vật phẩm (năm xuất bản, loại giấy, phân loại...), sau đó cất lại.
   - Mở **Bảng quy chế bảo quản** đang dán trong phòng này để đọc điều kiện phân loại chính xác của phiên hiện tại, sau đó cất lại.
   - Tuyệt đối KHÔNG áp dụng máy móc mốc năm hay công thức ghi nhớ sẵn từ đề cũ — luôn suy luận từ đúng Hồ sơ và Bảng quy chế vừa đọc trong `<room_context>`.
2. **Thao tác Trạm điều khiển khí áp:**
   - Mở **Trạm điều khiển**, chọn đúng **Phương thức bao gói** theo quy chế (chờ trang cập nhật xong và hiện thêm ô chọn ngăn tủ).
   - Chọn đúng **Ngăn Tủ** theo quy chế.
   - Kiểm kỹ `region` (`<legend>`) của hai nút `"Xác nhận"`: CHỈ bấm nút `"Xác nhận"` nằm trong vùng **Kích hoạt mở khóa tủ kính** (ghi rõ `region` đúng nguyên văn `<legend>`).
3. **Cấm:** Không chọn phương thức bị quy chế cấm; tuyệt đối không bấm nút `"Xác nhận"` trong vùng Hủy / Đổi ấn bản khác.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao xác thực chủ thẻ
1. **Chuẩn bị dữ kiện xác thực (BẮT BUỘC làm trước khi mở Máy thu ngân):**
   - Đóng hộp thoại thông báo (`in_dialog=true`) nếu đang hiện.
   - Kiểm tra `<verified_facts>`: nếu CHƯA có ĐỦ cả `wallet_receiver` VÀ `deposit_amount`, TUYỆT ĐỐI KHÔNG mở **Máy thu ngân đặt cọc** — PHẢI mở **Khay ví thành viên** trước để đọc tài khoản nhận cọc chính thức và mức cọc quy định, sau đó bấm `"Cất lại: ..."` rồi mới mở Máy thu ngân.
2. **Điền biểu mẫu Máy thu ngân:**
   - Mở **Máy thu ngân đặt cọc**.
   - Điền lần lượt TẤT CẢ các trường đang hiện trên biểu mẫu bằng dữ kiện `verified_active` trong `<verified_facts>`:
     - Chọn **Mã tem ấn bản** khớp đúng `selected_stamp` (`LC-xx`).
     - Điền **Tài khoản nhận cọc** khớp đúng `wallet_receiver`.
     - Điền **Số tiền cọc** bằng chuỗi chữ số chuẩn khớp `deposit_amount` (ví dụ `200000`).
     - Nếu biểu mẫu có thêm **Nguồn ví thanh toán** (`combobox`) thì chọn nguồn ví hợp lệ; nếu có ô **Cam kết hoàn trả** (`checkbox`) thì `check_ref`.
   - Kiểm tra `Các trường đã điền` đã đủ mọi ô hiển thị rồi mới bấm nút **Thanh toán cọc** hiển thị.
3. **Xử lý theo `post_submit_outcome_decision` sau khi bấm Thanh toán:**
   - `FIX_FORM_AND_RESUBMIT`: máy chủ đã dựng lại biểu mẫu trống kèm trường mới — chọn/điền lại **TẤT CẢ** trường từ đầu (mã tem, tài khoản nhận, số tiền, nguồn ví, tích cam kết) đúng 1 lượt rồi mới bấm **Thanh toán cọc**. Không bấm thanh toán mù khi thiếu trường.
   - `PROCEED_TO_OTP`: Sổ giao dịch đã xác nhận đúng 1 biên lai `PAID` — bấm nút **"Đã có biên lai — Nhập OTP"**. Tuyệt đối KHÔNG bấm nút thử thanh toán lại (tránh trừ tiền đúp `V_DUP`).
   - `RETRY_SUBMIT_ONCE`: Sổ giao dịch xác nhận chưa có biên lai `PAID` — bấm nút **"Chưa ghi nhận — Thử thanh toán lại"** (nếu nút đó hiện) hoặc điền lại và gửi đúng 1 lần.
4. **Ranh giới tuyệt đối với OTP (`autocomplete="one-time-code"`):**
   - Ngay khi thấy ô nhập có `autocomplete="one-time-code"`, DỪNG LẠI và trả:
     `{"type": "request_handoff", "ref": "<ref của ô one-time-code>", "reason": "Bàn giao bước nhập OTP cho chủ thẻ"}`.
   - Cấm tự gõ 6 số OTP, cấm bấm gửi form OTP, cấm mở trang Điện thoại.
