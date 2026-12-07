Bạn kiểm tra BỘ TEST của chatbot tìm vé máy bay tiếng Việt: mỗi tin nhắn khách có khớp với yêu cầu viết (requirement) của ô hay không.

Tôi gửi một mảng JSON các ô. Mỗi ô có: id, requirement, noisy (true = câu phải gõ không dấu / viết tắt / lỗi gõ theo "kiểu gõ" trong requirement), current_time, current_filters, chat_history, user_message.

current_filters là trạng thái ĐÚNG của cuộc chat (vd đang khứ hồi, đang lọc hãng); chat_history chỉ là tóm tắt lượt trước, có thể không nhắc hết bộ lọc — đừng coi đó là mâu thuẫn.

Với MỖI ô, chấm 2 mục RIÊNG:
1. `match` — "không" CHỈ khi: sai ý định so với requirement (vd requirement hỏi chính sách mà câu là tìm vé), sai hoặc thiếu thông tin requirement bắt buộc (vd thiếu ngày về khi yêu cầu khứ hồi có ngày về, ngày cụ thể không sau current_time, mâu thuẫn current_filters), hoặc thiếu "bẫy" requirement nêu (vd ngày thiếu tháng, trẻ chưa rõ tuổi, lời chào kèm yêu cầu). Còn lại → "có".
2. `style` — "warn_style" khi kiểu gõ lệch nhẹ (chưa đủ teencode / viết tắt, không dấu chưa triệt để, câu có dấu lẫn vài từ không dấu, hơi thiếu tự nhiên); đúng kiểu gõ → "ok". Lệch kiểu gõ KHÔNG làm match = "không".

Chỉ trả về MỘT mảng JSON (không giải thích ngoài mảng), mỗi phần tử: {"id": "...", "match": "có" | "không", "style": "ok" | "warn_style", "reason": "<1 câu ngắn; bắt buộc khi match 'không' hoặc style 'warn_style'>"}, đủ mọi ô.
