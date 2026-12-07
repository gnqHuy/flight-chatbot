"""
scripts/knowledge_base/url_discovery_rules.py — luật THUẦN (không mạng, không DB) của discover: chuẩn hoá URL, khoá bài viết, được phép /
không được phép mở, trạng thái trang (ok / soft404 / empty / error), nhóm và tầng. Đọc / ghi: không.

Nguồn luật: allowlist tiền tố + denylist riêng từng hãng ở dưới; loại trang (category) dùng chung luật của bước import
(steps/importer.classify) → tầng (tier_guess) so được với crawler_urls.
"""
import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from app.services.data_pipeline.airlines.registry import get_adapter
from app.services.data_pipeline.config import CATEGORY_PRIORITY
from app.services.data_pipeline.page_checks import PageStatus, is_blocked, page_status  # noqa: F401 — luật chung với fetcher
from app.services.data_pipeline.steps.importer import classify

HOSTS = {"VN": {"www.vietnamairlines.com", "vietnamairlines.com"},
         "VJ": {"newweb.vietjetair.com", "www.vietjetair.com", "vietjetair.com"},
         "SKYJOY": {"skyjoy.vietjetair.com"}}
# bản khu vực khác (/go/vi, /at/vi, /vi-vn…) bị bỏ; SkyJoy: bản tiếng Việt không có tiền tố, bản Anh ở /en/
PREFIX = {"VN": "/vn/vi", "VJ": "/vi", "SKYJOY": ""}
# SkyJoy = chương trình hội viên của Vietjet (site riêng, WordPress tĩnh) → adapter VJ, mọi trang là loyalty
AIRLINE = {"VN": "VN", "VJ": "VJ", "SKYJOY": "VJ"}
PATH_SAFE_CHARS = "/-._~,&()@!*+=:"                  # ký tự giữ nguyên khi %-encode lại đường dẫn
NOT_PAGE = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|svg|webp|mp4|zip|xml|json|css|js|ico)$", re.I)
ARTICLE_ID = re.compile(r"-(\d{10,})$")              # mã bài VJ ở cuối đoạn đường dẫn
# Loại trang không cần: khuyến mãi đi luồng promo riêng; điểm đến / chặng bay / tuyển dụng… không dùng cho RAG
DENIED_CATEGORIES = {"promotion", "destination", "route", "exclude"}

ALLOW = {
    "VN": re.compile(
        r"^(travel-information|help-desk|support|legal|buy-tickets-other-products|additional-services|special-services|"
        r"experience|lotusmiles|ticket-purchase-contact|quan-ly-dat-cho|ticket|book-menu|ancillary|mua-ve|"
        r"useful-information|travel-alerts|familyaccount|feed-back|flightschedule|sites|"
        r"plan-book/(travel/travel-guide|lotusociety|flight-package/fare-types-ibe|"
        r"flight-package/special-deals/.*cac-loai-gia-ve-dac-biet))(/|$)"),
    "VJ": re.compile(r"^(faq|pages|insurance|e-sim|e-visa|currency-exchange|news/(khuyen-cao-di-chuyen|cam-nang-du-lich|"
                     r"thong-tin-dat-cho|thong-tin-chuyen-bay)[^/]*)(/|$)"),
    # chỉ thể lệ / quyền lợi hạng thẻ / FAQ — tin khuyến mãi, đối tác, game bỏ
    "SKYJOY": re.compile(r"^(terms-conditions|dieu-khoan|dieu-kien|quy-dinh|chuong-trinh-khach|gioi-thieu-ve-skyjoy|"
                         r"vietjet-ffp|gold-plus|membership-pass|skyjoy-passport|mua-skypoint|huong-dan-su-dung|"
                         r"vietject-booking-terms|chinh-sach|faq|hoi-dap|cau-hoi|hang-the|hang-hoi-vien|quyen-loi)"),
}
DENY = {
    "VN": re.compile(r"pacific|news-and-promotion|uu-dai-lotusmiles|quang-cao|/404$|"
                     r"(^|/)(login|logout|payment|checkout)(/|$)"),
    "VJ": re.compile(r"pacific|thai-?vietjet|vietjet-thai-lan|/404$|tuyen-dung|co-hoi-tro-thanh|(^|/)test-|"
                     r"covid|rt-pcr|xet-nghiem|quang-cao-cung|(^|/)ve-chung-toi|power-pass|holidays"),
    "SKYJOY": re.compile(r"^en(/|$)|backup|-bk$|uat|maintenance|doanh-nghiep|galaxy-pay|vinclub|feed"),
}
# Mục của bài trong sitemap List được giữ; mục khác (tin-tuc, khuyen-mai, dai-ly, diem-den…) bỏ cả bản phẳng /pages/
KEPT_SECTIONS = ("khuyen-cao-di-chuyen", "cam-nang-du-lich", "thong-tin-dat-cho", "thong-tin-chuyen-bay")


