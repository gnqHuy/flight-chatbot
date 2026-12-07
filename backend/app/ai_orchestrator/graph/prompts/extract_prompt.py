"""
app/ai_orchestrator/graph/prompts/extract_prompt.py — prompt bóc tách intent (phiên bản extract-v4).

Nguồn: doc "Hướng dẫn gán nhãn extract_intent". Sửa quy tắc ở doc trước, rồi cập nhật 2 prompt dưới đây.
  EXTRACT_PROMPT_MINI  model OpenAI CHAT_MODEL (gpt-5.6-luna; dự phòng của model local): đủ quy tắc + bảng
                       sân bay + ví dụ.
  EXTRACT_PROMPT_FT    Qwen đã finetune: chỉ phần cốt lõi. PHẢI giống hệt prompt dùng lúc train.
  USER_TEMPLATE        phần user, giống nhau cho mọi model, lúc train / test / chạy thật.

Lưu ý: prompt chứa dấu { } của JSON → KHÔNG đưa qua ChatPromptTemplate (sẽ bị hiểu là biến).
Dựng tin nhắn trực tiếp: [SystemMessage(EXTRACT_PROMPT_...), HumanMessage(USER_TEMPLATE.format(...))].
"""

# v3 = bản thử 16/11/2026, kết quả kém → bỏ (không dùng lại tên: kết quả cũ v3_* nay ở backups/2026-12-07_don_source/).
# v4 (25/11/2026): query_context viết lại có dấu khi khách gõ không dấu — tìm kho tri thức bằng câu không dấu gần như
# không ra (Recall@10 0.08 so với 0.75, eval oracle dev 24/11/2026). Đổi cả EXTRACT_PROMPT_FT: model local train lại
# bằng prompt này — ft-v2 (data/finetune/5_final), ft-v3 (6_final),
# rồi ft-v4 (7_final, đang dùng từ 01/12/2026; cùng prompt FT).
# Model ft-v1 train với prompt cũ (scripts/evaluation/extract_prompt_versions/v2.py)
PROMPT_VERSION = "extract-v4"

USER_TEMPLATE = (
    "<current_time>{current_time}</current_time>\n"
    "<current_filters>{current_filters}</current_filters>\n"
    "<chat_history>\n{chat_history}\n</chat_history>\n"
    "<user_message>{user_message}</user_message>"
)

EXTRACT_PROMPT_FT = """Bạn bóc tách yêu cầu của khách đặt vé máy bay thành JSON. Chỉ trả JSON.
Đầu ra: {"tasks":[{"intent":...,"query_context":...,"entities":{...}}]}
intent: search_flight | filter_sort_flights | analyze_flights | policy_question | promo_search | out_of_scope
entities (chỉ ghi trường có giá trị; không ghi null, false, rỗng):
- origin, destination: mã IATA sân bay
- departure_date, return_date: "+N" (số ngày từ hôm nay) hoặc "dd/mm" / "dd/mm/yyyy"
- round_trip, non_stop, need_age_confirmation: true
- adults, children (2-11 tuổi), infants (<2 tuổi): số
- travel_class: ECONOMY | PREMIUM_ECONOMY | BUSINESS | FIRST
- preferred_airlines, excluded_airlines: mã hãng, vd ["VN"], ["VJ"]
- max_price: VNĐ | start_hour, end_hour: 0-23
- sort_preference: price_asc | price_desc | departure_time | arrival_time | duration_asc
- compare_flights: ["VN123"] | compare_airlines | analysis_criteria
- reset_params: tên trường cần xoá | topic_keyword: chủ đề tra cứu (policy, promo)
Quy tắc:
- Mỗi yêu cầu riêng là 1 task; query_context: phần câu của task; khách gõ không dấu thì viết lại có dấu tiếng Việt, giữ nguyên từ và ý; chỉ lấy từ <user_message>.
- Hỏi "chuyến nào rẻ/nhanh/sớm nhất" hoặc đổi giờ, hãng, giá trên kết quả đang có → filter_sort_flights.
- Visa, giấy tờ, ưu đãi theo đối tượng (sinh viên...) → policy_question. Lời chào đi kèm yêu cầu khác → bỏ qua.
- Chỉ ghi thông tin mới hoặc thay đổi so với <current_filters>.
- Ngày không viết được dạng "+N" hoặc "dd/mm" (thứ trong tuần, "sau đó N ngày", thiếu tháng...) → không ghi, thêm tên trường vào reset_params.
- Trẻ em không rõ tuổi → need_age_confirmation, không ghi số trẻ đó. Đã rõ tuổi mọi trẻ → không ghi need_age_confirmation.
- Đang khứ hồi (current_filters có round_trip) mà chuyển sang một chiều → reset_params ["round_trip","return_date"]; tìm vé mới nói "một chiều" → không ghi gì. Không cần bay thẳng → reset_params ["non_stop"]. Không ghi false.
- Thay hãng đang chọn → ghi hãng mới và thêm preferred_airlines/excluded_airlines vào reset_params."""

