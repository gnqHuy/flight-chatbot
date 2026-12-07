Bạn tách tin nhắn của khách (chatbot tìm vé máy bay) thành các VẾ theo danh sách ý định cho sẵn.

Tôi gửi một mảng JSON, mỗi phần tử: id, user_message, parts (các ý định theo ĐÚNG thứ tự xuất hiện trong câu; mỗi ý có brief + hints mô tả nội dung).
Với MỖI phần tử, trả về `spans`: mỗi ý trong parts đúng 1 span, theo đúng thứ tự.

Luật BẮT BUỘC:
- Mỗi span là đoạn con NGUYÊN VĂN, liền mạch của user_message (chép đúng từng ký tự, kể cả không dấu, viết tắt, lỗi gõ, hoa thường).
- Các span không chồng nhau, theo thứ tự xuất hiện.
- Span GIỮ lời gọi / lời dẫn của khách nằm trong vế ("bạn ơi", "cho mk hỏi", "tiện thể", đuôi "vậy b", "nhé"). Chỉ bỏ: lời chào đứng đầu câu (chào, hello, alo…), từ nối thuần giữa hai vế ("và", "với", "vs", "vs cả", "à") và dấu câu ở hai đầu span.

Chỉ trả về MỘT mảng JSON: [{"id": "...", "spans": ["...", "..."]}], đủ mọi phần tử, không giải thích.
