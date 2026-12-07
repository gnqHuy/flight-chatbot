"""
scripts/extract_model/01_generate_scenarios.py — bước 1: sinh kịch bản + NHÃN ĐÚNG cho dữ liệu finetune extract_intent (extract-v2).

Code chọn mọi giá trị (intent, chặng, ngày, khách, bộ lọc, state trước đó) và sinh nhãn theo "Hướng dẫn gán nhãn".
Teacher (realize.py) chỉ viết câu nói tự nhiên chứa đúng các "gợi ý bề mặt" (hint) — không quyết định nhãn.

  python -m scripts.extract_model.01_generate_scenarios --n 2300 --seed 1     # → data/finetune/1_scenarios/scenarios.jsonl (paths.py)
  (file đã có → dừng, thêm --force để sinh lại)
Mỗi dòng: {id, template_id, group, style, current_time, chat_history, current_filters, parts, expected_output}
  parts: danh sách vế câu theo thứ tự (mỗi vế ứng 1 task, hoặc lời chào không có task) — {brief, hints, task_index|null}
"""
import argparse
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.extract_model import paths

# ── từ điển ───────────────────────────────────────────────────────────────────────────────────────────────────────
DOMESTIC = {  # IATA: các cách gọi (có dấu, không dấu, viết tắt)
    "HAN": ["Hà Nội", "HN", "ha noi", "hn"], "SGN": ["Sài Gòn", "TP.HCM", "HCM", "sg", "sài gòn", "tphcm"],
    "DAD": ["Đà Nẵng", "đà nẵng", "dn", "da nang"], "PQC": ["Phú Quốc", "phu quoc", "pq"],
    "CXR": ["Nha Trang", "nha trang", "Cam Ranh"], "DLI": ["Đà Lạt", "da lat", "đà lạt"],
    "HPH": ["Hải Phòng", "hai phong", "hp"], "HUI": ["Huế", "hue"], "UIH": ["Quy Nhơn", "quy nhon"],
    "VCA": ["Cần Thơ", "can tho"], "VII": ["Vinh", "vinh"], "THD": ["Thanh Hóa", "thanh hoa"],
    "BMV": ["Buôn Ma Thuột", "bmt", "ban me"], "VDH": ["Đồng Hới", "dong hoi"], "PXU": ["Pleiku", "pleiku"],
    "TBB": ["Tuy Hòa", "tuy hoa"], "VCL": ["Chu Lai", "chu lai"], "VCS": ["Côn Đảo", "con dao"],
    "VDO": ["Vân Đồn", "Hạ Long", "ha long"], "DIN": ["Điện Biên", "dien bien"], "CAH": ["Cà Mau"], "VKG": ["Rạch Giá"],
}
INTL = {   # chỉ tên thành phố; tên nước (Anh, Mỹ, Nhật...) có nhiều sân bay → không gán cứng
    "BKK": ["Bangkok", "băng cốc"], "SIN": ["Singapore", "sing"], "KUL": ["Kuala Lumpur", "KL"],
    "ICN": ["Seoul", "Incheon"], "NRT": ["Tokyo", "Narita"], "KIX": ["Osaka"],
    "TPE": ["Đài Bắc", "Taipei"], "HKG": ["Hồng Kông", "hong kong"], "PVG": ["Thượng Hải"], "SYD": ["Sydney"],
    "CDG": ["Paris"], "LHR": ["London", "Luân Đôn"], "DPS": ["Bali"], "MNL": ["Manila"], "HKT": ["Phuket"],
    "CGK": ["Jakarta"], "DXB": ["Dubai"], "PEK": ["Bắc Kinh"], "SFO": ["San Francisco"], "PNH": ["Phnom Penh"],
}
POPULAR = ["HAN", "SGN", "DAD", "PQC", "CXR", "DLI", "HPH", "HUI", "VCA", "VII", "UIH", "BKK", "ICN", "SIN", "NRT"]
AIRLINE_NAMES = {"VN": ["Vietnam Airlines", "VNA", "vietnam airlines", "VN", "hãng quốc gia"],
                 "VJ": ["Vietjet", "vietjet", "VJ", "vj", "Vietjet Air"]}
OTHER_AIRLINES = {"QH": "Bamboo", "VU": "Vietravel"}
WEEKDAYS = ["thứ 2", "thứ 3", "thứ 4", "thứ 5", "thứ 6", "thứ 7", "chủ nhật"]
HOURS = {"sáng sớm": (5, 8), "buổi sáng": (5, 11), "buổi trưa": (11, 13), "buổi chiều": (12, 17),
         "buổi tối": (18, 23), "đêm khuya": (21, 23), "ban ngày": (6, 17)}
SORTS = {"rẻ nhất": "price_asc", "đắt nhất": "price_desc", "cất cánh sớm nhất": "departure_time",
         "hạ cánh sớm nhất": "arrival_time", "bay nhanh nhất": "duration_asc"}
CLASSES = {"phổ thông": "ECONOMY", "phổ thông đặc biệt": "PREMIUM_ECONOMY", "thương gia": "BUSINESS",
           "hạng nhất": "FIRST"}
CRITERIA = {"giá": "PRICE", "thời gian bay": "DURATION", "dịch vụ": "SERVICE", "máy bay": "AIRCRAFT",
            "hành lý": "BAGGAGE", "giờ cất cánh": "TIME", "đổi hoàn vé": "FLEXIBILITY", "độ đúng giờ": "AIRLINE"}
