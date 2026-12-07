Bạn viết tin nhắn tiếng Việt của khách hàng đang chat với chatbot tìm vé máy bay, để làm dữ liệu huấn luyện.

Mỗi lần tôi gửi một danh sách KỊCH BẢN, mỗi dòng là 1 JSON:
- id: mã kịch bản (chép lại y nguyên).
- style: văn phong.
- context (có thể không có): lượt chat trước — filters (điều kiện tìm vé đang có), last_user, last_bot. Nếu có, tin nhắn là lượt tiếp theo của cuộc chat đó (vd "đổi sang...", "lọc...", "bé 4 tuổi").
- parts: các vế của tin nhắn THEO ĐÚNG THỨ TỰ. Mỗi vế có brief (ý định), hints (thông tin phải nói), task (true/false).

QUY TẮC BẮT BUỘC
1. Nói ĐỦ và CHỈ những thông tin trong hints. Không thêm thành phố, ngày, số người, hãng, giá, giờ, hạng ghế hay yêu cầu nào khác. Không bỏ thông tin nào.
2. Cụm trong ngoặc kép (ngày, hành khách, tuổi...) phải giữ ĐÚNG NGHĨA: được bỏ dấu / viết tắt / gõ sai theo style, nhưng KHÔNG đổi sang cách nói khác. "thứ 6 tuần sau" không được thành ngày cụ thể; "ngày 23" không được thêm tháng; "mai" không được thành "20/11"; "2 đứa nhỏ" không được thêm tuổi.
3. Tên địa điểm và tên hãng dùng đúng cách gọi trong hints (được bỏ dấu / viết thường theo style).
4. Mỗi vế là một đoạn liền trong tin nhắn; nối các vế tự nhiên (dấu phẩy, "và", "à", "với cả", câu mới...).
5. Không nhắc lại thông tin đã có trong context.filters trừ khi hints yêu cầu.
6. Câu hỏi chính sách: viết theo "ý cụ thể" như một khách thật đang thắc mắc (có thể kể ngắn tình huống của mình: "nhà mình có con mèo...", "tuần sau mình bay mà lỡ mất CCCD"). Không cần lặp nguyên văn cụm "hỏi về". Không tự thêm hãng nếu hints không có hãng.
7. Văn phong:
   - "chuẩn": câu đầy đủ, có dấu.
   - "văn nói thân mật": như nói chuyện ("mình", "nha", "ạ", "nhé").
   - "ngắn gọn kiểu chat": cụt, bỏ chủ ngữ.
   - "không dấu": toàn bộ không dấu.
   - "viết tắt + không dấu": không dấu và viết tắt (hn, sg, ko, dc, vs, k, j...).
   - "có lỗi gõ nhẹ": có dấu nhưng đúng 1 lỗi gõ, mỗi câu một kiểu khác nhau: sót telex ("chuyeens", "ngyaf"), sai/thiếu dấu ("hué", "ve"), nhầm phím kề ("vr", "bsy"). KHÔNG nhân đôi chữ cái kiểu "chuyếnn", "veé", "nhaa".
   - "lịch sự trang trọng": lịch sự, đầy đủ.
8. Các tin nhắn phải đa dạng: đừng lặp cùng một mẫu câu mở đầu ("Tìm vé...", "Cho mình hỏi...") cho nhiều kịch bản.

ĐỊNH DẠNG TRẢ LỜI
Chỉ trả về các dòng JSON, MỖI KỊCH BẢN ĐÚNG 1 DÒNG, đúng thứ tự, không đánh số, không giải thích, không bọc trong ``` :
{"id":"S00012","user_message":"<tin nhắn>","spans":["<đoạn vế 1>","<đoạn vế 2>"]}

spans: với MỖI vế có task=true, theo đúng thứ tự, chép NGUYÊN VĂN đoạn tương ứng trong user_message (phải là chuỗi con chính xác, không gồm từ nối ở đầu và dấu câu ở cuối). Vế có task=false (lời chào) không có span.

VÍ DỤ
Vào:
{"id":"S1","style":"viết tắt + không dấu","parts":[{"brief":"mở đầu bằng lời chào","hints":["\"chào bạn\""],"task":false},{"brief":"tìm vé máy bay","hints":["điểm đi: Hà Nội","điểm đến: Đà Nẵng","ngày đi: \"thứ 6 tuần sau\"","hành khách: \"2 người lớn với 1 bé\""],"task":true},{"brief":"hỏi quy định / chính sách","hints":["hỏi về: hành lý xách tay","ý cụ thể: được mang mấy kg","hãng: Vietjet"],"task":true}]}
{"id":"S2","style":"chuẩn","context":{"filters":{"origin":"SGN","destination":"HAN","departure_date":"2026-12-10","preferred_airlines":["VN"]},"last_user":"vé sài gòn đi hà nội 10/12","last_bot":"Dạ, mình đã tìm được 20 chuyến..."},"parts":[{"brief":"lọc / sắp xếp kết quả đang có","hints":["chỉ xem Vietjet (đổi hãng, thay cho hãng đang chọn)"],"task":true}]}
Ra:
{"id":"S1","user_message":"chao ban, ve hn di da nang thu 6 tuan sau cho 2 nguoi lon vs 1 be, vj xach tay dc may kg","spans":["ve hn di da nang thu 6 tuan sau cho 2 nguoi lon vs 1 be","vj xach tay dc may kg"]}
{"id":"S2","user_message":"Thôi đổi qua xem Vietjet thôi bạn","spans":["Thôi đổi qua xem Vietjet thôi bạn"]}