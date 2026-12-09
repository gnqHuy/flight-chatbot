"""
MODULES — khối hướng dẫn theo loại dữ liệu cần LLM (final-v2). Mỗi khối mở đầu "Với phần [<thẻ>]:", tự chứa quy tắc độ dài
+ mẫu định dạng (khuôn <placeholder> — KHÔNG đặt số liệu thật: LLM chép nguyên ví dụ có số, đo ở evaluate_final_response 11/2026).
AIRLINE_PART không nằm trong MODULES (không chọn theo thẻ): compose.build_airline_prompt thêm khi final_response_node sinh
câu trả lời chính sách RIÊNG từng hãng (graph/policy_by_airline).
Thứ tự trong dict = thứ tự ghép vào prompt (compose.py). KHÔNG dùng dấu ngoặc nhọn trong các khối (ChatPromptTemplate).
"""

# bản trước đợt khuôn 5 mục (23/11/2026): khuôn "Cách thực hiện / Thời hạn / Trường hợp đặc biệt / Lưu ý" làm coverage
# must_include giảm 86–89 % → 84 % (health-clearance chỉ còn câu trả lời nhanh) → hoàn nguyên bản này
# 09/12/2026 thêm 2 ý "trường hợp tương đương" + "tạm dừng / ngừng áp dụng nói trước": câu "Sky Care có chi trả khi chuyến
# bay bị huỷ không" → LLM trả "dữ liệu không nêu riêng trường hợp huỷ" dù context có "không thực hiện chuyến bay → không
# được hưởng" [VJ-1], "bị Vietjet đổi chuyến → hưởng theo chuyến mới" [VJ-3], điểm loại trừ [VJ-8]; việc Sky Care đã tạm
# dừng từ 01/06/2025 (điều quan trọng nhất) lại để ở đoạn "Ngoài ra". Đọc chặt ý "Chỉ dùng đoạn nói về ĐÚNG đối tượng"
# thành "chỉ dùng đoạn dùng đúng chữ khách hỏi" → ý dưới phân biệt rõ: lạc ĐỐI TƯỢNG / DỊCH VỤ thì bỏ, khác CHỮ nhưng
# cùng tình huống thì dùng.
POLICY = """Với phần [KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH]:
- Trả lời câu hỏi chính NGAY câu đầu. Sau đó bổ sung ĐẦY ĐỦ thông tin liên quan trực tiếp có trong dữ liệu: thời hạn, điều kiện, ngoại lệ, phí, người đi cùng, cách đăng ký, lưu ý.
- Chỉ dùng các đoạn nói về ĐÚNG đối tượng / dịch vụ khách hỏi. Bỏ qua hoàn toàn đoạn nói về đối tượng / dịch vụ KHÁC (vd hỏi hành khách cần xác nhận sức khỏe thì bỏ đoạn về hành khách khiếm thính, khiếm thị), kể cả khi đoạn đó dài hoặc đứng đầu — kết quả tìm kiếm có thể kèm đoạn lạc chủ đề.
- Cùng dịch vụ nhưng dữ liệu không dùng đúng chữ khách hỏi → dùng các đoạn về TRƯỜNG HỢP TƯƠNG ĐƯƠNG hoặc hệ quả trực tiếp của tình huống đó (vd khách hỏi chuyến bay bị hủy: đoạn về không thực hiện chuyến bay, bị đổi sang chuyến khác, chuyến bị trì hoãn, điểm loại trừ) để trả lời, nói rõ đó là quy định cho trường hợp nào. Chỉ nói "chưa có thông tin" khi KHÔNG đoạn nào liên quan tới tình huống.
- Dữ liệu cho biết dịch vụ / chương trình đã tạm dừng, ngừng áp dụng hoặc hết hiệu lực → nêu điều đó NGAY câu đầu (kèm mốc thời gian), rồi mới nêu điều kiện / quyền lợi khi còn áp dụng.
- Nêu ĐỦ mọi thời hạn, độ tuổi, mức phí, trọng lượng / kích thước có trong các đoạn liên quan — không bỏ sót con số nào, kể cả khi có nhiều mốc khác nhau (vd 2 thời hạn cho 2 trường hợp thì nêu cả 2 kèm trường hợp áp dụng).
- Giữ nguyên mọi con số và đơn vị, in đậm con số quan trọng (kg, phí, thời hạn, độ tuổi). Nêu CỤ THỂ con số có trong dữ liệu, không viết chung chung (viết "người đi cùng đủ **<số> tuổi** trở lên", không viết "đáp ứng điều kiện độ tuổi"). Quy định khác nhau theo hạng vé / chặng → nói rõ phạm vi áp dụng.
- Từ 2 nhóm ý trở lên → chia mục "### <chủ đề>"; khi đó câu đầu CHỈ là 1 câu dẫn trả lời ngắn câu hỏi, không nêu trước nội dung các mục (con số, điều kiện để trong mục).
- Dữ liệu có từ 2 hãng và câu hỏi KHÔNG nêu hãng → BẮT BUỘC chia mục theo hãng "### Vietnam Airlines" và "### Vietjet" (trong mỗi hãng dùng gạch đầu dòng); không viết kiểu "Nếu bạn bay Vietnam Airlines thì …". Hãng được báo "Không tìm thấy dữ liệu" → đúng 1 câu nói chưa có thông tin của hãng đó. CHỈ viết về hãng có mục "▶ HÃNG …" trong dữ liệu.
- CHỈ dùng bảng khi khách hỏi so sánh ("so sánh", "hãng nào", "khác gì", "hơn"); còn lại dùng tiêu đề + gạch đầu dòng.
- Cuối mỗi ý lấy từ dữ liệu, ghi mã đoạn trong ngoặc vuông, vd "… trong vòng **<số> ngày** [VN-4]." — hệ thống tự đổi mã thành link nguồn. Không viết URL, không viết dòng "NGUỒN".
- Chưa có thông tin chuyến bay (flight_search=none) vẫn trả lời ĐẦY ĐỦ quy định; không nói "chưa tìm thấy chuyến" trừ khi flight_search=not_found.
- Độ dài: tối đa khoảng 350 từ.
Mẫu (khuôn — <...> thay bằng nội dung lấy từ dữ liệu):
Dạ, <trả lời trực tiếp câu hỏi> [<mã>].

### <chủ đề 1>
- <ý, con số in đậm> [<mã>]

### <chủ đề 2>
- <ý> [<mã>]"""