# chủ đề → (hãng gắn liền | None, các ý hỏi cụ thể). Tham khảo FAQ VN/VJ. topic_keyword = khóa; ý hỏi chỉ để Gemini đa dạng câu.
POLICY = {
    "hành lý xách tay": (None, ["được mang mấy kg", "kích thước tối đa", "được mang mấy kiện", "quá cân thì xử lý sao"]),
    "hành lý ký gửi": (None, ["tiêu chuẩn miễn cước bao nhiêu kg", "chia 23kg thành 2 kiện được không", "kích thước một kiện tối đa"]),
    "mua thêm hành lý": (None, ["mua thêm sau khi đặt vé thế nào", "mua tại sân bay được không", "hủy/hoàn hành lý đã mua", "đã check-in online còn mua thêm được không", "đổi chuyến thì hành lý mua thêm có chuyển theo không"]),
    "hành lý quá khổ": (None, ["ký gửi đồ cồng kềnh", "phí hành lý quá kích thước"]),
    "hành lý thất lạc": (None, ["hành lý bị mất/trễ/hư hỏng phải làm gì", "khiếu nại thế nào", "thất lạc khi nối chuyến liên hệ ai"]),
    "bồi thường hành lý": (None, ["hành lý bị móc trộm cần giấy tờ gì", "có bảo hiểm hành lý ký gửi không"]),
    "để quên đồ trên máy bay": (None, ["quên hành lý xách tay trên tàu bay tìm lại sao"]),
    "đồ có giá trị": (None, ["có nên để tiền, trang sức trong hành lý ký gửi", "mua thêm ghế để chở đồ cổ"]),
    "chất lỏng": (None, ["được mang bao nhiêu ml", "mang sữa mẹ lên máy bay được không", "nước hoa có được mang không"]),
    "sạc dự phòng": (None, ["được mang lên máy bay không", "giới hạn dung lượng", "có được ký gửi không"]),
    "thiết bị điện tử": (None, ["laptop để xách tay hay ký gửi", "tại sao phải tắt điện thoại"]),
    "vật phẩm cấm": (None, ["những đồ nào không được mang", "đồ nào cấm xách tay nhưng được ký gửi", "mang dao cạo được không"]),
    "đồ có mùi": (None, ["mang sầu riêng được không", "mang nước mắm được không"]),
    "rượu bia": (None, ["được mang bao nhiêu rượu", "mang rượu ký gửi được không"]),
    "mang đồ ăn lên máy bay": (None, ["tự mang đồ ăn uống được không", "có được ăn đồ mang theo trên máy bay không"]),
    "kim tiêm y tế": (None, ["mang kim tiêm insulin lên máy bay", "mang thuốc men lên máy bay"]),
    "nhạc cụ": (None, ["mang đàn guitar lên cabin", "ký gửi nhạc cụ thế nào"]),
    "dụng cụ thể thao": (None, ["mang bộ golf", "mang xe đạp", "mang ván lướt sóng", "mang cần câu", "đăng ký vận chuyển dụng cụ thể thao"]),
    "hoa và cây": (None, ["mang hoa tươi lên máy bay", "mang cây cảnh, hạt giống được không"]),
    "xe đẩy em bé": (None, ["xe đẩy gấp gọn ký gửi hay xách tay", "có tính vào cân hành lý không"]),
    "vận chuyển thú cưng": (None, ["mang chó mèo lên khoang khách được không", "kích thước lồng", "giấy tờ cho thú cưng", "đăng ký dịch vụ thú cưng", "trường hợp nào bị từ chối"]),
    "chó dẫn đường": (None, ["mang chó dẫn đường cần lưu ý gì"]),
    "giấy tờ tùy thân": (None, ["bay nội địa cần giấy tờ gì", "dùng ảnh chụp CCCD được không", "quên CCCD có bay được không", "người nước ngoài bay nội địa cần gì", "thông tin trên giấy tờ không khớp vé"]),
    "giấy tờ cho trẻ em": (None, ["trẻ dưới 14 tuổi cần giấy tờ gì", "cần giấy khai sinh không", "đi cùng cháu cần giấy ủy quyền không", "trẻ dưới 2 tuổi chưa có hộ chiếu"]),
    "visa": (None, ["kiểm tra có cần visa không", "quá cảnh có cần visa không", "bị từ chối visa có hoàn vé không", "hãng có hỗ trợ xin visa không"]),
    "hộ chiếu": (None, ["hộ chiếu còn hạn bao lâu mới được bay", "bay quốc tế không có hộ chiếu dùng giấy gì"]),
    "trẻ em đi một mình": (None, ["mấy tuổi được bay một mình", "đặt dịch vụ trẻ đi một mình thế nào", "giá vé trẻ đi một mình"]),
    "em bé sơ sinh": (None, ["bé mấy tháng tuổi được bay", "có nôi em bé không", "hành lý miễn cước cho em bé", "check-in online với em bé được không"]),
    "giá vé trẻ em": (None, ["vé trẻ em tính bao nhiêu phần trăm", "tuổi trẻ em tính thế nào"]),
    "phụ nữ mang thai": (None, ["bầu mấy tháng được bay", "cần giấy tờ gì", "đặt dịch vụ cho bà bầu"]),
    "xác nhận sức khỏe": (None, ["trường hợp nào cần giấy xác nhận sức khỏe", "nộp trước bao lâu"]),
    "bay khi đang ốm": (None, ["đang sốt có được bay không", "mới mổ có bay được không"]),
    "xe lăn": (None, ["yêu cầu dịch vụ xe lăn", "mang xe lăn điện riêng", "đặt xe lăn có check-in online được không"]),
    "hành khách khuyết tật": (None, ["người khiếm thị đi một mình được không", "có người hỗ trợ suốt chuyến không", "người đi cùng cần điều kiện gì"]),
    "người cao tuổi": (None, ["người già có được hỗ trợ tại sân bay không", "có giảm giá cho người cao tuổi không"]),
    "ưu đãi sinh viên": (None, ["sinh viên có được giảm giá không"]),
    "đổi ngày bay": (None, ["đổi ngày giờ bay thế nào", "phí đổi vé", "đổi chuyến sau khi check-in", "điều kiện đổi vé xem ở đâu"]),
    "hoàn vé": (None, ["không bay nữa có hoàn tiền không", "trường hợp nào được hoàn", "hoàn cho 1 người trong mã đặt chỗ", "đã hoàn mà chưa nhận tiền", "hủy yêu cầu hoàn vé"]),
    "vé khứ hồi bỏ chặng": (None, ["không bay chiều đi thì chiều về còn dùng được không"]),
    "đổi tên hành khách": (None, ["sửa tên sai trên vé", "đổi tên người bay", "không có tên đệm thì nhập sao"]),
    "đặt trùng vé": (None, ["lỡ đặt trùng vé thì sao", "bị trừ tiền 2 lần"]),
    "chậm chuyến": (None, ["chuyến bị delay được bồi thường gì", "chậm chuyến lâu có được hoàn vé không"]),
    "hủy chuyến": (None, ["hãng hủy chuyến thì được hỗ trợ gì", "lỡ nối chuyến do hủy chuyến"]),
    "đổi lịch bay từ hãng": (None, ["hãng đổi giờ bay không phù hợp thì làm sao", "nhận thông báo đổi lịch qua đâu", "đổi chuyến không tự nguyện là gì"]),
    "nối chuyến": (None, ["nối chuyến có phải check-in lại không", "hành lý nối chuyến có chuyển thẳng không", "lỡ chuyến nối thì sao"]),
    "check-in online": (None, ["check-in online khi nào", "check-in online rồi có cần ra quầy không", "check-in online lỗi", "gỡ check-in thế nào", "quên check-in online"]),
    "giờ đóng quầy": (None, ["đến sân bay trước mấy tiếng", "quầy đóng trước bao lâu", "mấy giờ phải có mặt ở cửa ra máy bay", "đến muộn thì sao"]),
    "thẻ lên tàu bay": (None, ["mất boarding pass in lại được không", "có boarding pass điện tử không", "chuyến hoãn có phải làm lại thẻ không"]),
    "vé điện tử": (None, ["vé điện tử là gì", "mã đặt chỗ là gì", "thanh toán rồi không nhận được vé"]),
    "đặt chỗ ngồi": (None, ["chọn chỗ ngồi trước có mất phí không", "đổi chuyến thì ghế đã chọn còn không", "ai được ngồi ghế thoát hiểm", "chọn ghế cạnh con nhỏ"]),
    "suất ăn": (None, ["có được ăn miễn phí không", "đặt trước suất ăn", "hủy hoặc đổi suất ăn đã đặt", "xem thực đơn trước"]),
    "suất ăn đặc biệt": (None, ["đặt suất ăn chay", "suất ăn đặc biệt có tính phí không"]),
    "nâng hạng": (None, ["nâng lên hạng thương gia thế nào", "nâng hạng giờ chót", "nâng hạng có hoàn được không", "vé giảm giá có nâng hạng được không"]),
    "hạng ghế": (None, ["hạng phổ thông đặc biệt khác gì phổ thông", "tiện nghi các khoang khác nhau ra sao"]),
    "thanh toán": (None, ["thanh toán bằng những cách nào", "trả sau được không", "lỗi thanh toán", "thanh toán bằng ngoại tệ"]),
    "hóa đơn VAT": (None, ["xuất hóa đơn cho công ty", "sửa thông tin hóa đơn", "chưa nhận được hóa đơn", "mua qua đại lý có xuất hóa đơn không"]),
    "đặt vé gấp": (None, ["đặt vé trước giờ bay bao lâu", "nên đặt trước bao lâu"]),
    "liên hệ tổng đài": (None, ["số tổng đài là gì", "cần tư vấn liên hệ ai"]),
    "bảo hiểm du lịch": (None, ["mua bảo hiểm thế nào", "quyền lợi bảo hiểm", "đổi chuyến có phải sửa hợp đồng bảo hiểm không", "bị trừ tiền bảo hiểm mà không nhớ đã mua"]),
    "phòng chờ": (None, ["ai được vào phòng chờ", "mua voucher phòng chờ", "phòng chờ ở nhà ga nào"]),
    "di chuyển giữa nhà ga": (None, ["đi từ ga quốc nội sang quốc tế thế nào"]),
    "đội máy bay": (None, ["hãng có bao nhiêu máy bay", "bay loại máy bay gì"]),
    "wifi và giải trí": (None, ["trên máy bay có wifi không", "có xem phim được không"]),
    "hàng miễn thuế": (None, ["mua hàng miễn thuế trên máy bay", "thanh toán hàng miễn thuế bằng gì"]),
    "tích dặm": (None, ["tích dặm thế nào", "bay rồi chưa được cộng dặm", "chuyển dặm cho người thân"]),
    "Bông Sen Vàng": ("VN", ["đăng ký hội viên", "nâng hạng thẻ", "quên số thẻ", "đổi vé thưởng", "dùng Tiền & Dặm mua vé"]),
    "Lotusmiles": ("VN", ["cộng dặm bị thiếu", "vé thưởng có phải trả thuế phí không"]),
    "TripCARE": ("VN", ["TripCARE bảo hiểm những gì", "hoàn phí TripCARE khi đổi kế hoạch"]),
    "SkyBOSS": ("VJ", ["hạng SkyBOSS có gì", "SkyBOSS có phòng chờ không"]),
    "Deluxe": ("VJ", ["hạng Deluxe gồm dịch vụ gì"]),
    "hội viên FUN": ("VJ", ["hội viên FUN là gì", "tích FUN coin thế nào", "dùng FUN coin làm gì"]),
    "credit shell": ("VJ", ["credit shell giữ được bao lâu", "đổi credit shell ra tiền mặt", "chuyển credit shell cho người khác"]),
    "xe bus sân bay": ("VJ", ["đi xe bus của hãng thế nào"]),
}
POLICY_TOPICS = list(POLICY)
PROMO_TOPICS = ["mã giảm giá", "khuyến mãi", "vé 0 đồng", "khuyến mãi tháng này", "ưu đãi cuối tuần",
                "khuyến mãi Tết", "ưu đãi đặt sớm", "săn vé rẻ"]
