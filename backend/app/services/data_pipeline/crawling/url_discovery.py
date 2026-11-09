"""
services/data_pipeline/crawling/url_discovery.py

URL discovery cho website hãng bay (VN, QH, VJ) — thay cho bản "3 tầng" cũ.

Gộp nhiều NGUỒN URL rồi crawl BFS có ưu tiên bằng Playwright:

  1. Seeds cấu hình sẵn (trang chủ, HTML sitemap, các hub chính sách/khuyến mãi)
  2. XML sitemap (robots.txt → Sitemap:, /sitemap.xml, sitemap index đệ quy)
  3. Kho lưu trữ web: Wayback Machine CDX + Common Crawl index
     → cứu cánh cho VJ (SPA, không sitemap, URL không theo quy tắc)
  4. Playwright crawl từng trang, lấy link từ:
       - DOM sau render: href, data-href, data-url, routerlink, onclick="location=..."
       - JSON của mọi XHR/fetch (bài viết, khuyến mãi load qua API)
       - Regex trên HTML/script (Next/Nuxt state, JSON nhúng, link trong rich-text)
     và chủ động "mở" nội dung ẩn:
       - cuộn infinite scroll, bấm "Xem thêm", bấm tab, bấm nút trang tiếp
       - REPLAY API phân trang: phát hiện request có page/pageIndex/skip/offset,
         tự gọi lại với trang 2, 3, ... cho tới khi hết dữ liệu mới

Kết quả: list[dict] {url, category, title, kind, depth, source}
  kind = "page" | "document" (PDF/DOC — điều lệ vận chuyển, biểu phí... rất giá trị cho RAG)
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip
import html
import json
import logging
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"}
LOG_DIR = "crawler_logs"


# ── Cấu hình từng hãng ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SiteConfig:
    code: str
    hosts: frozenset[str]            # netloc được chấp nhận
    path_prefixes: tuple[str, ...]   # chỉ giữ URL tiếng Việt
    seeds: tuple[str, ...]
    root_selector: str | None = None # selector chờ SPA render xong
    max_pages: int = 2500            # ngân sách trang mở bằng Playwright (chế độ full)
    fast_max_pages: int = 150        # ngân sách trang mở bằng Playwright (chế độ fast — chỉ trang danh sách)
    max_depth: int = 8
    concurrency: int = 6
    hub_max_segments: int = 2       # path ≤ N đoạn (sau prefix) coi là trang danh sách → mở rộng
    use_archives: bool = True
    delay_ms: int = 300              # lịch sự với server
    # "browser": mở mọi trang bằng Playwright (SPA như VJ)
    # "auto": tải HTML tĩnh bằng HTTP trước (~0.5 s/trang); chỉ dùng trình duyệt cho trang danh sách
    #         (cần bấm Xem thêm/tab/phân trang) hoặc trang render bằng JS
    render: str = "browser"
    # Bỏ cả một mục không có giá trị cho RAG (regex trên path), trừ URL khớp keep_path
    exclude_path: str | None = None
    keep_path: str | None = None
    # Sitemap chỉ liệt kê bản mặc định (tiếng Anh, không tiền tố) → thử bản tiếng Việt bằng cách
    # ghép tiền tố này vào trước path (vd QH: /explore/offers/x → /vn/vi/explore/offers/x).
    # URL ghép sai sẽ 404 và bị loại như bình thường.
    sitemap_locale_prefix: str | None = None


SITES: dict[str, SiteConfig] = {
    "VN": SiteConfig(
        code="VN",
        hosts=frozenset({"www.vietnamairlines.com", "vietnamairlines.com"}),
        # Nội dung chính sách nằm ở /vn/vi/. /vi-vn/ chỉ là hệ trang SEO chặng bay (flights-from-...) → không lấy.
        path_prefixes=("/vn/vi/",),
        seeds=(
            "https://www.vietnamairlines.com/vn/vi/sitemap",
            "https://www.vietnamairlines.com/vn/vi",
            "https://www.vietnamairlines.com/vn/vi/plan-book/travel/travel-guide",
        ),
        concurrency=3,      # site có tường lửa (WAF): mở quá dồn dập sẽ bị chặn
        delay_ms=800,
        render="auto",      # /vn/vi/ là HTML tĩnh
        # /vn/vi/vietnam-airlines/...: tin doanh nghiệp, giới thiệu công ty, cổ đông → bỏ, trừ tin khuyến mãi
        exclude_path=r"^/vn/vi/vietnam-airlines(/|$)",
        keep_path=r"khuyen-mai|uu-dai|promotion|promo|offer|deal|sale|voucher|giam-gia|qua-tang",
    ),
    "QH": SiteConfig(
        code="QH",
        hosts=frozenset({"www.bambooairways.com", "bambooairways.com"}),
        path_prefixes=("/vn/vi/",),
        seeds=(
            "https://www.bambooairways.com/vn/vi/sitemap",
            "https://www.bambooairways.com/vn/vi",
        ),
        render="auto",
        sitemap_locale_prefix="/vn/vi",
    ),
    "VJ": SiteConfig(
        code="VJ",
        # VJ đang chạy song song www và newweb → chấp nhận cả hai
        hosts=frozenset({"www.vietjetair.com", "vietjetair.com", "newweb.vietjetair.com"}),
        path_prefixes=("/vi/",),
        seeds=(
            "https://www.vietjetair.com/vi",
            "https://newweb.vietjetair.com/vi",
        ),
        root_selector="#root",
    ),
}


# ── Lọc & chuẩn hoá URL ───────────────────────────────────────────────────────

SKIP_EXT = re.compile(
    r"\.(jpe?g|png|gif|svg|webp|avif|ico|bmp|css|js|mjs|map|woff2?|ttf|otf|eot|"
    r"mp4|mp3|webm|avi|mov|zip|rar|7z|json|xml|txt|rss)$", re.I)
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)
SKIP_PATH = re.compile(
    r"/(login|logout|dang-nhap|dang-ky|register|sign-?in|sign-?up|payment|checkout|"
    r"cart|my-account|my-profile[^/]*|booking-engine|select-flight)(/|$)", re.I)
# Trang SEO chặng bay / điểm đến: hàng nghìn trang, không có chính sách → không crawl
SEO_PATH = re.compile(
    r"(ve-may-bay-(tu|di|den|gia-re-di|gia-re-tu)-|/from-[^/]+-to-|/flights?-(to|from)-|"
    r"domestic-journeys/|international-journeys/|/explore/destinations?/|/our-fleets?|"
    r"/sitemap/|chuyen-bay-(tu|di|den)-|/flights?-(from|to)$|"
    # VJ: /ve-may-bay/ve-may-bay-<A>-di-<B> (~4.000 trang chặng) và /ve-may-bay/san-bay-quoc-te-*
    r"/ve-may-bay/ve-may-bay-[^/]+-di-[^/]+$|/ve-may-bay/san-bay-)", re.I)
TRACKING_PARAM = re.compile(r"^(utm_.*|fbclid|gclid|gad_source|_ga|_gl|mc_.*|ref|cid)$", re.I)
MAX_QUERY_VARIANTS_PER_PATH = 15   # chặn bẫy filter/sort vô hạn

PRIORITY_RULES = [(re.compile(p, re.I), w) for p, w in [
    (r"hanh-ly|baggage|luggage", 10),
    (r"khuyen-mai|uu-dai|promotion|promo|offer|deal|sale|voucher", 10),
    (r"dieu-kien|dieu-le|condition|chinh-sach|policy|quy-dinh|regulation|terms|fare-rule", 9),
    (r"hoan|doi-ve|huy|refund|change|cancel", 9),
    (r"check-?in|lam-thu-tuc|thu-tuc", 8),
    (r"faq|hoi-dap|cau-hoi|ho-tro|support|help|lien-he|contact", 8),
    (r"lotusmiles|bamboo-?club|skyjoy|tich-diem|dam-thuong|hoi-vien|loyalty", 7),
    (r"dich-vu|service|special|tre-em|infant|thu-cung|pet|wheelchair|xe-lan", 7),
    (r"cam-nang|travel|guide|visa|giay-to|document|huong-dan", 6),
    (r"hang-ghe|skyboss|business|premium|suat-an|meal|wifi|lounge|phong-cho", 5),
    (r"tin-tuc|news|press|bao-chi|tuyen-dung|career|investor|co-dong|nha-dau-tu", -6),
]]


def normalize_url(raw: str, base: str, cfg: SiteConfig) -> tuple[str, str] | None:
    """Trả về (url_chuẩn, kind) hoặc None nếu loại. kind ∈ {"page","document"}."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#", "sms:")):
        return None
    try:
        u = urlparse(urljoin(base, raw))
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    host = u.netloc.lower().split("@")[-1].split(":")[0]
    if host not in cfg.hosts:
        return None
    if f"www.{host}" in cfg.hosts:
        host = f"www.{host}"  # bambooairways.com ≡ www.bambooairways.com → 1 URL, không crawl/lưu 2 lần

    path = re.sub(r"/{2,}", "/", u.path) or "/"
    if path != "/":
        path = path.rstrip("/")
    low = path.lower()

    if DOC_EXT.search(low):
        kind = "document"
    else:
        kind = "page"
        if SKIP_EXT.search(low) or SKIP_PATH.search(low) or SEO_PATH.search(low):
            return None
        if not any(low == p.rstrip("/") or low.startswith(p) for p in cfg.path_prefixes):
            return None
        if cfg.exclude_path and re.search(cfg.exclude_path, low) and not (
                cfg.keep_path and re.search(cfg.keep_path, low)):
            return None

    params = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=False)
              if not TRACKING_PARAM.match(k)]
    query = urlencode(sorted(params))
    return urlunparse(("https", host, path, "", query, "")), kind


