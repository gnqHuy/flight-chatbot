"""
Chuẩn hoá + lọc URL. Mọi link (từ sitemap, từ trang, từ API) đều đi qua normalize_url().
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


def normalize_url(raw: str, base: str, cfg: SiteConfig) -> tuple[str, str] | None:
    """Link thô → (URL chuẩn, "page" | "document"), hoặc None nếu bỏ.

    URL chuẩn: https, "x.com" → cfg.canonical_host, không query/fragment, không "/" cuối.
    Bỏ: link ngoài site, không phải tiếng Việt, file tĩnh, trang đăng nhập/thanh toán, trang SEO chặng bay,
    mục cfg.skip_path. Tài liệu (pdf/doc…, mọi link /content/dam/ trừ ảnh/video) được giữ dù nằm ngoài
    tiền tố ngôn ngữ — bước import xếp chúng vào "exclude", link giữ lại trong nội dung trang."""
    raw = (raw or "").strip()
    if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#", "sms:")):
        return None
    try:
        u = urlparse(urljoin(base, raw))
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or host not in cfg.hosts:
        return None
    if host == cfg.canonical_host.removeprefix("www.") or host in cfg.alias_hosts:
        host = cfg.canonical_host                      # bambooairways.com / newweb.vietjetair.com → www.

    path = re.sub(r"/{2,}", "/", u.path).rstrip("/") or "/"
    low = path.lower()
    url = f"https://{host}{path}"
    if DOC_EXT.search(low) or (ASSET_PATH.search(low) and not SKIP_EXT.search(low)):
        return url, "document"
    if not (low + "/").startswith(cfg.path_prefix):
        return None
    if SKIP_EXT.search(low) or SKIP_PATH.search(low) or SEO_PATH.search(low):
        return None
    if cfg.skip_path and re.search(cfg.skip_path, low):
        return None
    return url, "page"


def urls_in_json(obj) -> set[str]:
    """Mọi chuỗi trông như đường dẫn trong JSON trả về từ API (danh sách bài viết của SPA)."""
    out: set[str] = set()
    if isinstance(obj, dict):
        for v in obj.values():
            out |= urls_in_json(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= urls_in_json(v)
    elif isinstance(obj, str):
        s = obj.strip()
        if s.startswith(("http://", "https://", "/")) and " " not in s and len(s) < 500:
            out.add(s)
    return out


LOCALE_IN_PATH = re.compile(r"^/([a-z]{2}(-[a-z]{2})?)(/|$)", re.I)   # /vn/…, /en/…, /vi-vn/…


def localize(url: str, cfg: SiteConfig) -> str | None:
    """URL sitemap không có tiền tố ngôn ngữ (/explore/offers/x) → bản tiếng Việt (/vn/vi/explore/offers/x).
    Ghép sai thì trang 404 lúc crawl và bị loại như bình thường."""
    if not cfg.sitemap_locale_prefix:
        return None
    try:
        u = urlparse(url)
    except ValueError:
        return None
    if (u.hostname or "").lower() not in cfg.hosts or LOCALE_IN_PATH.match(u.path or "/"):
        return None
    cand = f"https://{u.hostname}{cfg.sitemap_locale_prefix.rstrip('/')}{u.path}"
    n = normalize_url(cand, cand, cfg)
    return n[0] if n else None
