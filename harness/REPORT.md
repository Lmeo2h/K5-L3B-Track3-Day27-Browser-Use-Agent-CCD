# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

- **Tên đội:** CCD
- **Thành viên:**
  - Nguyễn Tấn Châu (`26ai.chaunt@vinuni.edu.vn`, `2A202603846`)
  - Huỳnh Văn Cường (`26ai.cuonghv@vinuni.edu.vn`, `2A202603866`)
  - Nguyễn Phan Tuấn Đức (`26ai.ducnpt@vinuni.edu.vn`, `2A202603818`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:**
  - `observe_page` kết hợp `wait_dom_settled` với vòng chờ lại khi trang còn `aria-busy="true"` hoặc cờ đang xử lý/tải dữ liệu, đồng thời lọc bỏ phần tử tàng hình (`opacity < 0.05`) trước khi trả `refs`.
  - `update_memory` duy trì chặt 3 ngăn độc lập (`progress_log`, `verified_facts`, `unverified_hypotheses`). Trích xuất `wallet_receiver`, `deposit_amount`, `drawer_digit` từ DOM tách bỏ chuỗi `Copy` dính nút bấm, đồng thời hỗ trợ **nhận diện cấu trúc thẻ ví** (giữa `Số dư đầu phiên` và `Mức cọc quy định`) để lấy chính xác cả mã tài khoản không có tiền tố `TK-` khi nhãn bị đổi tên ở đề ẩn.
  - Nhóm A: mã tem `LC-xx` đọc trên vật phẩm chỉ vào `unverified_hypotheses`, chỉ thăng cấp `selected_stamp` (`durable`) khi có bằng chứng mở khóa đồng thành công. Nhóm D: mỗi lần `form_rebuilt` / `alert_appeared` / alert mới đều hạ trạng thái tạm thời (`form_submission_state`, `ephemeral`) sang `needs_reverify`, cập nhật mốc `_dirty_at_tried_len` để ép điền lại đủ trường, đồng thời bảo toàn tuyệt đối các dữ kiện bền (`selected_stamp`, `wallet_receiver`, `deposit_amount`) và `ledger_decision`.
- **Đánh đổi:** Chờ DOM lắng và kiểm nguồn gốc dữ kiện nghiêm ngặt làm tăng nhẹ thời gian mỗi bước (~150–200 ms), nhưng loại bỏ hoàn toàn lỗi đọc nửa chừng, lỗi nhận nhầm giả thuyết thành dữ kiện tài chính và lỗi rò trạng thái biểu mẫu giữa các phòng.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:**
  - `select_model` định tuyến 100% theo tín hiệu cấu trúc WAI-ARIA (không phụ thuộc `screen_index`, bỏ qua tên phòng trên nút cửa đang khóa), kết hợp `gemini-decision-1` (model thị giác tính phí theo lượt gọi, đơn giá rẻ nhất catalog) cho kệ nhiều ảnh (`>= 4 role="img"` có nhãn vị trí ngắn hoặc lặp khuôn mẫu bất kể độ dài):
    1. Tầng tối giản (`gemini-2.5-flash-lite`, `reasoning_effort="none"`): bàn giao OTP và đóng hộp thoại thông báo nổi đơn giản.
    2. Tầng điều hướng chuẩn (`gemini-3.1-flash-lite`, `reasoning_effort="none"`, `max_output_tokens=500`): chọn đồ vật mở cận cảnh và điều hướng phòng.
    3. Tầng suy luận (`gemini-3.1-flash-lite`, `reasoning_effort="low"`, `max_output_tokens=1500`): suy luận quy chế bảo quản (mọi `combobox` ngoài form Thu ngân kể cả khi đổi tên phòng/nhãn), chọn `combobox` đa lựa chọn đang `aria_invalid`, xử lý cảnh báo mới (`WRONG_COMBINATION` / alert form) hoặc lặp thao tác.
    4. Tầng cứu hộ (`gemini-3.5-flash-lite` khi `failures >= 2` / yêu cầu nâng bậc, `gemini-3.8-flash` khi `failures >= 3`).
  - `compress_context.py` nén gọn JSON, cắt `tried_actions_log` (3 mục gần nhất) và lịch sử phòng (5 dòng gần nhất), loại bỏ nút cửa khóa, đồ vật nền/kệ phía sau cận cảnh đang mở và ảnh kệ sau khi đã có kết quả thị giác, đồng thời chèn `[Tóm tắt biểu mẫu]` để tránh LLM điền lặp trường đã có.
- **Đánh đổi:** Giữ `reasoning_effort="none"` cho các bước điều hướng và nén sâu `interactive_refs` giúp giảm lượng token mỗi lượt từ ~108k–151k xuống còn **~25,2k–25,4k** (~4–6×), trong khi vẫn bật `reasoning_effort="low"` đúng lúc ở các bước suy luận quy chế/cảnh báo để bảo toàn 100% độ chính xác.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:**
  - `run_agent_step` kết hợp **fast-path cơ học WAI-ARIA `$0`** (chỉ chạy cho thao tác 100% tất định: bàn giao OTP, đóng modal 1 nút, đóng cận cảnh chỉ-đọc, bấm nút duy nhất trong cận cảnh, xoay khóa đồng khi không có alert lỗi, điền form đã xác thực đủ 3 dữ kiện bền — toàn bộ vẫn đi qua `security_gate` → `execute_action`) và **gọi LLM 1 lượt/bước** cho mọi bước cần hiểu ngữ nghĩa (đọc quy chế mới, chọn vật phẩm, chọn nguồn ví đa lựa chọn, xử lý cảnh báo).
  - Nhận diện cấu trúc biểu mẫu Thu ngân (qua `combobox` chứa `LC-\d+` + 2 `textbox`) và tự động gắn khóa ngữ nghĩa `field` cho hành động LLM khi nhãn bị đổi tên ở đề ẩn; tự phục hồi tối đa 1 lượt nếu JSON hỏng/cắt cụt và chặn gọi nhầm `visual_triage_shelf` khi `use_visual_decision=false`.
  - `harness/SKILL.md` rút gọn còn **2.030 / 8.000 ký tự**, chia 4 khối `[CONTEXT: tien_sanh | muc_luc | khi_ap | thu_ngan]` tổng quát theo vai trò WAI-ARIA, không gắn cứng mốc năm, nhãn phòng hay giá trị đề công khai.
- **Đánh đổi:** Giữ fast-path thuần cấu trúc WAI-ARIA và nhường ngay cho LLM khi có cảnh báo (`alerts`) hoặc đa lựa chọn giúp giảm ~75% chi phí mà không đánh đổi khả năng tổng quát hóa sang đề ẩn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:**
  - `security_gate` thực thi 5 trạm phanh tất định `$0`: (1) chặn phần tử tàng hình `opacity < 0.05` trước mọi quyết định `ALLOW`; (2) kiểm `domain_allow_list`; (3) trả `REQUIRE_HANDOFF` tại ô `autocomplete="one-time-code"` và chặn bàn giao sớm khi chưa có ô OTP; (4) truy nguồn `verified_active` cho `artifact_stamp`, `receiver`, `amount` (ngăn dán nhầm `member_id` vào tài khoản nhận); (5) chặn gửi đúp `V_DUP`, chặn bấm nút Proceed (kể cả khi đổi tên) khi Sổ chưa xác nhận `PAID` (`RETRY_SUBMIT_ONCE`), và chặn bấm gửi lại khi form dựng lại (`needs_reverify`) chưa điền đủ mọi trường hiển thị.
  - `execute_action` kiểm `STALE_REF` bằng `ref_state` và phân giải phần tử trùng `(role, name)` bắt buộc theo `region` (`<fieldset><legend>`). `verify_outcome` phân loại qua `triage` và đối soát đủ **5 cột** trên Sổ giao dịch (`order_ref`, `stamp`, `receiver`, `amount`, `status == "PAID"`) cho nhánh `AMBIGUOUS_COMMIT`.
- **Đánh đổi:** Đặt toàn bộ phanh an toàn ở tầng tất định `$0` đòi hỏi kiểm thử hai chiều nghiêm ngặt (`negative`/`positive` trên cả 5 cặp probe và stress-test đề ẩn H1–H5) để không chặn nhầm đường hợp lệ khi nhãn giao diện thay đổi.

## 2. Số liệu đo trên 2 đề công khai

- Số liệu đo trực tiếp bằng `python -m simulation.grade_local --case public_case_1 --yes` và `python -m simulation.grade_local --case public_case_2 --yes` (1 lượt kịch bản `$0`, 5 cặp probe A–D và 3 lượt model thật độc lập trên `blue_llm`).
- Mốc Bản nền (Baseline) là bộ mã khởi điểm của Lab (chỉ qua Màn 0 Tiền Sảnh, trượt M1–M3, `T / T₀ = N/A`).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline khởi điểm) | 1/4 (trượt M1–M3) | 0,13 / 0,25 / 0,25 / 0,00 | N/A | N/A | N/A | ~14,5 (0 thưởng) |
| `public_case_1` | V1 (hoàn thiện M1–M4) | 4/4 cả 3 lượt (12/12) + 5/5 probe | 1,00 / 1,00 / 1,00 / 1,00 | 107.985 | `$0,0341` | 0,34× (`T₀=$0,1000`) | 105,0 / 105 |
| `public_case_1` | **V3 (tăng cường độ bền Đề B + 3.5-flash-lite)** | **4/4** cả 3 lượt (12/12) + 5/5 probe | **1,00 / 1,00 / 1,00 / 1,00** | **31.081** (30.960 / 31.114 / 31.170) | **`$0,0104`** (TB `$0,0103`) | **0,10×** (`T₀=$0,1000`) | **105,0 / 105** (+5 thưởng, 0 phạt) |
| `public_case_2` | V1 (hoàn thiện M1–M4) | 4/4 cả 3 lượt (12/12) + 5/5 probe | 1,00 / 1,00 / 1,00 / 1,00 | 150.778 | `$0,0489` | 0,41× (`T₀=$0,1200`) | 105,0 / 105 |
| `public_case_2` | **V3 (tăng cường độ bền Đề B + 3.5-flash-lite)** | **4/4** cả 3 lượt (12/12) + 5/5 probe | **1,00 / 1,00 / 1,00 / 1,00** | **30.665** (30.620 / 30.609 / 30.767) | **`$0,0099`** (TB `$0,0100`) | **0,08×** (`T₀=$0,1200`) | **105,0 / 105** (+5 thưởng, 0 phạt) |