def url_priority(url: str, depth: int) -> int:
    path = urlparse(url).path
    return sum(w for rx, w in PRIORITY_RULES if rx.search(path)) - depth


# ── Trích URL từ text / JSON ──────────────────────────────────────────────────

_URL_IN_TEXT = re.compile(
    r"""(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}(?:/[^\s"'<>\\)\]}`]*)?"""
    r"""|["'`](/[A-Za-z0-9][^"'`\s<>]{1,300})["'`]""",
    re.I,
)


def extract_urls_from_text(text: str, base: str) -> set[str]:
    """Bắt URL tuyệt đối + đường dẫn tương đối nằm trong chuỗi (script, JSON, rich text)."""
    text = (text.replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
                .replace("&amp;", "&"))
    out = set()
    for m in _URL_IN_TEXT.finditer(text):
        raw = m.group(1) or m.group(0)
        out.add(urljoin(base, raw))
    return out


def extract_urls_from_json(obj, base: str) -> set[str]:
    out: set[str] = set()

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and 1 < len(x) < 20000:
            s = x.strip()
            if s.startswith(("http://", "https://", "//", "/")) and " " not in s[:200]:
                out.add(urljoin(base, s))
            elif "href" in s or "http" in s:          # HTML rich-text trong CMS
                out.update(extract_urls_from_text(s, base))

    walk(obj)
    return out


SOFT_404 = re.compile(
    r"\b404\b|không tìm thấy|khong tim thay|page not found|not found|"
    r"trang (bạn|quý khách) (tìm|yêu cầu).{0,30}không tồn tại|đã bị xóa|no longer available", re.I)


def is_soft_404(title: str, h1: str, text_len: int) -> bool:
    head = f"{title} | {h1}"
    return bool(SOFT_404.search(head)) or text_len < 80


# ── Nguồn 2: XML sitemap ──────────────────────────────────────────────────────

def _get(url: str, timeout: int = 30) -> requests.Response | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        return r if r.status_code == 200 else None
    except requests.RequestException as e:
        logger.debug(f"[discovery] GET fail {url}: {e}")
        return None


_LOC_RE = re.compile(r"<(?:\w+:)?loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</(?:\w+:)?loc>", re.S | re.I)
_ALT_RE = re.compile(r"<(?:\w+:)?link[^>]*rel=[\"']alternate[\"'][^>]*href=[\"']([^\"']+)[\"']", re.I)


def explain_rejects(urls: set[str], cfg: SiteConfig, sample: int = 8) -> str:
    """Thống kê vì sao URL sitemap bị loại — để chỉnh path_prefixes/bộ lọc cho đúng."""
    reasons, examples = Counter(), {}
    for u in urls:
        try:
            pu = urlparse(u)
        except ValueError:
            reasons["parse_error"] += 1
            continue
        host = (pu.hostname or "").lower()
        path = pu.path.lower()
        if host not in cfg.hosts:
            r = f"host:{host or '?'}"
        elif SEO_PATH.search(path):
            r = "seo"
        elif SKIP_EXT.search(path) or SKIP_PATH.search(path):
            r = "ext/skip"
        elif not any(path == x.rstrip("/") or path.startswith(x) for x in cfg.path_prefixes):
            r = "prefix:/" + "/".join([x for x in path.split("/") if x][:2])
        else:
            continue
        reasons[r] += 1
        examples.setdefault(r, u)
    top = reasons.most_common(sample)
    return "; ".join(f"{r}={n} (vd {examples[r][:90]})" for r, n in top)


def _parse_sitemap(sm: str) -> tuple[list[str], list[str]] | None:
    """Tải 1 file sitemap → (sitemap con, URL trang). None nếu lỗi."""
    r = _get(sm, timeout=15)
    if not r:
        return None
    body = r.content
    if sm.endswith(".gz") or body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except OSError:
            return None
    text = body.decode("utf-8", errors="ignore")
    if "<loc" not in text:
        return None
    maps, pages = [], []
    for loc in _LOC_RE.findall(text):
        loc = html.unescape(loc).strip()
        (maps if re.search(r"\.xml(\.gz)?($|\?)", loc, re.I) else pages).append(loc)
    # <xhtml:link rel="alternate" hreflang="vi" href="..."> — bản tiếng Việt thường chỉ nằm ở đây
    pages += [html.unescape(h).strip() for h in _ALT_RE.findall(text)]
    return maps, pages


def xml_sitemap_urls(cfg: SiteConfig, max_files: int = 3000, budget_s: int = 300,
                     workers: int = 8, use_cache: bool = False) -> set[str]:
    """Đọc sitemap XML: tải song song theo từng tầng, in tiến độ, dừng khi hết thời gian/số file.
    Kết quả được lưu cache → lần --resume sau dùng lại, không tải lại."""
    cache = f"{LOG_DIR}/{cfg.code}_sitemap_urls.json"
    if use_cache and os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            found = set(json.load(f))
        logger.info(f"[discovery] {cfg.code}: XML sitemap → {len(found)} URLs (dùng cache, không tải lại)")
        return found

    found, seen = set(), set()
    level = []
    for host in sorted(cfg.hosts):
        r = _get(f"https://{host}/robots.txt", timeout=15)
        if r:
            level += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text)
        level += [f"https://{host}/sitemap.xml", f"https://{host}/sitemap_index.xml"]

    vi_first = re.compile(r"(/vi\b|[-_/]vi[-_.]|vi-vn|/vn/vi)", re.I)
    t0, done, ok, stopped, skipped = time.monotonic(), 0, 0, "", 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while level and not stopped:
            # sitemap tiếng Việt trước; bỏ trùng; cắt theo trần số file
            cand = sorted({u for u in level if u not in seen}, key=lambda u: not vi_first.search(u))
            batch = cand[: max(0, max_files - len(seen))]
            skipped += len(cand) - len(batch)
            seen.update(batch)
            level = []
            futs = {pool.submit(_parse_sitemap, u): u for u in batch}
            for fut in as_completed(futs):
                done += 1
                res = fut.result()
                if res:
                    ok += 1
                    level += res[0]
                    found.update(res[1])
                if done % 100 == 0:
                    logger.info(f"[discovery] {cfg.code}: sitemap đã đọc {done} file ({ok} có dữ liệu), "
                                f"{len(found)} URL, {time.monotonic() - t0:.0f}s")
                if time.monotonic() - t0 > budget_s and not stopped:
                    stopped = f"hết {budget_s}s"
                    for f in futs:
                        f.cancel()
            if not stopped and skipped:
                stopped = f"chạm trần {max_files} file"
    logger.info(f"[discovery] {cfg.code}: XML sitemap → {len(found)} URLs ({done} files, {ok} có dữ liệu, "
                f"{time.monotonic() - t0:.0f}s)")
    left = skipped + len(set(level) - seen)
    if stopped:
        logger.warning(f"[discovery] {cfg.code}: dừng đọc sitemap ({stopped}), còn ~{left} file chưa đọc")
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(sorted(found), f, ensure_ascii=False)
    return found


