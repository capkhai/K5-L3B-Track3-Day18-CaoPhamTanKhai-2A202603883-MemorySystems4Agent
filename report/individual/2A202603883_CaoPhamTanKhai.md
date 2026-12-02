# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- **Họ và tên:** Cao Phạm Tấn Khải
- **MSSV:** 2A202603883
- **Repo / commit gốc khi chạy:** `K5-L3B-Track3-Day18-CaoPhamTanKhai-2A202603883-MemorySystems4Agent` (base commit `fab9df1`; cần cập nhật commit mới nhất sau khi commit bài làm)
- **Môi trường:** Python 3.11.0, Windows (PowerShell)
- **Lệnh cài đặt và chạy kiểm chứng từ root repo:**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
python lab/tools/test_lab.py -q
```

---

## Thiết kế CP1–CP3

### 1. Tách ba lớp bộ nhớ
- **Within-session (short-term):** `BaselineAgent` ([lab/src/agent_baseline.py](../../lab/src/agent_baseline.py)) chỉ lưu danh sách message theo `thread_id` trong `self.sessions`, không tạo hay đọc `User.md`, nên quên hoàn toàn khi chuyển sang thread mới.
- **Persistent profile (`User.md`):** `UserProfileStore` ([lab/src/memory_store.py](../../lab/src/memory_store.py)) ánh xạ mỗi `user_id` tới `state/profiles/<safe_id>/User.md` với định dạng Markdown `- key: value` theo gợi ý `PROFILE_FIELDS`. `AdvancedAgent` ([lab/src/agent_advanced.py](../../lab/src/agent_advanced.py)) đọc/ghi trực tiếp trên đĩa nên giữ được hồ sơ sau khi khởi tạo lại instance mới.
- **Compact memory:** `CompactMemoryManager` ([lab/src/memory_store.py](../../lab/src/memory_store.py)) theo dõi lịch sử từng `thread_id`. Khi `estimate_tokens(summary) + sum(estimate_tokens(m)) > threshold_tokens` và `len(messages) > keep_messages`, phần tin nhắn cũ hơn được tóm tắt qua `summarize_messages()`, hợp nhất với summary cũ qua `_merge_summaries()`, giữ nguyên `keep_messages` tin nhắn gần nhất và tăng bộ đếm `compactions` riêng cho thread đó.

### 2. Token estimator, đường dẫn an toàn và tách user/thread
- **Estimator (`estimate_tokens`):** trả về `0` cho chuỗi rỗng hoặc chỉ có khoảng trắng; ngược lại trả về `max(1, math.ceil(len(cleaned) / 4))`. Cả `BaselineAgent`, `AdvancedAgent` và `CompactMemoryManager` dùng chung một hàm.
- **Bảo vệ đường dẫn (`_sanitize_user_id`, `UserProfileStore.path_for`):** từ chối `user_id` rỗng, `.` / `..`, hoặc chứa `/`, `\`, `:`, `\x00` bằng `ValueError`. Ký tự ngoài `[A-Za-z0-9_.-]` được slugify kèm hash SHA-1 8 ký tự để hai user hợp lệ khác nhau không dùng chung file, và kiểm tra `target.is_relative_to(root_resolved)`.
- **Tách user & thread:** hồ sơ tách theo `user_id` trên đĩa; lịch sử ngắn hạn và counter `compactions` tách theo `thread_id`.

### 3. Trích xuất fact, xử lý correction và lọc nhiễu
- `extract_profile_updates()` dùng `split_sentences()` và `find_known_locations()` từ [lab/src/vi_text.py](../../lab/src/vi_text.py).
- **Bỏ qua câu hỏi:** lọc theo `_QUESTION_HINTS_RE` (dấu `?`, `tên gì`, `ở đâu`, `nhắc lại`, `phải không`, ...).
- **Xử lý correction & nhiễu:**
  - `_extract_location()`: kiểm tra ngữ cảnh theo từng mệnh đề (tách dấu `,` / `;`) để loại bỏ địa danh phủ định (`không còn ở ...`, `từ ... sang ...`) hoặc nơi đi họp tạm thời (`chỉ là nơi đi họp`, `bay ra họp`), đồng thời giữ lại địa danh mới sau khi chuyển (`giờ chuyển sang ...`).
  - `_extract_profession()`: tách mệnh đề khi gặp `câu đùa`, bỏ mệnh đề đùa và giữ nghề thật; bỏ qua cụm phủ định (`không còn`, `đừng nói ... nữa`) và từ khóa chung chung (`nghiệp`, `hiện tại`, `mới`).
  - `upsert_facts()`: ghi đè các field đơn trị (`location`, `profession`, `name`, ...) bằng giá trị mới nhất; riêng `interests` và `response_style` được merge để không làm mất thuộc tính đã có (ví dụ giữ `"3 bullet ngắn"` khi câu sau chỉ nhắc `"bullet ngắn"`).

---

## Hai bảng benchmark CP4

Nguồn log chạy thật: [lab/results/benchmark.txt](../../lab/results/benchmark.txt).

### Standard Benchmark (`conversations.json` — 10 conversations, 101 lượt, 14 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2946 | 13204 | 0.00 | 0.54 | 0 | 0 |
| Advanced | 2748 | 18767 | 1.00 | 5.00 | 318 | 0 |

### Long-Context Stress Benchmark (`advanced_long_context.json` — 1 conversation, 16 lượt, 3 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2793 | 22534 | 0.00 | 0.50 | 0 | 0 |
| Advanced | 2730 | 8420 | 0.67 | 3.67 | 331 | 8 |

### Định nghĩa phép đo và tính lặp lại
- **Chuẩn hóa recall (`recall_points`):** chuẩn hóa Unicode NFC và `casefold()` cho cả `answer` và từng chuỗi trong `expected_contains`. Trả về `1.0` nếu đủ tất cả chuỗi kỳ vọng, `0.5` nếu có một phần, `0.0` nếu không có hoặc `expected` rỗng.
- **Công thức `heuristic_quality` (0–5):**
  $$\text{quality} = \min\Big(5,\; 4.0 \times \text{recall\_points} + 0.5 \times \mathbb{I}[\text{không từ chối}] + 0.5 \times \mathbb{I}[10 \le |\text{answer}| \le 400]\Big)$$
  *Giới hạn:* đây là heuristic so khớp chuỗi cho chế độ offline, không đánh giá đầy đủ ngữ nghĩa hay độ tự nhiên như LLM judge thật.
- **Phạm vi đo và state sạch:** mỗi suite dùng `tempfile.TemporaryDirectory()` riêng và `dataclasses.replace(config, state_dir=...)`; mỗi câu hỏi recall chạy trên một `thread_id` mới hoàn toàn ngay sau conversation tương ứng; tổng token và compactions cộng cả training threads lẫn recall threads.
- **Đối chiếu hai lần chạy:** chạy `python lab/src/benchmark.py` hai lần liên tiếp cho ra cùng một bảng số liệu chính xác tuyệt đối (xác định 100% ở chế độ offline).

---

## Phân tích và test CP5

### Phân tích hành vi hệ thống
1. **Recall qua instance mới:** `AdvancedAgent` ghi fact vào `User.md` trên ổ đĩa, nên khi tạo một instance `AdvancedAgent` mới trỏ cùng `state_dir` và hỏi ở `thread_id` mới, agent vẫn đọc lại đúng thông tin. `BaselineAgent` chỉ giữ dict trong RAM theo `thread_id` nên recall chéo phiên đạt `0.00`.
2. **Tại sao Advanced tốn `Prompt tokens processed` hơn ở hội thoại ngắn (Standard):**
   Ở Standard benchmark (`18,767` vs `13,204` tokens), mỗi conversation chỉ dài ~10 lượt nên chưa chạm ngưỡng compact (`Compactions = 0`). `AdvancedAgent` phải mang thêm nội dung `User.md` (tối đa 318 bytes) vào mọi lượt — kể cả 14 lượt recall ở thread mới — làm chi phí prompt tích lũy cao hơn Baseline.
3. **Compact giảm tải prompt ở thread dài (Stress):**
   Ở Long-Context Stress (`8,420` vs `22,534` tokens), Baseline nhồi toàn bộ lịch sử tăng dần qua 16 lượt dài, khiến prompt load tăng bậc hai. Advanced kích hoạt compact **8 lần**, nén các lượt cũ thành `summary` ngắn gọn và chỉ giữ `keep_messages = 4` lượt gần nhất, giảm **~62.6%** prompt tokens processed.
4. **Rủi ro memory growth, fact sai, summary mất thông tin và giới hạn so khớp:**
   - *Memory growth:* `User.md` tăng dần (`318` bytes ở Standard, `331` bytes ở Stress); nếu lưu cả chi tiết nhất thời, chi phí prompt mọi thread sau đều tăng.
   - *Fact sai & summary mất thông tin:* rule-based extractor có thể bắt nhầm hoặc bỏ sót cách diễn đạt mới (ở Stress benchmark, trường `profession` bị câu đùa/ngữ cảnh xen kẽ làm recall đạt `0.67` thay vì `1.00`); nếu summary cắt quá mạnh ở thread nhiều lượt, chi tiết hội thoại không thuộc `PROFILE_FIELDS` có thể bị mất.
   - *Giới hạn so khớp chuỗi:* `recall_points` chỉ kiểm tra chuỗi con xuất hiện, chưa tự phát hiện nếu một câu trả lời liệt kê cả fact cũ lẫn fact mới (cần kết hợp negative assertions như trong test correction).

### Bốn test cá nhân và lỗi đã sửa
Trong [lab/tests/student/test_agents.py](../../lab/tests/student/test_agents.py) (log tại [lab/results/pytest-student.txt](../../lab/results/pytest-student.txt)):
1. `test_user_markdown_read_write_edit`: kiểm tra tạo, đọc rỗng ban đầu, tách biệt 2 user, `edit_text` thay đúng 1 lần và trả `False` khi không tìm thấy, kiểm tra `file_size`.
2. `test_compact_trigger`: kiểm tra ngưỡng compact, giữ đúng `keep_messages = 2` tin nhắn cuối, bảo toàn fact `"Minh Quân"` trong `summary` và tách biệt counter giữa 2 thread.
3. `test_cross_session_recall`: kiểm tra Baseline quên ở `session_2`, còn Advanced sau khi khởi tạo instance mới vẫn nhớ đúng bản đính chính (`Huế`, `MLOps engineer`) và không nhắc `Đà Nẵng` / `backend engineer`.
4. `test_compact_reduces_prompt_load_on_long_thread`: kiểm tra trên chuỗi 20 lượt dài, Advanced kích hoạt compact và có `prompt_token_usage` nhỏ hơn Baseline.

**Lỗi thực tế tìm được và cách sửa:** Khi chạy `test_cross_session_recall` lần đầu với câu `"Mình không còn ở Đà Nẵng, giờ chuyển sang Huế."`, test fail vì agent vẫn giữ `Đà Nẵng`. Nguyên nhân là trong `_extract_location()`, cửa sổ `before` lấy 40 ký tự trước `Huế` đã tràn ngược sang mệnh đề trước và khớp nhầm cụm `"không còn ở"`. Sau khi giới hạn `before` và `after` trong phạm vi từng mệnh đề (tách tại `,` và `;`), cả `pytest-core` (`27 passed`), `pytest-student` (`4 passed`) và toàn bộ bộ test (`51 passed`) đều xanh.

---

## Bonus và tự đánh giá

- **Bonus (B1–B3):** Không thực hiện (tập trung hoàn thiện 100% phần bắt buộc offline).
- **Tự đánh giá phần bắt buộc (C1–C10):**
  - C1 (Estimator): 5/5
  - C2 (CRUD & path containment): 10/10
  - C3 (Compact memory): 15/15
  - C4 (Baseline & counters): 10/10
  - C5 (Advanced persistent recall): 15/15
  - C6 (Correction, nhiễu, isolation): 10/10
  - C7 (Định nghĩa 6 chỉ số): 10/10
  - C8 (Giao thức benchmark & lặp lại): 10/10
  - C9 (4 test cá nhân): 5/5
  - C10 (Báo cáo & bằng chứng log): 10/10
  - **Tổng tự đánh giá:** **100/100** (Bonus: **0/10**).
  - *Phần còn hạn chế:* ở Stress benchmark, `Cross-session recall` đạt `0.67` do rule trích `profession` chưa bao phủ hết mọi biến thể câu dài có đan xen câu đùa.

---

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI sử dụng:** Trợ lý AI lập trình hỗ trợ đọc cấu trúc repo, triển khai code khung theo contract CP1–CP5, chẩn đoán lỗi regex trong `_extract_location` / `_extract_profession`, chạy test và tổng hợp báo cáo. Toàn bộ code, test và kết quả benchmark đều đã được chạy kiểm chứng trực tiếp bằng `pytest` và `benchmark.py` trên máy.
- **Tài liệu tham khảo:** Tài liệu nội bộ trong `docs/` (`contracts.md`, `RULES.md`, `CHECKPOINTS.md`, `RUBRIC.md`, `SUBMISSION.md`) và helper `vi_text.py`.
- **Khó khăn:** Xử lý tiếng Việt tự nhiên khi vừa có đính chính vừa có nhiễu trong cùng một câu hoặc xuyên suốt hội thoại dài mà không dùng LLM; cần tách phạm vi mệnh đề cẩn thận để tránh phủ định ở vế trước ảnh hưởng tới vế sau.