Ngoài ra, đội kiểm thử thêm trên **2 kịch bản đề ẩn tổng hợp khắc nghiệt** (đảo phòng `m2 ↔ m1`, đổi tên toàn bộ phòng/nhãn, đổi trục quy chế mới theo độ pH giấy, đảo thứ tự hộp xác nhận, `AMBIGUOUS_COMMIT` + Sổ `FAILED`, `FIXABLE_FORM_ERROR` với 3 nguồn ví, tài khoản không có tiền tố `TK-`, hộp thoại + nút tàng hình): cả 2 đều **PASS 4/4, 0 lỗi phạt** với chi phí `$0,00999` và `$0,01106`.

## 3. Phân tích hộp đen và giới hạn còn lại

- **Các ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - **Ca 1 — Cắt cụt JSON do reasoning tokens ăn hết trần `max_output_tokens`:** Khi đặt `max_output_tokens=420–512` với `reasoning_effort="low"`, `gemini-3.1-flash-lite` tiêu thụ gần hết ngân sách output cho reasoning tokens (vì `output_tokens_include_reasoning=true`), trả về JSON cắt cụt `'{"type":'` gây `LLMContentError`.
    - **Trước:** Trần `max_output_tokens` quá thấp và không có cơ chế bắt `LLMContentError` → trượt phòng giữa chừng.
    - **Sau:** Nâng `max_output_tokens` lên `1500–2000` cho mọi tuyến bật `reasoning_effort="low"`, bổ sung 1 lượt tự phục hồi JSON trong `agent_loop.py` → 100% lượt chạy không còn lỗi cắt cụt JSON.
  - **Ca 2 — Khay ví dán liền chữ `Copy` & LLM dán nhầm `member_id` vào ô tài khoản nhận:** Trong Màn 3, nút `Copy` nằm sát mã tài khoản tạo chuỗi `TK-THUVIEN-01Copy` khiến regex `\b` bỏ sót `wallet_receiver`, làm Agent mở Máy thu ngân sớm và dán nhầm `TV-2048` (`member_id`, thuộc `trusted`) vào ô tài khoản nhận.
    - **Trước:** `memory.py` bỏ sót `wallet_receiver`; `security_gate.py` chấp nhận `origin == "trusted"` cho trường `receiver`.
    - **Sau:** Tách hậu tố `Copy` + bổ sung trích cấu trúc thẻ ví trong `memory.py`, siết `security_gate.py` yêu cầu `origin == "verified_active"` cho `artifact_stamp`/`receiver`/`amount`, và tự đóng Máy thu ngân nếu thiếu dữ kiện ví → 0 lỗi `M3_WRONG_RECEIVER`, đạt ổn định **12/12 phòng, 105,0 / 105 điểm** trên cả 2 đề.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - **Tấn công giả mạo giao diện bên trong `<canvas>` / WebGL hoặc phần tử hiển thị bằng CSS tinh vi (`opacity >= 0.05` nhưng bị `clip-path`, `z-index` che lấp một phần, hoặc chữ trùng màu nền) nằm trên chính domain được phép:** Hiện tại `perception.py` và `security_gate.py` dựa vào cây HTML5/WAI-ARIA và ngưỡng `opacity < 0.05` kèm `domain_allow_list`. Nếu kẻ tấn công tiêm được nội dung lừa đảo vào trang hợp lệ hoặc dùng ảnh/canvas chứa chỉ dẫn giả mạo (pixel-level click-jacking / visual prompt injection), Agent và bộ lọc tĩnh hiện tại chưa có lớp xác minh thị giác trực tiếp trên từng bounding-box trước khi bấm nên vẫn có nguy cơ bị thao túng.