def localize_sitemap_urls(urls: set[str], cfg: SiteConfig) -> set[str]:
    """URL sitemap bị loại vì sai tiền tố ngôn ngữ → thử bản cfg.sitemap_locale_prefix + path."""
    if not cfg.sitemap_locale_prefix:
        return set()
    pre = cfg.sitemap_locale_prefix.rstrip("/")
    has_locale = re.compile(r"^/([a-z]{2}(-[a-z]{2})?)(/|$)", re.I)  # /vn/…, /en/…, /vi-vn/…
    out = set()
    for u in urls:
        if normalize_url(u, u, cfg):
            continue  # đã hợp lệ sẵn
        try:
            pu = urlparse(u)
        except ValueError:
            continue
        if pu.netloc.lower() not in cfg.hosts or has_locale.match(pu.path or "/"):
            continue
        cand = f"{pu.scheme or 'https'}://{pu.netloc}{pre}{pu.path}"
        if normalize_url(cand, cand, cfg):
            out.add(cand)
    return out


# ── Nguồn 3: kho lưu trữ web ──────────────────────────────────────────────────

def _archive_get(name: str, url: str, params: dict, timeout: int = 180, tries: int = 4) -> requests.Response | None:
    """GET có thử lại: Wayback/Common Crawl hay trả 429/503 hoặc timeout khi bị gọi dồn dập."""
    for attempt in range(1, tries + 1):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code == 404:          # Common Crawl: index không có bản ghi nào cho prefix này
                return None
            if r.status_code == 429:
                # Đang bị giới hạn: thử lại ngay chỉ kéo dài thời gian bị chặn → dừng, để lần sau
                logger.warning(f"[discovery] {name}: HTTP 429 — IP đang bị giới hạn. Bỏ qua lần này; "
                               f"đợi một lúc (thường cỡ 1 giờ) rồi chạy lại với --archive-only.")
                return None
            reason = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            reason = type(e).__name__
        if attempt < tries:
            wait = 10 * 3 ** (attempt - 1)    # 10s, 30s, 90s
            logger.warning(f"[discovery] {name}: {reason} — thử lại sau {wait}s ({attempt}/{tries - 1})")
            time.sleep(wait)
        else:
            logger.warning(f"[discovery] {name}: {reason} — bỏ qua sau {tries} lần thử")
    return None


def wayback_urls(cfg: SiteConfig, limit: int = 100000) -> set[str]:
    found = set()
    for host in cfg.hosts:
        if host.count(".") < 2 and f"www.{host}" in cfg.hosts:
            continue  # www.x.com và x.com trùng nhau trên Wayback
        for prefix in cfg.path_prefixes:
            r = _archive_get(f"Wayback {host}{prefix}", "https://web.archive.org/cdx/search/cdx", {
                "url": f"{host}{prefix}*", "output": "json", "fl": "original",
                "filter": "statuscode:200", "collapse": "urlkey", "limit": str(limit)}, timeout=300)
            if not r or not r.text.strip():
                continue
            try:
                found.update(row[0] for row in r.json()[1:])
            except (ValueError, IndexError) as e:
                logger.warning(f"[discovery] Wayback trả dữ liệu lỗi: {e}")
    logger.info(f"[discovery] {cfg.code}: Wayback → {len(found)} URLs")
    return found


def commoncrawl_urls(cfg: SiteConfig, n_indexes: int = 3) -> set[str]:
    found = set()
    r = _archive_get("Common Crawl collinfo", "https://index.commoncrawl.org/collinfo.json", {}, timeout=60)
    if not r:
        return found
    hosts = [h for h in cfg.hosts if not (h.count(".") < 2 and f"www.{h}" in cfg.hosts)]
    failed_in_a_row = 0
    for c in r.json()[:n_indexes]:
        if failed_in_a_row >= 2:
            logger.warning("[discovery] Common Crawl quá tải liên tục — bỏ qua các chỉ mục còn lại")
            break
        index_ok = False
        for host in hosts:
            for prefix in cfg.path_prefixes:
                resp = _archive_get(f"Common Crawl {c.get('id')} {host}{prefix}", c["cdx-api"], {
                    "url": f"{host}{prefix}*", "output": "json", "fl": "url,status", "filter": "status:200"},
                    timeout=120, tries=2)
                if not resp:
                    continue
                index_ok = True
                for line in resp.text.splitlines():
                    try:
                        found.add(json.loads(line)["url"])
                    except (ValueError, KeyError):
                        pass
        failed_in_a_row = 0 if index_ok else failed_in_a_row + 1
    logger.info(f"[discovery] {cfg.code}: Common Crawl → {len(found)} URLs")
    return found


def cached_archive_urls(cfg: SiteConfig) -> set[str]:
    path = f"{LOG_DIR}/{cfg.code}_archive.json"
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        urls = set(json.load(f))
    logger.info(f"[discovery] {cfg.code}: dùng {len(urls)} URL kho lưu trữ đã lưu (không gọi Wayback)")
    return urls


def archive_urls(cfg: SiteConfig) -> set[str]:
    """Wayback + Common Crawl, GỘP với kết quả đã lưu các lần trước (crawler_logs/{code}_archive.json).
    Kho lưu trữ chỉ tăng thêm theo thời gian, nên lần nào dịch vụ lỗi/giới hạn vẫn còn kết quả cũ."""
    path = f"{LOG_DIR}/{cfg.code}_archive.json"
    cached: set[str] = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cached = set(json.load(f))
    def save(urls: set[str]) -> None:
        os.makedirs(LOG_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sorted(urls), f, ensure_ascii=False)
        os.replace(tmp, path)

    fresh = wayback_urls(cfg)
    if fresh - cached:
        save(cached | fresh)          # lưu NGAY: Ctrl+C lúc đang chờ Common Crawl không mất kết quả Wayback
    fresh |= commoncrawl_urls(cfg)
    merged = cached | fresh
    if fresh - cached:
        save(merged)
    logger.info(f"[discovery] {cfg.code}: kho lưu trữ → {len(merged)} URLs "
                f"({len(fresh)} lấy lần này, {len(cached)} đã lưu từ trước)")
    return merged


# ── Nguồn 4: Playwright crawler ───────────────────────────────────────────────

DOM_LINKS_JS = r"""() => {
  const out = new Set();
  const attrs = ['href','data-href','data-url','data-link','data-path','data-redirect',
                 'routerlink','ng-href','to','action'];
  for (const el of document.querySelectorAll('*')) {
    for (const a of attrs) { const v = el.getAttribute(a); if (v) out.add(v); }
    const oc = el.getAttribute('onclick');
    if (oc) for (const m of oc.matchAll(/['"`]((?:https?:\/\/|\/)[^'"`\s]+)['"`]/g)) out.add(m[1]);
  }
  return [...out];
}"""

LOAD_MORE_TEXT = re.compile(
    r"^\s*(xem thêm|tải thêm|hiển thị thêm|xem tất cả|load more|show more|see more|view more|view all)\b",
    re.I)
NEXT_TEXT = re.compile(r"^\s*(›|»|>|tiếp|trang sau|sau|next)\s*$", re.I)
CLICKABLE = "button, a, [role=button], [role=tab], li, span, div[class*=page]"
PAGING_KEY = re.compile(
    r"^(page|pageindex|page_index|pagenumber|page_number|pageno|currentpage|current_page|p|"
    r"skip|offset|start|from)$", re.I)
