"""Cấu hình chung của pipeline xây kho tri thức."""
import os

KB_DIR = os.getenv("KB_DIR", "kb_data")                  # HTML/PDF gốc (.gz) lưu ở đây
CRAWLER_LOG_DIR = os.getenv("CRAWLER_LOG_DIR", "crawler_logs")

AIRLINES = {
    "VN": {"name": "Vietnam Airlines", "website_url": "https://www.vietnamairlines.com", "hotline": "1900 1100"},
    "VJ": {"name": "Vietjet Air", "website_url": "https://www.vietjetair.com", "hotline": "1900 1886"},
    "QH": {"name": "Bamboo Airways", "website_url": "https://www.bambooairways.com", "hotline": "1900 1166"},
}

# Tầng được đưa qua pipeline. route để dành cho bước trích dữ kiện chặng sau này; exclude bỏ.
PIPELINE_TIERS = ("policy", "service", "travel_tip", "notice", "loyalty", "promotion", "airport_guide",
                  "destination")
# Thứ tự ưu tiên khi chọn bản gốc giữa các trang trùng nội dung, và khi các nguồn mâu thuẫn
TIER_PRIORITY = {"policy": 1, "service": 2, "notice": 2, "loyalty": 3, "promotion": 3, "travel_tip": 4,
                 "airport_guide": 4, "destination": 5, "route": 6, "exclude": 9}
TIER_LABEL = {"policy": "Chính sách", "service": "Dịch vụ & hướng dẫn", "travel_tip": "Cẩm nang thủ tục bay",
              "notice": "Thông báo", "loyalty": "Hội viên", "promotion": "Khuyến mãi",
              "airport_guide": "Sân bay", "destination": "Cẩm nang điểm đến", "route": "Chặng bay"}
SCOPE_LABEL = {"domestic": "nội địa", "international": "quốc tế", "both": "nội địa + quốc tế", "unknown": ""}

# ── fetch ──
FETCH_CONCURRENCY = {"VN": 2, "VJ": 2, "QH": 3}          # VN có WAF → chậm
FETCH_DELAY_S = {"VN": 1.0, "VJ": 0.5, "QH": 0.5}
FETCH_TIMEOUT_S = 25
BROWSER_AIRLINES = {"VJ"}                                 # site React: luôn mở bằng trình duyệt
STATIC_MIN_TEXT = 600                                     # HTML tĩnh ít chữ hơn → mở lại bằng trình duyệt
MAX_EXPAND_CLICKS = 40                                    # số accordion tối đa bấm mở / trang
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/130.0 Safari/537.36",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.6",
}

# ── extract ──
BOILERPLATE_MIN_PAGES = 8          # ít trang hơn → không lọc theo tần suất (không đủ thống kê)
BOILERPLATE_DF = 0.3               # dòng xuất hiện ở >30% trang cùng hãng = menu/footer
BOILERPLATE_DF_HEADING = 0.6       # tiêu đề cần ngưỡng cao hơn (dễ là tiêu đề mục thật)
HUB_LINK_DENSITY = 0.5
HUB_MAX_SENTENCES = 5
MIN_TEXT_CHARS = 150
IMAGE_ONLY_MAX_CHARS = 300

# ── format (LLM) ──
FORMAT_MODEL = os.getenv("KB_FORMAT_MODEL", "gpt-4o-mini")
FORMAT_CONCURRENCY = int(os.getenv("KB_FORMAT_CONCURRENCY", "5"))
FORMAT_PART_CHARS = 16_000         # ~5k token/lần gọi; trang dài hơn được chia theo tiêu đề
LENGTH_RATIO_RANGE = (0.2, 2.5)    # độ dài output/input ngoài khoảng này → NEEDS_REVIEW

# ── chunk ──
CHARS_PER_TOKEN = 3.5              # ước lượng cho tiếng Việt
CHUNK_MAX_TOKENS = 420
CHUNK_MIN_TOKENS = 90
PARENT_MAX_TOKENS = 1000

# ── index ──
EMBED_BATCH = 32
NO_EXPIRY = 99991231               # valid_until_int cho nội dung không có hạn