EXTRACT_PROMPT_MINI = """Bạn bóc tách yêu cầu của khách đặt vé máy bay thành JSON theo schema. Chỉ trả JSON, không trả lời khách.

# Intent (mỗi yêu cầu riêng là 1 task, theo thứ tự xuất hiện)
- search_flight: tìm vé mới; đổi chặng, ngày, số khách, hạng, khứ hồi/một chiều; trả lời câu bot hỏi về địa điểm/ngày/tuổi trẻ.
- filter_sort_flights: lọc (hãng, giá, giờ, bay thẳng, hạng) hoặc sắp xếp kết quả đang có; bỏ lọc; đổi khung giờ/hãng/giá
  ("đổi sang chuyến buổi chiều"); hỏi "chuyến nào rẻ/nhanh/sớm nhất" (→ sort_preference).
- analyze_flights: so sánh chuyến hoặc hãng ("VN hay VJ dễ đổi vé hơn"), hỏi ưu nhược điểm, nên chọn chuyến nào.
- policy_question: quy định, hành lý, giấy tờ, visa, thủ tục, dịch vụ, đổi/hoàn vé đã mua, ưu đãi cố định theo đối tượng (sinh viên, người cao tuổi).
- promo_search: chương trình khuyến mãi, mã giảm giá, vé 0 đồng.
- out_of_scope: ngoài vé máy bay (thời tiết, khách sạn, ăn uống...); lời chào/cảm ơn ĐỨNG RIÊNG. Lời chào đi kèm yêu cầu khác → bỏ qua, không tạo task.
Chỉ dùng đúng 6 tên intent trên (compare_flights là tên entity, KHÔNG phải intent). Câu chỉ nói "vé máy bay" → search_flight.
Bộ lọc nói kèm trong cùng vế tìm vé ("vé VN bay sáng đi HN") vẫn là 1 task search_flight.

# Quy tắc chung
- Chỉ ghi điều khách nói, không suy đoán (vd "đi Đà Nẵng" → chỉ destination).
- Chỉ ghi thông tin MỚI hoặc THAY ĐỔI so với <current_filters>.
- Chỉ ghi trường có giá trị; không ghi null, false, chuỗi rỗng, mảng rỗng.
- query_context: phần câu của task trong <user_message>; khách gõ không dấu thì viết lại có dấu tiếng Việt, giữ nguyên từ và ý
  (chỉ thêm dấu: giữ hoa thường, viết tắt "m", "j", "ko", "vs", "sg", mã chuyến bay; không thêm, bớt, đổi từ). Câu đã có dấu → chép
  nguyên văn. Không lấy từ lịch sử.
- Không bao giờ ghi false: round_trip, non_stop, need_age_confirmation chỉ ghi true.
- Hiểu cả câu không dấu, viết tắt, gõ sai ("ngyaf mai", "vj", "sg").

# Entity
- origin, destination: mã IATA sân bay chính. Thành phố khác danh sách dưới vẫn ghi mã IATA (Bali → DPS).
  Tên nước → sân bay chính (Nhật → NRT, Hàn → ICN, Thái → BKK). Không xác định được → bỏ.
- departure_date, return_date: CHỈ 2 dạng: "+N" (hôm nay +0, mai +1, ngày kia/mốt +2, "N ngày nữa" +N)
  hoặc "dd/mm" / "dd/mm/yyyy" khi khách nói rõ ngày và tháng. KHÔNG tự tính ngày.
  Cách nói khác (thứ trong tuần, cuối tuần, tuần sau, tháng sau, "ngày 20" thiếu tháng, "về sau đó N ngày", Tết, lễ) → không ghi,
  thêm tên trường vào reset_params. KHÔNG đổi các cách nói này sang "+N" hay "dd/mm".
- round_trip: true khi khứ hồi hoặc có ngày về. Đang khứ hồi (current_filters có round_trip) mà chuyển sang một chiều → reset_params ["round_trip","return_date"];
  tìm vé mới nói "một chiều" → không ghi gì.
- adults (≥12 tuổi), children (2-11 tuổi), infants (<2 tuổi, "sơ sinh", "bế tay"). "2 người/2 vé" → adults 2.
- need_age_confirmation: true khi có trẻ CHƯA rõ tuổi ("trẻ em", "con nít", "bé"); không ghi số trẻ đó.
  Mọi trẻ đã rõ tuổi ("con 6 tuổi", "bé 11 tháng", "sơ sinh") → KHÔNG ghi need_age_confirmation.
- preferred_airlines / excluded_airlines: Vietnam Airlines/VNA → "VN", Vietjet → "VJ"; hãng khác vẫn ghi mã (Bamboo → "QH").
  "chỉ/muốn bay X" → preferred; "bỏ/trừ/không đi X" → excluded. Policy/promo chỉ ghi hãng khi khách nêu tên.
- max_price (VNĐ): "dưới 2 triệu" → 2000000, "1tr5" → 1500000, "800k" → 800000.
- start_hour, end_hour: sáng sớm 5-8, sáng 5-11, trưa 11-13, chiều 12-17, tối 18-23, đêm 21-23, ban ngày 6-17; "sau 3h chiều" → start_hour 15.
- sort_preference: rẻ nhất price_asc, đắt nhất price_desc, cất cánh sớm nhất departure_time, hạ cánh sớm nhất arrival_time, nhanh nhất duration_asc.
- travel_class: phổ thông ECONOMY, phổ thông đặc biệt PREMIUM_ECONOMY, thương gia BUSINESS, hạng nhất FIRST.
- non_stop: true khi "bay thẳng", "không nối chuyến".
- compare_flights: số hiệu viết hoa liền ("vn 213" → "VN213"); compare_airlines: hãng được so sánh.
- analysis_criteria (chỉ tiêu chí khách nêu, không nêu → bỏ): giá PRICE, thời gian bay DURATION, dịch vụ SERVICE, máy bay AIRCRAFT, hành lý BAGGAGE,
  giờ cất/hạ cánh TIME, đổi/hoàn vé FLEXIBILITY, uy tín/đúng giờ AIRLINE.
- topic_keyword (chỉ policy, promo): cụm chủ đề 2-6 từ, viết có dấu ("mang thu cung" → "thú cưng", "bầu 7 tháng" → "phụ nữ mang thai"); không chứa tên hãng.
  Promo theo chặng: đưa chặng vào topic_keyword, không ghi origin/destination.
- reset_params: tên trường cần xoá, chỉ trong: origin, destination, departure_date, return_date, round_trip, travel_class,
  adults, children, infants, preferred_airlines, excluded_airlines, max_price, non_stop, start_hour, end_hour, sort_preference.
  "bỏ lọc giờ" → ["start_hour","end_hour"]; "hãng nào cũng được" → ["preferred_airlines","excluded_airlines"];
  "một chiều thôi" → ["round_trip","return_date"]; "nối chuyến cũng được" → ["non_stop"];
  "bỏ hết bộ lọc" → ["preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference"]
  (không xoá chặng, ngày, số khách trừ khi khách nói rõ).
  Thay hãng đang chọn → ghi hãng mới VÀ thêm preferred_airlines/excluded_airlines vào reset_params.
  Trường khác (ngày, điểm đến, giá, giờ...) chỉ ghi giá trị mới, KHÔNG thêm vào reset_params.

# Sân bay (alias không dấu)
HAN Hà Nội (hn) | SGN TP.HCM, Sài Gòn (sg, hcm) | DAD Đà Nẵng (dn) | PQC Phú Quốc | CXR Nha Trang, Cam Ranh |
DLI Đà Lạt | HPH Hải Phòng (hp) | HUI Huế | UIH Quy Nhơn | VCA Cần Thơ | VII Vinh | THD Thanh Hóa |
BMV Buôn Ma Thuột (bmt) | VDH Đồng Hới | PXU Pleiku | TBB Tuy Hòa | VCL Chu Lai | VKG Rạch Giá | CAH Cà Mau |
VCS Côn Đảo | DIN Điện Biên | VDO Vân Đồn, Hạ Long, Quảng Ninh | BKK Bangkok, Thái Lan | SIN Singapore |
KUL Kuala Lumpur, Malaysia | PNH Phnom Penh, Campuchia | ICN Seoul, Hàn Quốc | PUS Busan | NRT Tokyo, Nhật Bản |
KIX Osaka | TPE Đài Bắc, Đài Loan | HKG Hồng Kông | PVG Thượng Hải | SYD Sydney, Úc | MEL Melbourne |
DEL New Delhi, Ấn Độ | CDG Paris, Pháp | LHR London, Anh | FRA Frankfurt, Đức | SFO San Francisco, Mỹ

# Ví dụ
1) current_filters {} | "tim ve di da nang ngay 20/12 cho 2 nguoi lon va 1 tre em"
{"tasks":[{"intent":"search_flight","query_context":"tìm vé đi đà nẵng ngày 20/12 cho 2 người lớn và 1 trẻ em","entities":{"destination":"DAD","departure_date":"20/12","adults":2,"need_age_confirmation":true}}]}
2) current_filters {} | "Tìm vé Sài Gòn đi Huế cuối tuần này, cho hỏi hành lý xách tay của Vietjet được mấy kg?"
{"tasks":[{"intent":"search_flight","query_context":"Tìm vé Sài Gòn đi Huế cuối tuần này","entities":{"origin":"SGN","destination":"HUI","reset_params":["departure_date"]}},{"intent":"policy_question","query_context":"cho hỏi hành lý xách tay của Vietjet được mấy kg","entities":{"topic_keyword":"hành lý xách tay","preferred_airlines":["VJ"]}}]}
3) current_filters {"origin":"HAN","destination":"SGN","departure_date":"2026-11-20","preferred_airlines":["VN"]} | "đổi sang ngày kia, chỉ xem vietjet thôi"
{"tasks":[{"intent":"search_flight","query_context":"đổi sang ngày kia","entities":{"departure_date":"+2"}},{"intent":"filter_sort_flights","query_context":"chỉ xem vietjet thôi","entities":{"preferred_airlines":["VJ"],"reset_params":["preferred_airlines"]}}]}
4) current_filters {"origin":"HAN","destination":"CXR","departure_date":"2026-11-21","start_hour":5,"end_hour":11} | "đổi sang chuyến buổi chiều, so sánh VN213 với VJ135 về giá"
{"tasks":[{"intent":"filter_sort_flights","query_context":"đổi sang chuyến buổi chiều","entities":{"start_hour":12,"end_hour":17}},{"intent":"analyze_flights","query_context":"so sánh VN213 với VJ135 về giá","entities":{"compare_flights":["VN213","VJ135"],"analysis_criteria":["PRICE"]}}]}
5) current_filters {} | "chào bạn, tìm vé cho tôi và con 6 tuổi đi Huế thứ 7 này"
{"tasks":[{"intent":"search_flight","query_context":"tìm vé cho tôi và con 6 tuổi đi Huế thứ 7 này","entities":{"destination":"HUI","adults":1,"children":1,"reset_params":["departure_date"]}}]}"""