"""
Tìm URL website hãng bay (VN, QH, VJ).

    python -m app.services.data_pipeline.discovery.discover VN QH VJ
    python -m app.services.data_pipeline.discovery.discover VJ --max-pages 500 --no-db
    python -m app.services.data_pipeline.discovery.discover VN QH VJ --out-dir crawler_logs/new   # chạy thử, so sánh
    python -m app.services.data_pipeline.discovery.discover VN --seed-file crawler_logs/old/VN_all.jsonl
        # mở lại + kiểm tra danh sách URL cũ (kể cả URL bản cũ lấy từ API/tab/kho lưu trữ) và tìm thêm từ đó

Luồng cho mỗi hãng:
  1. sitemap_urls()  đọc sitemap XML → danh sách URL
  2. Crawler.run()   BFS: mở seeds, rồi URL sitemap, rồi link tìm thấy trong các trang (tới max_pages)
                     VN/QH: tải HTML tĩnh; VJ (SPA): Playwright, cuộn + bấm "Xem thêm", gom link trong JSON API
  3. write_results() crawler_logs/{HÃNG}_all.jsonl  (+ {HÃNG}_invalid.txt)
  4. save_to_db()    phân loại + lưu bảng crawler_urls (categorize)

Mỗi dòng _all.jsonl: {url, kind: page|document, source: crawl|sitemap, depth, title?}
  source=crawl   — trang ĐÃ MỞ được (có title) → chắc chắn còn sống
  source=sitemap — có trong sitemap nhưng chưa kịp mở (hết max_pages) → bước fetch của pipeline sẽ kiểm tra
"""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup

from app.services.data_pipeline.discovery import sites
from app.services.data_pipeline.discovery.sites import (HEADERS, MAX_LOAD_MORE, PAGE_TIMEOUT_S,
                                                                  SITEMAP_MAX_FILES, SITES, UA, SiteConfig)
from app.services.data_pipeline.discovery.urls import localize, normalize_url, urls_in_json

logger = logging.getLogger(__name__)

SOFT_404 = re.compile(r"\b404\b|không tìm thấy|khong tim thay|page not found|not found|không tồn tại|"
                      r"đã bị xóa|no longer available", re.I)
LOAD_MORE = re.compile(r"^\s*(xem thêm|tải thêm|hiển thị thêm|load more|show more|view more)\s*$", re.I)
# nút "Xem thêm" tải thêm tại chỗ (không phải link sang trang khác)
LOAD_MORE_SELECTOR = "button, [role=button], a:not([href]), a[href='#'], a[href^='javascript']"
LINKS_JS = """() => [...document.querySelectorAll('[href],[data-href],[data-url]')]
                     .map(e => e.getAttribute('href') || e.getAttribute('data-href') || e.getAttribute('data-url'))"""


# ═══════════════════════════ 1. Sitemap ═══════════════════════════
def _get(url: str, timeout: int = 20) -> requests.Response | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        return r if r.status_code == 200 else None
    except requests.RequestException:
        return None


def _read_sitemap(url: str) -> list[str]:
    """1 file sitemap (có thể .gz) → mọi <loc> trong đó (URL trang hoặc sitemap con)."""
    r = _get(url)
    if not r:
        return []
    body = r.content
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except OSError:
            return []
    return re.findall(r"<(?:\w+:)?loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</(?:\w+:)?loc>",
                      body.decode("utf-8", "ignore"), re.S | re.I)


def sitemap_urls(cfg: SiteConfig) -> set[str]:
    """robots.txt (dòng Sitemap:) + /sitemap.xml → đọc đệ quy sitemap index → URL trang đã lọc."""
    todo: list[str] = []
    for host in sorted(h for h in cfg.hosts if h != cfg.canonical_host.removeprefix("www.")):
        todo.append(f"https://{host}/sitemap.xml")
        robots = _get(f"https://{host}/robots.txt")
        if robots:
            todo += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots.text)
    done: set[str] = set()
    pages: set[str] = set()
    with ThreadPoolExecutor(max_workers=8) as pool:
        while todo and len(done) < SITEMAP_MAX_FILES:
            batch = [u for u in dict.fromkeys(todo) if u not in done][: SITEMAP_MAX_FILES - len(done)]
            done.update(batch)
            todo = []
            for locs in pool.map(_read_sitemap, batch):
                for loc in locs:
                    if re.search(r"\.xml(\.gz)?($|\?)", loc, re.I):
                        todo.append(loc)          # sitemap con → đọc ở vòng sau
                    else:
                        pages.add(loc)
            logger.info(f"[discovery] {cfg.code}: sitemap đã đọc {len(done)} file, {len(pages)} URL")
    kept = {n[0] for u in pages if (n := normalize_url(u, u, cfg))}
    localized = {x for u in pages if not normalize_url(u, u, cfg) and (x := localize(u, cfg))} - kept
    logger.info(f"[discovery] {cfg.code}: sitemap → {len(kept)}/{len(pages)} URL sau lọc"
                + (" (site không có sitemap XML hoặc bị chặn — chỉ crawl từ seeds)" if not pages else "")
                + (f", + {len(localized)} URL ghép tiền tố tiếng Việt" if localized else ""))
    return kept | localized


