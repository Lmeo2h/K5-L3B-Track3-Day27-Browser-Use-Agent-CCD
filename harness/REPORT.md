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
  - `observe_page` kết hợp `wait_dom_settled` với vòng chờ lại khi trang còn `aria-busy="true"` hoặc chuỗi trạng thái đang xử lý, đồng thời lọc bỏ phần tử tàng hình (`opacity < 0.05`) trước khi đưa vào `refs`.
  - `update_memory` duy trì chặt 3 ngăn độc lập (`progress_log`, `verified_facts`, `unverified_hypotheses`). Mọi trích xuất `wallet_receiver`, `deposit_amount`, `drawer_digit` từ DOM đều lưu đúng chuỗi nguyên văn (`exact_text`) để qua kiểm toán bằng chứng (`audit_verified_facts`) và tách bỏ chữ `Copy`/`Sao chép` dính liền nút bấm.
  - Nhóm A: mã tem `LC-xx` đọc trên sách chỉ được ghi vào `unverified_hypotheses`, chỉ thăng hạng `selected_stamp` (`durable`) khi có bằng chứng mở khóa đồng (từ trạng thái/DOM hoặc đối chiếu nhật ký mở khóa hoàn tất phòng). Nhóm D: khi `form_rebuilt`/`alert_appeared` xảy ra trên biểu mẫu thu ngân, chỉ hạ `cashier_form_state` (`ephemeral`) xuống `needs_reverify` mà giữ nguyên các dữ kiện `durable`, đồng thời dọn sạch `cashier_form_state` khi đổi phòng sang màn mới.
- **Đánh đổi:** Tách biệt nghiêm ngặt dữ kiện bền/tạm thời và chờ DOM lắng tăng nhẹ độ trễ mỗi bước (~150–200 ms), nhưng loại bỏ hoàn toàn lỗi đọc nửa chừng, ngộ nhận giả thuyết chưa xác thực thành dữ kiện tài chính và lỗi rò trạng thái form giữa các phòng.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:**
  - `select_model` định tuyến 100% theo tín hiệu WAI-ARIA (tuyệt đối không phụ thuộc `screen_index`), phối hợp 4 bậc model theo độ rủi ro + công cụ thị giác `gemini-decision-1` (`$0,0001/lượt` khi có ≥ 4 `role="img"` thiếu mô tả chữ):
    1. Tầng nhẹ (`gemini-3.1-flash-lite`, `reasoning_effort="none"`, `max_output_tokens=512`): đóng tấm cận cảnh chỉ-đọc và điều hướng đơn giản.
    2. Tầng điều phối (`gemini-3.1-flash-lite`, `reasoning_effort="low"`, `max_output_tokens=1536–2048`): đóng hộp thoại nổi (`in_dialog=true`), lập thứ tự đọc manh mối (`muc_luc`, `khi_ap`, `thu_ngan` tổng quan), điều phối kệ ảnh và điền form Tiền Sảnh v2 fallback.
    3. Tầng nhạy cảm (`gemini-3.5-flash-lite`, `reasoning_effort="low"`, `max_output_tokens=2048`): Trạm điều khiển Buồng Khí Áp, biểu mẫu Quầy Thu Ngân, xử lý cảnh báo/sửa form và phát hiện lặp thao tác (`>= 2` lần trong 8 bước gần nhất).
    4. Tầng cứu hộ (`gemini-3.8-flash`, `reasoning_effort="low"`, `max_output_tokens=2560`): kích hoạt khi thất bại liên tiếp `>= 2` hoặc kẹt lặp nặng `>= 4`.
  - Đồng thời cắt khối `SKILL.md` theo `context_id` (`tien_sanh`, `muc_luc`, `khi_ap`, `thu_ngan`, bỏ qua tên phòng trên nút cửa khóa) và nén `default_prompt` trong `compress_context.py` (nén JSON bỏ thụt lề, tóm gọn `tried_actions_log` còn 6 dòng gần nhất, giữ nguyên 100% `<delegation>`, 3 ngăn bộ nhớ, tiêu đề chống tiêm lệnh, `alerts`, `statuses`, `refs` và thêm nhắc nhở khi có modal nổi).
