"""Cấu hình chung của pipeline xây kho tri thức."""
import os

KB_DIR = os.getenv("KB_DIR", "kb_data")                  # HTML gốc (.gz) lưu ở đây
CRAWLER_LOG_DIR = os.getenv("CRAWLER_LOG_DIR", "crawler_logs")

AIRLINES = {
    "VN": {"name": "Vietnam Airlines", "website_url": "https://www.vietnamairlines.com", "hotline": "1900 1100"},
    "VJ": {"name": "Vietjet Air", "website_url": "https://www.vietjetair.com", "hotline": "1900 1886"},
    "QH": {"name": "Bamboo Airways", "website_url": "https://www.bambooairways.com", "hotline": "1900 1166"},
}

# Loại được đưa qua pipeline. route để dành cho bước trích dữ kiện chặng sau này; exclude bỏ.
PIPELINE_CATEGORIES = ("policy", "service", "travel_tip", "notice", "loyalty", "promotion", "airport_guide",
                  "destination")
# Thứ tự ưu tiên khi chọn bản gốc giữa các trang trùng nội dung, và khi các nguồn mâu thuẫn
CATEGORY_PRIORITY = {"policy": 1, "service": 2, "notice": 2, "loyalty": 3, "promotion": 3, "travel_tip": 4,
                 "airport_guide": 4, "destination": 5, "route": 6, "exclude": 9}
CATEGORY_LABEL = {"policy": "Chính sách", "service": "Dịch vụ & hướng dẫn", "travel_tip": "Cẩm nang thủ tục bay",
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
HUB_LINK_DENSITY = 0.5
HUB_MAX_SENTENCES = 5
MIN_TEXT_CHARS = 150
IMAGE_ONLY_MAX_CHARS = 300

# ── đọc ảnh (trang IMAGE_ONLY: nội dung nằm trong infographic) ──
VISION_ENABLED = os.getenv("KB_VISION", "1") == "1"
VISION_MODEL = os.getenv("KB_VISION_MODEL", "gpt-4o")      # đọc số nhỏ trong bảng: gpt-4o chính xác hơn bản mini
VISION_CATEGORIES = {"policy", "service", "notice", "loyalty", "travel_tip", "airport_guide"}   # không đọc ảnh banner KM
VISION_MAX_IMAGES = 6              # tối đa N ảnh nội dung / trang
VISION_MIN_SIDE = 400              # ảnh có cạnh nhỏ hơn (px) → bỏ (huy hiệu, ảnh thu nhỏ)
VISION_CONCURRENCY = 3

# ── format (LLM) ──
FORMAT_MODEL = os.getenv("KB_FORMAT_MODEL", "gpt-4o-mini")
FORMAT_CONCURRENCY = int(os.getenv("KB_FORMAT_CONCURRENCY", "5"))
FORMAT_PART_CHARS = 6_000          # ~2k token/lần gọi; trang dài hơn được chia theo tiêu đề (16k: LLM hay bỏ dở)
FORMAT_RETRY_PART_CHARS = 2_500    # kết quả quá ngắn (< LENGTH_RATIO_RANGE[0]) → format lại với phần nhỏ hơn
FORMAT_RETRY_MIN_CHARS = 1_500     # chỉ thử lại với trang từ ngần này ký tự
LENGTH_RATIO_RANGE = (0.6, 2.5)    # độ dài output/input ngoài khoảng này → NEEDS_REVIEW (<0.6: nghi bị tóm tắt)

# ── chunk ──
CHARS_PER_TOKEN = 3.5              # ước lượng cho tiếng Việt
CHUNK_MAX_TOKENS = 420
CHUNK_MIN_TOKENS = 90
PARENT_MAX_TOKENS = 1000

# ── index ──
EMBED_BATCH = 32
NO_EXPIRY = 99991231               # valid_until_int cho nội dung không có hạn