OOS = ["thời tiết ở Đà Nẵng", "khách sạn gần sân bay", "quán ăn ngon ở Huế", "giá vàng hôm nay", "đặt taxi ra sân bay",
       "kết quả bóng đá", "dịch tiếng Anh giúp", "viết bài thơ", "bạn là ai", "thuê xe máy ở Phú Quốc",
       "tỷ giá đô la", "lịch thi đại học", "công thức nấu phở", "gợi ý phim hay"]
GREETINGS = ["chào bạn", "hello", "alo", "chào shop"]
THANKS = ["cảm ơn bạn", "ok cảm ơn", "thanks nhé"]
STYLES = ["chuẩn", "chuẩn", "văn nói thân mật", "ngắn gọn kiểu chat", "không dấu", "viết tắt + không dấu",
          "có lỗi gõ nhẹ", "lịch sự trang trọng"]
FILTER_KEYS = ["preferred_airlines", "excluded_airlines", "max_price", "non_stop", "start_hour", "end_hour",
               "sort_preference"]

R = random.Random()


def pick(xs):
    return R.choice(xs)


def name_of(code):
    return pick((DOMESTIC | INTL)[code])


def route(intl_rate=0.15):
    pool_o = list(DOMESTIC)
    dest_pool = list(INTL) if R.random() < intl_rate else list(DOMESTIC)
    o = pick(POPULAR[:11]) if R.random() < 0.7 else pick(pool_o)
    d = pick([c for c in dest_pool if c != o])
    return o, d