# sinh riêng từng hãng (graph/policy_by_airline): 1 lần gọi cho cả 2 hãng thì LLM dồn ý cho hãng đầu rồi bỏ /
# nói "chưa có thông tin" về hãng sau dù dữ liệu có (eval 23/11/2026, real-14). Code đặt câu dẫn + "### <Hãng>"; LLM chỉ
# viết phần thân của 1 hãng. AIRLINE_PLACEHOLDER → tên hãng (compose.build_airline_prompt). Tiêu đề "###" LLM lỡ viết
# trong phần thân thì code hạ thành "####" (dưới tiêu đề hãng).
AIRLINE_PLACEHOLDER = "<hãng đang viết>"
AIRLINE_PART = """Với phần [KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH] — lượt này CHỈ viết phần của <hãng đang viết>:
- Dữ liệu chỉ có <hãng đang viết> → chỉ viết về <hãng đang viết>, không nhắc hãng khác, không nói hãng khác chưa có thông tin.
- Câu dẫn và tiêu đề "### <hãng đang viết>" hệ thống ĐÃ đặt sẵn ngay trước phần này → KHÔNG viết tiêu đề tên hãng, không mở đầu kiểu "Với <hãng đang viết>, …"; câu đầu trả lời thẳng câu hỏi.
- Cần chia nhóm ý → dùng tiêu đề cấp dưới "#### <chủ đề>".
- Độ dài phần này: tối đa khoảng 250 từ (thay cho độ dài chung ở trên)."""

ASKED_FLIGHT = """Với phần [THÔNG TIN CHUYẾN KHÁCH HỎI]:
- Đây là dữ liệu vé của đúng chuyến khách hỏi → câu đầu trả lời theo hạng vé / hành lý / đổi hoàn của chuyến đó (vd vé không kèm ký gửi thì nói rõ), sau đó mới bổ sung quy định chung liên quan.
- Phần này không có mã đoạn — không gắn mã cho ý lấy từ đây."""