def read_seed_file(path: str) -> set[str]:
    """URL từ file: .jsonl ({"url": …} mỗi dòng — vd {HÃNG}_all.jsonl cũ), .json (danh sách), hoặc .txt (1 URL/dòng)."""
    with open(path, encoding="utf-8") as f:
        if path.endswith(".jsonl"):
            return {json.loads(line)["url"] for line in f if line.strip()}
        if path.endswith(".json"):
            return set(json.load(f))
        return {line.strip() for line in f if line.strip().startswith("http")}


# ═══════════════════════════ 2. Crawl ═══════════════════════════
@dataclass
class Fetched:
    """Kết quả mở 1 trang."""
    status: int
    final_url: str
    title: str = ""
    text_len: int = 0
    links: set[str] = field(default_factory=set)


class Crawler:
    """BFS từ seeds: mở trang → lưu nếu hợp lệ → thêm link mới vào hàng đợi (tới max_depth / max_pages)."""

    def __init__(self, cfg: SiteConfig, max_pages: int | None = None, max_depth: int | None = None):
        self.cfg = cfg
        self.max_pages = max_pages or cfg.max_pages
        self.max_depth = cfg.max_depth if max_depth is None else max_depth
        self.queue: deque[tuple[str, int]] = deque()   # (url, độ sâu)
        self.seen: set[str] = set()
        self.pages: dict[str, dict] = {}               # url → {url, kind, source, depth, title}
        self.docs: dict[str, dict] = {}
        self.invalid: dict[str, str] = {}              # url → lý do
        self.opened = 0
        self.visited: set[str] = set()                 # URL đã mở (kể cả lỗi / chuyển hướng)
        self.active = 0
        self.browser = None
        self._last_log = 0.0

    # ── hàng đợi ──
    def add(self, raw: str, base: str, depth: int) -> None:
        norm = normalize_url(raw, base, self.cfg)
        if not norm or norm[0] in self.seen:
            return
        url, kind = norm
        self.seen.add(url)
        if kind == "document":
            self.docs[url] = {"url": url, "kind": "document", "source": "crawl", "depth": depth}
        elif depth <= self.max_depth:
            self.queue.append((url, depth))

    # ── chạy ──
    async def run(self, extra: set[str] = frozenset()) -> None:
        """extra: URL từ sitemap / --seed-file — mở sau seeds (độ sâu 1)."""
        for s in self.cfg.seeds:
            self.add(s, s, 0)
        for u in sorted(extra):
            self.add(u, u, 1)
        t0 = time.monotonic()
        logger.info(f"[discovery] {self.cfg.code}: bắt đầu crawl {len(self.queue)} URL ban đầu "
                    f"({len(self.cfg.seeds)} seed + sitemap/seed-file) — mở bằng {self.cfg.render}, {self.cfg.concurrency} luồng, "
                    f"tối đa {self.max_pages} trang")
        self._last_log = t0
        if self.cfg.render == "browser":
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                self.browser = await p.chromium.launch(headless=True)
                await asyncio.gather(*(self._worker() for _ in range(self.cfg.concurrency)))
                await self.browser.close()
        else:
            await asyncio.gather(*(self._worker() for _ in range(self.cfg.concurrency)))
        logger.info(f"[discovery] {self.cfg.code}: đã mở {self.opened} trang trong "
                    f"{(time.monotonic() - t0) / 60:.1f} phút — hợp lệ {len(self.pages)}, lỗi {len(self.invalid)}, "
                    f"tài liệu {len(self.docs)}, còn {len(self.queue)} URL chưa mở (hết ngân sách / độ sâu)")

    async def _worker(self) -> None:
        while self.opened < self.max_pages:
            if not self.queue:
                if self.active == 0:
                    return                      # hết việc và không ai đang mở trang → xong
                await asyncio.sleep(0.2)        # worker khác có thể sắp thêm link mới
                continue
            url, depth = self.queue.popleft()
            self.opened += 1
            self.visited.add(url)
            self.active += 1
            try:
                await self._visit(url, depth)
            except Exception as e:  # noqa: BLE001 — 1 trang lỗi không làm dừng cả crawl
                self.invalid[url] = f"lỗi: {type(e).__name__}"
                logger.warning(f"[discovery] {self.cfg.code}: {url} ✗ {type(e).__name__}: {str(e)[:120]}")
            finally:
                self.active -= 1
            if time.monotonic() - self._last_log >= 20:     # tiến độ mỗi 20 giây
                self._last_log = time.monotonic()
                logger.info(f"[discovery] {self.cfg.code}: đã mở {self.opened}/{self.max_pages} | "
                            f"hợp lệ {len(self.pages)} | lỗi {len(self.invalid)} | hàng đợi {len(self.queue)}")
            await asyncio.sleep(self.cfg.delay_s)

    async def _visit(self, url: str, depth: int) -> None:
        fetch = self._fetch_browser if self.cfg.render == "browser" else self._fetch_http
        f = None
        for attempt in range(2):                # lỗi mạng / quá giờ → thử lại 1 lần
            try:
                f = await asyncio.wait_for(fetch(url), PAGE_TIMEOUT_S)
                break
            except (asyncio.TimeoutError, requests.RequestException):
                if attempt:
                    raise
        if f.status == 415:
            self.invalid[url] = "không_phải_html"
            return
        if f.status >= 400:
            self.invalid[url] = f"http_{f.status}"
            return
        if SOFT_404.search(f.title) or f.text_len < 80:
            self.invalid[url] = "soft404"
            return
        final = normalize_url(f.final_url, f.final_url, self.cfg)
        canonical = final[0] if final else url       # lưu theo URL sau chuyển hướng
        self.seen.add(canonical)
        self.pages[canonical] = {"url": canonical, "kind": "page", "source": "crawl", "depth": depth,
                                 "title": f.title[:200]}
        for link in f.links:
            self.add(link, f.final_url, depth + 1)

    # ── mở 1 trang ──
    async def _fetch_http(self, url: str) -> Fetched:
        r = await asyncio.to_thread(requests.get, url, headers=HEADERS, timeout=30)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
            return Fetched(r.status_code if r.status_code >= 400 else 415, r.url)
        soup = BeautifulSoup(r.text, "html.parser")
        links = {a["href"] for a in soup.find_all("a", href=True)}
        title = soup.title.get_text(strip=True) if soup.title else ""
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        return Fetched(r.status_code, r.url, title, len(soup.get_text(" ", strip=True)), links)

    async def _fetch_browser(self, url: str) -> Fetched:
        ctx = await self.browser.new_context(user_agent=UA, locale="vi-VN")
        await ctx.route("**/*", lambda route: route.abort()
                        if route.request.resource_type in ("image", "media", "font") else route.continue_())
        page = await ctx.new_page()
        api_links: set[str] = set()

        async def collect_api(resp):            # SPA tải danh sách bài viết qua API JSON
            try:
                if resp.request.resource_type in ("xhr", "fetch") and "json" in resp.headers.get("content-type", ""):
                    api_links.update(urls_in_json(await resp.json()))
            except Exception:  # noqa: BLE001
                pass

        page.on("response", collect_api)
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = resp.status if resp else 0
            if status >= 400:
                return Fetched(status, page.url)
            if self.cfg.root_selector:
                try:
                    await page.wait_for_selector(self.cfg.root_selector, timeout=10000)
                except Exception:  # noqa: BLE001
                    pass
            await self._settle(page)
            await self._load_more(page)
            text_len = await page.evaluate("document.body ? document.body.innerText.length : 0")
            links = {x for x in await page.evaluate(LINKS_JS) if x}
            return Fetched(status, page.url, await page.title(), text_len, links | api_links)
        finally:
            await ctx.close()

    @staticmethod
    async def _settle(page) -> None:
        try:
            await page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:  # noqa: BLE001
            pass

    async def _load_more(self, page) -> None:
        """Cuộn xuống cuối + bấm "Xem thêm" (tối đa MAX_LOAD_MORE lần) để lộ thêm bài trong danh sách."""
        for _ in range(MAX_LOAD_MORE):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await self._settle(page)
            btn = page.locator(LOAD_MORE_SELECTOR).filter(has_text=LOAD_MORE).first
            try:
                if not await btn.is_visible():
                    return
                await btn.click(timeout=3000)
            except Exception:  # noqa: BLE001
                return


