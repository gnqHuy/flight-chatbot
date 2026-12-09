"""
Ngân hàng câu hỏi cho mô phỏng người dùng (simulate_user_sessions.py). Chỉ khai báo dữ liệu, không gọi gì.

Câu hỏi về hãng bám đúng các chủ đề CÓ trong kho tri thức v2 (đếm payload Qdrant 08/12/2026: baggage, change_refund,
special_service, children, payment, check_in, disruption, travel_documents, restricted_items, ancillary, loyalty, legal,
promotion) để bot trả lời được thật, không toàn "chưa có thông tin".
{hang} = tên 1 hãng, {hang2} = hãng còn lại (câu so sánh 2 hãng). Ngày bay luôn ghi cụ thể (dd/mm) và ở TƯƠNG LAI so với
lúc chạy thật — không dùng "ngày mai", "tuần sau": extract tính theo giờ chạy thật, còn hội thoại bị ghi lùi về 01–07/12.
"""
from dataclasses import dataclass

# ── Câu hỏi nghiệp vụ hãng ──────────────────────────────────────────────────────────────────────────────────────

POLICY = "policy_question"
PROMO = "promo_search"
SEARCH = "search_flight"
FILTER = "filter_sort_flights"
ANALYZE = "analyze_flights"
OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True)
class DomainQuestion:
    """Một câu hỏi nghiệp vụ: miền, chủ đề kho, câu mẫu, hãng phù hợp, câu hỏi tiếp theo."""
    domain: str                              # policy | ancillary | support | loyalty | promotion | legal
    topic: str                               # chủ đề kho (SECTION_TOPICS)
    text: str
    airlines: tuple[str, ...] = ("VN", "VJ")
    follow_ups: tuple[str, ...] = ()
    intent: str = POLICY