# ── ngày: (hint cho teacher, giá trị nhãn | None=mơ hồ) ───────────────────────────────────────────────────────────
def date_spec(today: date, allow_vague=True, vague_rate=0.25):
    """→ (hint, nhãn | None nếu mơ hồ, ngày thực | None)."""
    if allow_vague and R.random() < vague_rate:
        return pick(vague_dates()), None, None
    if R.random() < 0.4:
        n = R.choice([0, 1, 1, 1, 2, 2, 3, 4, 5])
        return offset_word(n), f"+{n}", today + timedelta(days=n)
    return dm_spec(today + timedelta(days=R.randint(3, 200)))


def offset_word(n):
    return pick({0: ["hôm nay"], 1: ["mai", "ngày mai"], 2: ["ngày kia", "mốt"]}.get(n, [f"{n} ngày nữa"]))


def dm_spec(d: date):
    if R.random() < 0.1:
        return f"{d.day}/{d.month}/{d.year}", f"{d.day:02d}/{d.month:02d}/{d.year}", d
    fmt = pick(["{d}/{m}", "{d:02d}/{m:02d}", "ngày {d} tháng {m}", "mùng {d} tháng {m}" if d.day <= 10 else "{d}/{m}"])
    return fmt.format(d=d.day, m=d.month), f"{d.day:02d}/{d.month:02d}", d


def return_spec(today: date, dep: date | None):
    """Ngày về luôn sau ngày đi (nếu biết ngày đi); 15% mơ hồ."""
    r = R.random()
    if dep is None:
        return pick(vague_dates() + [f"về sau đó {R.randint(2, 7)} ngày"]), None
    if r < 0.15:   # đã biết ngày đi → không dùng cụm tính từ hôm nay (tránh ngày về trước ngày đi)
        return pick(["dịp lễ", "chưa chốt ngày về", "khoảng 1 tuần sau", "tầm vài hôm sau", "sớm nhất có thể"]), None
    back = dep + timedelta(days=R.randint(2, 10))
    if r < 0.3 and (back - today).days <= 9:
        n = (back - today).days
        return f"{n} ngày nữa", f"+{n}"
    h, v, _ = dm_spec(back)
    return h, v


