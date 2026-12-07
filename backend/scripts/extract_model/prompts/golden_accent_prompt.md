Bạn soát bản THÊM DẤU tiếng Việt của tin nhắn khách gửi chatbot tìm vé máy bay.

Tôi gửi một mảng JSON, mỗi phần tử: id, user_message (khách gõ không dấu / viết tắt / lỗi gõ), message_accented (bản đã thêm dấu).
Với MỖI phần tử, kiểm tra message_accented có đặt dấu ĐÚNG theo nghĩa câu không: tên riêng ("nha trang" → "nha trang" chứ không "nhà trang", "da nang" → "đà nẵng", "quy nhon" → "quy nhơn"), từ đồng âm khác dấu theo ngữ cảnh ("tu" → "từ" / "tớ" / "tự"…), dấu thanh.

Luật BẮT BUỘC khi sửa:
- CHỈ thêm / đổi dấu (kể cả d ↔ đ): giữ nguyên từng chữ cái gốc, thứ tự, hoa thường, dấu câu, khoảng trắng, số, mã chuyến bay, chữ viết tắt (m, j, b, vs, ko, dc, sg, hn) và lỗi gõ. Bỏ hết dấu của bản sửa phải ra đúng user_message.
- Tên riêng giữ hoa thường như khách gõ (khách gõ "nha trang" → "nha trang", không viết hoa).
- Từ viết tắt / teencode / lỗi gõ không có dạng có dấu rõ ràng → để nguyên.
- Đúng rồi thì giữ nguyên message_accented.

Chỉ trả về MỘT mảng JSON, mỗi phần tử: {"id": "...", "message_accented": "<bản đúng>", "changed": true | false, "note": "<khi changed: từ nào sửa, vì sao — 1 câu ngắn>"}, đủ mọi phần tử.