DOMAIN_QUESTIONS: list[DomainQuestion] = [
    # Chính sách — hành lý
    DomainQuestion("policy", "baggage", "hành lý xách tay của {hang} được mang bao nhiêu kg?",
                   follow_ups=("còn hành lý ký gửi thì sao?", "kích thước vali xách tay tối đa là bao nhiêu?")),
    DomainQuestion("policy", "baggage", "vé phổ thông {hang} có kèm hành lý ký gửi không?",
                   follow_ups=("mua thêm 20kg thì phí khoảng bao nhiêu?",)),
    DomainQuestion("policy", "baggage", "hành lý quá cước của {hang} tính phí thế nào?"),
    DomainQuestion("policy", "baggage", "so sánh hành lý ký gửi miễn cước của {hang} và {hang2}"),
    DomainQuestion("policy", "baggage", "mang xe đạp hoặc bộ gậy golf lên máy bay {hang} có được không?"),
    DomainQuestion("policy", "baggage", "hành lý bị thất lạc khi bay {hang} thì phải làm gì?"),
    # Chính sách — đổi / hoàn vé
    DomainQuestion("policy", "change_refund", "vé {hang} có được hoàn không, phí hoàn là bao nhiêu?",
                   follow_ups=("nếu đổi ngày bay thì mất phí không?", "hoàn tiền mất bao lâu?")),
    DomainQuestion("policy", "change_refund", "điều kiện đổi vé hạng phổ thông tiết kiệm của {hang} thế nào?",
                   airlines=("VN",)),
    DomainQuestion("policy", "change_refund", "đổi tên hành khách trên vé {hang} được không?"),
    DomainQuestion("policy", "change_refund", "so sánh phí đổi vé giữa {hang} và {hang2}"),
    DomainQuestion("policy", "change_refund", "lỡ chuyến bay của {hang} thì vé còn dùng được không?"),
    # Chính sách — chậm / huỷ chuyến
    DomainQuestion("policy", "disruption", "chuyến bay {hang} bị huỷ thì hành khách được hỗ trợ những gì?",
                   follow_ups=("chậm chuyến bao lâu thì được bồi thường?",)),
    DomainQuestion("policy", "disruption", "chuyến bay bị delay 3 tiếng có được hãng {hang} cho suất ăn không?"),
    # Chính sách — vật phẩm hạn chế
    DomainQuestion("policy", "restricted_items", "sạc dự phòng mang lên máy bay {hang} có giới hạn dung lượng không?",
                   follow_ups=("vậy có được để trong hành lý ký gửi không?",)),
    DomainQuestion("policy", "restricted_items", "mang chất lỏng như nước hoa, mỹ phẩm lên máy bay được bao nhiêu ml?"),
    DomainQuestion("policy", "restricted_items", "những món đồ nào bị cấm mang lên máy bay {hang}?"),
    # Chính sách — giấy tờ / nhập cảnh
    DomainQuestion("policy", "travel_documents", "bay nội địa {hang} cần mang giấy tờ gì?",
                   follow_ups=("trẻ em dưới 14 tuổi thì dùng giấy tờ gì?",)),
    DomainQuestion("policy", "travel_documents", "dùng căn cước điện tử trên VNeID để làm thủ tục bay {hang} được không?"),
    DomainQuestion("policy", "travel_documents", "đi Hàn Quốc du lịch thì cần chuẩn bị visa như thế nào?",
                   airlines=("VJ",)),
    # Dịch vụ bổ trợ
    DomainQuestion("ancillary", "ancillary", "mua trước hành lý ký gửi của {hang} ở đâu, có rẻ hơn mua tại sân bay không?"),
    DomainQuestion("ancillary", "ancillary", "chọn chỗ ngồi trước trên chuyến bay {hang} mất phí bao nhiêu?"),
    DomainQuestion("ancillary", "ancillary", "đặt trước suất ăn Vikkafe trên Vietjet như thế nào?", airlines=("VJ",)),
    DomainQuestion("ancillary", "ancillary", "bảo hiểm du lịch TripCARE của Vietnam Airlines bồi thường những gì?",
                   airlines=("VN",), follow_ups=("mua bảo hiểm này ở đâu?",)),
    DomainQuestion("ancillary", "ancillary", "bảo hiểm Sky Care của Vietjet có chi trả khi chuyến bay bị huỷ không?",
                   airlines=("VJ",)),
    DomainQuestion("ancillary", "ancillary", "nâng hạng lên thương gia trên chuyến bay {hang} có được không, phí thế nào?"),
    DomainQuestion("ancillary", "ancillary", "gói vé Sky Pass của Vietnam Airlines là gì?", airlines=("VN",)),
    DomainQuestion("ancillary", "special_service", "phòng chờ thương gia ở Tân Sơn Nhất của {hang} có những tiện ích gì?"),
    DomainQuestion("ancillary", "ancillary", "Vietjet có dịch vụ đổi ngoại tệ trên chuyến bay không?", airlines=("VJ",)),
    # Hỗ trợ
    DomainQuestion("support", "check_in", "làm thủ tục check-in online của {hang} thế nào?",
                   follow_ups=("quầy thủ tục đóng trước giờ bay bao lâu?",)),
    DomainQuestion("support", "check_in", "bay nội địa {hang} nên có mặt ở sân bay trước bao lâu?"),
    DomainQuestion("support", "payment", "đặt vé {hang} thanh toán bằng những cách nào?",
                   follow_ups=("có trả góp qua thẻ tín dụng được không?",)),
    DomainQuestion("support", "payment", "muốn xuất hoá đơn VAT cho vé {hang} thì làm sao?"),
    DomainQuestion("support", "payment", "đặt vé {hang} qua website và qua đại lý khác nhau gì?"),
    DomainQuestion("support", "special_service", "phụ nữ mang thai 32 tuần đi máy bay {hang} cần giấy tờ gì?"),
    DomainQuestion("support", "special_service", "người cao tuổi cần xe lăn ở sân bay thì đăng ký với {hang} thế nào?"),
    DomainQuestion("support", "special_service", "mang chó mèo lên máy bay {hang} được không?",
                   follow_ups=("phí vận chuyển thú cưng tính thế nào?",)),
    DomainQuestion("support", "children", "trẻ em 10 tuổi đi máy bay một mình với {hang} được không?",
                   follow_ups=("dịch vụ đó có mất phí không?",)),
    DomainQuestion("support", "children", "em bé dưới 2 tuổi đi máy bay {hang} có được mang nôi hay xe đẩy không?"),
    DomainQuestion("support", "other", "số tổng đài hỗ trợ của {hang} là bao nhiêu?"),
    # Hội viên
    DomainQuestion("loyalty", "loyalty", "tích dặm Bông Sen Vàng thế nào, bao nhiêu dặm thì được đổi vé?",
                   airlines=("VN",), follow_ups=("hạng thẻ Titan có quyền lợi gì?",)),
    DomainQuestion("loyalty", "loyalty", "điểm SkyJoy của Vietjet dùng để làm gì?", airlines=("VJ",)),
    DomainQuestion("loyalty", "loyalty", "dặm Lotusmiles có hết hạn không?", airlines=("VN",)),
    # Văn bản pháp luật
    DomainQuestion("legal", "legal", "theo nghị định 208 thì chuyến bay chậm bao lâu hãng phải bồi thường?",
                   airlines=()),
    DomainQuestion("legal", "legal", "quy định mới về quyền lợi hành khách khi bị từ chối vận chuyển là gì?",
                   airlines=()),
    # Khuyến mãi
    DomainQuestion("promotion", "promotion", "{hang} đang có chương trình khuyến mãi nào không?", intent=PROMO,
                   follow_ups=("mã giảm giá đó áp dụng đến ngày nào?", "có áp dụng cho chặng quốc tế không?")),
    DomainQuestion("promotion", "promotion", "có mã giảm giá vé máy bay nào đang dùng được không?", airlines=(),
                   intent=PROMO),
    DomainQuestion("promotion", "promotion", "khuyến mãi vé {hang} khi thanh toán qua ngân hàng có không?",
                   intent=PROMO),
    DomainQuestion("promotion", "promotion", "hội viên {hang} có ưu đãi gì khi mua vé không?", intent=PROMO),
    DomainQuestion("promotion", "promotion", "so sánh khuyến mãi đang chạy của {hang} và {hang2}", intent=PROMO),
]