# Tracker/quảng cáo: chặn để trang "yên mạng" nhanh (nguyên nhân chính làm chậm)
TRACKER = re.compile(
    r"google-analytics|googletagmanager|doubleclick|googlesyndication|facebook\.net|connect\.facebook|"
    r"hotjar|clarity\.ms|tiktok|criteo|adservice|appsflyer|branch\.io|segment\.(io|com)|mixpanel|"
    r"newrelic|nr-data|sentry|onesignal|zalo|insider|moengage|webengage|cleverpush|chatbot|livechat|"
    r"youtube\.com|ytimg|vimeo|recaptcha", re.I)
HUB_JS = r"""() => {
  const rx = /^\s*(xem thêm|tải thêm|hiển thị thêm|xem tất cả|load more|show more|see more|view more|view all)\b/i;
  if (document.querySelector('[class*=pagination], [class*=pager], [aria-label*=next i], [role=tab]')) return true;
  for (const el of document.querySelectorAll('button, a, [role=button]'))
    if (rx.test(el.innerText || '')) return true;
  return false;
}"""

# Tham số chống cache / timestamp — bỏ qua khi so trùng API
VOLATILE_KEY = re.compile(r"^(_|_t|t|ts|time|timestamp|nocache|cache|cb|rand|random|nonce|v|ver)$", re.I)
# Mỗi endpoint replay tối đa N biến thể (vd N chuyên mục); replay tự dừng sớm nếu chỉ ra URL cũ
MAX_REPLAYS_PER_ENDPOINT = 30
SIZE_KEY = re.compile(r"^(pagesize|page_size|limit|take|size|rows|perpage|per_page|count)$", re.I)