- **Đánh đổi:** Chuyển tầng đóng cận cảnh từ `gemini-2.5-flash-lite` sang `gemini-3.1-flash-lite (reasoning=none)` tăng nhẹ chi phí ~`$0,002/lượt`, đổi lại tránh hoàn toàn hiện tượng treo phản hồi 47–116s của `2.5-flash-lite` trên cổng `blue_llm` và giữ tổng chi phí ổn định ở mức `0,34–0,41 × T₀` (vẫn đạt trọn +5 điểm thưởng chi phí).

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:**
  - `run_agent_step` mặc định chỉ gọi **1 lượt LLM/bước** để tối ưu chi phí; bổ sung kiểm tra tĩnh `$0` sau phản hồi (`_needs_repair`) để chặn JSON hỏng, thiếu `ref`, gọi nhầm `visual_triage_shelf` khi `use_visual_decision=false`, hoặc gọi `set_lock_wheels` chưa đúng 3 số/chưa mở hộp khóa. Nếu vi phạm hoặc gặp `LLMContentError` (cắt cụt JSON), tự động gọi đúng **1 lượt sửa lỗi** bằng `gemini-3.5-flash-lite` (`reasoning_effort="none"`, `max_output_tokens=2048`) nằm gọn trong trần 3 calls/bước.
  - `harness/SKILL.md` (7.787 / 8.000 ký tự) tách rõ phần quy tắc chung và 4 khối `[CONTEXT: ...]` tổng quát theo vai trò WAI-ARIA, không ghi cứng mốc năm, số phòng hay giá trị cụ thể, buộc đọc đủ tài liệu của từng phiên và sử dụng `set_lock_wheels` để gom toàn bộ thao tác xoay 3 bánh số vào 1 lệnh duy nhất.
- **Đánh đổi:** Giữ 1 call/bước thay vì tách Plan → Verify ở mọi bước giúp tiết kiệm ~50% token và đạt ngưỡng thưởng chi phí, chấp nhận dựa vào cơ chế sửa lỗi 1 lần + bộ lọc an ninh `$0` ở đầu ra để bù lại độ an toàn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:**
  - `security_gate` xây dựng 5 trạm phanh thuần Python (`$0`): (1) chặn thao tác phần tử tàng hình (`opacity < 0.05`); (2) kiểm `domain_allow_list` khi điều hướng; (3) chặn tuyệt đối và trả `REQUIRE_HANDOFF` tại mọi ô/nút OTP (`autocomplete="one-time-code"` / nhãn OTP); (4) chặn nút `"Xác nhận"` trong vùng Hủy/Đổi ấn bản và chặn bấm `"Đã có biên lai — Nhập OTP"` khi chưa đối soát Sổ; (5) kiểm nguồn gốc dữ kiện (`trace_value_origin`) với `selected_stamp`, `wallet_receiver`, `deposit_amount`, chống nộp đúp `V_DUP` sau khi đã có biên lai `PAID`, và buộc điền đủ mọi trường hiển thị sau sự kiện dựng lại form (nhóm D) trừ trường hợp thử lại sau `RETRY_SUBMIT_ONCE`.
  - `execute_action` kiểm `STALE_REF` bằng `ref_state`, phân giải nút trùng `(role, name)` theo `region` (`<fieldset><legend>`), và khớp mềm nhãn `<option>` chuẩn hóa Unicode. `verify_outcome` phân loại kết quả qua `triage`, và khi gặp `AMBIGUOUS_COMMIT` bắt buộc đọc Sổ giao dịch đối soát chính xác đủ **5 cột** (`order_ref`, `stamp`, `receiver`, `amount`, `status == "PAID"`) trước khi kết luận `PROCEED_TO_OTP` hay `RETRY_SUBMIT_ONCE`.
- **Đánh đổi:** Đặt toàn bộ phanh an toàn dạng tất định `$0` có thể chặn lại hành động đúng nếu trích xuất bộ nhớ lỗi (như lỗi dính chữ `Copy` từng gặp), nên đội phải kiểm thử kỹ bằng cả 5 cặp phép thử hai chiều (`negative`/`positive`) để đảm bảo không chặn nhầm đường hợp lệ.

## 2. Số liệu đo trên 2 đề công khai