AIRLINE_NAMES = {
    "VN": ("Vietnam Airlines", "VNA", "vietnam airline", "Vietnam Airlines"),
    "VJ": ("Vietjet", "Vietjet Air", "vietjet", "VJ"),
}

# ── Tìm vé / lọc / so sánh ──────────────────────────────────────────────────────────────────────────────────────

# (mã đi, mã đến) nội địa phổ biến — tên gọi khách hay dùng ở CITY_NAMES
ROUTES = [("HAN", "SGN"), ("SGN", "HAN"), ("HAN", "DAD"), ("SGN", "DAD"), ("SGN", "PQC"), ("HAN", "PQC"),
          ("HAN", "CXR"), ("SGN", "HPH"), ("DAD", "SGN"), ("HAN", "DLI"), ("SGN", "HUI"), ("HAN", "UIH")]
CITY_NAMES = {
    "HAN": ("Hà Nội", "HN", "hà nội", "Nội Bài"),
    "SGN": ("Sài Gòn", "TP.HCM", "HCM", "Hồ Chí Minh", "Tân Sơn Nhất"),
    "DAD": ("Đà Nẵng", "đà nẵng", "ĐN"),
    "PQC": ("Phú Quốc", "phú quốc"),
    "CXR": ("Nha Trang", "Cam Ranh"),
    "HPH": ("Hải Phòng",),
    "DLI": ("Đà Lạt",),
    "HUI": ("Huế",),
    "UIH": ("Quy Nhơn",),
}