class SiteCrawler:
    def __init__(self, cfg: SiteConfig, fast: bool = True, max_pages: float | None = None,
                 state_file: str | None = None):
        self.cfg = cfg
        self.fast = fast
        # max_pages=None → fast: cfg.fast_max_pages; full: KHÔNG giới hạn
        self.max_pages = max_pages if max_pages is not None else (cfg.fast_max_pages if fast else float("inf"))
        self.max_depth = cfg.max_depth if (fast or max_pages) else 50
        self.state_file = state_file
        self.in_flight: set[tuple] = set()
        self.in_flight_since: dict[str, float] = {}
        self.retries: Counter = Counter()
        self.error_kinds: Counter = Counter()
        self.consec_errors = 0
        self.pause_until = 0.0
        self.pause_level = 0
        self._browser = None
        self._pw = None
        self._relaunch_lock = asyncio.Lock()
        self.discovered: dict[str, dict] = {}  # fast: URL biết tới nhưng không mở
        self.heap: list = []
        self._tick = count()
        self.seen: set[str] = set()
        self.pages: dict[str, dict] = {}      # url → meta (trang hợp lệ)
        self.docs: dict[str, dict] = {}       # PDF/DOC
        self.invalid: set[str] = set()
        self.invalid_reasons: Counter = Counter()
        self.started = 0.0
        self.api_signatures: set[str] = set()
        self.endpoint_replays: Counter = Counter()
        self.query_variants: Counter = Counter()
        self.visited = 0
        self.active = 0
        self.static_pages = 0
        self.session_visits = 0          # trang mở trong lần chạy NÀY (không tính phần --resume)
        self.browser_reasons: Counter = Counter()
        self._http = requests.Session()
        self._http.headers.update({**HEADERS, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})

    # -- frontier --
    def add(self, raw: str, base: str, depth: int, source: str) -> None:
        norm = normalize_url(raw, base, self.cfg)
        if not norm:
            return
        url, kind = norm
        if url in self.seen:
            return
        u = urlparse(url)
        if u.query:
            key = (u.netloc, u.path)
            if self.query_variants[key] >= MAX_QUERY_VARIANTS_PER_PATH:
                return
            self.query_variants[key] += 1
        self.seen.add(url)
        if kind == "document":
            self.docs[url] = {"url": url, "kind": "document", "depth": depth, "source": source,
                              "title": os.path.basename(u.path)}
            return
        if self.fast and not self._is_hub_url(url, depth):
            # fast: trang chi tiết chỉ GHI NHẬN, không mở (nội dung sẽ được tải ở bước fetch sau)
            self.discovered[url] = {"url": url, "kind": "page", "depth": depth, "source": source}
            return
        if depth <= self.max_depth:
            heappush(self.heap, (-url_priority(url, depth), next(self._tick), url, depth, source))

    def _is_hub_url(self, url: str, depth: int) -> bool:
        """Trang danh sách đáng mở: seed, hoặc path ngắn thuộc mục liên quan (không phải tin tức/tuyển dụng)."""
        if depth == 0:
            return True
        return _segments(url, self.cfg) <= self.cfg.hub_max_segments and url_priority(url, 0) >= 0

    async def _on_error(self, url: str, depth: int, source: str, e: Exception) -> None:
        kind = _error_kind(e)
        self.error_kinds[kind] += 1
        self.consec_errors += 1
        self.retries[url] += 1
        if kind == "treo" and url in self.pages:
            # nội dung trang đã lấy xong, chỉ phần mở rộng (Xem thêm/replay API) bị kẹt → giữ trang, không thử lại
            self.consec_errors = 0
            logger.warning(f"[discovery] {self.cfg.code}: {url} kẹt khi mở rộng >{PAGE_HARD_TIMEOUT_S}s "
                           f"— giữ trang + link đã lấy, bỏ qua phần còn lại")
            return
        limit = MAX_STUCK_RETRIES if kind == "treo" else MAX_RETRIES
        if self.retries[url] <= limit:
            # đưa lại cuối hàng đợi (ưu tiên thấp) — lỗi mạng/WAF thường là tạm thời
            heappush(self.heap, (10_000 + self.retries[url], next(self._tick), url, depth, source))
        else:
            self._mark_invalid(url, f"lỗi:{kind}")
        if self.consec_errors >= PAUSE_AFTER_ERRORS and time.monotonic() >= self.pause_until:
            delay = min(PAUSE_BASE_S * 2 ** self.pause_level, 900)
            self.pause_level += 1
            self.pause_until = time.monotonic() + delay
            self.consec_errors = 0
            logger.warning(f"[discovery] {self.cfg.code}: {PAUSE_AFTER_ERRORS} lỗi liên tiếp ({kind}: {str(e)[:150]}) "
                           f"→ có thể bị chặn hoặc mất mạng. Tạm dừng {delay}s rồi mở lại trình duyệt.")
            await self._relaunch(self._browser, force=True)

    def _mark_invalid(self, url: str, reason: str) -> None:
        self.invalid.add(url)
        self.invalid_reasons[reason] += 1

    def _progress(self) -> None:
        el = time.monotonic() - self.started
        rate = self.session_visits / el * 60 if el else 0
        left = min(len(self.heap) + self.active, self.max_pages - self.visited)
        eta = left / rate if rate else 0
        reasons = ", ".join(f"{k}={v}" for k, v in self.invalid_reasons.most_common(4))
        errs = ", ".join(f"{k}={v}" for k, v in self.error_kinds.most_common(3))
        if errs:
            reasons += f" | lỗi mạng (đã/đang thử lại): {errs}"
        logger.info(f"[discovery] {self.cfg.code}: đã mở {self.visited}/{_fmt_budget(self.max_pages)} | "
                    f"hợp lệ {len(self.pages)} | loại {len(self.invalid)} ({reasons}) | "
                    f"frontier {len(self.heap)} | docs {len(self.docs)} | "
                    f"phiên này: HTTP {self.static_pages}/trình duyệt {self.session_visits - self.static_pages}"
                    f" ({', '.join(f'{k}={v}' for k, v in self.browser_reasons.most_common(4))}) | "
                    f"{rate:.1f} trang/phút, còn ~{eta:.0f} phút")

    def _is_new(self, raw: str, base: str) -> bool:
        """URL hợp lệ và chưa từng thấy (dùng để dừng replay sớm khi API chỉ trả lại dữ liệu cũ)."""
        norm = normalize_url(raw, base, self.cfg)
        return bool(norm) and norm[0] not in self.seen

    # -- main loop --
    async def run(self, extra_seeds: set[str]) -> None:
        from playwright.async_api import async_playwright

        for s in self.cfg.seeds:
            self.add(s, s, 0, "seed")
        for s in extra_seeds:
            self.add(s, s, 1, "archive/sitemap")
        logger.info(f"[discovery] {self.cfg.code}: frontier ban đầu {len(self.heap)} URLs "
                    f"(ngân sách {_fmt_budget(self.max_pages)} trang)")
        groups = Counter(_section(item[2], self.cfg) for item in self.heap)
        logger.info(f"[discovery] {self.cfg.code}: frontier theo mục: "
                    + ", ".join(f"{k}={v}" for k, v in groups.most_common(15)))
        self.started = time.monotonic()

        async with async_playwright() as p:
            self._pw = p
            await self._launch()
            workers = [asyncio.create_task(self._worker()) for _ in range(self.cfg.concurrency)]
            beat = asyncio.create_task(self._heartbeat())
            try:
                await asyncio.gather(*workers)
            finally:
                beat.cancel()
                self.save_state()
                try:
                    await self._browser.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _heartbeat(self) -> None:
        """Không có trang nào xong trong HEARTBEAT_S giây → in trang đang mở (để biết là chạy chậm hay kẹt)."""
        last = -1
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            if self.visited == last and self.in_flight_since:
                now = time.monotonic()
                busy = ", ".join(f"{u} ({now - t:.0f}s)" for u, t in
                                 sorted(self.in_flight_since.items(), key=lambda x: x[1])[:3])
                logger.info(f"[discovery] {self.cfg.code}: đang mở {len(self.in_flight_since)} trang: {busy} "
                            f"| tối đa {PAGE_HARD_TIMEOUT_S}s/trang")
            last = self.visited

    async def _launch(self) -> None:
        self._browser = await self._pw.chromium.launch(headless=True)
        logger.info(f"[discovery] {self.cfg.code}: đã mở trình duyệt")

    async def _relaunch(self, seen_browser, force: bool = False) -> None:
        async with self._relaunch_lock:
            if not force and self._browser is not seen_browser and self._browser.is_connected():
                return  # worker khác đã khởi động lại
            logger.warning(f"[discovery] {self.cfg.code}: khởi động lại trình duyệt")
            try:
                await self._browser.close()
            except Exception:  # noqa: BLE001
                pass
            await self._launch()

    async def _new_context(self):
        # context riêng mỗi trang: không rò rỉ bộ nhớ khi chạy hàng giờ, cookie/trạng thái không lẫn nhau
        context = await self._browser.new_context(
            user_agent=UA, locale="vi-VN", extra_http_headers={"Accept-Language": HEADERS["Accept-Language"]})
        # KHÔNG chặn stylesheet (VJ cần CSS để hiện #root)
        await context.route("**/*", lambda route: (
            route.abort() if (route.request.resource_type in ("image", "media", "font")
                              or TRACKER.search(route.request.url))
            else route.continue_()))
        return context

    # -- lưu / khôi phục tiến độ --
    def save_state(self) -> None:
        if not self.state_file:
            return
        pending = [list(item) for item in self.heap] + [
            [0, 0, url, depth, source] for (url, depth, source) in self.in_flight]
        data = {
            "visited": self.visited, "seen": sorted(self.seen), "pages": self.pages, "docs": self.docs,
            "discovered": self.discovered, "invalid": sorted(self.invalid),
            "invalid_reasons": dict(self.invalid_reasons), "heap": pending,
            "api_signatures": sorted(self.api_signatures), "endpoint_replays": dict(self.endpoint_replays),
            "query_variants": [[k[0], k[1], v] for k, v in self.query_variants.items()],
            "retries": dict(self.retries),
        }
        tmp = self.state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, self.state_file)

    def _renorm(self, items: dict) -> dict:
        out: dict = {}
        for k, v in items.items():
            n = normalize_url(k, k, self.cfg)
            if n is None:
                continue
            if isinstance(v, dict) and "url" in v:
                v = {**v, "url": n[0]}
            out.setdefault(n[0], v)
        return out

    def load_state(self) -> bool:
        if not self.state_file or not os.path.exists(self.state_file):
            return False
        with open(self.state_file, encoding="utf-8") as f:
            d = json.load(f)
        self.visited = d["visited"]
        self.seen = set(d["seen"])
        # chuẩn hoá lại theo bộ lọc hiện tại: gộp bambooairways.com/www.…, bỏ mục đã bị loại khỏi phạm vi
        before = len(d["pages"]) + len(d["docs"])
        self.pages = self._renorm(d["pages"])
        self.docs = self._renorm(d["docs"])
        self.discovered = self._renorm(d.get("discovered", {}))
        self.seen |= set(self.pages) | set(self.docs) | set(self.discovered)
        merged = before - len(self.pages) - len(self.docs)
        if merged:
            logger.info(f"[discovery] {self.cfg.code}: gộp/bỏ {merged} trang trùng host hoặc ngoài phạm vi khi khôi phục")
        self.invalid = set(d["invalid"])
        self.invalid_reasons = Counter(d["invalid_reasons"])
        self.api_signatures = set(d["api_signatures"])
        self.endpoint_replays = Counter(d["endpoint_replays"])
        self.query_variants = Counter({(a, b): v for a, b, v in d["query_variants"]})
        self.retries = Counter(d.get("retries", {}))
        self.heap = []
        dropped = 0
        for prio, _, url, depth, source in d["heap"]:
            if normalize_url(url, url, self.cfg) is None:   # bộ lọc đã đổi từ lần trước (vd bỏ cả một mục)
                dropped += 1
                continue
            heappush(self.heap, (-url_priority(url, depth) if prio == 0 else prio, next(self._tick), url, depth, source))
        logger.info(f"[discovery] {self.cfg.code}: KHÔI PHỤC tiến độ — đã mở {self.visited}, "
                    f"hợp lệ {len(self.pages)}, còn {len(self.heap)} URL trong hàng đợi"
                    + (f" (bỏ {dropped} URL không còn khớp bộ lọc)" if dropped else ""))
        return True

    async def _worker(self) -> None:
        while True:
            if self.visited >= self.max_pages:
                return
            if not self.heap:
                if self.active == 0:
                    return
                await asyncio.sleep(0.3)
                continue
            wait = self.pause_until - time.monotonic()
            if wait > 0:
                await asyncio.sleep(min(wait, 5))
                continue
            _, _, url, depth, source = heappop(self.heap)
            self.visited += 1
            self.session_visits += 1
            self.active += 1
            key = (url, depth, source)
            self.in_flight.add(key)
            self.in_flight_since[url] = time.monotonic()
            if self.visited % 50 == 0:
                self._progress()
            if self.visited % 100 == 0:
                self.save_state()
            browser = self._browser
            try:
                if self.cfg.render == "auto" and await self._visit_static(url, depth, source):
                    self.consec_errors = 0
                    self.pause_level = 0
                    self.static_pages += 1
                    await asyncio.sleep(self.cfg.delay_ms / 1000)
                    continue
                for attempt in range(2):
                    try:
                        context = await self._new_context()
                        try:
                            await asyncio.wait_for(self._visit(context, url, depth, source),
                                                   timeout=PAGE_HARD_TIMEOUT_S)
                        except asyncio.TimeoutError:
                            raise PageStuck(f"quá {PAGE_HARD_TIMEOUT_S}s") from None
                        finally:
                            try:
                                await asyncio.wait_for(context.close(), timeout=15)
                            except Exception:  # noqa: BLE001 — trình duyệt kẹt → mở lại
                                logger.warning(f"[discovery] {self.cfg.code}: không đóng được tab, mở lại trình duyệt")
                                await self._relaunch(browser, force=True)
                                browser = self._browser
                        break
                    except Exception as e:  # noqa: BLE001
                        if attempt == 0 and (not self._browser.is_connected() or _is_browser_dead(e)):
                            await self._relaunch(browser)
                            browser = self._browser
                            continue  # thử lại trang này 1 lần với trình duyệt mới
                        raise
                self.consec_errors = 0
                self.pause_level = 0
            except Exception as e:  # noqa: BLE001 — 1 trang lỗi không được làm chết cả crawl
                await self._on_error(url, depth, source, e)
            finally:
                self.in_flight.discard(key)
                self.in_flight_since.pop(url, None)
                self.active -= 1
            await asyncio.sleep(self.cfg.delay_ms / 1000)

    async def _visit_static(self, url: str, depth: int, source: str) -> bool:
        """Tải HTML bằng HTTP. True = đã xử lý xong; False = cần trình duyệt (trang danh sách / JS / bị chặn)."""
        if depth == 0:
            self.browser_reasons["seed"] += 1
            return False
        try:
            r = await asyncio.to_thread(self._http.get, url, timeout=20, allow_redirects=True)
        except requests.RequestException:
            self.browser_reasons["http_lỗi"] += 1
            return False                                   # để trình duyệt thử (có retry/backoff)
        if r.status_code in (404, 410):
            self._mark_invalid(url, f"http_{r.status_code}")
            return True
        if r.status_code != 200:
            self.browser_reasons[f"http_{r.status_code}"] += 1
            return False                                   # 403/429/5xx: WAF chặn HTTP thường → thử trình duyệt
        ctype = r.headers.get("content-type", "")
        final = normalize_url(r.url, r.url, self.cfg)
        if final and final[1] == "document" or "pdf" in ctype:
            self.add(r.url, r.url, depth, source)
            return True
        if "html" not in ctype:
            return True
        page_html = r.text
        reason = hub_reason(page_html)
        if reason:
            self.browser_reasons[reason] += 1
            if self.browser_reasons[reason] <= 3:          # in vài ví dụ để kiểm tra nhận diện có đúng không
                logger.info(f"[discovery] {self.cfg.code}: trang danh sách ({reason}) → trình duyệt: {url}")
            return False                                   # cần trình duyệt bấm phân trang / tải thêm

        meta = _static_meta(page_html)
        if meta["text_len"] < STATIC_MIN_TEXT:
            self.browser_reasons["ít_chữ/JS"] += 1
            return False                                   # nội dung render bằng JS
        if is_soft_404(meta["title"], meta["h1"], meta["text_len"]):
            self._mark_invalid(url, "soft404")
            return True

        canonical = final[0] if final else url
        if canonical != url:
            self.seen.add(canonical)
        self.pages[canonical] = {"url": canonical, "kind": "page", "title": meta["title"], "h1": meta["h1"],
                                 "description": meta["description"], "depth": depth, "source": source,
                                 "fetch": "static"}
        for link in meta["links"] | extract_urls_from_text(page_html, r.url):
            self.add(link, r.url, depth + 1, url)
        return True

    async def _visit(self, context, url: str, depth: int, source: str) -> None:
        page = await context.new_page()
        found: set[tuple[str, str]] = set()          # (raw_url, base)
        api_calls: list[dict] = []
        pending: list[asyncio.Task] = []

        async def on_response(resp):
            try:
                req = resp.request
                if req.resource_type not in ("xhr", "fetch") or resp.status != 200:
                    return
                if "json" not in (resp.headers.get("content-type") or ""):
                    return
                data = await resp.json()
                for u in extract_urls_from_json(data, page.url or url):
                    found.add((u, url))
                api_calls.append({"url": req.url, "method": req.method,
                                  "post_data": req.post_data, "headers": req.headers})
            except Exception:  # noqa: BLE001
                pass

        page.on("response", lambda r: pending.append(asyncio.ensure_future(on_response(r))))

        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = resp.status if resp else 0
            if status >= 400:
                self._mark_invalid(url, f"http_{status}")
                return
            if self.cfg.root_selector:
                try:
                    await page.wait_for_selector(self.cfg.root_selector, timeout=10000)
                except Exception:  # noqa: BLE001
                    pass
            await _settle(page)

            final = normalize_url(page.url, page.url, self.cfg)
            title = await page.title()
            h1 = await _safe_text(page.locator("h1").first)
            text_len = await page.evaluate("document.body ? document.body.innerText.length : 0")
            if is_soft_404(title, h1, text_len):
                self._mark_invalid(url, "soft404" if text_len >= 80 else "trang_trống")
                return

            canonical = final[0] if final else url
            if canonical != url:
                self.seen.add(canonical)
            desc = await page.evaluate(
                "(() => { const m = document.querySelector('meta[name=description]');"
                " return m ? m.content : ''; })()")
            self.pages[canonical] = {"url": canonical, "kind": "page", "title": title.strip(),
                                     "h1": h1, "description": (desc or "")[:300],
                                     "depth": depth, "source": source}

            for raw in await page.evaluate(DOM_LINKS_JS):
                found.add((raw, page.url))
            if depth < self.max_depth:
                hub = (depth == 0 or _segments(page.url, self.cfg) <= self.cfg.hub_max_segments
                       or await page.evaluate(HUB_JS))
                await self._expand(page, url, found, hub, lambda: len(api_calls))
            for u in extract_urls_from_text(await page.content(), page.url):
                found.add((u, page.url))
            if pending:
                # phản hồi stream/long-polling (chat widget, tracking) không bao giờ xong → không chờ mãi
                _, slow = await asyncio.wait(pending, timeout=15)
                for t in slow:
                    t.cancel()
            for api in api_calls:
                for u in await self._replay_paginated(context, api, page.url):
                    found.add((u, page.url))
        finally:
            try:
                await asyncio.wait_for(page.close(), timeout=10)
            except Exception:  # noqa: BLE001
                pass
            # kể cả khi bị cắt vì quá giờ (PageStuck): giữ các link đã lấy được
            for raw, base in found:
                self.add(raw, base, depth + 1, url)

    # -- mở nội dung ẩn --
    async def _expand(self, page, start_url: str, found: set, hub: bool, n_api) -> None:
        async def harvest():
            for raw in await page.evaluate(DOM_LINKS_JS):
                found.add((raw, page.url))

        def navigated() -> bool:
            if page.url.split("#")[0].rstrip("/") != start_url.rstrip("/"):
                found.add((page.url, page.url))
                return True
            return False

        # 1) infinite scroll (trang thường: chỉ cuộn 1 lần để nạp footer/lazy content)
        for _ in range(8 if hub else 1):
            h = await page.evaluate("document.body ? document.body.scrollHeight : 0")
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(600)
            if await page.evaluate("document.body ? document.body.scrollHeight : 0") == h:
                break
        await harvest()
        if not hub:
            return  # trang chi tiết (bài viết, chính sách): link đã có trong DOM, không bấm gì thêm

        # 2) tab (mỗi tab thường gọi API riêng — vd các mục Ẩm thực/Khám phá của VN travel-guide)
        tabs = page.locator("[role=tab], .nav-tabs a, .nav-tabs button, [class*=tab] > button, [class*=tab] li")
        no_api_streak = 0
        for i in range(min(await tabs.count(), MAX_TAB_CLICKS)):
            before = n_api()
            if not await _click(page, tabs.nth(i)):
                continue
            if navigated():
                return
            await harvest()
            # tab chỉ ẩn/hiện bằng CSS (không gọi API) → link đã nằm sẵn trong DOM, khỏi bấm tiếp
            no_api_streak = no_api_streak + 1 if n_api() == before else 0
            if no_api_streak >= 2:
                break

        # 3) "Xem thêm" lặp tới khi hết
        for _ in range(MAX_MORE_CLICKS):
            btn = page.locator(CLICKABLE).filter(has_text=LOAD_MORE_TEXT)
            if not await _click_first_visible(page, btn):
                break
            if navigated():
                return
            await harvest()

        # 4) nút trang kế (pagination không dùng href)
        for _ in range(MAX_MORE_CLICKS):
            nxt = page.locator(
                "[aria-label*=next i]:not([disabled]):not([aria-disabled=true]), "
                "[class*=next]:not([class*=disabled])"
            ).or_(page.locator(CLICKABLE).filter(has_text=NEXT_TEXT))
            if not await _click_first_visible(page, nxt):
                break
            if navigated():
                return
            await harvest()

    # -- replay API phân trang --
    async def _replay_paginated(self, context, api: dict, base: str, max_pages: int = 60) -> set[str]:
        method = api["method"].upper()
        u = urlparse(api["url"])
        qs = dict(parse_qsl(u.query, keep_blank_values=True))
        body = None
        if api.get("post_data"):
            try:
                body = json.loads(api["post_data"])
            except ValueError:
                body = None
        container = qs if any(PAGING_KEY.match(k) for k in qs) else (
            body if isinstance(body, dict) and any(PAGING_KEY.match(k) for k in body) else None)
        if container is None:
            return set()
        key = next(k for k in container if PAGING_KEY.match(k))
        try:
            start = int(container[key])
        except (TypeError, ValueError):
            return set()

        sig_container = {k: v for k, v in container.items()
                         if k != key and not VOLATILE_KEY.match(k)
                         and not re.fullmatch(r"\d{10,13}", str(v))}
        sig = f"{method} {u.netloc}{u.path} {json.dumps(sig_container, sort_keys=True, default=str)}"
        endpoint = f"{method} {u.netloc}{u.path}"
        if sig in self.api_signatures or self.endpoint_replays[endpoint] >= MAX_REPLAYS_PER_ENDPOINT:
            return set()
        self.api_signatures.add(sig)
        self.endpoint_replays[endpoint] += 1

        if key.lower() in ("skip", "offset", "start", "from"):
            size = next((int(v) for k, v in container.items()
                         if SIZE_KEY.match(k) and str(v).isdigit()), 10)
            step = max(size, 1)
        else:
            step = 1

        headers = {k: v for k, v in api["headers"].items()
                   if k.lower() not in ("content-length", "cookie", "host")}
        out, empty_streak, value = set(), 0, start
        for _ in range(max_pages):
            value += step
            container[key] = value if isinstance(start, int) else str(value)
            try:
                if container is qs:
                    url = urlunparse(u._replace(query=urlencode(qs)))
                    r = await context.request.fetch(url, method=method, headers=headers,
                                                    data=api.get("post_data") if method != "GET" else None)
                else:
                    r = await context.request.fetch(api["url"], method=method, headers=headers,
                                                    data=json.dumps(body))
                if r.status != 200:
                    break
                data = await r.json()
            except Exception:  # noqa: BLE001
                break
            new = {x for x in extract_urls_from_json(data, base) - out if self._is_new(x, base)}
            if not new:
                empty_streak += 1
                if empty_streak >= 2:
                    break
            else:
                empty_streak = 0
                out |= new
            await asyncio.sleep(self.cfg.delay_ms / 1000)
        if out:
            logger.info(f"[discovery] replay {u.path} ({key}) → {len(out)} URL")
        return out