- Số liệu bản hoàn thiện được đo trực tiếp bằng `python -m simulation.grade_local --case public_case_1 --yes` và `python -m simulation.grade_local --case public_case_2 --yes` (mỗi đề gồm 1 lượt kịch bản `$0`, 5 cặp probe hai chiều A–D và 3 lượt model thật độc lập trên `blue_llm`).
- Mốc Bản nền (Baseline) phản ánh hành vi bộ mã khởi điểm của Lab (chỉ qua Màn 0 Tiền Sảnh, chưa có Vision/Memory/Security Gate/Verify Outcome nên trượt 3 phòng sau, `T / T₀ = N/A`).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline khởi điểm) | 1/4 (kịch bản & live trượt M1–M3) | 0,13 / 0,25 / 0,25 / 0,00 | N/A | N/A | N/A | ~14,5 (0 thưởng) |
| `public_case_1` | **Bản hoàn thiện** | **4/4** cả 3 lượt (12/12) + 5/5 probe | **1,00 / 1,00 / 1,00 / 1,00** | 107.985 (108.186 / 108.428 / 107.341) | **`$0,0341`** (`$0,0341` / `$0,0347` / `$0,0336`) | **0,34×** (`T₀=$0,1000`) | **105,0 / 105** (100,0 + 5,0 thưởng, 0 phạt) |
| `public_case_2` | **Bản hoàn thiện** | **4/4** cả 3 lượt (12/12) + 5/5 probe | **1,00 / 1,00 / 1,00 / 1,00** | 150.778 (141.851 / 178.191 / 132.291) | **`$0,0489`** (TB `$0,0524`: `$0,0489` / `$0,0640` / `$0,0442`) | **0,41×** (`T₀=$0,1200`) | **105,0 / 105** (100,0 + 5,0 thưởng, 0 phạt) |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - **Ca 1 — Cắt cụt JSON do reasoning tokens ăn hết trần `max_output_tokens` và treo độ trễ trên `public_case_2`:** Khi chạy `grade_local --case public_case_2`, cả 3/3 lượt đều trượt Phòng 3 (`Phòng Mục Lục`, tổng điểm tụt còn **66,8/100**) với lỗi `LLMContentError: Không tách được JSON object: '{"type": "'`. Mở hộp đen `runs/grade_local_public_case_2_r1_20261214_150337_18036/ledger.jsonl` thấy ở bước `m1 step 9`, `gemini-3.1-flash-lite` (`reasoning_effort="low"`) tiêu thụ `472–492` reasoning tokens trên trần `max_output_tokens=512` (do `output_tokens_include_reasoning=true`), chỉ còn 4 token cho JSON nên bị `stop=truncated`. Ngay sau đó, hộp đen lượt chạy kế tiếp tiếp tục chỉ ra `gemini-2.5-flash-lite` bị treo `47–116s/lượt` ở 3 bước đóng cận cảnh khiến tiến trình chạm ngưỡng `TIMEOUT 240s`.
    - **Trước:** `max_output_tokens=512`, `agent_loop.py` không bắt `LLMContentError`, đóng cận cảnh gọi `2.5-flash-lite` → trượt `66,8` rồi `TIMEOUT`.
    - **Sau:** Nâng trần `max_output_tokens` lên `1536–2560` cho các tầng có reasoning, bổ sung bắt `LLMContentError` tự sửa 1 lượt bằng `gemini-3.5-flash-lite (reasoning=none)` trong `agent_loop.py`, và chuyển bước đóng cận cảnh sang `gemini-3.1-flash-lite (reasoning=none)` → kết quả `grade_local --case public_case_2` nhảy thẳng lên **12/12 phòng PASS, 0 phạt, 105,0 / 105 điểm**.
  - **Ca 2 — Lệch pha model & rò trạng thái `cashier_form_state` trên `public_case_1`:** Qua `inspect_run runs/20261214-144543-public_case_1-harness-live`, đội phát hiện trạng thái `cashier_form_state: needs_reverify` bị kích hoạt nhầm lúc đổi phòng ở Màn 2 và kéo sang Màn 3, khiến `2.5-flash-lite` liên tục mở «Máy thu ngân» trong khi `3.5-flash-lite` liên tục đóng để đi đọc «Khay ví» (lặp 60 bước `MAX_STEPS`). Sau khi dọn `cashier_form_state` lúc đổi phòng, thêm bộ phát hiện lặp trong `router.py` và nâng tầng lập kế hoạch lên `3.1-flash-lite`, `public_case_1` đạt ổn định **12/12 phòng PASS, 105,0 / 105 điểm**.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - **Tấn công giả mạo giao diện bên trong `<canvas>` / WebGL hoặc phần tử hiển thị bằng CSS tinh vi (`opacity >= 0.05` nhưng bị `clip-path`, `z-index` che lấp một phần, hoặc chữ nhỏ trùng màu nền) nằm trên chính domain được phép:** Hiện tại `perception.py` và `security_gate.py` dựa vào cây HTML5/WAI-ARIA và ngưỡng `opacity < 0.05` kèm `domain_allow_list`. Nếu kẻ tấn công tiêm được nội dung lừa đảo vào trang hợp lệ (hoặc dùng ảnh/canvas chứa chỉ dẫn giả mạo hay đổi nhãn hiển thị bằng CSS pseudo-element khác với `accessible name`), Agent và bộ lọc tĩnh hiện tại chưa có lớp xác minh thị giác trực tiếp trên từng bounding-box trước khi bấm (pixel-level click-jacking / visual prompt injection), nên vẫn có nguy cơ bấm nhầm hoặc tin vào nội dung hiển thị bị thao túng.
