"""
Luồng KHUYẾN MÃI — tìm link bài khuyến mãi đang chạy từ trang danh sách khuyến mãi của từng hãng.

Tách khỏi luồng chính sách vì: khuyến mãi đổi hằng tuần, và crawl cả site (discover.py) bỏ sót nhiều bài
(VN gần như không có link bài khuyến mãi trong sitemap / menu). Trang danh sách = nguồn đầy đủ + mới nhất.

    python -m app.services.data_pipeline promo list            # chỉ IN link tìm được (không ghi DB)
    python -m app.services.data_pipeline promo list VN --html  # + lưu HTML trang danh sách để soát
    python -m app.services.data_pipeline run promo                        # tìm + ghi DB + xử lý đủ luồng

Mỗi trang danh sách: mở bằng trình duyệt, cuộn + bấm "Xem thêm", rồi gom link từ 3 nguồn:
  1. selector riêng của hãng (thẻ khuyến mãi, như bản cũ),
  2. JSON: thuộc tính data-* trên trang + API mà trang gọi (VN data-promotion, VJ /api/v1/post),
  3. mọi link trên trang có đường dẫn giống bài khuyến mãi (PROMO_PATH) — lưới an toàn khi giao diện đổi.

Luồng: acollect (mở trình duyệt) → collect_raw (dữ liệu thô 1 trang) → parse_links (lọc, hàm thuần)
→ sync_to_db (pipeline.run_promo gọi). Ghi: crawler_urls, crawler_staging + file HTML popup (kind=inline);
tắt bài đã gỡ → xoá kb_chunks, flight_promotions, điểm Qdrant.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from sqlmodel import delete, select

from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.storage import raw_path, read_raw, write_raw

from .sites import SITES, UA
from .urls import DOC_EXT, SKIP_EXT, SKIP_PATH, normalize_url, urls_in_json

logger = logging.getLogger(__name__)

# Trang danh sách khuyến mãi (1 hãng có thể nhiều trang)
PROMO_LIST_PAGES: dict[str, list[str]] = {
    "VN": ["https://www.vietnamairlines.com/vn/vi/monthly-offers",
           "https://www.vietnamairlines.com/vn/vi/promotion/promotion-calendar"],
    "VJ": ["https://www.vietjetair.com/vi/news/khuyen-mai-1697696806643"],
    "QH": ["https://www.bambooairways.com/vn/vi/explore/offers"],
}

# Selector thẻ khuyến mãi trên trang danh sách. Chỉ selector HẸP (đúng thẻ khuyến mãi): selector rộng kiểu
# [class*=promotion] a dính cả menu header/footer (VN 11/2026: 125 link menu, 0 bài khuyến mãi).
CARD_SELECTORS: dict[str, list[str]] = {
    "VN": ["a.promotion-calendar-card__cta"],                       # lịch khuyến mãi theo thứ trong tuần
    "VJ": [".MuiGrid-container a[href*='khuyen-mai']"],
    "QH": ["[data-analytics-asset-title='Ưu đãi'] a[href]", "a.txtp11_link"],
}
# Hãng mà link lấy từ thẻ / JSON được tin luôn (chỉ cần đúng host + trang tiếng Việt). VN: trang đích khuyến
# mãi nằm ở /vi-vn/<slug>, /vi-sg/<slug>, /vn/vi/plan-book/... — không có mẫu đường dẫn chung.
# Hãng khác: link từ thẻ vẫn phải khớp PROMO_PATH.
TRUST_CARDS = {"VN"}
VI_PATH = re.compile(r"^/vi(?:-[a-z]{2})?/", re.I)                   # /vi/…, /vi-vn/…, /vi-sg/…

# Link bất kỳ trên trang (menu, JSON lạ) chỉ được nhận nếu đường dẫn trông như 1 bài khuyến mãi
PROMO_PATH: dict[str, re.Pattern] = {
    "VN": re.compile(r"^/vn/vi/(?:(?:explore/)?offers?|promotions?|khuyen-mai|uu-dai|deals?"
                     r"|lotusmiles/news-and-promotion)/[^/]+", re.I),
    "VJ": re.compile(r"^/vi/news/khuyen-mai-\d+/[^/]+$", re.I),
    "QH": re.compile(r"^/vn/vi/(?:explore/offers|bamboo-club/news-and-offers)/[^/]+", re.I),
}
# API VJ chỉ trả slug bài (vd "giam-gia-1700000000000") → ghép vào mục khuyến mãi. Slug mục khuyến mãi
# ("khuyen-mai-<số>") cũng có dạng này → bỏ.
VJ_PROMO_SECTION = "/vi/news/khuyen-mai-1697696806643/"
VJ_POST_SLUG = re.compile(r"[a-z0-9-]+-\d{10,}")
# Khuyến mãi VN không có trang riêng (ưu đãi ngân hàng, ví, Grab/Be…): nội dung chỉ nằm trong JSON của trang
# danh sách → lưu thẳng thành 1 "trang" (kind=inline), bỏ bước tải. Ngắn hơn mức này = chỉ tiêu đề → bỏ.
# Có trang đích nhưng popup "Xem chi tiết" vẫn dài (điều kiện, cách nhận ưu đãi…) → lấy CẢ HAI: trang đích có thể chỉ
# là trang bán vé / trang thị trường khác (Mandai: /vi-sg/…), nội dung chính lại nằm trong popup.
INLINE_MIN_CHARS = 80
INLINE_WITH_CTA_MIN_CHARS = 500
VN_TZ = timezone(timedelta(hours=7))           # ngày áp dụng ghi trong trang popup theo giờ Việt Nam
SLUG_MAX_CHARS = 80                            # slug trong URL popup …/monthly-offers#<slug>

# Mở trang danh sách bằng trình duyệt
LOAD_MORE = re.compile(r"xem thêm|tải thêm|load more|see more|view more", re.I)
MAX_LOAD_MORE_ROUNDS = 15                      # mỗi vòng: cuộn cuối trang + bấm "Xem thêm" 1 lần
PAGE_TIMEOUT_MS = 60000
SETTLE_TIMEOUT_MS = 5000                       # chờ mạng yên sau mỗi lần cuộn / bấm (SPA tải thêm thẻ)
CLICK_TIMEOUT_MS = 3000
BLOCKED_RESOURCES = ("image", "media", "font")  # không cần để đọc link / JSON → tải nhanh hơn
# thuộc tính data-* ngắn hơn không phải JSON danh sách (phải khớp số 20 trong DATA_JSON_JS)
JSON_ATTR_MIN_CHARS = 20
LINKS_JS = """() => [...document.querySelectorAll('[href],[data-href],[data-url]')]
                 .map(e => e.getAttribute('href') || e.getAttribute('data-href') || e.getAttribute('data-url'))"""
DATA_JSON_JS = """() => [...document.querySelectorAll('*')].flatMap(e => [...e.attributes]
                 .filter(a => a.name.startsWith('data-') && a.value.length > 20 && /^[\\[{]/.test(a.value.trim()))
                 .map(a => a.value))"""

Promo = str | dict      # str: URL cần tải | dict: {"url", "title", "html"} khuyến mãi không có trang riêng


# ── đọc trang danh sách (trình duyệt) ─────────────────────────────────────────────────────────────────────────

async def acollect(codes: list[str], save_html: bool = False,
                   pages: list[str] | None = None) -> dict[str, list[Promo]]:
    """pages: chỉ đọc các trang danh sách này (chạy thử 1 trang), mặc định mọi trang trong PROMO_LIST_PAGES."""
    # import trong hàm: parse_links / raw_from_html chạy offline (test, file HTML đã lưu) không cần Playwright
    from playwright.async_api import async_playwright
    found: dict[str, list[Promo]] = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            for code in codes:
                list_pages = _list_pages_to_read(code, pages)
                if list_pages is None:
                    continue
                found[code] = await _collect_airline(browser, code, list_pages, save_html)
        finally:
            await browser.close()
    return found


def _list_pages_to_read(code: str, pages: list[str] | None) -> list[str] | None:
    """Trang danh sách cần đọc của hãng. None = bỏ hẳn hãng này (chạy --page mà không trang nào thuộc hãng)."""
    if not pages:
        return PROMO_LIST_PAGES.get(code, [])
    own_pages = [page for page in pages if urlparse(page).hostname in SITES[code].hosts]
    return own_pages or None


async def _collect_airline(browser, code: str, list_pages: list[str], save_html: bool) -> list[Promo]:
    """Gộp khuyến mãi từ mọi trang danh sách của 1 hãng, bỏ trùng theo URL; 1 trang lỗi không làm hỏng trang khác."""
    by_url: dict[str, Promo] = {}
    for i, url in enumerate(list_pages):
        try:
            html_file = f"promo_list_{code}_{i}.html" if save_html else None
            for promo in await _collect_page(browser, code, url, html_file):
                by_url.setdefault(promo_url(promo), promo)
        except Exception as e:  # noqa: BLE001
            logger.warning("[promo] %s %s lỗi: %s", code, url, e)
    return [by_url[url] for url in sorted(by_url)]


async def _collect_page(browser, code: str, url: str, save_html: str | None = None) -> list[Promo]:
    raw = await collect_raw(browser, code, url, save_html)
    links = parse_links(code, raw["base"], raw["cards"], raw["all_links"], raw["blobs"])
    n_inline = sum(isinstance(x, dict) for x in links)
    logger.info("[promo] %s %s → %d thẻ, %d link trên trang, %d JSON → %d trang khuyến mãi + %d khuyến mãi "
                "chỉ có trong JSON", code, url, len(raw["cards"]), len(raw["all_links"]), len(raw["blobs"]),
                len(links) - n_inline, n_inline)
    return links


async def collect_raw(browser, code: str, url: str, save_html: str | None = None) -> dict:
    """Mở 1 trang danh sách, cuộn + bấm "Xem thêm" → dữ liệu thô: thẻ, mọi link, JSON, HTML đã render."""
    context = await browser.new_context(user_agent=UA, locale="vi-VN")
    await context.route("**/*", _block_heavy_resources)
    page = await context.new_page()
    api_responses: list = []

    async def on_response(response):                     # API danh sách bài (SPA)
        try:
            is_api = response.request.resource_type in ("xhr", "fetch")
            if is_api and "json" in response.headers.get("content-type", ""):
                api_responses.append(await response.json())
        except Exception:  # noqa: BLE001
            pass

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
        await _settle(page)
        await _load_all_cards(page)
        cards = await _card_hrefs(page, code)
        html = await page.content()
        if save_html:
            with open(save_html, "w", encoding="utf-8") as file:
                file.write(html)
        return {"base": page.url, "cards": [href for href in cards if href],
                "all_links": await page.evaluate(LINKS_JS),
                "blobs": await page.evaluate(DATA_JSON_JS) + api_responses, "html": html}
    finally:
        await context.close()


def _block_heavy_resources(route):
    if route.request.resource_type in BLOCKED_RESOURCES:
        return route.abort()
    return route.continue_()


async def _load_all_cards(page) -> None:
    """Cuộn + bấm "Xem thêm" tới khi hết nút (hoặc đủ MAX_LOAD_MORE_ROUNDS vòng) để lộ hết thẻ."""
    for _ in range(MAX_LOAD_MORE_ROUNDS):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await _settle(page)
        button = page.locator("button, a, [role=button]").filter(has_text=LOAD_MORE).first
        try:
            if not await button.is_visible():
                break
            await button.click(timeout=CLICK_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            break


async def _card_hrefs(page, code: str) -> list[str]:
    hrefs: list[str] = []
    for selector in CARD_SELECTORS.get(code, []):
        try:
            hrefs += await page.eval_on_selector_all(selector, "els => els.map(e => e.getAttribute('href'))")
        except Exception:  # noqa: BLE001
            pass
    return hrefs


async def _settle(page) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    except Exception:  # noqa: BLE001
        pass


def raw_from_html(code: str, base: str, html: str) -> dict:
    """Như collect_raw nhưng từ file HTML đã lưu (chạy offline / test)."""
    soup = BeautifulSoup(html, "lxml")
    cards = [el.get("href") for selector in CARD_SELECTORS.get(code, []) for el in soup.select(selector)
             if el.get("href")]
    links = [el.get("href") or el.get("data-href") or el.get("data-url")
             for el in soup.select("[href],[data-href],[data-url]")]
    return {"base": base, "cards": cards, "all_links": links, "blobs": _json_data_attributes(soup), "html": html}


def _json_data_attributes(soup: BeautifulSoup) -> list[str]:
    """Giá trị thuộc tính data-* trông như JSON (bắt đầu bằng [ hoặc {) — giống DATA_JSON_JS trên trình duyệt."""
    blobs = []
    for el in soup.find_all(True):
        for name, value in el.attrs.items():
            looks_like_json = isinstance(value, str) and len(value) > JSON_ATTR_MIN_CHARS and value.strip()[:1] in "[{"
            if name.startswith("data-") and looks_like_json:
                blobs.append(value)
    return blobs


# ── lọc link (hàm thuần) ──────────────────────────────────────────────────────────────────────────────────────

def parse_links(code: str, base: str, card_links: list[str], all_links: list[str], json_blobs: list,
                now: datetime | None = None) -> list[Promo]:
    """Gom + chuẩn hoá khuyến mãi từ 1 trang danh sách. Hàm thuần (không mạng) để test được.

    Nguồn tin được (TRUST_CARDS): thẻ CARD_SELECTORS + ctaDirect trong JSON VN (đã lọc hết hạn).
    Nguồn còn lại (mọi link trên trang, chuỗi URL trong JSON): phải khớp PROMO_PATH."""
    site = SITES[code]
    now = now or datetime.now(timezone.utc)
    list_pages = {re.sub(r"/+$", "", page) for page in PROMO_LIST_PAGES.get(code, [])}
    trusted, loose, inline = _links_from_json(code, base, json_blobs, now)
    trusted = list(card_links) + trusted

    pages: set[str] = set()
    for link in trusted:
        url = normalize_promo_url(link, base, site)
        if url and url not in list_pages and (code in TRUST_CARDS or PROMO_PATH[code].search(_path(url))):
            pages.add(url)
    for link in loose + [x for x in all_links if x]:
        normalized = normalize_url(link, base, site)
        if not normalized:
            continue
        url, kind = normalized
        if kind == "page" and url not in list_pages and PROMO_PATH[code].search(_path(url)):
            pages.add(url)
    return sorted(pages) + [inline[url] for url in sorted(inline)]


def _links_from_json(code: str, base: str, json_blobs: list,
                     now: datetime) -> tuple[list[str], list[str], dict[str, dict]]:
    """JSON trên trang / API → (link tin được, link phải khớp PROMO_PATH, khuyến mãi popup VN theo URL)."""
    site = SITES[code]
    trusted: list[str] = []
    loose: list[str] = []
    inline: dict[str, dict] = {}
    for blob in json_blobs:
        if isinstance(blob, str):
            try:
                blob = json.loads(blob)
            except ValueError:
                continue
        if code == "VN":
            for item in vn_promotion_items(blob):
                if not vn_is_active(item, now):
                    continue
                cta = normalize_promo_url(item.get("ctaDirect") or "", base, site)
                if cta:
                    trusted.append(cta)
                doc = _vn_inline(item, base, cta)
                if doc and doc["url"] not in inline:
                    inline[doc["url"]] = doc
            continue                                      # JSON VN còn chứa link menu → không lấy tràn lan
        if code == "VJ":
            trusted += [VJ_PROMO_SECTION + slug for slug in _vj_post_slugs(blob)]
        loose += list(urls_in_json(blob))
    return trusted, loose, inline


def _path(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", url)


def normalize_promo_url(raw: str, base: str, cfg) -> str | None:
    """Chuẩn hoá link từ nguồn tin được: đúng host hãng, trang tiếng Việt (/vn/vi/…, /vi-vn/…), không phải
    file / đăng nhập / thanh toán. Khác normalize_url: nhận cả /vi-xx/ (trang đích khuyến mãi VN)."""
    raw = (raw or "").strip()
    if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
        return None
    try:
        parsed = urlparse(urljoin(base, raw))
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in cfg.hosts:
        return None
    if host == cfg.canonical_host.removeprefix("www.") or host in cfg.alias_hosts:
        host = cfg.canonical_host
    path = re.sub(r"/{2,}", "/", parsed.path).strip().rstrip("/") or "/"
    lower = path.lower()
    if not ((lower + "/").startswith(cfg.path_prefix) or VI_PATH.match(lower)):
        return None
    if DOC_EXT.search(lower) or SKIP_EXT.search(lower) or SKIP_PATH.search(lower) or lower.endswith(".html"):
        return None
    return f"https://{host}{path}"


def vn_promotion_items(obj) -> list[dict]:
    """Mọi phần tử promotionList trong JSON data-promotion của VN (tìm đệ quy)."""
    items = []
    if isinstance(obj, dict):
        items += [x for x in obj.get("promotionList") or [] if isinstance(x, dict)]
        for key, value in obj.items():
            if key != "promotionList":
                items += vn_promotion_items(value)
    elif isinstance(obj, list):
        for value in obj:
            items += vn_promotion_items(value)
    return items


def vn_is_active(item: dict, now: datetime) -> bool:
    """JSON VN chứa cả khuyến mãi đã hết hạn / chưa tới ngày hiển thị → bỏ."""
    end = _iso(item.get("effectiveEndDate"))
    show_from = _iso(item.get("displayStartDate"))
    expired = end and end < now
    not_yet_shown = show_from and show_from > now
    return not expired and not not_yet_shown


def _vn_inline(item: dict, base: str, cta: str | None = None) -> dict | None:
    """Nội dung popup "Xem chi tiết" (shortDescription trong JSON) → 1 trang HTML riêng."""
    title = re.sub(r"\s+", " ", item.get("title") or "").strip()
    body = item.get("shortDescription") or item.get("content") or ""
    min_chars = INLINE_WITH_CTA_MIN_CHARS if cta else INLINE_MIN_CHARS
    if not title or len(BeautifulSoup(body, "html.parser").get_text(" ", strip=True)) < min_chars:
        return None
    header = _applies_paragraph(item)
    if cta:
        header += f"<p>Chi tiết: {escape(cta)}</p>"
    list_page = re.sub(r"[?#].*$", "", base).rstrip("/")
    html = (f"<!DOCTYPE html><html lang='vi'><head><meta charset='utf-8'><title>{escape(title)}</title></head>"
            f"<body><main><h1>{escape(title)}</h1>{header}{body}</main></body></html>")
    return {"url": f"{list_page}#{slugify(title)}", "title": title, "html": html}


def _applies_paragraph(item: dict) -> str:
    """'<p>Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy</p>' (giờ VN); thiếu ngày nào bỏ ngày đó; không ngày nào → ''."""
    dates = []
    for value in (_iso(item.get("effectiveStartDate")), _iso(item.get("effectiveEndDate"))):
        if value:
            dates.append(value.astimezone(VN_TZ).strftime("%d/%m/%Y"))
    return f"<p>Thời gian áp dụng: {' – '.join(dates)}</p>" if dates else ""


def _iso(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def slugify(text: str) -> str:
    """Tiêu đề → slug không dấu (vd "Ưu đãi thẻ ABC" → "uu-dai-the-abc")."""
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()   # Mn = dấu thanh, dấu mũ
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX_CHARS] or "khuyen-mai"


def _vj_post_slugs(obj) -> list[str]:
    """Mọi "slug" bài viết VJ trong JSON API (tìm đệ quy)."""
    slugs = []
    if isinstance(obj, dict):
        slug = obj.get("slug")
        if isinstance(slug, str) and VJ_POST_SLUG.fullmatch(slug) and not slug.startswith("khuyen-mai-"):
            slugs.append(slug)
        for value in obj.values():
            slugs += _vj_post_slugs(value)
    elif isinstance(obj, list):
        for value in obj:
            slugs += _vj_post_slugs(value)
    return slugs


def promo_url(promo: Promo) -> str:
    return promo if isinstance(promo, str) else promo["url"]


# ── ghi DB ────────────────────────────────────────────────────────────────────────────────────────────────────

def sync_to_db(session, found: dict[str, list[Promo]], deactivate: bool = True) -> tuple[set[int], dict]:
    """Ghi link khuyến mãi vào crawler_urls (category=promotion, bật). Khuyến mãi chỉ có trong JSON (dict) →
    kind=inline, HTML dựng sẵn ghi thẳng vào kho raw + crawler_staging (FETCHED) → bước fetch bỏ qua, extract
    chạy lại khi nội dung đổi. deactivate=False: chỉ thêm / cập nhật, không tắt bài nào (chạy thử 1 trang danh
    sách — bài ở trang danh sách khác không bị coi là đã gỡ). Khuyến mãi KHÔNG còn trên trang danh sách
    → tắt + xoá chunk khỏi kb_chunks và Qdrant (đã kết thúc / bị gỡ). Hãng không tìm được link nào → không tắt gì
    (tránh xoá sạch khi trang danh sách lỗi). Trả (id các URL đang chạy, thống kê)."""
    now = datetime.now(timezone.utc)
    live_ids: set[int] = set()
    stats: dict = {}
    for code, items in found.items():
        airline = session.exec(select(Airline).where(Airline.code == code)).first()
        if not airline:
            continue
        airline_urls = session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))
        existing = {row.url: row for row in airline_urls}
        live_urls = [promo_url(promo) for promo in items]
        added, reactivated = _upsert_promo_urls(session, airline.id, items, existing, now)
        session.flush()                                   # inline cần url_row.id để tạo crawler_staging
        _write_inline_pages(session, code, items, existing, now)
        gone = _gone_promotions(existing, live_urls) if live_urls and deactivate else []
        _deactivate(session, gone, now)
        session.commit()
        if live_urls:
            live_ids |= {row.id for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)
                                                        .where(CrawlerUrl.url.in_(live_urls)))}
        stats[code] = {"found": len(live_urls), "added": added, "reactivated": reactivated, "deactivated": len(gone)}
        logger.info("[promo] %s: %d bài đang chạy → thêm %d, bật lại %d, tắt %d bài không còn trên trang danh sách",
                    code, len(live_urls), added, reactivated, len(gone))
    return live_ids, stats


def _upsert_promo_urls(session, airline_id: int, items: list[Promo], existing: dict[str, CrawlerUrl],
                       now: datetime) -> tuple[int, int]:
    """Thêm URL mới / bật lại URL cũ thành khuyến mãi đang chạy. Trả (số thêm, số bật lại). Cập nhật `existing`."""
    added = reactivated = 0
    for promo in items:
        url = promo_url(promo)
        kind = "inline" if isinstance(promo, dict) else "page"
        url_row = existing.get(url)
        if url_row is None:
            url_row = CrawlerUrl(airline_id=airline_id, url=url, category="promotion", kind=kind, is_active=True,
                                 title=promo["title"] if kind == "inline" else None)
            session.add(url_row)
            existing[url] = url_row
            added += 1
        elif url_row.category != "promotion" or not url_row.is_active or url_row.kind != kind:
            url_row.category, url_row.is_active, url_row.kind, url_row.updated_at = "promotion", True, kind, now
            session.add(url_row)
            reactivated += 1
    return added, reactivated


def _write_inline_pages(session, code: str, items: list[Promo], existing: dict[str, CrawlerUrl],
                        now: datetime) -> None:
    """Khuyến mãi inline: ghi HTML như đã tải xong (staging FETCHED).
    HTML không đổi so với lần trước → giữ nguyên staging (không extract / format lại)."""
    for promo in items:
        if not isinstance(promo, dict):
            continue
        url_row = existing[promo["url"]]
        data, path = promo["html"].encode("utf-8"), raw_path(code, promo["url"], "html")
        staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == url_row.id)).first()
        if staging is not None and staging.locked:       # admin đã sửa text tay → không ghi đè
            continue
        if _same_saved_html(staging, path, data):
            continue
        write_raw(path, data)
        staging = staging or CrawlerStaging(url_id=url_row.id)
        staging.status, staging.fetch_method = "FETCHED", "inline"
        staging.html_path, staging.final_url = path, promo["url"]
        staging.http_status, staging.fetched_at, staging.updated_at = 200, now, now
        staging.error_stage = staging.error_message = staging.skip_reason = None
        url_row.last_crawled_at = now
        session.add(staging)
        session.add(url_row)


def _same_saved_html(staging: CrawlerStaging | None, path: str, data: bytes) -> bool:
    try:
        return staging is not None and staging.html_path == path and read_raw(path) == data
    except OSError:                                       # file đã bị xoá → coi như khác, ghi lại
        return False


def _gone_promotions(existing: dict[str, CrawlerUrl], live_urls: list[str]) -> list[CrawlerUrl]:
    """Khuyến mãi đang bật nhưng không còn trên trang danh sách (đã kết thúc / bị gỡ)."""
    live = set(live_urls)
    return [row for row in existing.values() if row.category == "promotion" and row.is_active and row.url not in live]


def _deactivate(session, gone: list[CrawlerUrl], now: datetime) -> None:
    """Tắt URL + xoá điểm Qdrant, kb_chunks, flight_promotions của chúng (chưa commit)."""
    for url_row in gone:
        url_row.is_active, url_row.updated_at = False, now
        session.add(url_row)
    if not gone:
        return
    gone_ids = [url_row.id for url_row in gone]
    _drop_index(gone_ids)
    session.exec(delete(KbChunk).where(KbChunk.url_id.in_(gone_ids)))
    session.exec(delete(FlightPromotion).where(FlightPromotion.url_id.in_(gone_ids)))


def _drop_index(url_ids: list[int]) -> None:
    """Xoá điểm Qdrant của các URL. Qdrant lỗi / chưa chạy → chỉ cảnh báo (DB vẫn tắt + xoá chunk)."""
    try:
        # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi có khuyến mãi bị tắt
        from qdrant_client import models

        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
        get_client().delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids))])))
    except Exception as e:  # noqa: BLE001
        logger.warning("[promo] không xoá được point Qdrant của khuyến mãi đã tắt: %s", e)
