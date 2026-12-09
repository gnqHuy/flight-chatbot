"""Cấu hình chung của pipeline xây kho tri thức."""
import os

from app.core import llm_models

KB_DIR = os.getenv("KB_DIR", "kb_data")                  # HTML gốc (.gz) lưu ở đây
CRAWLER_LOG_DIR = os.getenv("CRAWLER_LOG_DIR", "crawler_logs")   # danh sách URL cũ (trước 25/11/2026), import không đọc nữa
FINAL_URLS_DIR = os.getenv("KB_FINAL_URLS_DIR", "data/kb/crawl")  # final_urls_{HÃNG}.jsonl (scripts/knowledge_base/02_build_url_list)

# Khoá chạy lại pipeline kho tri thức từ admin (08/12/2026): kho v2 dựng bằng E1–E4 + script ngoài worker, chạy lại
# bước từ trang admin dễ ghi đè dữ liệu đã duyệt → chỉ còn đồng bộ khuyến mãi và chạy lại URL khuyến mãi (runs.run_allowed).
KB_RERUN_ENV = "PIPELINE_KB_RERUN_ENABLED"


def kb_rerun_enabled() -> bool:
    """Có mở chạy lại pipeline kho tri thức không (.env PIPELINE_KB_RERUN_ENABLED=1). Đọc lúc gọi: server / worker
    nạp .env sau khi import module này."""
    return os.getenv(KB_RERUN_ENV, "0") == "1"

AIRLINES = {
    "VN": {"name": "Vietnam Airlines", "website_url": "https://www.vietnamairlines.com", "hotline": "1900 1100"},
    "VJ": {"name": "Vietjet Air", "website_url": "https://www.vietjetair.com", "hotline": "1900 1886"},
    "QH": {"name": "Bamboo Airways", "website_url": "https://www.bambooairways.com", "hotline": "1900 1166"},
}

PIPELINE_CATEGORIES = ("policy", "service", "travel_tip", "notice", "loyalty", "airport_guide", "destination")
# Thứ tự ưu tiên khi chọn bản gốc giữa các trang trùng nội dung, và khi các nguồn mâu thuẫn
CATEGORY_PRIORITY = {"policy": 1, "service": 2, "notice": 2, "loyalty": 3, "promotion": 3, "travel_tip": 4,
                 "airport_guide": 4, "destination": 5, "route": 6, "exclude": 9}
CATEGORY_LABEL = {"policy": "Chính sách", "service": "Dịch vụ & hướng dẫn", "travel_tip": "Cẩm nang thủ tục bay",
              "notice": "Thông báo", "loyalty": "Hội viên", "promotion": "Khuyến mãi",
              "airport_guide": "Sân bay", "destination": "Cẩm nang điểm đến", "route": "Chặng bay"}
# Chủ đề (topic) của TỪNG section (format kb-format-v6.1, 27/11/2026). Loại trang (page_type) là chuyện khác: lấy từ
# crawler_urls.category như cũ (policy / service / …), KHÔNG để LLM chọn ở mức section — v6 cho LLM chọn cả loại trang
# lẫn chủ đề thì 38% section rơi vào "policy" chung chung (chạy thử D2 27/11/2026). Mã → nhãn; schema Literal.
SECTION_TOPICS = {
    "baggage": "Hành lý", "change_refund": "Đổi / hoàn vé", "special_service": "Dịch vụ đặc biệt",
    "children": "Trẻ em", "payment": "Thanh toán", "check_in": "Thủ tục / làm thủ tục",
    "disruption": "Chậm / hủy chuyến", "travel_documents": "Giấy tờ / nhập cảnh",
    "restricted_items": "Vật phẩm hạn chế", "ancillary": "Dịch vụ bổ trợ", "loyalty": "Hội viên",
    "legal": "Văn bản pháp luật / điều lệ", "promotion": "Khuyến mãi", "other": "Khác",
}
SCOPE_LABEL = {"domestic": "nội địa", "international": "quốc tế", "both": "nội địa + quốc tế", "unknown": ""}

# ── fetch ──
FETCH_CONCURRENCY = {"VN": 1, "VJ": 1}                   # mỗi hãng 1 trang một lúc (các hãng chạy song song)
FETCH_DELAY_S = {"VN": 2.0, "VJ": 2.0}
FETCH_TIMEOUT_S = 25
STATIC_MIN_TEXT = 600                                     # HTML tĩnh ít chữ hơn → mở lại bằng trình duyệt
FETCH_RETRY_WAITS_S = (5.0, 20.0)                        # lỗi mạng / quá giờ / 5xx: thử lại 2 lần, giãn dần
MAX_NETWORK_ERRORS = 4                                   # trang lỗi mạng liên tiếp của 1 hãng → dừng hãng đó
MAX_EXPAND_CLICKS = 40                                    # số accordion tối đa bấm mở / trang
# tự giới thiệu thật, không giả Chrome: hãng muốn chặn bot thì ta dừng (403 / 429 / captcha → dừng hãng, steps/fetcher)
USER_AGENT = "Mozilla/5.0 (compatible; kb-discover/1.0)"
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.6",
}

# ── extract ──
HUB_LINK_DENSITY = 0.5
HUB_MAX_SENTENCES = 5
MIN_TEXT_CHARS = 150
IMAGE_ONLY_MAX_CHARS = 300

# ── format (LLM) ──
FORMAT_MODEL = os.getenv("FORMAT_MODEL") or os.getenv("KB_FORMAT_MODEL", "gpt-5.6-luna")   # tên cũ KB_FORMAT_MODEL
FORMAT_CONCURRENCY = int(os.getenv("KB_FORMAT_CONCURRENCY", "5"))
# giá USD / 1 triệu token (vào, ra): 1 nguồn chung core/llm_models (29/11/2026); giữ tên ở đây vì formatter,
# scripts/knowledge_base/13_add_chunk_context, judge_retrieval_with_llm đọc data_pipeline.config.MODEL_PRICES
MODEL_PRICES = llm_models.MODEL_PRICES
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