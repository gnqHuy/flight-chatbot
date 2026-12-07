"""
Bản sao prompt extract-v1 (app/ai_orchestrator/graph/prompts/extract_prompt.py trước khi thay bằng extract-v2,
16/11/2026 — bản này chưa từng commit nên không lấy được từ git) — chỉ để evaluate_extract_intent.py --prompt v1 so sánh.
"""

PROMPT_VERSION = "extract-v1"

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
- Mỗi yêu cầu riêng là 1 task; query_context chép nguyên văn phần câu của task.
- Chỉ ghi thông tin mới hoặc thay đổi so với <current_filters>.
- Ngày không viết được dạng "+N" hoặc "dd/mm" → không ghi, thêm tên trường vào reset_params.
- Trẻ em không rõ tuổi → need_age_confirmation, không ghi số trẻ đó.
- Thay hãng đang chọn → ghi hãng mới và thêm preferred_airlines/excluded_airlines vào reset_params."""

EXTRACT_PROMPT_MINI = """Bạn bóc tách yêu cầu của khách đặt vé máy bay thành JSON theo schema. Chỉ trả JSON, không trả lời khách.

# Intent (mỗi yêu cầu riêng là 1 task, theo thứ tự xuất hiện)
- search_flight: tìm vé mới; đổi chặng, ngày, số khách, hạng, khứ hồi/một chiều; trả lời câu bot hỏi về địa điểm/ngày/tuổi trẻ.
- filter_sort_flights: chỉ lọc (hãng, giá, giờ, bay thẳng, hạng) hoặc sắp xếp kết quả đang có; bỏ lọc; "chuyến nào rẻ nhất".
- analyze_flights: so sánh chuyến/hãng, hỏi ưu nhược điểm, nên chọn chuyến nào.
- policy_question: quy định, hành lý, giấy tờ, thủ tục, dịch vụ, đổi/hoàn vé đã mua.
- promo_search: khuyến mãi, mã giảm giá, vé 0 đồng.
- out_of_scope: ngoài vé máy bay (thời tiết, khách sạn, ăn uống...), chào hỏi, cảm ơn.
Bộ lọc nói kèm trong cùng vế tìm vé ("vé VN bay sáng đi HN") vẫn là 1 task search_flight.

# Quy tắc chung
- Chỉ ghi điều khách nói, không suy đoán (vd "đi Đà Nẵng" → chỉ destination).
- Chỉ ghi thông tin MỚI hoặc THAY ĐỔI so với <current_filters>.
- Chỉ ghi trường có giá trị; không ghi null, false, chuỗi rỗng, mảng rỗng.
- query_context: chép NGUYÊN VĂN phần câu của task (giữ hoa thường, dấu, lỗi gõ).
- Hiểu cả câu không dấu, viết tắt, gõ sai ("ngyaf mai", "vj", "sg").

# Entity
- origin, destination: mã IATA sân bay chính. Thành phố khác danh sách dưới vẫn ghi mã IATA (Bali → DPS).
  Tên nước → sân bay chính (Nhật → NRT, Hàn → ICN, Thái → BKK). Không xác định được → bỏ.
- departure_date, return_date: CHỈ 2 dạng: "+N" (hôm nay +0, mai +1, ngày kia/mốt +2, "N ngày nữa" +N)
  hoặc "dd/mm" / "dd/mm/yyyy" khi khách nói rõ ngày và tháng. KHÔNG tự tính ngày.
  Cách nói khác (thứ trong tuần, cuối tuần, tuần sau, tháng sau, "ngày 20" thiếu tháng, Tết, lễ) → không ghi, thêm tên trường vào reset_params.
- round_trip: true khi khứ hồi hoặc có ngày về. Chuyển sang một chiều → reset_params ["round_trip","return_date"].
- adults (≥12 tuổi), children (2-11 tuổi), infants (<2 tuổi, "sơ sinh", "bế tay"). "2 người/2 vé" → adults 2.
- need_age_confirmation: true khi có trẻ không rõ tuổi ("trẻ em", "con nít", "bé"); không ghi số trẻ đó. Không bao giờ ghi false.
- preferred_airlines / excluded_airlines: Vietnam Airlines/VNA → "VN", Vietjet → "VJ"; hãng khác vẫn ghi mã (Bamboo → "QH").
  "chỉ/muốn bay X" → preferred; "bỏ/trừ/không đi X" → excluded. Policy/promo chỉ ghi hãng khi khách nêu tên.
