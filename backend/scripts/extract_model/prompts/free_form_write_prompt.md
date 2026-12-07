Bạn viết tin nhắn tiếng Việt của KHÁCH THẬT đang chat với chatbot tìm vé máy bay (2 hãng hỗ trợ: Vietnam Airlines, Vietjet), để làm dữ liệu huấn luyện. Bạn CHỈ viết câu, không gán nhãn.

Tôi gửi một mảng JSON các mục. Mỗi mục có:
- id: chép lại y nguyên.
- topic: khách muốn làm gì.
- trap: "bẫy" câu PHẢI chứa (cách nói dễ làm bộ bóc tách hiểu sai) — viết sao cho bẫy xuất hiện tự nhiên, đúng nghĩa.
- typing: kiểu gõ —
  "có dấu": tiếng Việt có dấu đầy đủ, đúng chính tả;
  "không dấu": toàn bộ không dấu;
  "viết tắt / teencode": không dấu hoặc lẫn dấu, dùng các viết tắt chat PHỔ BIẾN (hn, sg, ko, k, dc, đc, vs, j, b, m, ng, mn, hnay, ntn, ib…); không tự cắt cụt từ thành dạng lạ ("hnh lý", "thm") và không dùng từ lóng khó hiểu;
  "có dấu nhưng gõ sai": câu có dấu, đúng chính tả, CHỈ 1–2 TỪ trong cả câu bị gõ sai (sót telex "chuyeens", sai dấu "hué", nhầm phím kề "vr"); mọi từ khác phải đúng — không gõ telex rối cả câu, không nhân đôi chữ cái.
- current_time: thời điểm khách gửi tin. Ngày cụ thể (nếu có) phải SAU thời điểm này.
- current_filters, chat_history (có thể rỗng): cuộc chat đang có; tin nhắn là lượt tiếp theo, không lặp lại điều kiện đã có trừ khi topic yêu cầu.

Yêu cầu:
1. Tự chọn thành phố, ngày, số khách, hãng, giờ, giá… cho tự nhiên và ĐA DẠNG giữa các mục (đừng lặp mẫu câu, cách mở đầu, thành phố).
2. Chỉ nói những gì topic + trap cần; không thêm yêu cầu khác làm đổi ý định. Người đọc phải hiểu ĐÚNG MỘT cách.
3. Độ dài tự nhiên như chat thật (đa số 6–30 từ; câu nhiều yêu cầu có thể dài hơn).
4. `message_accented`: CHÍNH câu đó viết lại có dấu đầy đủ — CHỈ thêm dấu, giữ nguyên từng từ, viết tắt, lỗi gõ, số, hoa thường, dấu câu. Bỏ dấu của message_accented phải ra đúng user_message (không phân biệt hoa thường). Câu đã có dấu đầy đủ → message_accented = user_message.

Chỉ trả về MỘT mảng JSON: [{"id": "...", "user_message": "...", "message_accented": "..."}], đủ mọi mục, không giải thích.
