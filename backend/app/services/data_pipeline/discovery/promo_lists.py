"""
Luồng KHUYẾN MÃI — tìm link bài khuyến mãi đang chạy từ trang danh sách khuyến mãi của từng hãng.

Tách khỏi luồng chính sách vì: khuyến mãi đổi hằng tuần, và crawl cả site (discover.py) bỏ sót nhiều bài
(VN gần như không có link bài khuyến mãi trong sitemap / menu). Trang danh sách = nguồn đầy đủ + mới nhất.

    python -m app.services.data_pipeline.discovery.promo_lists            # chỉ IN link tìm được (không ghi DB)
    python -m app.services.data_pipeline.discovery.promo_lists VN --html  # + lưu HTML trang danh sách để soát
    python -m app.services.data_pipeline.run promo                        # tìm + ghi DB + xử lý đủ luồng

Mỗi trang danh sách: mở bằng trình duyệt, cuộn + bấm "Xem thêm", rồi gom link từ 3 nguồn:
  1. selector riêng của hãng (thẻ khuyến mãi, như bản cũ),
  2. JSON: thuộc tính data-* trên trang + API mà trang gọi (VN data-promotion, VJ /api/v1/post),
  3. mọi link trên trang có đường dẫn giống bài khuyến mãi (PROMO_PATH) — lưới an toàn khi giao diện đổi.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urljoin, urlparse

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
VJ_PROMO_SECTION = "/vi/news/khuyen-mai-1697696806643/"
# Khuyến mãi VN không có trang riêng (ưu đãi ngân hàng, ví, Grab/Be…): nội dung chỉ nằm trong JSON của trang
# danh sách → lưu thẳng thành 1 "trang" (kind=inline), bỏ bước tải. Ngắn hơn mức này = chỉ tiêu đề → bỏ.
# Có trang đích nhưng popup "Xem chi tiết" vẫn dài (điều kiện, cách nhận ưu đãi…) → lấy CẢ HAI: trang đích có thể chỉ
# là trang bán vé / trang thị trường khác (Mandai: /vi-sg/…), nội dung chính lại nằm trong popup.
INLINE_MIN_CHARS = 80
INLINE_WITH_CTA_MIN_CHARS = 500

LOAD_MORE = re.compile(r"xem thêm|tải thêm|load more|see more|view more", re.I)
LINKS_JS = """() => [...document.querySelectorAll('[href],[data-href],[data-url]')]
                 .map(e => e.getAttribute('href') || e.getAttribute('data-href') || e.getAttribute('data-url'))"""
DATA_JSON_JS = """() => [...document.querySelectorAll('*')].flatMap(e => [...e.attributes]
                 .filter(a => a.name.startsWith('data-') && a.value.length > 20 && /^[\\[{]/.test(a.value.trim()))
                 .map(a => a.value))"""

Promo = str | dict      # str: URL cần tải | dict: {"url", "title", "html"} khuyến mãi không có trang riêng


def parse_links(code: str, base: str, card_links: list[str], all_links: list[str], json_blobs: list,
                now: datetime | None = None) -> list[Promo]:
    """Gom + chuẩn hoá khuyến mãi từ 1 trang danh sách. Hàm thuần (không mạng) để test được.

    Nguồn tin được (TRUST_CARDS): thẻ CARD_SELECTORS + ctaDirect trong JSON VN (đã lọc hết hạn).
    Nguồn còn lại (mọi link trên trang, chuỗi URL trong JSON): phải khớp PROMO_PATH."""
    cfg = SITES[code]
    now = now or datetime.now(timezone.utc)
    lists = {re.sub(r"/+$", "", p) for p in PROMO_LIST_PAGES.get(code, [])}
    trusted: list[str] = list(card_links)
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
                cta = normalize_promo_url(item.get("ctaDirect") or "", base, cfg)
                if cta:
                    trusted.append(cta)
                doc = _vn_inline(item, base, cta)
                if doc and doc["url"] not in inline:
                    inline[doc["url"]] = doc
            continue                                      # JSON VN còn chứa link menu → không lấy tràn lan
        if code == "VJ":                                  # API VJ chỉ trả slug bài → ghép vào mục khuyến mãi
            trusted += [VJ_PROMO_SECTION + s for s in _slugs(blob)]
        loose += list(urls_in_json(blob))

    out: set[str] = set()
    for link in trusted:
        n = normalize_promo_url(link, base, cfg)
        if n and n not in lists and (code in TRUST_CARDS or PROMO_PATH[code].search(_path(n))):
            out.add(n)
    for link in loose + [x for x in all_links if x]:
        n = normalize_url(link, base, cfg)
        if n and n[1] == "page" and n[0] not in lists and PROMO_PATH[code].search(_path(n[0])):
            out.add(n[0])
    return sorted(out) + [inline[k] for k in sorted(inline)]


def _path(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", url)


def normalize_promo_url(raw: str, base: str, cfg) -> str | None:
    """Chuẩn hoá link từ nguồn tin được: đúng host hãng, trang tiếng Việt (/vn/vi/…, /vi-vn/…), không phải
    file / đăng nhập / thanh toán. Khác normalize_url: nhận cả /vi-xx/ (trang đích khuyến mãi VN)."""
    raw = (raw or "").strip()
    if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
        return None
    try:
        u = urlparse(urljoin(base, raw))
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or host not in cfg.hosts:
        return None
    if host == cfg.canonical_host.removeprefix("www.") or host in cfg.alias_hosts:
        host = cfg.canonical_host
    path = re.sub(r"/{2,}", "/", u.path).strip().rstrip("/") or "/"
    low = path.lower()
    if not ((low + "/").startswith(cfg.path_prefix) or VI_PATH.match(low)):
        return None
    if DOC_EXT.search(low) or SKIP_EXT.search(low) or SKIP_PATH.search(low) or low.endswith(".html"):
        return None
    return f"https://{host}{path}"


def vn_promotion_items(obj) -> list[dict]:
    """Mọi phần tử promotionList trong JSON data-promotion của VN."""
    out = []
    if isinstance(obj, dict):
        out += [x for x in obj.get("promotionList") or [] if isinstance(x, dict)]
        for k, v in obj.items():
            if k != "promotionList":
                out += vn_promotion_items(v)
    elif isinstance(obj, list):
        for v in obj:
            out += vn_promotion_items(v)
    return out


def _iso(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def vn_is_active(item: dict, now: datetime) -> bool:
    """JSON VN chứa cả khuyến mãi đã hết hạn / chưa tới ngày hiển thị → bỏ."""
    end, show = _iso(item.get("effectiveEndDate")), _iso(item.get("displayStartDate"))
    return not (end and end < now) and not (show and show > now)


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:80] or "khuyen-mai"


def _vn_inline(item: dict, base: str, cta: str | None = None) -> dict | None:
    """Nội dung popup "Xem chi tiết" (shortDescription trong JSON) → 1 trang HTML riêng."""
    from bs4 import BeautifulSoup
    title = re.sub(r"\s+", " ", item.get("title") or "").strip()
    body = item.get("shortDescription") or item.get("content") or ""
    need = INLINE_WITH_CTA_MIN_CHARS if cta else INLINE_MIN_CHARS
    if not title or len(BeautifulSoup(body, "html.parser").get_text(" ", strip=True)) < need:
        return None
    vn = timezone(timedelta(hours=7))
    d = [x.astimezone(vn).strftime("%d/%m/%Y") for x in (_iso(item.get("effectiveStartDate")),
                                                         _iso(item.get("effectiveEndDate"))) if x]
    when = f"<p>Thời gian áp dụng: {' – '.join(d)}</p>" if d else ""
    if cta:
        when += f"<p>Chi tiết: {escape(cta)}</p>"
    page = re.sub(r"[?#].*$", "", base).rstrip("/")
    html = (f"<!DOCTYPE html><html lang='vi'><head><meta charset='utf-8'><title>{escape(title)}</title></head>"
            f"<body><main><h1>{escape(title)}</h1>{when}{body}</main></body></html>")
    return {"url": f"{page}#{slugify(title)}", "title": title, "html": html}


def _slugs(obj) -> list[str]:
    out = []
    if isinstance(obj, dict):
        s = obj.get("slug")
        if isinstance(s, str) and re.fullmatch(r"[a-z0-9-]+-\d{10,}", s) and not s.startswith("khuyen-mai-"):
            out.append(s)
        for v in obj.values():
            out += _slugs(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _slugs(v)
    return out


def promo_url(p: Promo) -> str:
    return p if isinstance(p, str) else p["url"]


async def collect_raw(browser, code: str, url: str, save_html: str | None = None) -> dict:
    """Mở 1 trang danh sách, cuộn + bấm "Xem thêm" → dữ liệu thô: thẻ, mọi link, JSON, HTML đã render."""
    ctx = await browser.new_context(user_agent=UA, locale="vi-VN")
    await ctx.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font")
                    else r.continue_())
    page = await ctx.new_page()
    api: list = []

    async def on_response(resp):                         # API danh sách bài (SPA)
        try:
            if resp.request.resource_type in ("xhr", "fetch") and "json" in resp.headers.get("content-type", ""):
                api.append(await resp.json())
        except Exception:  # noqa: BLE001
            pass

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await _settle(page)
        for _ in range(15):                              # cuộn + "Xem thêm" để lộ hết thẻ
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await _settle(page)
            btn = page.locator("button, a, [role=button]").filter(has_text=LOAD_MORE).first
            try:
                if not await btn.is_visible():
                    break
                await btn.click(timeout=3000)
            except Exception:  # noqa: BLE001
                break
        cards: list[str] = []
        for sel in CARD_SELECTORS.get(code, []):
            try:
                cards += await page.eval_on_selector_all(sel, "els => els.map(e => e.getAttribute('href'))")
            except Exception:  # noqa: BLE001
                pass
        html = await page.content()
        if save_html:
            with open(save_html, "w", encoding="utf-8") as f:
                f.write(html)
        return {"base": page.url, "cards": [c for c in cards if c], "all_links": await page.evaluate(LINKS_JS),
                "blobs": await page.evaluate(DATA_JSON_JS) + api, "html": html}
    finally:
        await ctx.close()


def raw_from_html(code: str, base: str, html: str) -> dict:
    """Như collect_raw nhưng từ file HTML đã lưu (chạy offline / test)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    cards = [e.get("href") for sel in CARD_SELECTORS.get(code, []) for e in soup.select(sel) if e.get("href")]
    links = [e.get("href") or e.get("data-href") or e.get("data-url")
             for e in soup.select("[href],[data-href],[data-url]")]
    blobs = [v for e in soup.find_all(True) for k, v in e.attrs.items()
             if k.startswith("data-") and isinstance(v, str) and len(v) > 20 and v.strip()[:1] in "[{"]
    return {"base": base, "cards": cards, "all_links": links, "blobs": blobs, "html": html}


async def _collect_page(browser, code: str, url: str, save_html: str | None = None) -> list[Promo]:
    raw = await collect_raw(browser, code, url, save_html)
    links = parse_links(code, raw["base"], raw["cards"], raw["all_links"], raw["blobs"])
    n_inline = sum(isinstance(x, dict) for x in links)
    logger.info("[promo] %s %s → %d thẻ, %d link trên trang, %d JSON → %d trang khuyến mãi + %d khuyến mãi "
                "chỉ có trong JSON", code, url, len(raw["cards"]), len(raw["all_links"]), len(raw["blobs"]),
                len(links) - n_inline, n_inline)
    return links


async def _settle(page) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=5000)
    except Exception:  # noqa: BLE001
        pass


async def acollect(codes: list[str], save_html: bool = False,
                   pages: list[str] | None = None) -> dict[str, list[Promo]]:
    """pages: chỉ đọc các trang danh sách này (chạy thử 1 trang), mặc định mọi trang trong PROMO_LIST_PAGES."""
    from playwright.async_api import async_playwright
    out: dict[str, list[str]] = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            for code in codes:
                links: dict[str, Promo] = {}
                todo = PROMO_LIST_PAGES.get(code, [])
                if pages:
                    todo = [p for p in pages if urlparse(p).hostname in SITES[code].hosts]
                    if not todo:
                        continue
                for i, url in enumerate(todo):
                    try:
                        html = f"promo_list_{code}_{i}.html" if save_html else None
                        for p in await _collect_page(browser, code, url, html):
                            links.setdefault(promo_url(p), p)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("[promo] %s %s lỗi: %s", code, url, e)
                out[code] = [links[k] for k in sorted(links)]
        finally:
            await browser.close()
    return out


def sync_to_db(session, found: dict[str, list[Promo]], deactivate: bool = True) -> tuple[set[int], dict]:
    """Ghi link khuyến mãi vào crawler_urls (category=promotion, bật). Khuyến mãi chỉ có trong JSON (dict) →
    kind=inline, HTML dựng sẵn ghi thẳng vào kho raw + crawler_staging (FETCHED) → bước fetch bỏ qua, extract
    chạy lại khi nội dung đổi. deactivate=False: chỉ thêm / cập nhật, không tắt bài nào (chạy thử 1 trang danh
    sách — bài ở trang danh sách khác không bị coi là đã gỡ). Khuyến mãi KHÔNG còn trên trang danh sách
    → tắt + xoá chunk khỏi kb_chunks và Qdrant (đã kết thúc / bị gỡ). Hãng không tìm được link nào → không tắt gì
    (tránh xoá sạch khi trang danh sách lỗi). Trả (id các URL đang chạy, thống kê)."""
    from sqlmodel import delete, select

    from app.database.models.airline import Airline
    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl
    from app.database.models.flight_promotion import FlightPromotion
    from app.database.models.kb_chunk import KbChunk
    from app.services.data_pipeline.storage import raw_path, read_raw, write_raw

    now = datetime.now(timezone.utc)
    ids: set[int] = set()
    stats: dict = {}
    for code, items in found.items():
        airline = session.exec(select(Airline).where(Airline.code == code)).first()
        if not airline:
            continue
        existing = {u.url: u for u in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
        links = [promo_url(p) for p in items]
        added = reactivated = 0
        for p in items:
            url, kind = promo_url(p), ("inline" if isinstance(p, dict) else "page")
            u = existing.get(url)
            if u is None:
                u = CrawlerUrl(airline_id=airline.id, url=url, category="promotion", kind=kind, is_active=True,
                               title=p["title"] if kind == "inline" else None)
                session.add(u)
                existing[url] = u
                added += 1
            elif u.category != "promotion" or not u.is_active or u.kind != kind:
                u.category, u.is_active, u.kind, u.updated_at = "promotion", True, kind, now
                session.add(u)
                reactivated += 1
        session.flush()
        for p in items:                                   # khuyến mãi inline: ghi HTML như đã tải xong
            if not isinstance(p, dict):
                continue
            u = existing[p["url"]]
            data, path = p["html"].encode("utf-8"), raw_path(code, p["url"], "html")
            st = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == u.id)).first()
            try:
                same = st is not None and st.html_path == path and read_raw(path) == data
            except OSError:
                same = False
            if same:
                continue
            write_raw(path, data)
            st = st or CrawlerStaging(url_id=u.id)
            st.status, st.fetch_method, st.html_path, st.final_url = "FETCHED", "inline", path, p["url"]
            st.http_status, st.fetched_at, st.updated_at = 200, now, now
            st.error_stage = st.error_message = st.skip_reason = None
            u.last_crawled_at = now
            session.add(st)
            session.add(u)
        live = set(links)
        gone = [u for u in existing.values() if u.category == "promotion" and u.is_active and u.url not in live] \
            if links and deactivate else []
        for u in gone:
            u.is_active, u.updated_at = False, now
            session.add(u)
        if gone:
            _drop_index([u.id for u in gone])
            session.exec(delete(KbChunk).where(KbChunk.url_id.in_([u.id for u in gone])))
            session.exec(delete(FlightPromotion).where(FlightPromotion.url_id.in_([u.id for u in gone])))
        session.commit()
        ids |= {u.id for u in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)
                                           .where(CrawlerUrl.url.in_(links)))} if links else set()
        stats[code] = {"found": len(links), "added": added, "reactivated": reactivated, "deactivated": len(gone)}
        logger.info("[promo] %s: %d bài đang chạy → thêm %d, bật lại %d, tắt %d bài không còn trên trang danh sách",
                    code, len(links), added, reactivated, len(gone))
    return ids, stats


def _drop_index(url_ids: list[int]) -> None:
    try:
        from qdrant_client import models

        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
        get_client().delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids))])))
    except Exception as e:  # noqa: BLE001
        logger.warning("[promo] không xoá được point Qdrant của khuyến mãi đã tắt: %s", e)


def main() -> None:
    ap = argparse.ArgumentParser(description="In link bài khuyến mãi tìm được từ trang danh sách (không ghi DB)")
    ap.add_argument("airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--html", action="store_true", help="lưu HTML trang danh sách ra promo_list_{HÃNG}_{i}.html")
    a = ap.parse_args()
    found = asyncio.run(acollect([c.upper() for c in a.airline], a.html))
    for code, items in found.items():
        pages = [p for p in items if isinstance(p, str)]
        inline = [p for p in items if isinstance(p, dict)]
        print(f"\n{code}: {len(pages)} trang khuyến mãi (sẽ tải)")
        for u in pages:
            print("  " + u)
        print(f"{code}: {len(inline)} khuyến mãi không có trang riêng (lấy nội dung từ JSON trang danh sách)")
        for p in inline:
            print(f"  {p['title'][:90]}  →  {p['url']}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    main()