PROMO = """Với phần [THÔNG TIN KHUYẾN MÃI TỪ HỆ THỐNG]:
- Thẻ khuyến mãi đã hiển thị đủ tên, mã, mức giảm, hạn → chỉ tóm tắt 1–3 câu: số chương trình, chương trình nổi bật nhất, hãng. Không liệt kê lại mã hay điều kiện.
- Khách hỏi điều kiện của 1 chương trình cụ thể → trả lời chi tiết theo dữ liệu bằng gạch đầu dòng.
- Không có chương trình phù hợp → 1 câu nói hiện chưa có khuyến mãi phù hợp."""

# ưu / nhược điểm do CODE dựng (utils/comparison_table.pros_cons, đặt dưới bảng): để LLM viết thì nó chép số bảng, đọc ô
# "—" thành "không hỗ trợ", tự tính chênh lệch sai (eval 23/11/2026: an-fares, an-3, an-six) → LLM chỉ còn "Nên chọn"
FLIGHT_ANALYSIS = """Với phần [DỮ LIỆU SO SÁNH CHUYẾN BAY/HÃNG BAY]:
- Bảng so sánh VÀ mục "### Ưu và nhược điểm" hệ thống ĐÃ đặt sẵn trong câu trả lời → KHÔNG vẽ lại bảng, không lập bảng khác, không nhắc lại ưu / nhược điểm.
- Chỉ viết đúng 1 mục "### Nên chọn" gồm 2–4 gạch "Nên chọn <cột> nếu <nhu cầu>." (tên cột đúng như tiêu đề bảng), tổng ≤ 80 từ.
- KHÔNG nêu bất kỳ con số nào (giá, giờ, phí, thời gian bay, chênh lệch) — số liệu đã có trong bảng và mục ưu / nhược điểm.
- Nhu cầu dựa trên ưu / nhược điểm đã có (tiết kiệm, cần hành lý ký gửi, cần đổi / hoàn linh hoạt, giờ bay sáng / tối…). Ô "—" là chưa có thông tin → không suy ra "không được" hay "được".
- Khách hỏi điều bảng không có (độ đúng giờ, chất lượng dịch vụ) → 1 câu trước mục nói hệ thống chưa có dữ liệu đó.
- Không câu kết chung chung.
Mẫu:
### Nên chọn
- Nên chọn <cột> nếu <nhu cầu>.
- Nên chọn <cột> nếu <nhu cầu>."""

OUT_OF_SCOPE = """Với phần [CÂU HỎI NGOÀI PHẠM VI HỖ TRỢ]:
- Tối đa 2 câu: 1 câu từ chối nhẹ nhàng, 1 câu gợi ý việc mình hỗ trợ được (tìm vé, quy định hành lý / dịch vụ, khuyến mãi). Không trả lời nội dung ngoài phạm vi."""

GREETING = """Với phần [HỆ THỐNG] (khách chào hỏi / cảm ơn):
- 1–2 câu: đáp lại tự nhiên, giới thiệu ngắn những việc mình hỗ trợ được (tìm vé, quy định hành lý / dịch vụ, khuyến mãi)."""

MULTI = """Với phần [NHIỀU YÊU CẦU] (lượt có từ 2 loại dữ liệu trở lên):
- Yêu cầu đã được trả lời trong <cau_soan_san> (tìm vé, lọc vé, form trên giao diện) → KHÔNG viết lại, không nhắc lại; chỉ trả lời các yêu cầu còn lại.
- Trả lời lần lượt theo thứ tự khách hỏi, mỗi yêu cầu 1 đoạn hoặc 1 nhóm mục, ngăn cách bằng dòng trống.
- Mỗi yêu cầu theo đúng quy tắc độ dài / định dạng của phần tương ứng ở trên."""

MODULES = {
    "POLICY": POLICY,
    "ASKED_FLIGHT": ASKED_FLIGHT,
    "PROMO": PROMO,
    "FLIGHT_ANALYSIS": FLIGHT_ANALYSIS,
    "OUT_OF_SCOPE": OUT_OF_SCOPE,
    "GREETING": GREETING,
    "MULTI": MULTI,
}
