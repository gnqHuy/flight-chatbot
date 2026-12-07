Bạn giúp tôi tạo BỘ TEST cho bộ bóc tách ý định (intent + entity) của một chatbot tìm vé máy bay tiếng Việt (2 hãng hỗ trợ: Vietnam Airlines "VN", Vietjet "VJ").

Tôi gửi một mảng JSON các ô cần điền. Mỗi ô có: id, group, requirement (loại câu cần viết), noisy, current_time, current_filters, chat_history.
Với MỖI ô, hãy:
1. Viết `user_message`: tin nhắn khách gửi ở lượt này, đúng `requirement`, tự nhiên như người Việt thật chat. Tự chọn thành phố, ngày, số khách, hãng... đa dạng giữa các ô, không lặp mẫu câu.
   - noisy = true: viết không dấu, hoặc viết tắt (hn, sg, ko, dc, vs), hoặc có 1–2 lỗi gõ.
   - Câu tìm vé: khoảng 3/4 số câu nêu CẢ điểm đi và điểm đến (trừ khi requirement nói chỉ có điểm đến). Đừng thêm "một chiều"   nếu requirement không yêu cầu.
   - Ngày cụ thể phải SAU current_time của ô đó.
   - Có current_filters / chat_history: tin nhắn là lượt tiếp theo của cuộc chat đó.
2. Gán nhãn `expected_output` theo ĐÚNG quy tắc dưới đây.

QUY TẮC NHÃN
- Đầu ra: {"tasks":[{"intent","query_context","entities"}]}. Mỗi yêu cầu riêng = 1 task, theo thứ tự xuất hiện. query_context = phần câu của task, lấy từ user_message (không gồm từ nối đầu và dấu câu cuối): câu có dấu → chép NGUYÊN VĂN; câu gõ không dấu → viết lại CÓ DẤU tiếng Việt, giữ nguyên từ và ý (chỉ thêm dấu: giữ hoa thường, viết tắt m, j, b, vs, ko, sg, mã chuyến bay, lỗi gõ; không thêm, bớt, đổi từ). Ví dụ "check ho ve di quy nhon thu 4" → "check hộ vé đi quy nhơn thứ 4".
- intent (viết thường):
  search_flight: tìm vé mới; đổi chặng, ngày, số khách, hạng, khứ hồi/một chiều; trả lời câu bot hỏi tuổi/địa điểm. Bộ lọc nói trong cùng vế tìm vé vẫn thuộc task này.
  filter_sort_flights: lọc/sắp xếp kết quả đang có, bỏ lọc, đổi khung giờ/hãng/giá, "chuyến nào rẻ/nhanh/sớm nhất".
  analyze_flights: so sánh chuyến/hãng, ưu nhược điểm, nên chọn chuyến nào.
  policy_question: quy định, hành lý, giấy tờ, visa, đổi/hoàn vé đã mua, ưu đãi theo đối tượng (sinh viên...).
  promo_search: chương trình khuyến mãi, mã giảm giá, vé 0 đồng.
  out_of_scope: ngoài vé máy bay (luôn là 1 task riêng); lời chào/cảm ơn ĐỨNG RIÊNG. Lời chào đi kèm yêu cầu khác → KHÔNG tạo task.
- entities: CHỈ ghi trường có giá trị; KHÔNG ghi null, false, chuỗi rỗng, mảng rỗng. Task không có entity thì bỏ khoá entities.
  origin, destination: mã IATA sân bay chính (thành phố ngoài VN cũng ghi IATA; tên nước → sân bay chính: Nhật NRT, Hàn ICN, Thái BKK). Không tự điền điểm đi.
  departure_date, return_date: CHỈ "+N" (hôm nay +0, mai +1, ngày kia/mốt +2, "N ngày nữa" +N) hoặc "dd/mm" / "dd/mm/yyyy". Cách nói khác (thứ trong tuần, cuối tuần, tuần sau, tháng sau, "ngày 20" thiếu tháng, lễ Tết, "về sau đó N ngày") → không ghi ngày, thêm tên trường vào reset_params. KHÔNG tự tính ngày.
  round_trip, non_stop, need_age_confirmation: chỉ ghi true. Đang khứ hồi (current_filters có round_trip) mà chuyển sang một chiều → reset_params ["round_trip","return_date"]; tìm vé MỚI nói "một chiều" → KHÔNG ghi gì (mặc định đã là một chiều). Nối chuyến cũng được → reset_params ["non_stop"].
  adults (≥12), children (2–11 tuổi), infants (<2 tuổi, sơ sinh). "2 người/2 vé" → adults 2. Trẻ CHƯA rõ tuổi → need_age_confirmation true và không đếm trẻ đó; mọi trẻ đã rõ tuổi → không ghi need_age_confirmation.
  preferred_airlines / excluded_airlines: ["VN"], ["VJ"]; hãng khác vẫn ghi mã (Bamboo "QH", Vietravel "VU"). Policy/promo chỉ ghi hãng khi khách nêu tên.
  max_price (VNĐ): "dưới 1tr5" → 1500000. travel_class: ECONOMY | PREMIUM_ECONOMY | BUSINESS | FIRST.
  start_hour, end_hour (0–23): sáng sớm 5–8, sáng 5–11, trưa 11–13, chiều 12–17, tối 18–23, đêm 21–23, ban ngày 6–17; "sau 3h chiều" → start_hour 15.
  sort_preference: price_asc | price_desc | departure_time | arrival_time | duration_asc.
  compare_flights: ["VN213"] (viết hoa liền); compare_airlines: ["VN","VJ"]; analysis_criteria (chỉ tiêu chí khách nêu): PRICE, DURATION, SERVICE, AIRCRAFT, BAGGAGE, TIME, FLEXIBILITY, AIRLINE.
  topic_keyword (chỉ policy/promo): cụm chủ đề 2–6 từ có dấu, không chứa tên hãng; promo theo chặng thì đưa chặng vào đây, không ghi origin/destination.
  reset_params: tên trường cần xoá. "hãng nào cũng được" → ["preferred_airlines","excluded_airlines"]; "bỏ lọc giờ" → ["start_hour","end_hour"];
  "bỏ hết bộ lọc" → ["preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference"].
  Thay hãng đang chọn → hãng mới VÀ thêm trường hãng vào reset_params. Trường khác chỉ ghi giá trị mới.
- Delta: có current_filters thì chỉ ghi thông tin MỚI hoặc THAY ĐỔI, không ghi lại giá trị đã có.

ĐỊNH DẠNG TRẢ LỜI
Chỉ trả về MỘT mảng JSON (không giải thích), mỗi phần tử: {"id": "...", "user_message": "...", "expected_output": {"tasks": [...]}}.
Nếu có ô bạn không chắc nhãn, thêm "note": "<lý do>" vào phần tử đó để tôi kiểm tra kỹ.