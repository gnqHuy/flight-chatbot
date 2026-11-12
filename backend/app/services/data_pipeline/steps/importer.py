"""
Bước 1 — Lưu danh sách URL đã crawl + phân loại (category) vào bảng crawler_urls.

Đọc thẳng crawler_logs/{HÃNG}_all.jsonl (danh sách URL tìm được), phân loại bằng phần 2 của file này
trong bộ nhớ rồi upsert theo URL (UNIQUE) — KHÔNG cần CSV. Chạy lại an toàn: đổi luật phân loại rồi import lại là DB
cập nhật. jsonl do crawler ngoài repo tạo; CSV chỉ dùng khi muốn nạp danh sách đã sửa tay
(--from-csv). Ghi: crawler_urls (thêm / cập nhật / tắt URL không còn trong danh sách — trừ khuyến mãi).

Phần 2 — Phân loại (category) các trang đã crawl → biết trang nào là chính sách, dịch vụ, khuyến mãi, cẩm nang...

Không cần crawl lại: đọc crawler_logs/{HÃNG}_all.jsonl (url, title, h1, …). Chỉ dựa vào URL + tiêu đề.

    python -m app.services.data_pipeline discover categorize VN VJ             # → lưu thẳng vào DB (crawler_urls)
    python -m app.services.data_pipeline discover categorize VN --csv          # + xuất CSV để soát bằng Excel
    python -m app.services.data_pipeline discover categorize VN --no-db --csv  # chỉ xuất CSV, không đụng DB

Luật ở đây là luật CHUNG (theo thứ tự, khớp đầu tiên thắng); website có luật riêng → adapter.categorize (trả None
= dùng luật chung) — xem classify(). URL được đưa về host chuẩn của adapter trước khi bỏ trùng (VJ: newweb).

Loại trang (category) và cách dùng ở giai đoạn 2:
  policy        Chính sách, quy định (hành lý, điều kiện vé, check-in, giấy tờ, điều lệ...) → RAG chính
  service       Dịch vụ, sản phẩm, hướng dẫn, FAQ, liên hệ                                → RAG chính
  notice        Thông báo khai thác (đổi lịch, thời tiết, khuyến cáo đi lại) — có hạn       → RAG, lọc theo ngày
  promotion     Khuyến mãi — có hạn, cần trích ngày hết hạn                                 → index riêng
  loyalty       Chương trình hội viên (Lotusmiles, Bamboo Club...)                         → RAG chính
  travel_tip    Cẩm nang dạng THỦ TỤC BAY (sạc dự phòng, chất lỏng, trẻ em, visa...)         → RAG chính
  airport_guide Hướng dẫn sân bay                                                           → bảng airport_facts
  route         Trang chặng bay (domestic-journeys...)                                      → bảng route_facts
  destination   Cẩm nang điểm đến (ăn gì, chơi đâu, mùa đẹp)                                → index "gợi ý chuyến đi"
  exclude       Doanh nghiệp, báo chí, đấu thầu, cargo, COVID cũ, rác                       → bỏ
  review        Luật không chắc → xem tay / để LLM đọc nội dung lúc nạp

Hàm thuần (classify, category_of, category_rows) dùng ở import_categories; save_to_db ghi crawler_urls.
"""
import csv
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timezone
from urllib.parse import unquote, urlparse, urlsplit, urlunsplit

from sqlmodel import Session, select

from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.airlines.base import AirlineAdapter
from app.services.data_pipeline.airlines.registry import get_adapter
from app.services.data_pipeline.config import CRAWLER_LOG_DIR
from app.services.data_pipeline.options import PipelineOptions

logger = logging.getLogger(__name__)
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)
INACTIVE_CATEGORIES = ("exclude", "review")    # có trong DB để xem lại nhưng không xử lý


def import_categories(session: Session, opts: PipelineOptions) -> dict:
    """opts.from_csv: nạp {DIR}/{HÃNG}_categories.csv đã sửa tay thay vì tự phân loại từ crawler_logs.
    opts.verified_only: chỉ nạp trang crawler ĐÃ MỞ được (+ tài liệu), bỏ link mới chỉ thấy mà chưa mở."""
    stats = {}
    now = datetime.now(timezone.utc)
    for code in opts.airlines:
        csv_path = f"{opts.from_csv}/{code}_categories.csv" if opts.from_csv else None
        stats[code] = _import_airline(session, code, csv_path, opts.verified_only, now)
    return stats


