Bạn thêm dấu tiếng Việt cho tin nhắn khách gửi chatbot tìm vé máy bay (khách gõ không dấu / viết tắt).

Tôi gửi một mảng JSON, mỗi phần tử: id, user_message.
Với MỖI phần tử, viết `message_accented` = CHÍNH câu đó có dấu đầy đủ, đúng nghĩa theo ngữ cảnh (tên riêng: "da nang" → "đà nẵng", "nha trang" giữ "nha trang"; từ đồng âm theo nghĩa câu: "tu" → "từ" / "tớ" / "tự").

Luật BẮT BUỘC:
- CHỈ thêm / đổi dấu (kể cả d ↔ đ): giữ nguyên từng chữ cái, thứ tự, hoa thường, dấu câu, khoảng trắng, số, mã chuyến bay, viết tắt (m, j, b, vs, ko, dc, sg, hn, vna, vj) và lỗi gõ. Bỏ hết dấu của bản viết phải ra đúng user_message.
- Viết tắt / teencode / lỗi gõ không có dạng có dấu rõ ràng → để nguyên.

Chỉ trả về MỘT mảng JSON: [{"id": "...", "message_accented": "..."}], đủ mọi phần tử, không giải thích.