def vague_dates():
    wd = pick(WEEKDAYS)
    return [f"{wd}", f"{wd} tuần này", f"{wd} tuần sau", f"{wd} tuần tới", "cuối tuần này", "cuối tuần sau",
            "tuần sau", "đầu tháng sau", "giữa tháng sau", "cuối tháng này", "tháng sau", "dịp Tết", "dịp Giáng sinh",
            "dịp lễ", f"ngày {R.randint(1, 28)}", "cuối năm", "sớm nhất có thể"]


# ── hành khách: (hint, entities) ──────────────────────────────────────────────────────────────────────────────────
def passengers():
    a = R.choice([1, 1, 2, 2, 2, 3, 4])
    kind = R.random()
    if kind < 0.25:
        return pick([f"{a} người", f"{a} vé", f"{a} người lớn", f"{a} khách"]) if a > 1 else pick(["1 người", "1 vé", "mình tôi"]), {"adults": a}
    if kind < 0.45:   # trẻ rõ tuổi
        ages = [R.randint(2, 11) for _ in range(R.choice([1, 1, 2]))]
        kid = " và ".join(f"bé {x} tuổi" for x in ages)
        return f"{a} người lớn, {kid}", {"adults": a, "children": len(ages)}
    if kind < 0.58:   # em bé rõ tuổi
        inf = pick(["em bé 10 tháng", "bé sơ sinh", "cháu 8 tháng tuổi", "bé 1 tuổi", "bế theo con nhỏ 6 tháng"])
        return f"{a} người lớn và {inf}", {"adults": a, "infants": 1}
    if kind < 0.66:   # trẻ + em bé rõ tuổi
        return f"{a} người lớn, 1 bé {R.randint(3, 10)} tuổi và 1 bé {R.randint(3, 11)} tháng", {"adults": a, "children": 1, "infants": 1}
    if kind < 0.85:   # không rõ tuổi (một phần hoặc toàn bộ)
        if R.random() < 0.3:
            x = R.randint(2, 11)
            return f"{a} người lớn, 1 bé {x} tuổi và 1 đứa nhỏ nữa", {"adults": a, "children": 1, "need_age_confirmation": True}
        kid = pick(["1 trẻ em", "2 đứa nhỏ", "con nít", "1 bé", "các cháu", "2 con"])
        return f"{a} người lớn với {kid}", {"adults": a, "need_age_confirmation": True}
    return f"tôi và con {R.randint(3, 11)} tuổi", {"adults": 1, "children": 1}


def task(intent, **ent):
    t = {"intent": intent}
    if ent:
        t["entities"] = ent
    return t


def part(brief, hints, t):
    return {"brief": brief, "hints": hints, "task": t}


# ── nhóm ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def g_search(today, *, with_pax=None, vague_rate=0.2, filters_rate=0.3):
    o, d = route()
    ent, hints = {}, []
    if R.random() < 0.85:
        ent["origin"] = o; hints.append(f"điểm đi: {name_of(o)}")
    ent["destination"] = d; hints.append(f"điểm đến: {name_of(d)}")
    dhint, dval, dday = date_spec(today, vague_rate=vague_rate)
    hints.append(f"ngày đi: \"{dhint}\"")
    if dval:
        ent["departure_date"] = dval
    else:
        ent["reset_params"] = ["departure_date"]
    if R.random() < 0.2:   # khứ hồi
        ent["round_trip"] = True
        rhint, rval = return_spec(today, dday)
        hints.append(f"khứ hồi, ngày về: \"{rhint}\"")
        if rval:
            ent["return_date"] = rval
        else:
            ent["reset_params"] = ent.get("reset_params", []) + ["return_date"]
    if with_pax or (with_pax is None and R.random() < 0.5):
        ph, pe = passengers(); ent.update(pe); hints.append(f"hành khách: \"{ph}\"")
    if R.random() < filters_rate:
        k = R.random()
        if k < 0.3:
            a = pick(["VN", "VJ"]); ent["preferred_airlines"] = [a]; hints.append(f"chỉ muốn bay {pick(AIRLINE_NAMES[a])}")
        elif k < 0.5:
            h = pick(list(HOURS)); ent["start_hour"], ent["end_hour"] = HOURS[h]; hints.append(f"bay {h}")
        elif k < 0.65:
            ent["non_stop"] = True; hints.append("bay thẳng")
        elif k < 0.8:
            m = R.choice([1, 1.5, 2, 3, 5]); ent["max_price"] = int(m * 1_000_000)
            hints.append(f"giá dưới {str(m).replace('.5', 'tr5') if m != int(m) else f'{int(m)} triệu'}")
        elif k < 0.9:
            c = pick(list(CLASSES)); ent["travel_class"] = CLASSES[c]; hints.append(f"hạng {c}")
        else:
            ent["sort_preference"] = "price_asc"; hints.append("muốn vé rẻ nhất")
    if R.random() < 0.05:
        q = pick(list(OTHER_AIRLINES)); ent["preferred_airlines"] = [q]; hints.append(f"muốn bay {OTHER_AIRLINES[q]}")
    return part("tìm vé máy bay", hints, task("search_flight", **ent))


def g_policy(_today):
    topic = pick(POLICY_TOPICS); lock, angles = POLICY[topic]
    ent = {"topic_keyword": topic}; hints = [f"hỏi về: {topic}", f"ý cụ thể: {pick(angles)}"]
    if R.random() < (0.6 if lock else 0.4):
        a = lock or pick(["VN", "VJ"]); ent["preferred_airlines"] = [a]; hints.append(f"hãng: {pick(AIRLINE_NAMES[a])}")
    return part("hỏi quy định / chính sách", hints, task("policy_question", **ent))