def _import_airline(session: Session, code: str, csv_path: str | None, verified_only: bool, now: datetime) -> dict:
    get_adapter(code)        # hãng chưa có adapter (vd QH) → báo lỗi rõ ràng trước khi đụng DB
    airline = session.exec(select(Airline).where(Airline.code == code)).first()
    if not airline:
        raise RuntimeError(f"Chưa có hãng {code} trong bảng airlines — chạy: "
                           f"python -m app.services.data_pipeline admin reset --yes (tự seed)")
    rows = _rows(code, csv_path)
    if not csv_path:     # khuyến mãi đi luồng riêng (run promo, lấy từ trang danh sách) → bỏ khỏi luồng chính
        rows = _without_promotions(code, rows)
    origin = Counter(row.get("origin") or "csv" for row in rows)
    active_origin = Counter(row.get("origin") or "csv" for row in rows
                            if (row.get("category") or "review") not in INACTIVE_CATEGORIES)
    logger.info("[import] %s: nguồn — %s | trong đó sẽ xử lý (không exclude/review): %s", code,
                dict(origin), dict(active_origin))
    if verified_only:
        rows = [row for row in rows if row.get("origin") != "unopened"]

    existing = {url_row.url: url_row
                for url_row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
    added, updated = _upsert(session, airline.id, rows, existing, now)
    deactivated = _deactivate_missing(session, rows, existing, now)
    if deactivated:
        logger.info("[import] %s: tắt %d URL không còn trong danh sách (trùng hoặc đã lọc)", code, deactivated)
    session.commit()
    logger.info("[import] %s: %d URL → thêm %d, cập nhật %d, tắt %d (bảng crawler_urls)", code, len(rows), added,
                updated, deactivated)
    return {"rows": len(rows), "added": added, "updated": updated, "deactivated": deactivated,
            "origin": dict(origin), "active_origin": dict(active_origin)}


def _rows(code: str, csv_path: str | None) -> list[dict]:
    if csv_path:                                   # danh sách đã soát/sửa tay
        with open(csv_path, encoding="utf-8-sig") as file:
            return list(csv.DictReader(file))
    return category_rows(code, f"{CRAWLER_LOG_DIR}/{code}_all.jsonl")


def _without_promotions(code: str, rows: list[dict]) -> list[dict]:
    kept = [row for row in rows if (row.get("category") or "") != "promotion"]
    n_promo = len(rows) - len(kept)
    if n_promo:
        logger.info("[import] %s: bỏ %d URL khuyến mãi (khuyến mãi lấy riêng bằng `run promo`)", code, n_promo)
    return kept


def _upsert(session: Session, airline_id: int, rows: list[dict], existing: dict[str, CrawlerUrl],
            now: datetime) -> tuple[int, int]:
    """Thêm URL mới; URL đã có mà khác category / title / kind / is_active → cập nhật. Trả (số thêm, số cập nhật)."""
    added = updated = 0
    for row in rows:
        url = (row.get("url") or "").strip()
        if not url:
            continue
        fields = _url_fields(url, row)
        url_row = existing.get(url)
        if url_row is None:
            session.add(CrawlerUrl(airline_id=airline_id, url=url, **fields))
            added += 1
        elif any(getattr(url_row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(url_row, name, value)
            url_row.updated_at = now
            session.add(url_row)
            updated += 1
    return added, updated


def _url_fields(url: str, row: dict) -> dict:
    category = (row.get("category") or "review").strip()
    return {
        "category": category,
        "title": (row.get("title") or "").strip() or None,
        "kind": "document" if DOC_EXT.search(url.split("?")[0]) else "page",
        "is_active": category not in INACTIVE_CATEGORIES,
    }


def _deactivate_missing(session: Session, rows: list[dict], existing: dict[str, CrawlerUrl], now: datetime) -> int:
    """URL có trong DB nhưng không còn trong danh sách (bản trùng bị thay bằng bản tốt hơn, link chưa mở khi
    --verified-only, hoặc đã bị bỏ khỏi file) → TẮT, không xoá (giữ lịch sử, staging, để admin xem lại)."""
    keep = {(row.get("url") or "").strip() for row in rows}
    deactivated = 0
    for url, url_row in existing.items():
        if url not in keep and url_row.is_active and url_row.category != "promotion":   # khuyến mãi do run promo quản
            url_row.is_active, url_row.updated_at = False, now
            session.add(url_row)
            deactivated += 1
    return deactivated

# ════ Phân loại trang (category) ══════════════════════════════════════════════════════════════════════════════════════

LOG_DIR = "crawler_logs"

# ── Luật theo đường dẫn: (category, regex) — duyệt theo thứ tự, khớp đầu tiên thắng ──────────────
# Đường dẫn đã bỏ host + tiền tố ngôn ngữ (/vn/vi/, /vi/), chữ thường, đã giải mã %xx, bỏ hậu tố -1234567890123.
DOC = r"\.(pdf|docx?|xlsx?|pptx?)$"
# Tài liệu (PDF/Word/Excel…) và kho tài nguyên AEM của VN (/content/dam/…): KHÔNG tải/trích riêng.
# Link tới chúng được giữ nguyên trong nội dung trang HTML chứa link (extractor) để chatbot đưa cho người dùng.
DOC_OR_ASSET = r"\.(pdf|docx?|xlsx?|pptx?)$|(^|/)content/dam/"
RULES: list[tuple[str, str]] = [
    # 1) Loại chắc chắn
    ("exclude", r"covid|chao-?gia|chào giá|moi-thau|đấu thầu|dau-thau|thu-moi"),
    ("exclude", r"^(vietnam-airlines/(press-room/(?!travel-advisory|news|press-release)|trach-nhiem-xa-hoi|procurement|about|"
                r"investor|careers?|tuyen-dung)|cargo/|bamboo-airways/(awards|about-us|press-release|our-fleet|"
                r"for-agency)|for-agency/|https?:)"),
    ("exclude", r"_msm_moved|/test-|/404$|(^|/)dashboard(/|$)|my-profile|my-account|(^|/)account(/|$)"),
    # trang biểu mẫu / đăng nhập (không có nội dung): đăng ký, quên/đặt lại mật khẩu, đăng nhập đối tác.
    # Bài HƯỚNG DẪN (how-to-reset-password-…, how-to-register-…) không khớp vì đoạn path không bắt đầu bằng các từ này.
    # lotusmiles/white-label/: bản nhúng trong app đối tác, trùng nội dung Lotusmiles chính, không có tiêu đề.
    ("exclude", r"(^|/)(login[^/]*|[^/]*-login|forgot-password[^/]*|reset-password[^/]*|change-password[^/]*|"
                r"enroll-(new|corporate|agent)|register-(vip|detail)[^/]*|login-vip[^/]*|[a-z-]*cobrand[a-z-]*-register)$|"
                r"(^|/)lotusmiles/white-label(/|$)"),
    # 2) Thông báo khai thác (có hạn)
    ("notice", r"press-room/travel-advisory|travel-alert|khuyen-cao-di-chuyen|thong-bao-(tam-ngung|thay-doi|"
               r"dieu-chinh|lich-bay)"),
    # 3) Trang chặng bay / sân bay
    ("route", r"(^|/)(domestic-journeys|international-journeys|flight-tickets)/|/from-[^/]+-to-|"
              r"(^|/)ve-may-bay-[^/]+-di-[^/]+$|ve-may-bay-(tu|di|den)-"),
    ("airport_guide", r"travel-guide/san-bay-|/san-bay-quoc-te-|airports?-info|airport-map|cac-san-bay|"
                      r"airports-and-network/airports"),
    # 4) Hội viên & khuyến mãi  (VJ: /ve-may-bay/<tên-chương-trình> còn lại sau route/san-bay là khuyến mãi)
    ("promotion", r"^ve-may-bay/"),
    ("promotion", r"(^|/)(explore/offers|news/khuyen-mai|khuyen-mai|lotusmiles/news-and-promotion|"
                  r"bamboo-club/news-and-offers|offers?|promotions?)(/|$)"),
    ("loyalty", r"(^|/)(lotusmiles|lotusociety|bamboo-club|bbc|skyjoy)(/|$)|point-?(exchange|caculator|calculator)|"
                r"top-up-point|tich-diem|doi-diem"),
    # 5) Chính sách
    ("policy", r"(^|/)(legal|travel-information/(baggage|check-in|special-services|dot|travel-advice|"
               r"airports-transit)|buy-tickets-other-products/fare-conditions|travel-info/|"
               r"(book|booking)/booking-information|quy-dinh-chinh-sach|support/(customer-service-plan|"
               r"special-assistance))"),
    ("policy", r"quy-dinh|dieu-kien|dieu-le|chinh-sach|conditions?-of|fare-rules?|fare-conditions|"
               r"baggage|hanh-ly|phi-va-le-phi|giay-to|necessary-documents|refund|hoan-ve|doi-hoan|huy-ve|"
               r"boi-thuong|quyen-loi|special-services|dich-vu-dac-biet|unaccompanied|pregnan|disabled"),
    # 6) Dịch vụ / hướng dẫn / hỗ trợ
    ("service", r"(^|/)(additional-services|ancillary|book/additional-services|book/bamboo-(and-more|experience)|"
                r"experience/|special-services/|pages/dich-vu-|faq|help-desk|support|contact-us|"
                r"buy-tickets-other-products/|quan-ly-dat-cho|plan-book/(flight-package|lotusociety)|"
                r"everything-you-need-to-fly|explore/flight-schedule)"),
    ("service", r"dich-vu|service|bao-hiem|insurance|suat-an|meal|seat|cho-ngoi|phong-cho|lounge|"
                r"thanh-toan|payment|hoa-don|invoice|huong-dan-dat|check-?in|noi-chuyen|transit|codeshare|"
                r"skyboss|business|deluxe|hang-ve|gift|voucher|taxi|xe-buyt"),
]
# Cẩm nang: tách "thủ tục bay" (hữu ích cho chính sách) với "điểm đến" (gợi ý du lịch)
GUIDE = re.compile(r"(^|/)(plan-book/travel|travel-guide|cam-nang-du-lich|diem-den|explore/destinations?)(/|$)")
_PROC_WORDS = (
    r"hanh-ly|vali|xach-tay|ky-gui|check-?in-(san-bay|online|truc-tuyen|tai-san-bay|tai-quay|kiosk|ve)|"
    r"cach-check-?in|lam-thu-tuc|thu-tuc|giay-to|visa|nhap-canh|xuat-canh|ho-chieu|sac-du-phong|pin-du-phong|"
    r"chat-long|tre-em|em-be|mang-thai|ba-bau|bau|tro-cot|thu-cung|vat-nuoi|noi-chuyen|quy-dinh|can-mang|"
    r"mang-gi|duoc-mang|huong-dan-dat-ve|cach-dat-ve|trang-web-dat-ve|truoc-bao-lau|hoan-ve|doi-ve|boarding|"
    r"the-len-may-bay|lan-dau-di-may-bay|di-may-bay|say-may-bay|u-tai|nguoi-cao-tuoi|khuyet-tat|vneid|"
    r"can-cuoc|cccd|xac-nhan-nhan-than")
# ranh giới: không khớp chuỗi con (vd "shopping" chứa "pin", "dia-diem-check-in" là điểm chụp ảnh)
PROCEDURE = re.compile(rf"(?<![a-z0-9])({_PROC_WORDS})(?![a-z0-9])")
AIRPORT_IN_GUIDE = re.compile(r"(?<![a-z0-9])(san-bay|phong-cho|nha-ga)(?![a-z0-9])")
# Tin tức: giữ thông báo khai thác / thay đổi chính sách / khuyến mãi — còn lại bỏ
# VN: thông báo khai thác / chính sách mới đăng cả ở news-vna lẫn press-release (vd "bộ điều kiện hành lý mới")
NEWS = re.compile(r"(^|/)(vietnam-airlines/press-room/(news[^/]*|press-release)|bamboo-airways/news|bambooairways/news|"
                  r"news/tin-tuc|tin-tuc)(/|$)")
NEWS_NOTICE = re.compile(r"thong-bao|travel-notice|notice|announce[a-z]*|relocat[a-z]*|terminal|check-in|"
                         r"anh-huong|affected|typhoon|suong-mu|chuyen-doi|nha-ga|quay-(lam-)?thu-tuc|doi-quay|"
                         r"lich-bay|tam-ngung|dieu-chinh|thay-doi|schedule-change|vneid|can-cuoc|huy-chuyen|"
                         r"anh-huong-khai-thac|san-bay-moi|codeshare|lien-danh")
NEWS_POLICY = re.compile(r"dieu-kien|quy-dinh|chinh-sach|sua-doi|bo-sung|hanh-ly|baggage|fare|hoan-thue")
# khớp theo ranh giới từ: "giam" đứng riêng từng khớp nhầm "tong-giam-doc", "tang-" khớp "tang-truong"
_B, _E = r"(?<![a-z0-9])", r"(?![a-z0-9])"
NEWS_PROMO = re.compile(rf"{_B}(uu-dai|khuyen-mai|giam-gia|giam-\d+|sale|flash-sale|deal|offers?|tang-(ve|qua|them)|"
                        rf"qua-tang|mien-phi|0-?dong|voucher|combo|ma-giam){_E}")
# tin doanh nghiệp: loại trước khi xét thông báo/chính sách/khuyến mãi
NEWS_CORP = re.compile(rf"{_B}(bo-nhiem|tong-giam-doc|pho-tong-giam-doc|hoi-dong-quan-tri|dai-hoi-co-dong|co-dong|"
                       rf"bao-cao-tai-chinh|loi-nhuan|doanh-thu|tang-truong|ky-ket|hop-tac-chien-luoc|mou|"
                       rf"giai-thuong|vinh-danh|trao-tang|tu-thien|thien-nguyen|ho-tro-dong-bao|cuu-tro|tuyen-dung|nhan-su){_E}")
NOTICE_MAX_AGE_YEARS = 1   # thông báo có năm trong URL cũ hơn mức này → bỏ (vd quy định nhập cảnh COVID 2021)
CURRENT_YEAR = date.today().year
YEAR_IN_PATH = re.compile(r"/(20\d\d)/")
VJ_POST_ID = re.compile(r"-\d{10,}(?=/|$)")          # mã bài VJ cuối đoạn đường dẫn: …-1679390903849
LANG_PREFIX = re.compile(r"^/(vn/vi|vi|vi-vn)(/|$)")

# Từ khoá dự phòng (path + tiêu đề) khi không luật nào ở trên khớp.
# Duyệt theo thứ tự, khớp đầu tiên thắng.
KEYWORD_FALLBACK: list[tuple[str, re.Pattern]] = [(t, re.compile(rf"{_B}({rx}){_E}")) for t, rx in [
    ("travel_tip", r"(huong-dan-)?(lam-)?thu-tuc|visa|nhap-canh|xuat-canh|ho-chieu"),
    ("loyalty", r"skyclub|hoi-vien|khach-hang-than-thiet|member[a-z-]*|familyaccount|enrol[a-z]*"),
    ("policy", r"thu-cung|pet|tre-em|children|kids|bay-mot-minh|hang-ghe|hang-pho-thong[a-z-]*|sinh-trac[a-z-]*|"
               r"dinh-danh"),
    ("promotion", r"uu-dai|khuyen-mai|giam-gia|flash-sale|deal|promo[a-z-]*|gia-re|san-ve|[a-z-]*-offers?|"
                  r"ve(-bay)?-0-dong|0-dong|loc-vang|happy-return|bay-truoc-tra-sau|mo-ban-som"),
    ("airport_guide", r"san-bay-[a-z-]+-dia-chi[a-z-]*"),
    ("service", r"booking|dat-ve|ticket[a-z-]*|ma-dat-cho|feed-?back|lien-he|contact|ngoai-te|doi-tien|travel-safe|"
                r"experience|request-support|call-center|flightschedule[0-9]*|tong-dai[a-z-]*|"
                r"trung-tam-phuc-vu[a-z-]*|phong-ban-ve|dai-ly-ban-ve|dat-cho-cho-doan|khach-hang-doanh-nghiep|"
                r"hang-mien-thue|e-sim|esim|tra-gop|san-bay-va-nha-ga[a-z-]*"),
    ("destination", r"cam-nang[a-z-]*|du-lich|kinh-nghiem|dia-diem|travel-info[a-z-]*|mua-nao-dep|co-gi-choi|"
                    r"an-gi|mon-an|dac-san|hai-san|canh-dep|nghi-duong|cho-dem|nha-hang|quan-ca-phe|di-tich|"
                    r"nha-tho|chua|thi-tran|phuot|tour|bai-bien|ban-cat-cat|mua-nuoc-noi"),
]]


# Thứ tự xét: EARLY_RULES (4 luật loại chắc chắn, thông báo khai thác, trang chặng bay) → tin tức (NEWS_*) →
# cẩm nang (GUIDE) → LATE_RULES (sân bay, khuyến mãi, hội viên, chính sách, dịch vụ) → KEYWORD_FALLBACK.
EARLY_RULES = RULES[:6]
LATE_RULES = RULES[6:]
NEWS_RULES = (("notice", NEWS_NOTICE), ("policy", NEWS_POLICY), ("promotion", NEWS_PROMO))


def classify(adapter: AirlineAdapter, url: str, title: str = "") -> str:
    """Luật riêng của website (adapter.categorize) trước, None → luật chung category_of."""
    return adapter.categorize(url, title) or category_of(url, title)


def category_of(url: str, title: str = "") -> str:
    path = rel_path(url)
    text = f"{path} {_fold(title)}"
    if re.search(DOC_OR_ASSET, path):
        return "exclude"                                  # tài liệu: chỉ giữ link trong trang
    category, from_news = _match_rules(path, text, bool(re.search(DOC, path)))
    if (category == "notice" or from_news) and _too_old(path):   # thông báo / tin có năm trong URL, quá cũ → bỏ
        return "exclude"
    return category


def rel_path(url: str) -> str:
    """Đường dẫn dùng để phân loại + so trùng: bỏ host, tiền tố ngôn ngữ, mã bài VJ; chữ thường, đã giải mã %xx."""
    path = unquote(urlparse(url.strip()).path).lower()
    path = LANG_PREFIX.sub("/", path).strip("/")
    return VJ_POST_ID.sub("", path)


def _fold(text: str) -> str:
    """Tiêu đề → không dấu, nối "-" (để khớp cùng regex với path: "Thông báo" → "thong-bao")."""
    text = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")   # Mn = dấu thanh, dấu mũ
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def _match_rules(path: str, text: str, is_doc: bool) -> tuple[str, bool]:
    """→ (category, có phải mục tin tức không). text = đường dẫn + tiêu đề không dấu."""
    for category, pattern in EARLY_RULES:
        if re.search(pattern, path):
            return category, False
    if NEWS.search(path):
        return _news_category(text), True
    if GUIDE.search(path):
        if AIRPORT_IN_GUIDE.search(text):
            return "airport_guide", False
        return ("travel_tip" if PROCEDURE.search(text) else "destination"), False
    for category, pattern in LATE_RULES:
        target = text if category == "service" else path      # luật dịch vụ xét cả tiêu đề
        if re.search(pattern, target):
            return category, False
    if is_doc:
        return "review", False
    for category, pattern in KEYWORD_FALLBACK:
        if pattern.search(text):
            return category, False
    return "review", False


def _news_category(text: str) -> str:
    """Tin tức: tin doanh nghiệp → bỏ; giữ thông báo / chính sách / khuyến mãi; còn lại bỏ."""
    if NEWS_CORP.search(text):
        return "exclude"
    for category, pattern in NEWS_RULES:
        if pattern.search(text):
            return category
    return "exclude"


def _too_old(path: str) -> bool:
    match = YEAR_IN_PATH.search(f"/{path}/")
    return bool(match) and CURRENT_YEAR - int(match.group(1)) > NOTICE_MAX_AGE_YEARS


def load(code: str, path_jsonl: str | None = None) -> list[dict]:
    with open(path_jsonl or f"{LOG_DIR}/{code}_all.jsonl", encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def origin_of(item: dict) -> str:
    """Nguồn gốc 1 dòng trong {HÃNG}_all.jsonl (crawler ghi 3 loại vào cùng file):
    opened   — trang đã MỞ và hợp lệ (có title/h1; trang 404/soft-404 đã bị loại, không có trong file)
    unopened — chỉ THẤY link (từ sitemap, link trong trang, Wayback/Common Crawl) nhưng CHƯA mở → chưa biết còn sống
    document — file PDF/Word… (crawler không mở)"""
    if item.get("kind") == "document":
        return "document"
    return "opened" if ("title" in item or "h1" in item) else "unopened"


ORIGIN_RANK = {"opened": 0, "document": 1, "unopened": 2}


def _keep_score(item: dict, adapter: AirlineAdapter) -> tuple:
    """Trong các URL trùng nhau, bản nào được giữ (nhỏ hơn = tốt hơn):
    đã mở > tài liệu > chưa mở; đã ở host chuẩn của adapter (VN: www., VJ: newweb.) > host khác; không query;
    URL ngắn hơn. (Trước 11/2026 VJ ưu tiên www — newweb khi đó chỉ trả khung trang; nay www chỉ redirect sang newweb.)"""
    parsed = urlparse(item["url"])
    host = parsed.netloc.lower()
    host_rank = 0 if host == adapter.host else 1
    return ORIGIN_RANK[origin_of(item)], host_rank, bool(parsed.query), len(item["url"]), item["url"]


def canonical_host_url(adapter: AirlineAdapter, url: str) -> str:
    """Chỉ đổi host sang host chuẩn (giữ nguyên scheme, đường dẫn, query) — URL khác của hãng không bị đổi chuỗi."""
    parts = urlsplit(url.strip())
    return urlunsplit(parts._replace(netloc=adapter.canonical_host(parts.netloc.lower())))


def category_rows(code: str, path_jsonl: str | None = None) -> list[dict]:
    """Phân loại toàn bộ URL đã crawl của 1 hãng (trong bộ nhớ, không ghi file).

    Bỏ trùng theo rel_path(): coi là MỘT trang khi chỉ khác host (www / không www / newweb.), tiền tố ngôn ngữ
    (/vn/vi, /vi, /vi-vn), chữ hoa-thường, query string (?…), #…, %-encode, hoặc mã số bài cuối URL của VJ.
    Mỗi nhóm trùng giữ 1 bản theo _keep_score (bản cũ giữ bản ĐẦU TIÊN trong file — file sắp theo chữ cái nên
    "https://newweb…" luôn thắng "https://www…" và link chưa mở có thể thắng trang đã mở), rồi đổi sang host chuẩn."""
    adapter = get_adapter(code)
    items = load(code, path_jsonl)
    best, n_dupes = _dedupe(items, adapter)
    rows = []
    for item in best.values():
        url = canonical_host_url(adapter, item["url"])
        title = item.get("title") or item.get("h1") or ""
        rows.append({"url": url, "category": classify(adapter, url, title), "title": title,
                     "origin": origin_of(item)})
    rows.sort(key=lambda row: row["url"])
    logger.info("[import] %s: %d dòng trong file → %d URL sau khi bỏ %d bản trùng", code, len(items), len(rows),
                n_dupes)
    return rows


def _dedupe(items: list[dict], adapter: AirlineAdapter) -> tuple[dict[str, dict], int]:
    """rel_path → bản được giữ (theo _keep_score); trả kèm số bản trùng đã bỏ."""
    best: dict[str, dict] = {}
    n_dupes = 0
    for item in items:
        if not (item.get("url") or "").strip():
            continue
        key = rel_path(item["url"])
        if key not in best:
            best[key] = item
            continue
        n_dupes += 1
        if _keep_score(item, adapter) < _keep_score(best[key], adapter):
            best[key] = item
    return best, n_dupes


ORDER = ["policy", "service", "travel_tip", "notice", "loyalty", "promotion", "airport_guide", "route",
         "destination", "exclude", "review"]


def summary_table(counts: dict[str, Counter]) -> str:
    codes = list(counts)
    lines = ["category".ljust(14) + "".join(code.rjust(7) for code in codes)]
    lines += [category.ljust(14) + "".join(str(counts[code][category]).rjust(7) for code in codes)
              for category in ORDER]
    return "\n".join(lines)


def export_csv(code: str, rows: list[dict]) -> str:
    os.makedirs(LOG_DIR, exist_ok=True)
    path = f"{LOG_DIR}/{code}_categories.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as file:   # utf-8-sig: Excel mở đúng tiếng Việt
        writer = csv.DictWriter(file, fieldnames=["category", "url", "title"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda row: (row["category"], row["url"])))
    return path


def save_to_db(codes: list[str]) -> dict:
    """Phân loại + upsert vào crawler_urls (dùng importer của pipeline kb)."""
    with Session(engine) as session:
        return import_categories(session, PipelineOptions(airlines=codes))


def run(codes: list[str], csv_out: bool = True, **paths) -> dict[str, Counter]:
    """Phân loại (và xuất CSV nếu csv_out) — giữ cho test/soát tay; lưu DB dùng save_to_db()."""
    summary: dict[str, Counter] = {}
    for code in codes:
        rows = category_rows(code, paths.get(f"{code}_jsonl"))
        if csv_out:
            export_csv(code, rows)
        summary[code] = Counter(row["category"] for row in rows)
    return summary