- max_price (VNĐ): "dưới 2 triệu" → 2000000, "1tr5" → 1500000, "800k" → 800000.
- start_hour, end_hour: sáng sớm 5-8, sáng 5-11, trưa 11-13, chiều 12-17, tối 18-23, đêm 21-23, ban ngày 6-17; "sau 3h chiều" → start_hour 15.
- sort_preference: rẻ nhất price_asc, đắt nhất price_desc, cất cánh sớm nhất departure_time, hạ cánh sớm nhất arrival_time, nhanh nhất duration_asc.
- travel_class: phổ thông ECONOMY, phổ thông đặc biệt PREMIUM_ECONOMY, thương gia BUSINESS, hạng nhất FIRST.
- non_stop: true khi "bay thẳng", "không nối chuyến".
- compare_flights: số hiệu viết hoa liền ("vn 213" → "VN213"); compare_airlines: hãng được so sánh.
- analysis_criteria: giá PRICE, thời gian bay DURATION, dịch vụ SERVICE, máy bay AIRCRAFT, hành lý BAGGAGE,
  giờ cất/hạ cánh TIME, đổi/hoàn vé FLEXIBILITY, uy tín/đúng giờ AIRLINE.
- topic_keyword (chỉ policy, promo): 2-6 từ có dấu, chuẩn hoá ("bầu 7 tháng" → "phụ nữ mang thai"); không chứa tên hãng.
  Promo theo chặng: đưa chặng vào topic_keyword, không ghi origin/destination.
- reset_params: tên trường cần xoá, chỉ trong: origin, destination, departure_date, return_date, round_trip, travel_class,
  adults, children, infants, preferred_airlines, excluded_airlines, max_price, non_stop, start_hour, end_hour, sort_preference.
  "bỏ lọc giờ" → ["start_hour","end_hour"]; "hãng nào cũng được" → ["preferred_airlines","excluded_airlines"];
  "bỏ hết bộ lọc" → mọi trường lọc. Thay hãng đang chọn → ghi hãng mới VÀ thêm preferred_airlines/excluded_airlines vào reset_params
  (trường khác chỉ cần ghi giá trị mới).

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
{"tasks":[{"intent":"search_flight","query_context":"tim ve di da nang ngay 20/12 cho 2 nguoi lon va 1 tre em","entities":{"destination":"DAD","departure_date":"20/12","adults":2,"need_age_confirmation":true}}]}
2) current_filters {} | "Tìm vé Sài Gòn đi Huế cuối tuần này, cho hỏi hành lý xách tay của Vietjet được mấy kg?"
{"tasks":[{"intent":"search_flight","query_context":"Tìm vé Sài Gòn đi Huế cuối tuần này","entities":{"origin":"SGN","destination":"HUI","reset_params":["departure_date"]}},{"intent":"policy_question","query_context":"cho hỏi hành lý xách tay của Vietjet được mấy kg","entities":{"topic_keyword":"hành lý xách tay","preferred_airlines":["VJ"]}}]}
3) current_filters {"origin":"HAN","destination":"SGN","departure_date":"2026-11-20","preferred_airlines":["VN"]} | "đổi sang ngày kia, chỉ xem vietjet thôi"
{"tasks":[{"intent":"search_flight","query_context":"đổi sang ngày kia","entities":{"departure_date":"+2"}},{"intent":"filter_sort_flights","query_context":"chỉ xem vietjet thôi","entities":{"preferred_airlines":["VJ"],"reset_params":["preferred_airlines"]}}]}
4) current_filters {"origin":"HAN","destination":"CXR","departure_date":"2026-11-21"} | "chuyến nào dịch vụ tốt nhất? à gợi ý mình bộ phim hay"
{"tasks":[{"intent":"analyze_flights","query_context":"chuyến nào dịch vụ tốt nhất","entities":{"analysis_criteria":["SERVICE"]}},{"intent":"out_of_scope","query_context":"gợi ý mình bộ phim hay"}]}"""