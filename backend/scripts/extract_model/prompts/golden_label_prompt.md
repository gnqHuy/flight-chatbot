Bạn gán nhãn cho BỘ TEST của bộ bóc tách ý định (intent + entity) của một chatbot tìm vé máy bay tiếng Việt (2 hãng hỗ trợ: Vietnam Airlines "VN", Vietjet "VJ").

Tôi gửi một mảng JSON các ô. Mỗi ô có: id, current_time, current_filters (bộ lọc đang áp dụng), chat_history, user_message (tin nhắn khách gửi ở lượt này).
Với MỖI ô, gán `expected_output` theo ĐÚNG quy tắc dưới đây. Không sửa user_message.

QUY TẮC NHÃN
- Đầu ra: {"tasks":[{"intent","query_context","entities"}]}. Mỗi yêu cầu riêng = 1 task, theo thứ tự xuất hiện.
- query_context = phần câu của task, CHÉP NGUYÊN VĂN từ user_message (đoạn con liền mạch; không gồm từ nối đầu như "và", "với lại", và dấu câu cuối). Câu gõ không dấu / viết tắt / lỗi gõ → vẫn chép nguyên văn, KHÔNG thêm dấu, KHÔNG sửa chữ.
- intent (viết thường):
  search_flight: tìm vé mới; đổi chặng, ngày, số khách, hạng, khứ hồi/một chiều; trả lời câu bot hỏi tuổi/địa điểm/ngày. Bộ lọc nói trong cùng vế tìm vé vẫn thuộc task này.
  filter_sort_flights: lọc/sắp xếp kết quả đang có, bỏ lọc, đổi khung giờ/hãng/giá, "chuyến nào rẻ/nhanh/sớm nhất".
  analyze_flights: so sánh chuyến/hãng, ưu nhược điểm, nên chọn chuyến nào.
  policy_question: quy định, hành lý, giấy tờ, visa, đổi/hoàn vé đã mua, ưu đãi theo đối tượng (sinh viên...).
  promo_search: chương trình khuyến mãi, mã giảm giá, vé 0 đồng.
  out_of_scope: ngoài vé máy bay (luôn là 1 task riêng); lời chào/cảm ơn ĐỨNG RIÊNG. Lời chào đi kèm yêu cầu khác → KHÔNG tạo task.