def g_promo(_today):
    topic = pick(PROMO_TOPICS); hints = [f"hỏi về: {topic}"]
    if R.random() < 0.3:
        d = pick(POPULAR); topic = f"{topic} đi {(DOMESTIC | INTL)[d][0]}"; hints = [f"hỏi về: {topic}"]
    ent = {"topic_keyword": topic}
    if R.random() < 0.4:
        a = pick(["VN", "VJ"]); ent["preferred_airlines"] = [a]; hints.append(f"hãng: {pick(AIRLINE_NAMES[a])}")
    return part("hỏi khuyến mãi", hints, task("promo_search", **ent))


def g_oos(_today):
    return part("hỏi chuyện ngoài vé máy bay", [f"chủ đề: {pick(OOS)}"], task("out_of_scope"))


def g_analyze(_today):
    r = R.random(); ent = {}; hints = []
    if r < 0.4:
        fl = [f"{pick(['VN', 'VJ'])}{R.randint(100, 999)}" for _ in range(R.choice([2, 2, 1]))]
        ent["compare_flights"] = fl; hints.append("số hiệu chuyến: " + ", ".join(fl) + " (có thể viết cách: \"vn 213\")")
    elif r < 0.7:
        ent["compare_airlines"] = ["VN", "VJ"]; hints.append("so sánh Vietnam Airlines và Vietjet")
    else:
        hints.append("hỏi chung chuyến nào nên chọn / ưu nhược điểm các chuyến đang xem")
    if R.random() < 0.7:
        cs = R.sample(list(CRITERIA), R.choice([1, 1, 2])); ent["analysis_criteria"] = [CRITERIA[c] for c in cs]
        hints.append("tiêu chí: " + ", ".join(cs))
    return part("so sánh / phân tích chuyến bay", hints, task("analyze_flights", **ent))


def state_after_search(today):
    """State hợp lệ của 1 lượt tìm vé trước đó (ngày ISO) + câu chat trước."""
    o, d = route(0.1); dep = today + timedelta(days=R.randint(1, 60))
    st = {"origin": o, "destination": d, "departure_date": dep.isoformat()}
    u = f"vé {DOMESTIC.get(o, INTL.get(o))[0]} đi {(DOMESTIC | INTL)[d][0]} ngày {dep.day}/{dep.month}"
    if R.random() < 0.3:
        st["round_trip"] = True; st["return_date"] = (dep + timedelta(days=R.randint(2, 10))).isoformat()
    if R.random() < 0.3:
        st["adults"] = R.choice([2, 3])
    if R.random() < 0.4:   # bộ lọc đang áp
        k = pick(FILTER_KEYS[:5])
        if k in ("preferred_airlines", "excluded_airlines"):
            st[k] = [pick(["VN", "VJ"])]
        elif k == "max_price":
            st[k] = R.choice([1, 2, 3]) * 1_000_000
        elif k == "non_stop":
            st[k] = True
        else:
            h = pick(list(HOURS)); st["start_hour"], st["end_hour"] = HOURS[h]
    bot = (f"Dạ, mình đã tìm được {R.randint(5, 40)} chuyến bay {(DOMESTIC | INTL)[o][0]} – {(DOMESTIC | INTL)[d][0]} "
           f"ngày {dep.day}/{dep.month}. Bạn xem danh sách bên cạnh nhé, mình có thể lọc theo hãng, giờ bay hoặc giá.")
    return st, [{"user": u, "bot": bot}]


def g_filter(today, st):
    r = R.random(); ent = {}; hints = []
    if r < 0.25:
        a = pick(["VN", "VJ"])
        if R.random() < 0.5:
            ent["excluded_airlines"] = [a]; hints.append(f"bỏ / không đi {pick(AIRLINE_NAMES[a])}")
        else:
            ent["preferred_airlines"] = [a]; hints.append(f"chỉ xem {pick(AIRLINE_NAMES[a])}")
            if st.get("preferred_airlines") and st["preferred_airlines"] != [a]:
                ent["reset_params"] = ["preferred_airlines"]; hints[-1] += " (đổi hãng, thay cho hãng đang chọn)"
    elif r < 0.45:
        h = pick(list(HOURS)); ent["start_hour"], ent["end_hour"] = HOURS[h]
        hints.append(pick([f"chỉ hiện chuyến {h}", f"đổi sang chuyến {h}", f"lọc chuyến {h}"]))
    elif r < 0.55:
        h = R.randint(6, 20); ent["start_hour" if R.random() < 0.6 else "end_hour"] = h
        hints.append(("sau " if "start_hour" in ent else "trước ") + f"{h}h")
    elif r < 0.7:
        s = pick(list(SORTS)); ent["sort_preference"] = SORTS[s]
        hints.append(pick([f"sắp xếp {s}", f"chuyến nào {s}?", f"xếp theo {s}"]))
    elif r < 0.82:
        m = R.choice([1, 1.5, 2, 2.5, 3]); ent["max_price"] = int(m * 1_000_000); hints.append(f"chỉ lấy vé dưới {m} triệu")
    elif r < 0.92:
        ent["non_stop"] = True; hints.append("chỉ chuyến bay thẳng")
    else:
        c = pick(list(CLASSES)); ent["travel_class"] = CLASSES[c]; hints.append(f"chỉ xem hạng {c}")
    return part("lọc / sắp xếp kết quả đang có", hints, task("filter_sort_flights", **ent))


