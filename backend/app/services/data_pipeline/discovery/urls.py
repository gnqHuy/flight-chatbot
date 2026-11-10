"""
Chuẩn hoá + lọc URL. Mọi link (từ sitemap, từ trang, từ API) đều đi qua normalize_url().
Hàm thuần (không mạng, không DB); dùng ở discover.py (crawl), promo_lists.py (link khuyến mãi).
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from .sites import SiteConfig

DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)
# kho tài nguyên AEM của VN: biểu phí, điều lệ… (có khi không có đuôi file) → coi là tài liệu, trừ ảnh/video
ASSET_PATH = re.compile(r"(^|/)content/dam/", re.I)
SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|svg|webp|avif|ico|css|js|map|woff2?|ttf|eot|"
                      r"mp4|mp3|webm|zip|rar|json|xml|txt|rss)$", re.I)
# đăng nhập, thanh toán, đặt vé
SKIP_PATH = re.compile(r"/(login|logout|dang-nhap|dang-ky|register|sign-?in|sign-?up|payment|checkout|"
                       r"cart|my-account|my-profile[^/]*|booking-engine|select-flight)(/|$)", re.I)
# hàng nghìn trang SEO chặng bay / vé máy bay A–B: không có chính sách.
# GIỮ chặng nội địa QH (domestic-journeys/from-x-to-y) → categorize xếp loại "route" (dùng kèm kết quả tìm vé).
SEO_PATH = re.compile(r"ve-may-bay-(tu|di|den|gia-re-di|gia-re-tu)-|(?<!domestic-journeys)/from-[^/]+-to-|"
                      r"/flights?-(to|from)-|international-journeys/|/explore/destinations?/|/our-fleets?|"
                      r"/sitemap/|chuyen-bay-(tu|di|den)-|/ve-may-bay/ve-may-bay-[^/]+-di-[^/]+$|"
                      r"/ve-may-bay/san-bay-", re.I)
NOT_LINKS = ("javascript:", "mailto:", "tel:", "data:", "#", "sms:")
LOCALE_IN_PATH = re.compile(r"^/([a-z]{2}(-[a-z]{2})?)(/|$)", re.I)   # /vn/…, /en/…, /vi-vn/…
JSON_URL_MAX_CHARS = 500             # chuỗi dài hơn trong JSON không phải đường dẫn (nội dung bài…)


def normalize_url(raw: str, base: str, cfg: SiteConfig) -> tuple[str, str] | None:
    """Link thô → (URL chuẩn, "page" | "document"), hoặc None nếu bỏ.

    URL chuẩn: https, "x.com" → cfg.canonical_host, không query/fragment, không "/" cuối.
    Bỏ: link ngoài site, không phải tiếng Việt, file tĩnh, trang đăng nhập/thanh toán, trang SEO chặng bay,
    mục cfg.skip_path. Tài liệu (pdf/doc…, mọi link /content/dam/ trừ ảnh/video) được giữ dù nằm ngoài
    tiền tố ngôn ngữ — bước import xếp chúng vào "exclude", link giữ lại trong nội dung trang."""
    raw = (raw or "").strip()
    if not raw or raw.startswith(NOT_LINKS):
        return None
    try:
        parsed = urlparse(urljoin(base, raw))
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in cfg.hosts:
        return None
    if host == cfg.canonical_host.removeprefix("www.") or host in cfg.alias_hosts:
        host = cfg.canonical_host                      # bambooairways.com / newweb.vietjetair.com → www.

    path = re.sub(r"/{2,}", "/", parsed.path).rstrip("/") or "/"
    lower = path.lower()
    url = f"https://{host}{path}"
    if DOC_EXT.search(lower) or (ASSET_PATH.search(lower) and not SKIP_EXT.search(lower)):
        return url, "document"
    if not (lower + "/").startswith(cfg.path_prefix):
        return None
    if SKIP_EXT.search(lower) or SKIP_PATH.search(lower) or SEO_PATH.search(lower):
        return None
    if cfg.skip_path and re.search(cfg.skip_path, lower):
        return None
    return url, "page"


def urls_in_json(obj) -> set[str]:
    """Mọi chuỗi trông như đường dẫn trong JSON trả về từ API (danh sách bài viết của SPA)."""
    found: set[str] = set()
    if isinstance(obj, dict):
        for value in obj.values():
            found |= urls_in_json(value)
    elif isinstance(obj, list):
        for value in obj:
            found |= urls_in_json(value)
    elif isinstance(obj, str):
        text = obj.strip()
        looks_like_path = text.startswith(("http://", "https://", "/")) and " " not in text
        if looks_like_path and len(text) < JSON_URL_MAX_CHARS:
            found.add(text)
    return found


def localize(url: str, cfg: SiteConfig) -> str | None:
    """URL sitemap không có tiền tố ngôn ngữ (/explore/offers/x) → bản tiếng Việt (/vn/vi/explore/offers/x).
    Ghép sai thì trang 404 lúc crawl và bị loại như bình thường."""
    if not cfg.sitemap_locale_prefix:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if (parsed.hostname or "").lower() not in cfg.hosts or LOCALE_IN_PATH.match(parsed.path or "/"):
        return None
    candidate = f"https://{parsed.hostname}{cfg.sitemap_locale_prefix.rstrip('/')}{parsed.path}"
    normalized = normalize_url(candidate, candidate, cfg)
    return normalized[0] if normalized else None