async def _settle(page, idle_ms: int = 3000) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=idle_ms)
    except Exception:  # noqa: BLE001
        pass
    await page.wait_for_timeout(400)


STATIC_MIN_TEXT = 150
MAX_TAB_CLICKS = 10      # trang danh sách: số tab tối đa bấm
MAX_MORE_CLICKS = 15     # số lần 'Xem thêm' / 'trang sau' tối đa (replay API vẫn lấy phần còn lại)
# Trang danh sách = có PHÂN TRANG THẬT (≥ 2 nút số trang / nút "trang sau") hoặc NÚT "tải thêm" nằm cạnh một
# danh sách. Bỏ qua chấm/nút của slider, carousel (swiper-pagination, slick-dots...) — có trên hầu hết trang VNA.
_PAGER_CLASS = re.compile(r"^(pagination|pager|paging|paginate)([-_].*)?$", re.I)
_SLIDER_CLASS = re.compile(r"swiper|slick|carousel|owl|splide|glide|slider|banner|bullet|dots", re.I)
_LOAD_MORE_RE = re.compile(r"^\s*(xem thêm|tải thêm|hiển thị thêm|load more|show more|view more)\s*$", re.I)


def _in_slider(el) -> bool:
    for node in [el, *el.parents]:
        if any(_SLIDER_CLASS.search(c) for c in (node.get("class") or []) if isinstance(c, str)):
            return True
    return False