# ── URL ───────────────────────────────────────────────────────────────────────────────────────────────────────

def normalize(code: str, raw: str, base: str = "") -> str | None:
    """URL trang của hãng ở bản tiếng Việt chuẩn; link ngoài hãng / khác bản / tài liệu → None.
    Bỏ #…, ?…, "/" cuối, "//", ".html"; host chuẩn (VJ: newweb); %-encode thống nhất."""
    raw = (raw or "").strip()
    if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#", "sms:")):
        return None
    try:
        parts = urlsplit(urljoin(base, raw))
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.netloc.lower() not in HOSTS[code]:
        return None
    path = re.sub(r"/{2,}", "/", unquote(parts.path)).rstrip("/")
    path = re.sub(r"\.html$", "", path, flags=re.I)
    if NOT_PAGE.search(path) or not _has_prefix(code, path):
        return None
    host = get_adapter(AIRLINE[code]).canonical_host(parts.netloc.lower())
    return urlunsplit(("https", host, quote(path, safe=PATH_SAFE_CHARS), "", ""))


def _has_prefix(code: str, path: str) -> bool:
    prefix = PREFIX[code]
    return path.lower() == prefix or path.lower().startswith(prefix + "/")


def rel_path(code: str, url: str) -> str:
    """Đường dẫn sau tiền tố ngôn ngữ, chữ thường, đã giải mã; giữ mã bài."""
    return unquote(urlsplit(url).path)[len(PREFIX[code]):].strip("/").lower()


def article_key(code: str, url: str) -> str:
    """Khoá 1 bài: VJ theo mã bài (cùng bài nằm ở /pages/x-ID, /pages/mục-…/x-ID, /news/cam-nang…/x-ID);
    VN theo đường dẫn chữ thường (AEM phân biệt hoa thường nhưng là cùng 1 trang)."""
    path = rel_path(code, url)
    match = ARTICLE_ID.search(path) if code == "VJ" else None
    return match.group(1) if match else path


def denied_reason(code: str, url: str) -> str | None:
    """Lý do KHÔNG mở URL (đã chuẩn hoá); None = được mở."""
    path = rel_path(code, url)
    if not ALLOW[code].search(path):
        return "ngoài allowlist"
    if DENY[code].search(path):
        return "denylist"
    category, _ = category_and_tier(code, url)
    if category in DENIED_CATEGORIES:
        return f"loại {category}"
    return None


def sitemap_sections(list_urls: list[str]) -> dict[str, str]:
    """Sitemap List của VJ (/vi/news/<mục>/<bài>): khoá bài → tên đoạn mục (còn mã)."""
    sections = {}
    for url in list_urls:
        parts = rel_path("VJ", url).split("/")
        if len(parts) >= 3 and parts[0] == "news":
            sections[article_key("VJ", url)] = parts[1]
    return sections


def keep_sitemap_page(url: str, sections: dict[str, str]) -> bool:
    """Mỗi bài tin VJ cũng có bản phẳng /pages/<slug>-<mã> trong sitemap → tra mục thật bằng mã bài: bài thuộc tin tức /
    khuyến mãi / đại lý… bỏ; không thuộc mục nào = trang tĩnh. Bài cẩm nang phân loại theo URL ĐẦY ĐỦ ở mục (bản phẳng
    không có tên mục → luật phân loại nhầm bài điểm đến thành dịch vụ)."""
    section = sections.get(article_key("VJ", url))
    if section is None:
        return denied_reason("VJ", url) is None
    if not section.startswith(KEPT_SECTIONS):
        return False
    return denied_reason("VJ", url.replace("/pages/", f"/news/{section}/")) is None


# ── nhóm / tầng ───────────────────────────────────────────────────────────────────────────────────────────────

def group_of(code: str, url: str) -> str:
    """Nhóm đường dẫn để báo cáo (bỏ mã bài VJ)."""
    parts = [ARTICLE_ID.sub("", part) for part in rel_path(code, url).split("/")]
    head = parts[0] or "(trang chủ)"
    if code == "SKYJOY":
        return "skyjoy"
    second = parts[1] if len(parts) > 1 else ""
    if code == "VN":
        if head in ("travel-information", "plan-book") and second:
            return f"{head}/{second}"
        if head == "buy-tickets-other-products" and second == "fare-conditions":
            return "fare-conditions"
        if head == "support" and second == "faq":
            return "support/faq"
        return head
    if head == "news" and second:
        return f"news/{second}"
    if head == "pages" and len(parts) > 2:
        return f"pages/{second}"
    return head


def category_and_tier(code: str, url: str, title: str = "") -> tuple[str, int]:
    category = "loyalty" if code == "SKYJOY" else classify(get_adapter(code), url, title)
    return category, CATEGORY_PRIORITY.get(category, 9)