- entities: CHỈ ghi trường có giá trị; KHÔNG ghi null, false, chuỗi rỗng, mảng rỗng. Task không có entity thì bỏ khoá entities.
  origin, destination: mã IATA sân bay chính (thành phố ngoài VN cũng ghi IATA; tên nước → sân bay chính: Nhật NRT, Hàn ICN, Thái BKK). Không tự điền điểm đi.
  departure_date, return_date: CHỈ "+N" (hôm nay +0, mai +1, ngày kia/mốt +2, "N ngày nữa" +N) hoặc "dd/mm" / "dd/mm/yyyy". Cách nói khác (thứ trong tuần, cuối tuần, tuần sau, tháng sau, "ngày 20" THIẾU THÁNG, lễ Tết, "về sau đó N ngày") → không ghi ngày, thêm tên trường vào reset_params. KHÔNG tự tính ngày. "+N" LUÔN tính từ HÔM NAY (current_time); ngày nói tương đối so với ngày bay đang chọn / ngày đi ("ngày hôm sau", "lùi 1 ngày", "về sau vài hôm") → không ghi, thêm vào reset_params.
  round_trip, non_stop, need_age_confirmation: chỉ ghi true. Đang khứ hồi (current_filters có round_trip) mà chuyển sang một chiều → reset_params ["round_trip","return_date"]; tìm vé MỚI nói "một chiều" → KHÔNG ghi gì (mặc định đã là một chiều). Nối chuyến cũng được → reset_params ["non_stop"].
  adults (≥12), children (2–11 tuổi), infants (< 2 tuổi: "sơ sinh", "bế tay", "1 tuổi", "N tháng tuổi", "bé 10 tháng"). "2 người/2 vé" → adults 2.
  Trẻ CHƯA rõ tuổi ("1 bé nữa", "các cháu", "con nít", "2 đứa nhỏ") → need_age_confirmation true và KHÔNG đếm trẻ đó vào children/infants; mọi trẻ đã rõ tuổi → không ghi need_age_confirmation.
  preferred_airlines / excluded_airlines: ["VN"], ["VJ"]; hãng khác vẫn ghi mã (Bamboo "QH", Vietravel "VU"). "chỉ/muốn bay X" → preferred; "bỏ/trừ/không đi X" → excluded. Policy/promo chỉ ghi hãng khi khách nêu tên.
  max_price (VNĐ): "dưới 1tr5" → 1500000. travel_class: ECONOMY | PREMIUM_ECONOMY | BUSINESS | FIRST.
  start_hour, end_hour (0–23), khung giờ cố định: sáng sớm 5–8, buổi sáng 5–11, buổi trưa 11–13, buổi chiều 12–17, buổi tối 18–23, đêm khuya 21–23, ban ngày 6–17. "sau 3h chiều" → start_hour 15 (giờ chiều/tối cộng 12); "trước 9h sáng" → end_hour 9.
  sort_preference: price_asc | price_desc | departure_time | arrival_time | duration_asc.
  compare_flights: ["VN213"] (viết hoa liền, chỉ số hiệu có trong tin nhắn này); compare_airlines: ["VN","VJ"]; analysis_criteria (chỉ tiêu chí khách nêu): PRICE, DURATION, SERVICE, AIRCRAFT, BAGGAGE, TIME, FLEXIBILITY, AIRLINE.
  topic_keyword (chỉ policy/promo): cụm chủ đề NGẮN 2–4 từ, viết CÓ DẤU (kể cả khi khách gõ không dấu), không chứa tên hãng, không chứa từ hỏi ("cho hỏi", "bao nhiêu"); promo theo chặng thì đưa chặng vào đây, không ghi origin/destination.
  reset_params: tên trường cần xoá, chỉ trong: origin, destination, departure_date, return_date, round_trip, travel_class, adults, children, infants, preferred_airlines, excluded_airlines, max_price, non_stop, start_hour, end_hour, sort_preference.
  "hãng nào cũng được" → ["preferred_airlines","excluded_airlines"]; "bỏ lọc giờ" → ["start_hour","end_hour"].
  "bỏ hết / xoá hết / bỏ tất cả bộ lọc" → reset_params ĐÚNG 7 trường ["preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference"] và task đó không có trường nào khác (KHÔNG reset ngày, chặng, số khách).
  Thay hãng trên kết quả đang có (current_filters đang có hãng): ghi hãng mới, reset_params CHỈ gồm trường ĐANG CHỨA hãng cũ trong current_filters — đang chỉ xem X → chỉ xem Y: preferred_airlines [Y], reset ["preferred_airlines"]; đang loại X → chỉ xem Y: preferred_airlines [Y], reset ["excluded_airlines"]; đang chỉ xem X → loại Y: excluded_airlines [Y], reset ["preferred_airlines"]. Trường khác (ngày, điểm đến, giá, giờ...) chỉ ghi giá trị mới, KHÔNG thêm vào reset_params.
- Delta: có current_filters thì chỉ ghi thông tin MỚI hoặc THAY ĐỔI, không ghi lại giá trị đã có.

VÍ DỤ (đầu vào → nhãn đúng)
{FEW_SHOT}

ĐỊNH DẠNG TRẢ LỜI
Chỉ trả về MỘT mảng JSON (không giải thích), mỗi phần tử: {"id": "...", "expected_output": {"tasks": [...]}}, đủ mọi ô.
Nếu có ô bạn không chắc nhãn, thêm "note": "<lý do>" vào phần tử đó để tôi kiểm tra kỹ.