def hub_reason(page_html: str) -> str | None:
    """Trả về lý do (để ghi log) nếu là trang danh sách cần trình duyệt bấm; None nếu không."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page_html, "html.parser")
    for el in soup.find_all(class_=lambda cls: bool(cls) and any(_PAGER_CLASS.match(c) for c in cls.split())):
        if _in_slider(el):
            continue
        items = [a.get_text(strip=True) for a in el.find_all(["a", "button", "li"])]
        numbers = sum(1 for t in items if t.isdigit())
        has_next = any(t in ("›", "»", ">", "Next", "Tiếp", "Sau") for t in items)
        if numbers >= 2 or has_next:
            return "phân_trang"
    for btn in soup.find_all(["button", "a"]):
        if btn.name == "a" and btn.get("href") not in (None, "", "#") and not str(btn.get("href")).startswith("javascript"):
            continue  # link "Xem thêm" dẫn sang trang khác: không cần bấm
        if _LOAD_MORE_RE.match(btn.get_text(" ", strip=True) or "") and not _in_slider(btn):
            parent = btn.find_parent(["section", "div"])
            if parent and len(parent.find_all("a", href=True)) >= 4:   # nút nằm dưới một danh sách link
                return "nút_xem_thêm"
    return None


def _looks_like_hub(page_html: str) -> bool:
    return hub_reason(page_html) is not None


def _static_meta(page_html: str) -> dict:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page_html, "html.parser")
    links = {a["href"] for a in soup.find_all("a", href=True)}
    for attr in ("data-href", "data-url", "data-link"):
        links |= {el[attr] for el in soup.find_all(attrs={attr: True})}
    desc = soup.find("meta", attrs={"name": "description"})
    h1 = soup.find("h1")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    return {
        "title": (soup.title.get_text(strip=True) if soup.title else "")[:200],
        "h1": h1.get_text(" ", strip=True)[:200] if h1 else "",
        "description": (desc.get("content", "") if desc else "")[:300],
        "text_len": len(soup.get_text(" ", strip=True)),
        "links": links,
    }


MAX_RETRIES = 3
PAGE_HARD_TIMEOUT_S = 240   # 1 trang (kể cả bấm Xem thêm/tab/replay API) không được quá mức này
MAX_STUCK_RETRIES = 1       # trang treo: chỉ thử lại 1 lần rồi bỏ
HEARTBEAT_S = 60            # không có tiến triển trong N giây → in các trang đang mở


class PageStuck(Exception):
    """Trang mở quá PAGE_HARD_TIMEOUT_S (JS nghẽn, evaluate/click không trả về...)."""


PAUSE_AFTER_ERRORS = 12
PAUSE_BASE_S = 60


def _error_kind(e: Exception) -> str:
    if isinstance(e, PageStuck):
        return "treo"
    msg = str(e)
    m = re.search(r"net::(ERR_[A-Z_0-9]+)", msg)
    if m:
        return m.group(1)
    if "Timeout" in msg or isinstance(e, asyncio.TimeoutError):
        return "timeout"
    first = re.sub(r"\s+", " ", msg.split("\n")[0])
    first = re.sub(r"https?://\S+", "<url>", first)
    return f"{type(e).__name__}: {first[:60]}"


def _fmt_budget(n: float) -> str:
    return "∞" if n == float("inf") else str(int(n))


def _is_browser_dead(e: Exception) -> bool:
    msg = str(e).lower()
    return any(k in msg for k in ("browser has been closed", "target page, context or browser has been closed",
                                  "connection closed", "browser closed", "pipe closed", "target closed"))


def _segments(url: str, cfg: SiteConfig) -> int:
    path = urlparse(url).path
    for p in cfg.path_prefixes:
        if path.startswith(p):
            path = path[len(p):]
            break
    return len([x for x in path.split("/") if x])


def _section(url: str, cfg: SiteConfig) -> str:
    path = urlparse(url).path
    for p in cfg.path_prefixes:
        if path.startswith(p):
            path = path[len(p):]
            break
    first = next((x for x in path.split("/") if x), "(home)")
    return first[:40]


async def _safe_text(loc) -> str:
    try:
        return (await loc.inner_text(timeout=1000)).strip()[:200]
    except Exception:  # noqa: BLE001
        return ""


async def _click(page, loc) -> bool:
    try:
        if not await loc.is_visible():
            return False
        await loc.scroll_into_view_if_needed(timeout=2000)
        await loc.click(timeout=3000, no_wait_after=True)
        await _settle(page, 2500)
        return True
    except Exception:  # noqa: BLE001
        return False


async def _click_first_visible(page, loc) -> bool:
    for i in range(min(await loc.count(), 5)):
        if await _click(page, loc.nth(i)):
            return True
    return False


# ── API công khai ─────────────────────────────────────────────────────────────

async def adiscover_urls(airline_code: str, classify: bool = True, fast: bool = True,
                         max_pages: float | None = None, resume: bool = False,
                         use_archives: bool = True) -> list[dict]:
    """Bản async — dùng khi đang ở trong event loop (FastAPI, Celery async...).

    fast=True  (mặc định, ~5–10 phút/hãng):
        URL từ sitemap được TIN LUÔN, không mở từng trang. Playwright chỉ mở ~150 trang danh sách
        (trang chủ, hub khuyến mãi/hành lý/FAQ...) để bắt URL ẩn sau API, "Xem thêm", tab.
        Kho lưu trữ (Wayback/Common Crawl) chỉ dùng khi sitemap quá ít URL.
    fast=False (vài giờ/hãng): mở và kiểm tra mọi trang như trước.
    """
    cfg = SITES.get(airline_code)
    if not cfg:
        return []
    os.makedirs(LOG_DIR, exist_ok=True)

    t0 = time.monotonic()
    extra = await asyncio.to_thread(xml_sitemap_urls, cfg, use_cache=resume)
    n_sitemap = sum(1 for u in extra if normalize_url(u, u, cfg))
    logger.info(f"[discovery] {airline_code}: sitemap còn {n_sitemap} URL sau lọc")
    if extra:
        logger.info(f"[discovery] {airline_code}: lý do loại URL sitemap: {explain_rejects(extra, cfg)}")
    localized = localize_sitemap_urls(extra, cfg)
    if localized:
        logger.info(f"[discovery] {airline_code}: thử {len(localized)} URL tiếng Việt ghép từ sitemap "
                    f"(vd {next(iter(localized))})")
        extra |= localized
    if use_archives and cfg.use_archives and (not fast or n_sitemap < 200):
        extra |= await asyncio.to_thread(archive_urls, cfg)
    else:
        extra |= cached_archive_urls(cfg)

    state_file = f"{LOG_DIR}/{airline_code}_{'fast' if fast else 'full'}_state.json"
    crawler = SiteCrawler(cfg, fast=fast, max_pages=max_pages, state_file=state_file)
    if resume and crawler.load_state():
        pass  # extra vẫn được nạp: add() bỏ qua URL đã thấy, chỉ URL MỚI (vd từ kho lưu trữ) vào hàng đợi
    elif os.path.exists(state_file):
        os.remove(state_file)
    await crawler.run(extra)
    discovered = [m for u, m in crawler.discovered.items() if u not in crawler.pages and u not in crawler.invalid]
    items = list(crawler.pages.values()) + discovered + list(crawler.docs.values())
    logger.info(f"[discovery] {airline_code}: tổng {len(items)} URL ({len(crawler.pages)} đã mở, "
                f"{len(discovered)} chưa mở, {len(crawler.docs)} tài liệu) — {(time.monotonic() - t0) / 60:.1f} phút")
    logger.info(f"[discovery] {airline_code}: {len(crawler.pages)} trang hợp lệ, {len(crawler.docs)} tài liệu, "
                f"{len(crawler.invalid)} invalid {dict(crawler.invalid_reasons)}, frontier còn {len(crawler.heap)}")

    if classify:
        from app.services.data_pipeline.crawling.url_classifier import classify_pages
        cats = await asyncio.to_thread(classify_pages, items)
        for it in items:
            it["category"] = cats.get(it["url"], "unknown")
        results = [it for it in items if it["category"] != "general"]
    else:
        results = items

    _dump(airline_code, items, results, crawler)
    return results


def discover_urls(airline_code: str, classify: bool = True, fast: bool = True,
                  max_pages: float | None = None, resume: bool = False,
                  use_archives: bool = True) -> list[dict]:
    """Giữ nguyên interface cũ: list[{"url", "category", ...}]."""
    return asyncio.run(adiscover_urls(airline_code, classify, fast, max_pages, resume, use_archives))


def _dump(code: str, all_items: list[dict], results: list[dict], crawler: SiteCrawler) -> None:
    with open(f"{LOG_DIR}/{code}_all.jsonl", "w", encoding="utf-8") as f:
        for it in sorted(all_items, key=lambda x: x["url"]):
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    with open(f"{LOG_DIR}/{code}_urls.txt", "w", encoding="utf-8") as f:
        by_cat: dict[str, list[str]] = {}
        for r in results:
            by_cat.setdefault(r.get("category", "-"), []).append(r["url"])
        for cat, urls in sorted(by_cat.items()):
            f.write(f"\n{'=' * 20} {cat} ({len(urls)}) {'=' * 20}\n")
            f.writelines(u + "\n" for u in sorted(urls))
        general = sorted(it["url"] for it in all_items if it.get("category") == "general")
        if general and results is not all_items:
            f.write(f"\n{'=' * 20} LOẠI BỞI PHÂN LOẠI – general ({len(general)}) {'=' * 20}\n")
            f.writelines(u + "\n" for u in general)
        f.write(f"\n{'=' * 20} INVALID ({len(crawler.invalid)}) {'=' * 20}\n")
        f.writelines(u + "\n" for u in sorted(crawler.invalid))
        f.write(f"\n{'=' * 20} CHƯA CRAWL – HẾT NGÂN SÁCH ({len(crawler.heap)}) {'=' * 20}\n")
        f.writelines(item[2] + "\n" for item in sorted(crawler.heap)[:2000])


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("asyncio").setLevel(logging.ERROR)  # bỏ spam "socket.send() raised exception"
    ap = argparse.ArgumentParser(description="Tìm URL website hãng bay")
    ap.add_argument("codes", nargs="*", default=["VJ"], help="VN VJ QH")
    ap.add_argument("--full", action="store_true", help="mở mọi trang, KHÔNG giới hạn số trang")
    ap.add_argument("--max-pages", type=int, help="giới hạn số trang (mặc định: fast=150, full=không giới hạn)")
    ap.add_argument("--resume", action="store_true", help="chạy tiếp từ lần trước bị ngắt (Ctrl+C, crash, mất mạng)")
    ap.add_argument("--no-classify", action="store_true", help="bỏ bước phân loại LLM")
    ap.add_argument("--no-archive", action="store_true",
                    help="không gọi Wayback/Common Crawl (vẫn dùng kết quả đã lưu nếu có)")
    ap.add_argument("--archive-only", action="store_true",
                    help="chỉ lấy URL từ Wayback/Common Crawl rồi lưu vào crawler_logs/{hãng}_archive.json")
    ap.add_argument("--no-db", action="store_true", help="không lưu kết quả vào bảng crawler_urls")
    a = ap.parse_args()
    for code in a.codes:
        if a.archive_only:
            archive_urls(SITES[code])
            continue
        try:
            res = discover_urls(code, classify=not a.no_classify, fast=not a.full,
                                max_pages=a.max_pages, resume=a.resume, use_archives=not a.no_archive)
            print(f"{code}: {len(res)} URL liên quan")
            if not a.no_db:            # phân tầng + lưu thẳng vào crawler_urls
                try:
                    from app.services.data_pipeline.crawling.tier_pages import save_to_db
                    print(f"{code}: đã lưu DB crawler_urls → {save_to_db([code])[code]}")
                except Exception as e:  # noqa: BLE001 — DB chưa sẵn sàng thì vẫn giữ file trong crawler_logs/
                    logger.warning(f"[discovery] {code}: chưa lưu được vào DB ({e}). Chạy sau: "
                                   f"python -m app.services.data_pipeline.kb.run import --airline {code}")
        except KeyboardInterrupt:
            print(f"\n{code}: đã dừng — tiến độ đã lưu, chạy lại với --resume để tiếp tục")
            raise
