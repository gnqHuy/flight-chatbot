"""
Tìm URL website hãng bay (VN, QH, VJ).

    python -m app.services.data_pipeline discover crawl VN QH VJ
    python -m app.services.data_pipeline discover crawl VJ --max-pages 500 --no-db
    python -m app.services.data_pipeline discover crawl VN QH VJ --out-dir crawler_logs/new   # chạy thử, so sánh
    python -m app.services.data_pipeline discover crawl VN --seed-file crawler_logs/old/VN_all.jsonl
        # mở lại + kiểm tra danh sách URL cũ (kể cả URL bản cũ lấy từ API/tab/kho lưu trữ) và tìm thêm từ đó

Luồng cho mỗi hãng:
  1. sitemap_urls()  đọc sitemap XML → danh sách URL
  2. Crawler.run()   BFS: mở seeds, rồi URL sitemap, rồi link tìm thấy trong các trang (tới max_pages)
                     VN/QH: tải HTML tĩnh; VJ (SPA): Playwright, cuộn + bấm "Xem thêm", gom link trong JSON API
  3. write_results() crawler_logs/{HÃNG}_all.jsonl  (+ {HÃNG}_invalid.txt)
  4. save_to_db()    phân loại + lưu bảng crawler_urls (categorize) — CLI gọi sau mỗi hãng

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
SOFT_404_MIN_CHARS = 80              # trang ít chữ hơn → coi là trang lỗi / rỗng
LOAD_MORE = re.compile(r"^\s*(xem thêm|tải thêm|hiển thị thêm|load more|show more|view more)\s*$", re.I)
# nút "Xem thêm" tải thêm tại chỗ (không phải link sang trang khác)
LOAD_MORE_SELECTOR = "button, [role=button], a:not([href]), a[href='#'], a[href^='javascript']"
LINKS_JS = """() => [...document.querySelectorAll('[href],[data-href],[data-url]')]
                     .map(e => e.getAttribute('href') || e.getAttribute('data-href') || e.getAttribute('data-url'))"""
SITEMAP_LOC = re.compile(r"<(?:\w+:)?loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</(?:\w+:)?loc>", re.S | re.I)
SITEMAP_FILE = re.compile(r"\.xml(\.gz)?($|\?)", re.I)          # <loc> trỏ tới sitemap con
ROBOTS_SITEMAP = re.compile(r"(?im)^\s*sitemap:\s*(\S+)")
GZIP_MAGIC = b"\x1f\x8b"

SITEMAP_TIMEOUT_S = 20
SITEMAP_WORKERS = 8
HTTP_TIMEOUT_S = 30
BROWSER_GOTO_TIMEOUT_MS = 45000
ROOT_SELECTOR_TIMEOUT_MS = 10000     # SPA: chờ khung nội dung (cfg.root_selector) render
SETTLE_TIMEOUT_MS = 3000
CLICK_TIMEOUT_MS = 3000
BLOCKED_RESOURCES = ("image", "media", "font")
IDLE_WAIT_S = 0.2                    # hàng đợi rỗng nhưng worker khác đang mở trang → chờ link mới
PROGRESS_EVERY_S = 20                # log tiến độ mỗi 20 giây
TITLE_MAX_CHARS = 200


# ═══════════════════════════ API ═══════════════════════════
async def adiscover_urls(code: str, max_pages: int | None = None, max_depth: int | None = None,
                         use_sitemap: bool = True, seed_file: str | None = None) -> list[dict]:
    cfg = SITES[code]
    from_sitemap = await asyncio.to_thread(sitemap_urls, cfg) if use_sitemap else set()
    extra = set(from_sitemap)
    if seed_file:
        seeds = _seed_pages(seed_file, cfg)
        logger.info(f"[discovery] {code}: + {len(seeds)} URL từ {seed_file} (sẽ mở lại để kiểm tra)")
        extra |= seeds
    crawler = Crawler(cfg, max_pages, max_depth)
    await crawler.run(extra)
    return write_results(code, crawler, from_sitemap)


def discover_urls(code: str, **kw) -> list[dict]:
    return asyncio.run(adiscover_urls(code, **kw))


def _seed_pages(seed_file: str, cfg: SiteConfig) -> set[str]:
    """URL trang (không phải tài liệu) hợp lệ trong file seed, đã chuẩn hoá."""
    pages = set()
    for raw in read_seed_file(seed_file):
        normalized = normalize_url(raw, raw, cfg)
        if normalized and normalized[1] == "page":
            pages.add(normalized[0])
    return pages


# ═══════════════════════════ 1. Sitemap ═══════════════════════════
def sitemap_urls(cfg: SiteConfig) -> set[str]:
    """robots.txt (dòng Sitemap:) + /sitemap.xml → đọc đệ quy sitemap index → URL trang đã lọc."""
    pages = _read_all_sitemaps(cfg, _sitemap_roots(cfg))
    kept = set()
    localized = set()
    for url in pages:
        normalized = normalize_url(url, url, cfg)
        if normalized:
            kept.add(normalized[0])
            continue
        candidate = localize(url, cfg)          # URL thiếu tiền tố ngôn ngữ → thử ghép /vn/vi/…
        if candidate:
            localized.add(candidate)
    localized -= kept
    logger.info(f"[discovery] {cfg.code}: sitemap → {len(kept)}/{len(pages)} URL sau lọc"
                + (" (site không có sitemap XML hoặc bị chặn — chỉ crawl từ seeds)" if not pages else "")
                + (f", + {len(localized)} URL ghép tiền tố tiếng Việt" if localized else ""))
    return kept | localized


def _sitemap_roots(cfg: SiteConfig) -> list[str]:
    """/sitemap.xml + các dòng "Sitemap:" trong robots.txt của mỗi host (trừ host không www trùng host chính)."""
    roots: list[str] = []
    for host in sorted(h for h in cfg.hosts if h != cfg.canonical_host.removeprefix("www.")):
        roots.append(f"https://{host}/sitemap.xml")
        robots = _get(f"https://{host}/robots.txt")
        if robots:
            roots += ROBOTS_SITEMAP.findall(robots.text)
    return roots


def _read_all_sitemaps(cfg: SiteConfig, roots: list[str]) -> set[str]:
    """Đọc theo vòng (song song trong mỗi vòng): sitemap index → sitemap con ở vòng sau;
    tối đa SITEMAP_MAX_FILES file."""
    todo = roots
    done: set[str] = set()
    pages: set[str] = set()
    with ThreadPoolExecutor(max_workers=SITEMAP_WORKERS) as pool:
        while todo and len(done) < SITEMAP_MAX_FILES:
            batch = [url for url in dict.fromkeys(todo) if url not in done][: SITEMAP_MAX_FILES - len(done)]
            done.update(batch)
            todo = []
            for locs in pool.map(_read_sitemap, batch):
                for loc in locs:
                    if SITEMAP_FILE.search(loc):
                        todo.append(loc)          # sitemap con → đọc ở vòng sau
                    else:
                        pages.add(loc)
            logger.info(f"[discovery] {cfg.code}: sitemap đã đọc {len(done)} file, {len(pages)} URL")
    return pages


def _read_sitemap(url: str) -> list[str]:
    """1 file sitemap (có thể .gz) → mọi <loc> trong đó (URL trang hoặc sitemap con)."""
    response = _get(url)
    if not response:
        return []
    body = response.content
    if body[:2] == GZIP_MAGIC:
        try:
            body = gzip.decompress(body)
        except OSError:
            return []
    return SITEMAP_LOC.findall(body.decode("utf-8", "ignore"))


def _get(url: str, timeout: int = SITEMAP_TIMEOUT_S) -> requests.Response | None:
    try:
        response = requests.get(url, headers=HEADERS, timeout=timeout)
        return response if response.status_code == 200 else None
    except requests.RequestException:
        return None


def read_seed_file(path: str) -> set[str]:
    """URL từ file: .jsonl ({"url": …} mỗi dòng — vd {HÃNG}_all.jsonl cũ), .json (danh sách), hoặc .txt (1 URL/dòng)."""
    with open(path, encoding="utf-8") as file:
        if path.endswith(".jsonl"):
            return {json.loads(line)["url"] for line in file if line.strip()}
        if path.endswith(".json"):
            return set(json.load(file))
        return {line.strip() for line in file if line.strip().startswith("http")}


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
        self.active = 0                                # số trang đang mở dở (worker biết còn link sắp tới)
        self.browser = None
        self._last_log = 0.0

    # ── hàng đợi ──
    def add(self, raw: str, base: str, depth: int) -> None:
        normalized = normalize_url(raw, base, self.cfg)
        if not normalized or normalized[0] in self.seen:
            return
        url, kind = normalized
        self.seen.add(url)
        if kind == "document":
            self.docs[url] = {"url": url, "kind": "document", "source": "crawl", "depth": depth}
        elif depth <= self.max_depth:
            self.queue.append((url, depth))

    # ── chạy ──
    async def run(self, extra: set[str] = frozenset()) -> None:
        """extra: URL từ sitemap / --seed-file — mở sau seeds (độ sâu 1)."""
        for seed in self.cfg.seeds:
            self.add(seed, seed, 0)
        for url in sorted(extra):
            self.add(url, url, 1)
        started = time.monotonic()
        logger.info(f"[discovery] {self.cfg.code}: bắt đầu crawl {len(self.queue)} URL ban đầu "
                    f"({len(self.cfg.seeds)} seed + sitemap/seed-file) — mở bằng {self.cfg.render}, "
                    f"{self.cfg.concurrency} luồng, tối đa {self.max_pages} trang")
        self._last_log = started
        if self.cfg.render == "browser":
            # import trong hàm: chỉ site SPA (VJ) cần Playwright
            from playwright.async_api import async_playwright
            async with async_playwright() as playwright:
                self.browser = await playwright.chromium.launch(headless=True)
                await self._run_workers()
                await self.browser.close()
        else:
            await self._run_workers()
        logger.info(f"[discovery] {self.cfg.code}: đã mở {self.opened} trang trong "
                    f"{(time.monotonic() - started) / 60:.1f} phút — hợp lệ {len(self.pages)}, "
                    f"lỗi {len(self.invalid)}, "
                    f"tài liệu {len(self.docs)}, còn {len(self.queue)} URL chưa mở (hết ngân sách / độ sâu)")

    async def _run_workers(self) -> None:
        await asyncio.gather(*(self._worker() for _ in range(self.cfg.concurrency)))

    async def _worker(self) -> None:
        while self.opened < self.max_pages:
            if not self.queue:
                if self.active == 0:
                    return                      # hết việc và không ai đang mở trang → xong
                await asyncio.sleep(IDLE_WAIT_S)  # worker khác có thể sắp thêm link mới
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
            self._log_progress()
            await asyncio.sleep(self.cfg.delay_s)

    def _log_progress(self) -> None:
        if time.monotonic() - self._last_log < PROGRESS_EVERY_S:
            return
        self._last_log = time.monotonic()
        logger.info(f"[discovery] {self.cfg.code}: đã mở {self.opened}/{self.max_pages} | "
                    f"hợp lệ {len(self.pages)} | lỗi {len(self.invalid)} | hàng đợi {len(self.queue)}")

    async def _visit(self, url: str, depth: int) -> None:
        fetched = await self._fetch_with_retry(url)
        reason = _invalid_reason(fetched)
        if reason:
            self.invalid[url] = reason
            return
        final = normalize_url(fetched.final_url, fetched.final_url, self.cfg)
        canonical = final[0] if final else url       # lưu theo URL sau chuyển hướng
        self.seen.add(canonical)
        self.pages[canonical] = {"url": canonical, "kind": "page", "source": "crawl", "depth": depth,
                                 "title": fetched.title[:TITLE_MAX_CHARS]}
        for link in fetched.links:
            self.add(link, fetched.final_url, depth + 1)

    async def _fetch_with_retry(self, url: str) -> Fetched:
        """Lỗi mạng / quá giờ → thử lại 1 lần; lần 2 vẫn lỗi → ném lỗi (worker ghi vào invalid)."""
        fetch = self._fetch_browser if self.cfg.render == "browser" else self._fetch_http
        for attempt in range(2):
            try:
                return await asyncio.wait_for(fetch(url), PAGE_TIMEOUT_S)
            except (asyncio.TimeoutError, requests.RequestException):
                if attempt:
                    raise

    # ── mở 1 trang ──
    async def _fetch_http(self, url: str) -> Fetched:
        response = await asyncio.to_thread(requests.get, url, headers=HEADERS, timeout=HTTP_TIMEOUT_S)
        if response.status_code >= 400 or "html" not in response.headers.get("content-type", ""):
            status = response.status_code if response.status_code >= 400 else 415   # 415 = không phải HTML
            return Fetched(status, response.url)
        soup = BeautifulSoup(response.text, "html.parser")
        links = {link["href"] for link in soup.find_all("a", href=True)}
        title = soup.title.get_text(strip=True) if soup.title else ""
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return Fetched(response.status_code, response.url, title, len(soup.get_text(" ", strip=True)), links)

    async def _fetch_browser(self, url: str) -> Fetched:
        context = await self.browser.new_context(user_agent=UA, locale="vi-VN")
        await context.route("**/*", _block_heavy_resources)
        page = await context.new_page()
        api_links: set[str] = set()

        async def collect_api(response):            # SPA tải danh sách bài viết qua API JSON
            try:
                is_api = response.request.resource_type in ("xhr", "fetch")
                if is_api and "json" in response.headers.get("content-type", ""):
                    api_links.update(urls_in_json(await response.json()))
            except Exception:  # noqa: BLE001
                pass

        page.on("response", collect_api)
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_GOTO_TIMEOUT_MS)
            status = response.status if response else 0
            if status >= 400:
                return Fetched(status, page.url)
            if self.cfg.root_selector:
                try:
                    await page.wait_for_selector(self.cfg.root_selector, timeout=ROOT_SELECTOR_TIMEOUT_MS)
                except Exception:  # noqa: BLE001
                    pass
            await self._settle(page)
            await self._load_more(page)
            text_len = await page.evaluate("document.body ? document.body.innerText.length : 0")
            links = {link for link in await page.evaluate(LINKS_JS) if link}
            return Fetched(status, page.url, await page.title(), text_len, links | api_links)
        finally:
            await context.close()

    @staticmethod
    async def _settle(page) -> None:
        try:
            await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            pass

    async def _load_more(self, page) -> None:
        """Cuộn xuống cuối + bấm "Xem thêm" (tối đa MAX_LOAD_MORE lần) để lộ thêm bài trong danh sách."""
        for _ in range(MAX_LOAD_MORE):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await self._settle(page)
            button = page.locator(LOAD_MORE_SELECTOR).filter(has_text=LOAD_MORE).first
            try:
                if not await button.is_visible():
                    return
                await button.click(timeout=CLICK_TIMEOUT_MS)
            except Exception:  # noqa: BLE001
                return


def _invalid_reason(fetched: Fetched) -> str | None:
    """Lý do bỏ trang (ghi vào {HÃNG}_invalid.txt), hoặc None nếu trang hợp lệ."""
    if fetched.status == 415:
        return "không_phải_html"
    if fetched.status >= 400:
        return f"http_{fetched.status}"
    if SOFT_404.search(fetched.title) or fetched.text_len < SOFT_404_MIN_CHARS:
        return "soft404"
    return None


def _block_heavy_resources(route):
    if route.request.resource_type in BLOCKED_RESOURCES:
        return route.abort()
    return route.continue_()


# ═══════════════════════════ 3. Ghi kết quả ═══════════════════════════
def write_results(code: str, crawler: Crawler, from_sitemap: set[str]) -> list[dict]:
    """Gộp trang đã mở + tài liệu + URL sitemap chưa mở → {HÃNG}_all.jsonl; URL lỗi → {HÃNG}_invalid.txt."""
    items = {**crawler.docs, **crawler.pages}
    for url in from_sitemap:
        if url not in items and url not in crawler.visited:
            items[url] = {"url": url, "kind": "page", "source": "sitemap", "depth": None}
    rows = sorted(items.values(), key=lambda x: x["url"])
    os.makedirs(sites.LOG_DIR, exist_ok=True)
    with open(f"{sites.LOG_DIR}/{code}_all.jsonl", "w", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(f"{sites.LOG_DIR}/{code}_invalid.txt", "w", encoding="utf-8") as file:
        for url, reason in sorted(crawler.invalid.items()):
            file.write(f"{reason}\t{url}\n")
    n_sitemap = sum(1 for row in rows if row["source"] == "sitemap")
    logger.info(f"[discovery] {code}: ghi {len(rows)} URL vào {sites.LOG_DIR}/{code}_all.jsonl "
                f"({len(crawler.pages)} đã mở, {n_sitemap} từ sitemap chưa mở, {len(crawler.docs)} tài liệu)")
    return rows