def g_reset(today, st):
    present = [k for k in FILTER_KEYS if k in st]
    opts = []
    if "preferred_airlines" in st or "excluded_airlines" in st:
        opts.append(("hãng nào cũng được", "filter_sort_flights", ["preferred_airlines", "excluded_airlines"]))
    if "start_hour" in st:
        opts.append(("giờ nào cũng được / bỏ lọc giờ", "filter_sort_flights", ["start_hour", "end_hour"]))
    if "max_price" in st:
        opts.append(("bỏ lọc giá / giá nào cũng được", "filter_sort_flights", ["max_price"]))
    if "non_stop" in st:
        opts.append(("nối chuyến cũng được", "filter_sort_flights", ["non_stop"]))
    if st.get("round_trip"):
        opts.append(("thôi đi một chiều thôi", "search_flight", ["round_trip", "return_date"]))
    if present and R.random() < 0.3:
        opts.append(("bỏ hết bộ lọc / xem tất cả", "filter_sort_flights", list(FILTER_KEYS)))
    if not opts:
        return None
    hint, intent, keys = pick(opts)
    return part("bỏ điều kiện đang áp", [hint], task(intent, reset_params=keys))


def g_delta(today, st):
    r = R.random()
    if r < 0.3:
        dh, dv, _ = date_spec(today, vague_rate=0.25); hints = [f"đổi ngày đi sang \"{dh}\""]
        ent = {"departure_date": dv} if dv else {"reset_params": ["departure_date"]}
    elif r < 0.45:
        d = pick([c for c in POPULAR if c not in (st["origin"], st["destination"])])
        ent = {"destination": d}; hints = [f"đổi điểm đến thành {name_of(d)}"]
    elif r < 0.55:
        o = pick([c for c in list(DOMESTIC)[:11] if c not in (st["origin"], st["destination"])])
        ent = {"origin": o}; hints = [f"đổi điểm đi thành {name_of(o)}"]
    elif r < 0.7:
        ph, pe = passengers(); ent = pe; hints = [f"đổi / thêm hành khách: \"{ph}\""]
    elif r < 0.8 and not st.get("round_trip"):
        rh, rv = return_spec(today, date.fromisoformat(st["departure_date"])); ent = {"round_trip": True}
        hints = [f"chuyển sang khứ hồi, về \"{rh}\""]
        ent.update({"return_date": rv} if rv else {"reset_params": ["return_date"]})
    elif r < 0.9:
        c = pick(list(CLASSES)); ent = {"travel_class": CLASSES[c]}; hints = [f"đổi sang hạng {c}"]
    else:
        ent = {"adults": st.get("adults", 1) + 1}; hints = ["thêm 1 người lớn nữa"]
    return part("thay đổi yêu cầu tìm vé hiện tại", hints, task("search_flight", **ent))


def g_age_answer(today):
    """Bot vừa hỏi tuổi trẻ em; khách trả lời."""
    o, d = route(0); dep = today + timedelta(days=R.randint(1, 40)); a = R.choice([1, 2])
    st = {"origin": o, "destination": d, "departure_date": dep.isoformat(), "adults": a, "need_age_confirmation": True}
    hist = [{"user": f"vé {DOMESTIC[o][0]} đi {DOMESTIC[d][0]} {dep.day}/{dep.month} cho {a} người lớn và {pick(['1 bé', '2 bé', 'trẻ em'])}",
             "bot": "Dạ, để tính đúng giá vé trẻ em, bạn cho mình biết tuổi của các bé nhé (dưới 2 tuổi hay từ 2 đến 11 tuổi)."}]
    c, i = R.choice([(1, 0), (0, 1), (1, 1), (2, 0)])
    desc = " và ".join([f"bé {R.randint(2, 11)} tuổi"] * c + [f"bé {R.randint(3, 20)} tháng"] * i)
    ent = {k: v for k, v in (("children", c), ("infants", i)) if v}
    return st, hist, part("trả lời tuổi của các bé", [f"tuổi: \"{desc}\""], task("search_flight", **ent))


def g_vague(today):
    r = R.random()
    if r < 0.25:
        return part("nói chung chung muốn mua vé", ["chỉ nói kiểu \"vé máy bay\" / \"đặt vé\", không có thông tin nào"], task("search_flight"))
    if r < 0.5:
        d = pick(POPULAR); return part("muốn đi đâu đó", [f"chỉ nói điểm đến: {name_of(d)}, không nói ngày"], task("search_flight", destination=d))
    if r < 0.75:
        vh = pick(vague_dates()); d = pick(POPULAR)
        return part("muốn đi nhưng ngày mơ hồ", [f"điểm đến: {name_of(d)}", f"ngày: \"{vh}\""],
                    task("search_flight", destination=d, reset_params=["departure_date"]))
    return part("muốn bay về quê / từ nhà, không nêu địa danh", ["không nêu tên thành phố", f"thời điểm: \"{pick(vague_dates())}\""],
                task("search_flight", reset_params=["departure_date"]))