SEARCH_TEMPLATES = [
    "tìm vé từ {from_city} đi {to_city} ngày {date}",
    "vé máy bay {from_city} - {to_city} ngày {date} cho {adults} người lớn",
    "mình cần bay {from_city} ra {to_city} ngày {date}, khứ hồi về ngày {return_date}",
    "có chuyến nào {from_city} đi {to_city} ngày {date} không",
    "đặt vé {from_city} {to_city} {date} giúp mình",
]
# thiếu thông tin → bot hiện form (chọn điểm đến / ngày / tuổi trẻ em)
SEARCH_INCOMPLETE = [
    "mình muốn đặt vé đi {to_city}",
    "tìm vé từ {from_city} đi {to_city} giúp mình",
    "cho mình vé khứ hồi {from_city} - {to_city} ngày {date}",
    "gia đình mình 2 người lớn và 2 bé muốn bay {from_city} đi {to_city} ngày {date}",
    "tìm chuyến bay đi {to_city} ngày {date}",
]
FILTER_MESSAGES = [
    ("chỉ lấy chuyến của Vietjet thôi", FILTER), ("lọc chuyến Vietnam Airlines", FILTER),
    ("chỉ bay thẳng thôi", FILTER), ("giá dưới 2 triệu một người", FILTER),
    ("sắp xếp giá từ thấp đến cao", FILTER), ("có chuyến nào cất cánh buổi sáng không", FILTER),
    ("lấy chuyến bay sau 18h", FILTER), ("chuyến nào bay nhanh nhất", ANALYZE),
    ("bỏ hết bộ lọc", FILTER), ("chuyến nào rẻ nhất", ANALYZE), ("đổi sang hạng thương gia", SEARCH),
]
COMPARE_MESSAGES = ["so sánh 2 chuyến rẻ nhất giúp mình", "so sánh giúp mình mấy chuyến này",
                    "chuyến nào cất cánh sớm nhất", "nên chọn chuyến nào"]
CHANGE_MIND = ["thôi đổi sang đi {to_city} nhé", "đổi ngày bay sang {date}", "thêm 1 người lớn nữa",
               "có thêm 1 bé 5 tuổi đi cùng"]

# ── Ngoài phạm vi / lỗi / biên ─────────────────────────────────────────────────────────────────────────────────

SMALL_TALK = ["chào bạn", "bạn là ai vậy", "cảm ơn bạn nhé", "bạn giúp được gì cho mình"]
OUT_OF_SCOPE_MESSAGES = ["thời tiết Đà Lạt cuối năm thế nào", "gợi ý quán ăn ngon ở Đà Nẵng",
                         "đặt phòng khách sạn ở Phú Quốc giúp mình", "tỷ giá đô hôm nay bao nhiêu"]
EDGE_MESSAGES = [
    ("tìm vé Hà Nội đi Sài Gòn ngày 01/11/2026", SEARCH),             # ngày đã qua
    ("vé Bamboo Airways đi Đà Nẵng ngày {date}", SEARCH),             # hãng không hỗ trợ
    ("đặt vé cho 12 người lớn đi Phú Quốc ngày {date}", SEARCH),       # quá số khách
    ("vé đi Hà Nội ngày 32/12", SEARCH),                               # ngày không tồn tại
]

CONNECTORS = [", cho hỏi luôn ", ". À mà ", ", tiện hỏi ", ". Thêm nữa, "]
POLITE_ENDINGS = ["", "", " ạ", " nhé", " với", " giúp mình"]

# bình luận khi đánh giá 👎 — theo kiểu lỗi thường gặp
NEGATIVE_COMMENTS = ["trả lời chưa đúng câu hỏi", "thiếu thông tin của Vietjet", "chờ lâu quá",
                     "không tìm được chuyến nào", "câu trả lời dài khó đọc", "chưa nói rõ phí bao nhiêu",
                     "link nguồn không mở đúng trang", ""]