# ═══════════════════════════ 3. Ghi kết quả ═══════════════════════════
def write_results(code: str, crawler: Crawler, from_sitemap: set[str]) -> list[dict]:
    """Gộp trang đã mở + tài liệu + URL sitemap chưa mở → {HÃNG}_all.jsonl; URL lỗi → {HÃNG}_invalid.txt."""
    items = {**crawler.docs, **crawler.pages}
    for url in from_sitemap:
        if url not in items and url not in crawler.visited:
            items[url] = {"url": url, "kind": "page", "source": "sitemap", "depth": None}
    rows = sorted(items.values(), key=lambda x: x["url"])
    os.makedirs(sites.LOG_DIR, exist_ok=True)
    with open(f"{sites.LOG_DIR}/{code}_all.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(f"{sites.LOG_DIR}/{code}_invalid.txt", "w", encoding="utf-8") as f:
        for url, reason in sorted(crawler.invalid.items()):
            f.write(f"{reason}\t{url}\n")
    n_sitemap = sum(1 for r in rows if r["source"] == "sitemap")
    logger.info(f"[discovery] {code}: ghi {len(rows)} URL vào {sites.LOG_DIR}/{code}_all.jsonl "
                f"({len(crawler.pages)} đã mở, {n_sitemap} từ sitemap chưa mở, {len(crawler.docs)} tài liệu)")
    return rows


# ═══════════════════════════ API ═══════════════════════════
async def adiscover_urls(code: str, max_pages: int | None = None, max_depth: int | None = None,
                         use_sitemap: bool = True, seed_file: str | None = None) -> list[dict]:
    cfg = SITES[code]
    from_sitemap = await asyncio.to_thread(sitemap_urls, cfg) if use_sitemap else set()
    extra = set(from_sitemap)
    if seed_file:
        seeds = {n[0] for u in read_seed_file(seed_file) if (n := normalize_url(u, u, cfg)) and n[1] == "page"}
        logger.info(f"[discovery] {code}: + {len(seeds)} URL từ {seed_file} (sẽ mở lại để kiểm tra)")
        extra |= seeds
    crawler = Crawler(cfg, max_pages, max_depth)
    await crawler.run(extra)
    return write_results(code, crawler, from_sitemap)


def discover_urls(code: str, **kw) -> list[dict]:
    return asyncio.run(adiscover_urls(code, **kw))


def main() -> None:
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    ap = argparse.ArgumentParser(description="Tìm URL website hãng bay")
    ap.add_argument("codes", nargs="+", choices=list(SITES), help="VN QH VJ")
    ap.add_argument("--max-pages", type=int, help="số trang tối đa được mở (mặc định theo config)")
    ap.add_argument("--max-depth", type=int, help="độ sâu tối đa (mặc định theo config)")
    ap.add_argument("--no-sitemap", action="store_true", help="không đọc sitemap, chỉ crawl từ seeds")
    ap.add_argument("--no-db", action="store_true", help="chỉ ghi file, không lưu bảng crawler_urls")
    ap.add_argument("--seed-file", help="thêm URL từ file (vd crawler_logs/old/VN_all.jsonl) làm điểm xuất phát; "
                                        "có thể dùng {code} trong đường dẫn khi chạy nhiều hãng")
    ap.add_argument("--out-dir", help="ghi kết quả vào thư mục khác (vd crawler_logs/new) để so với lần trước; "
                                      "kèm --out-dir thì không lưu DB")
    a = ap.parse_args()
    if a.out_dir:
        sites.LOG_DIR, a.no_db = a.out_dir, True
    for code in a.codes:
        discover_urls(code, max_pages=a.max_pages, max_depth=a.max_depth, use_sitemap=not a.no_sitemap,
                      seed_file=a.seed_file.format(code=code) if a.seed_file else None)
        if not a.no_db:
            try:
                from app.services.data_pipeline.discovery.categorize import save_to_db
                save_to_db([code])
            except Exception as e:  # noqa: BLE001 — DB chưa sẵn sàng: file vẫn còn, import sau
                logger.warning(f"[discovery] {code}: chưa lưu được DB ({e}) — chạy sau: "
                               f"python -m app.services.data_pipeline.run import --airline {code}")


if __name__ == "__main__":
    main()
