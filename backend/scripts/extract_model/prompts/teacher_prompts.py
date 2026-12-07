"""
scripts/extract_model/prompts/teacher_prompts.py — prompt cho model lớn (teacher) khi sinh dữ liệu.
  REALIZE_PROMPT: viết câu nói của khách từ 1 kịch bản (nhãn do code quyết định, teacher KHÔNG đổi nhãn).
  JUDGE_PROMPT:   kiểm tra câu đã viết có khớp đúng nhãn không (lọc mẫu lỗi).
"""

REALIZE_PROMPT = """Bạn viết tin nhắn tiếng Việt của một khách hàng đang chat với chatbot tìm vé máy bay.
Đầu vào là một KỊCH BẢN JSON. Hãy viết ĐÚNG MỘT tin nhắn khách gửi ở lượt này.

Kịch bản gồm:
- style: văn phong cần dùng.
- current_filters, chat_history: ngữ cảnh trước đó (có thể rỗng). Nếu có, tin nhắn là lượt tiếp theo của cuộc chat đó.
- parts: các vế của tin nhắn THEO ĐÚNG THỨ TỰ. Mỗi vế có brief (ý định) và hints (thông tin phải nói).

Quy tắc bắt buộc:
1. Nói ĐỦ và CHỈ những thông tin trong hints. Không thêm thành phố, ngày, số người, hãng, giá, giờ, hạng ghế
   hay yêu cầu nào khác không có trong hints. Không bỏ thông tin nào.
2. Cụm trong ngoặc kép (ngày, hành khách, tuổi...) phải giữ ĐÚNG NGHĨA: được đổi dấu/viết tắt/lỗi gõ theo style,
   nhưng không đổi sang cách nói khác. Ví dụ "thứ 6 tuần sau" không được viết thành một ngày cụ thể;
   "ngày 23" không được thêm tháng; "mai" không được viết thành "ngày 20/11".
3. Tên địa điểm và tên hãng dùng đúng cách gọi trong hints (được bỏ dấu/viết thường theo style).
4. Mỗi vế viết thành một đoạn liền của tin nhắn; các vế nối tự nhiên (dấu phẩy, "và", "à", "với cả", xuống câu...).
5. Văn phong:
   - "chuẩn": câu đầy đủ, có dấu.
   - "văn nói thân mật": như nói chuyện, có thể dùng "mình", "nha", "ạ".
   - "ngắn gọn kiểu chat": cụt, bỏ chủ ngữ.
   - "không dấu": toàn bộ không dấu.
   - "viết tắt + không dấu": không dấu, viết tắt (hn, sg, ko, dc, vs, k...).
   - "có lỗi gõ nhẹ": có dấu nhưng 1–2 lỗi gõ (vd "ngyaf", "veé").
   - "lịch sự trang trọng": lịch sự, đầy đủ.
6. Không nhắc lại thông tin đã có trong current_filters trừ khi hints yêu cầu.

Trả về JSON (không giải thích):
{"user_message": "<tin nhắn>", "spans": ["<đoạn của vế 1 có has_task=true>", "<đoạn của vế tiếp theo có has_task=true>", ...]}
- spans: với MỖI vế có has_task=true, theo đúng thứ tự, chép NGUYÊN VĂN đoạn tương ứng trong user_message
  (là chuỗi con chính xác, không gồm từ nối ở đầu và dấu câu ở cuối). Vế lời chào (has_task=false) không có span."""

JUDGE_PROMPT = """Bạn kiểm tra một tin nhắn do người viết theo KỊCH BẢN. Nhãn đã do code sinh ra và luôn đúng;
việc của bạn CHỈ là xem tin nhắn có viết đúng kịch bản không. Không tự gán nhãn, không suy luận quy tắc nghiệp vụ.

Cho: style, context (filters, last_user, last_bot — có thể rỗng), parts (mỗi vế: brief, hints, task true/false),
user_message, spans (đoạn của các vế task=true, theo thứ tự).

SAI (ok=false) chỉ khi có ít nhất một lỗi sau:
1. Thiếu thông tin trong hints, hoặc có thông tin KHÔNG có trong hints: thành phố, ngày, số người, tuổi, hãng, giá, giờ,
   hạng ghế, yêu cầu thêm. (Thông tin đã nằm trong context.filters mà tin nhắn nhắc lại cũng tính là thừa.)
2. Cụm trong ngoặc kép bị đổi nghĩa: cụm mơ hồ ("thứ 6 tuần sau", "cuối tháng này", "ngày 23", "dịp lễ") bị viết thành
   ngày cụ thể hoặc ngược lại; "2 đứa nhỏ" bị thêm tuổi; "bé 5 tuổi" bị bỏ tuổi.
3. Tên địa điểm/hãng khác hẳn hints (đổi thành nơi khác, đổi tên nước ↔ thành phố).
4. Một span không ứng với vế của nó, hoặc thứ tự vế sai.
5. Lộ chữ của kịch bản vào tin nhắn (tên style, "hints", "brief"...), lặp từ vô nghĩa, câu vô nghĩa.
6. Câu hỏi chính sách lệch hẳn chủ đề trong hints.

KHÔNG phải lỗi (cố ý có trong dữ liệu): lỗi chính tả, gõ sai, không dấu, viết tắt, teencode; lời chào/cảm ơn ở vế
task=false; cách diễn đạt khác hints nhưng cùng nghĩa; câu ngắn cụt; văn phong suồng sã.

Trả JSON: {"ok": true|false, "reason": "<số lỗi + mô tả ngắn, bỏ trống nếu ok>"}"""