# ── ghép kịch bản ─────────────────────────────────────────────────────────────────────────────────────────────────
SINGLE = {"policy": g_policy, "promo": g_promo, "out_of_scope": g_oos}
GROUP_WEIGHTS = {"search_single": 190, "search_passengers": 150, "date": 150, "filter_sort": 150, "analyze": 80,
                 "policy": 180, "promo": 100, "out_of_scope": 100, "multi_intent_2": 160, "multi_intent_3_4": 80,
                 "multi_turn_delta": 160, "multi_turn_reset": 80, "vague": 40}


def build(group, today):
    st, hist = {}, []
    if group == "search_single":
        parts = [g_search(today, with_pax=False, vague_rate=0.0)]
    elif group == "search_passengers":
        parts = [g_search(today, with_pax=True, vague_rate=0.1, filters_rate=0.15)]
    elif group == "date":
        parts = [g_search(today, with_pax=False, vague_rate=0.55, filters_rate=0.1)]
    elif group in SINGLE:
        parts = [SINGLE[group](today)]
        if group == "out_of_scope" and R.random() < 0.25:
            parts = [part("chào hỏi / cảm ơn đứng riêng", [f"chỉ nói: \"{pick(GREETINGS + THANKS)}\""], task("out_of_scope"))]
    elif group in ("filter_sort", "analyze"):
        st, hist = state_after_search(today)
        parts = [g_filter(today, st) if group == "filter_sort" else g_analyze(today)]
    elif group == "multi_turn_delta":
        if R.random() < 0.25:
            st, hist, p = g_age_answer(today); parts = [p]
        else:
            st, hist = state_after_search(today); parts = [g_delta(today, st)]
    elif group == "multi_turn_reset":
        for _ in range(10):
            st, hist = state_after_search(today); p = g_reset(today, st)
            if p:
                break
        parts = [p]
    elif group == "vague":
        parts = [g_vague(today)]
    else:   # multi_intent
        n = 2 if group == "multi_intent_2" else R.choice([3, 3, 4])
        has_state = R.random() < 0.35
        if has_state:
            st, hist = state_after_search(today)
        pool = ["search", "policy", "promo", "oos"] + (["filter", "analyze", "delta"] if has_state else [])
        kinds = R.sample(pool, n) if R.random() < 0.8 else ["policy", "policy"] + R.sample(pool, n - 2)
        gen = {"search": lambda: g_search(today, filters_rate=0.1), "policy": lambda: g_policy(today),
               "promo": lambda: g_promo(today), "oos": lambda: g_oos(today), "filter": lambda: g_filter(today, st),
               "analyze": lambda: g_analyze(today), "delta": lambda: g_delta(today, st)}
        parts = [gen[k]() for k in kinds]
        topics = [p["task"]["entities"]["topic_keyword"] for p in parts if p["task"]["intent"] == "policy_question"]
        if len(topics) != len(set(topics)):
            return build(group, today)
        if "search" in kinds and "delta" in kinds:   # vừa tìm mới vừa đổi → bỏ delta
            parts = [p for k, p in zip(kinds, parts) if k != "delta"]
    if R.random() < 0.1 and group != "out_of_scope":   # lời chào đi kèm → không có task
        parts.insert(0, part("mở đầu bằng lời chào", [f"\"{pick(GREETINGS)}\""], None))
    return st, hist, parts


def current_time():
    start = datetime(2026, 11, 1, 7, 0)
    return start + timedelta(days=R.randint(0, 364), minutes=R.randint(0, 15 * 60))


def make(i, group):
    now = current_time()
    st, hist, parts = build(group, now.date())
    tasks = [p["task"] for p in parts if p["task"]]
    tid = f"{group}:" + "+".join(p["task"]["intent"] if p["task"] else "greet" for p in parts)
    return {"id": f"S{i:05d}", "template_id": tid, "group": group, "style": pick(STYLES),
            "current_time": now.strftime("%Y-%m-%dT%H:%M:00+07:00"), "chat_history": hist, "current_filters": st,
            "parts": [{"brief": p["brief"], "hints": p["hints"], "has_task": p["task"] is not None} for p in parts],
            "expected_output": {"tasks": tasks}}


def main():
    ap = argparse.ArgumentParser(description="Sinh kịch bản + nhãn cho dữ liệu finetune extract_intent")
    ap.add_argument("--n", type=int, default=2300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path, default=paths.SCENARIOS, help=f"mặc định {paths.short(paths.SCENARIOS)}")
    ap.add_argument("--force", action="store_true", help="ghi đè file --out đã có")
    a = ap.parse_args()
    # mặc định giờ trỏ vào file thật: realized / verified gắn theo id kịch bản → sinh lại = mất khớp, phải hỏi rõ
    if a.out.exists() and not a.force:
        raise SystemExit(f"{a.out} đã có — realized.jsonl / verified.jsonl dựa trên id trong file này. "
                         "Thêm --force nếu thật sự muốn sinh lại.")
    R.seed(a.seed)
    total = sum(GROUP_WEIGHTS.values())
    groups = [g for g, w in GROUP_WEIGHTS.items() for _ in range(round(a.n * w / total))]
    R.shuffle(groups)
    with open(paths.ensure_parent(a.out), "w", encoding="utf-8") as f:
        for i, g in enumerate(groups, 1):
            f.write(json.dumps(make(i, g), ensure_ascii=False) + "\n")
    print(f"{len(groups)} kịch bản → {a.out}")


if __name__ == "__main__":
    main()