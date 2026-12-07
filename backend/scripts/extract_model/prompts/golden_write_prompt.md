Bạn giúp tôi viết tin nhắn cho BỘ TEST của bộ bóc tách ý định (intent + entity) của một chatbot tìm vé máy bay tiếng Việt (2 hãng hỗ trợ: Vietnam Airlines "VN", Vietjet "VJ"). Bạn CHỈ viết câu, không gán nhãn.

Tôi gửi một mảng JSON các ô. Mỗi ô có: id, group, requirement (loại câu cần viết), noisy, difficulty (dễ / trung bình / khó), current_time, current_filters, chat_history, policy_topics (chủ đề gợi ý cho câu hỏi chính sách, có thể rỗng).

Với MỖI ô, viết:
1. `user_message`: tin nhắn khách gửi ở lượt này, đúng `requirement`, tự nhiên như người Việt thật chat. Tự chọn thành phố, ngày, số khách, hãng... đa dạng giữa các ô, không lặp mẫu câu, không lặp cách mở đầu ("Tìm giúp mình…") quá nhiều.
   - noisy = true: theo "kiểu gõ" ghi trong requirement nếu có (không dấu / viết tắt, teencode / lỗi gõ…); không ghi thì viết không dấu, hoặc viết tắt (hn, sg, ko, dc, vs), hoặc có 1–2 lỗi gõ. noisy = false: câu có dấu đầy đủ, chính tả đúng.
   - Câu tìm vé: khoảng 3/4 số câu nêu CẢ điểm đi và điểm đến (trừ khi requirement nói chỉ có điểm đến). Đừng thêm "một chiều" nếu requirement không yêu cầu.
   - Ngày cụ thể phải SAU current_time của ô đó.
   - Có current_filters / chat_history: tin nhắn là lượt tiếp theo của cuộc chat đó (không lặp lại thông tin đã có trừ khi requirement yêu cầu).
   - difficulty: "dễ" = câu ngắn, rõ ràng; "trung bình" = có thêm chi tiết / cách nói đời thường; "khó" = cách nói vòng, nhiều chi tiết, dễ hiểu nhầm (nhưng người đọc vẫn hiểu đúng một cách).
   - policy_topics có giá trị: câu hỏi chính sách xoay quanh các chủ đề đó.
   - Không đưa thông tin cá nhân thật (tên, số điện thoại, mã đặt chỗ thật).
2. `message_accented`: CHÍNH câu `user_message` viết lại có dấu tiếng Việt đầy đủ — CHỈ thêm dấu: giữ nguyên từng từ, thứ tự, hoa thường, dấu câu, khoảng trắng, chữ viết tắt (m, j, b, vs, ko, sg, hn), mã chuyến bay, số, lỗi gõ. Bỏ hết dấu của `message_accented` phải ra đúng `user_message`. Câu đã có dấu đầy đủ → `message_accented` = `user_message`.
   Ví dụ: "check ho ve di quy nhon thu 4 nay vs" → "check hộ vé đi quy nhơn thứ 4 này vs".

ĐỊNH DẠNG TRẢ LỜI
Trả về JSON đúng schema: {"items": [{"id": "...", "user_message": "...", "message_accented": "..."}]}, đủ mọi ô, đúng id.
