"""
scripts/knowledge_base/01_discover_urls.py — tìm URL trang chính sách / dịch vụ / hội viên của VN và VJ (giai đoạn C, bước 2).

    python -m scripts.knowledge_base.01_discover_urls VN
    python -m scripts.knowledge_base.01_discover_urls VJ --max-pages 20           # chạy thử
    python -m scripts.knowledge_base.01_discover_urls VJ --resume                 # chạy tiếp: trang đã mở không tải lại
    python -m scripts.knowledge_base.01_discover_urls VJ --sitemap-dir <thư mục>  # dùng file sitemap đã tải (tên = URL thay "/" bằng "_")

BFS từ trang mục lục (SEEDS) tới độ sâu MAX_DEPTH, rồi (VJ) mở thêm bài trong sitemap chưa gặp. Luật URL: url_discovery_rules.
Mỗi hãng 1 trang một lúc, nghỉ DELAY_S giữa 2 lần tải. VN: HTML tĩnh trước, ít chữ → Playwright. VJ: SPA → luôn Playwright.
Gặp 403 / 429 / captcha → DỪNG hãng đó (mã thoát 2), không thử né (không đổi user-agent, không đổi cách tải).
VJ: 1 bài có nhiều đường dẫn (mã bài giống nhau) → mở tới khi 1 đường dẫn sống; đường dẫn còn lại ghi vào aliases.

Không lưu HTML, không đụng DB / Qdrant.
Ghi: data/kb/crawl/discovered_{HÃNG}.jsonl (1 dòng / URL đã mở) và .links.jsonl (link từng trang, cho --resume).
"""
import argparse
import asyncio
import hashlib
import json
import logging
import re
import sys
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from app.services.data_pipeline.airlines.base import block_heavy_resources, load_list_page
from app.services.data_pipeline.airlines.registry import get_adapter
from app.services.data_pipeline.config import HEADERS, STATIC_MIN_TEXT, USER_AGENT
from app.services.data_pipeline.steps.extractor import html_to_lines
from scripts.knowledge_base import url_discovery_rules as rules
from scripts.knowledge_base import paths

logger = logging.getLogger("discover")

MAX_DEPTH = {"VN": 3, "VJ": 3, "SKYJOY": 2}
DELAY_S = 2.0
HTTP_TIMEOUT_S = 30
GOTO_TIMEOUT_MS = 45_000
IDLE_TIMEOUT_MS = 8_000
RENDER_TIMEOUT_MS = 10_000               # SPA: chờ có <h1> hoặc bị chuyển về /404
AFTER_RENDER_MS = 1_200                  # sau <h1> còn chờ API đổ nội dung bài
RETRY_WAIT_S = 5.0                       # lỗi mạng / quá giờ → thử lại 1 lần
PROGRESS_EVERY = 20
EXIT_BLOCKED, EXIT_OFFLINE = 2, 3
MAX_NETWORK_ERRORS = 4                   # lỗi mạng liên tiếp → dừng, chạy lại bằng --resume (25/11: mất mạng, đốt hết hàng đợi)

VN, VJ = "https://www.vietnamairlines.com/vn/vi", "https://newweb.vietjetair.com/vi"
SKYJOY = "https://skyjoy.vietjetair.com"
SEEDS = {
    "VN": [f"{VN}/{path}" for path in (
        "sitemap", "travel-information", "travel-information/baggage", "travel-information/check-in",
        "travel-information/special-services", "travel-information/travel-advice", "help-desk", "support", "support/faq",
        "legal", "legal/conditions-of-carriage", "buy-tickets-other-products",
        "buy-tickets-other-products/fare-conditions", "buy-tickets-other-products/fare-conditions/fare-types",
        "additional-services", "special-services", "experience", "lotusmiles", "ticket-purchase-contact",
        "plan-book/travel/travel-guide", "travel-information/dot", "travel-information/airports-transit",
        # fare-types là ô chọn do JS vẽ, không có thẻ <a> → vào từ bản IBE và 1 trang điều kiện vé (hai trang này có link)
        "plan-book/flight-package/fare-types-IBE", "buy-tickets-other-products/fare-conditions/fare-types/fare-DOM-buz")],
    "VJ": [f"{VJ}{path}" for path in (
        "", "/faq", "/pages/quy-dinh-chinh-sach-1791346035165", "/pages/dich-vu-khac-1791345621946",
        "/pages/chuyen-bay-tot-dep-1791346227410", "/pages/dich-vu-cao-cap-1689909996583",
        "/pages/mua-hanh-ly-suat-an-chon-cho-ngoi-va-hon-the-nua-1754713926921", "/pages/dich-vu-dac-biet-1601999003316",
        "/pages/bao-hiem-1619494868035", "/pages/mua-ve-o-dau-1578323999177",
        "/pages/quy-dinh-chinh-sach-1791346035165/quy-dinh-hanh-ly-1578483259803",
        "/news/khuyen-cao-di-chuyen-1662615365620")],
    "SKYJOY": [f"{SKYJOY}{path}" for path in (
        "", "/chuong-trinh-khach-hanh-than-thiet", "/terms-conditions", "/vietjet-ffp", "/gioi-thieu-ve-skyjoy")],
}
# trang danh sách có nút "Xem thêm" → cuộn + bấm cho lộ hết link
LOAD_MORE_SEEDS = {f"{VN}/plan-book/travel/travel-guide"}
VJ_SITEMAP = "https://www.vietjetair.com/sitemap.xml"
VJ_SITEMAP_FILE = re.compile(r"/vi/sitemap/(Page/|List/|faqs)")
SKYJOY_SITEMAP = f"{SKYJOY}/page-sitemap.xml"
SITEMAP_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]]+?)\s*(?:\]\]>)?\s*</loc>")


@dataclass
class Page:
    """1 trang đã tải (không lưu HTML ra đĩa)."""
    http_status: int
    final_url: str
    title: str = ""
    h1: str = ""
    text: str = ""                       # chữ hiển thị (chỉ để nhận trang chặn bot)
    text_len: int = 0                    # độ dài vùng nội dung chính (adapter)
    links: list[str] = field(default_factory=list)
    method: str = "static"
    content_hash: str = ""               # của vùng nội dung chính


@dataclass
class Item:
    """1 URL trong hàng đợi."""
    url: str
    depth: int
    found_via: str                       # link | sitemap
    parent: str = ""


class Blocked(RuntimeError):
    """Hãng chặn (403 / 429 / captcha) → dừng hãng."""


class Offline(RuntimeError):
    """Nhiều trang lỗi mạng liên tiếp → dừng, không ghi các trang đó là hỏng."""


# ── chương trình chính ────────────────────────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    return asyncio.run(_run(args))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.01_discover_urls", description="Tìm URL website hãng bay")
    parser.add_argument("airline", choices=sorted(SEEDS))
    parser.add_argument("--resume", action="store_true", help="chạy tiếp từ file đã ghi (thiếu cờ này mà file đã có → dừng)")
    parser.add_argument("--max-pages", type=int, default=2000, help="số trang mở tối đa trong lần chạy này")
    parser.add_argument("--sitemap-dir", type=Path, help="đọc sitemap VJ từ thư mục thay vì tải lại")
    return parser


async def _run(args: argparse.Namespace) -> int:
    out = paths.discovered(args.airline)
    if out.exists() and not args.resume:
        print(f"{out} đã có — thêm --resume để chạy tiếp, hoặc dời file này trước khi chạy lại từ đầu.")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    fetcher = Fetcher(args.airline)
    reader = SitemapReader(fetcher, args.sitemap_dir)
    sitemap = {"VJ": reader.vj_articles, "SKYJOY": reader.skyjoy_pages}.get(args.airline)
    crawler = Crawler(args.airline, fetcher, out, paths.discovered_links(args.airline), sitemap=sitemap,
                      max_pages=args.max_pages)
    try:
        await crawler.run()
    except Blocked as error:
        print(f"DỪNG {args.airline}: {error}. Không thử né. Đã ghi {len(crawler.rows)} URL ở {out}.")
        return EXIT_BLOCKED
    except Offline as error:
        print(f"DỪNG {args.airline}: {error}. Chạy lại với --resume khi có mạng. Đã ghi {len(crawler.rows)} URL ở {out}.")
        return EXIT_OFFLINE
    finally:
        await fetcher.close()
    print(f"{args.airline}: {len(crawler.rows)} URL → {out}; {dict(Counter(row['status'] for row in crawler.rows.values()))}")
    return 0


# ── BFS ───────────────────────────────────────────────────────────────────────────────────────────────────────

class Crawler:
    def __init__(self, code: str, fetcher, out: Path, links_out: Path, sitemap=None, max_pages: int = 2000,
                 delay_s: float = DELAY_S):
        self.code, self.fetcher, self.out, self.links_out = code, fetcher, out, links_out
        self.sitemap, self.max_pages, self.delay_s = sitemap, max_pages, delay_s
        self.queue: deque[Item] = deque()
        self.seen: set[str] = set()                # URL đã vào hàng đợi
        self.live: dict[str, str] = {}             # khoá bài → URL sống đã ghi (đường dẫn khác của bài = alias)
        self.rows: dict[str, dict] = {}            # url → dòng kết quả
        self.links: dict[str, list[str]] = {}      # url → link đã chuẩn hoá (đọc lại khi --resume)
        self.denied: Counter = Counter()           # lý do không mở → số URL
        self.denied_urls: set[str] = set()
        self.sitemap_urls: list[str] = []
        self.opened = 0
        self.network_errors = 0                    # liên tiếp

    async def run(self) -> None:
        self._load_previous()
        for seed in SEEDS[self.code]:
            self._enqueue(Item(rules.normalize(self.code, seed), 0, "link"), check=False)
        await self._drain()
        if self.sitemap:                           # sau BFS: bài nào menu chưa dẫn tới mới lấy từ sitemap
            self.sitemap_urls = await self.sitemap()
            for url in self.sitemap_urls:
                self._enqueue(Item(url, 1, "sitemap"), check=False)
            await self._drain()
        self._write_all()
        logger.info("[%s] xong: mở %d trang, không mở: %s", self.code, self.opened, dict(self.denied.most_common()))

    async def _drain(self) -> None:
        while self.queue and self.opened < self.max_pages:
            item = self.queue.popleft()
            live_url = self.live.get(rules.article_key(self.code, item.url))
            if live_url and live_url != item.url:
                if item.url in self.rows and _retryable(self.rows[item.url]):
                    del self.rows[item.url]        # lỗi mạng lần trước, nay bài đã mở được ở đường dẫn khác
                self._add_alias(live_url, item)
                continue
            if item.url in self.rows and not _retryable(self.rows[item.url]):
                self._follow(item, self.links.get(item.url, []))     # --resume: không tải lại, chỉ đi tiếp link
                continue
            await self._visit(item)

    async def _visit(self, item: Item) -> None:
        page = await self.fetcher.get(item.url)
        self.opened += 1
        if rules.is_blocked(page.http_status, page.title, page.text):
            raise Blocked(f"HTTP {page.http_status} tại {item.url} ({page.title[:60]})")
        self.network_errors = self.network_errors + 1 if page.http_status == 0 else 0
        if self.network_errors >= MAX_NETWORK_ERRORS:
            raise Offline(f"{self.network_errors} trang lỗi mạng liên tiếp, trang cuối {item.url}")
        row = self._row(item, page)
        links = sorted({url for raw in page.links if (url := rules.normalize(self.code, raw, page.final_url))})
        self._save(row, links)
        if row["status"] == "ok":
            self.live[rules.article_key(self.code, item.url)] = item.url
            self.live.setdefault(rules.article_key(self.code, row["canonical_url"]), item.url)
        if row["status"] != "soft404":             # trang 404 chỉ có menu — menu đã lấy ở trang khác
            self._follow(item, links)
        if self.opened % PROGRESS_EVERY == 0:
            logger.info("[%s] đã mở %d, hàng đợi %d, %s", self.code, self.opened, len(self.queue),
                        dict(Counter(row["status"] for row in self.rows.values())))
        await asyncio.sleep(self.delay_s)

    def _follow(self, item: Item, links: list[str]) -> None:
        if item.depth >= MAX_DEPTH[self.code]:
            return
        for url in links:
            self._enqueue(Item(url, item.depth + 1, "link", item.url))

    def _enqueue(self, item: Item, check: bool = True) -> None:
        if item.url in self.seen:
            return
        reason = rules.denied_reason(self.code, item.url) if check else None
        if reason:                                 # không đánh dấu seen: sitemap có thể giữ bài này (biết mục thật)
            if item.url not in self.denied_urls:
                self.denied_urls.add(item.url)
                self.denied[reason] += 1
            return
        self.seen.add(item.url)
        self.queue.append(item)

    def _row(self, item: Item, page: Page) -> dict:
        result = rules.page_status(item.url, page.http_status, page.final_url, page.title, page.h1, page.text_len)
        hub = self._same_as_seed(item, page)
        if result.status == "ok" and hub:          # VJ: FAQ đã gỡ → trang vẽ lại nội dung trang mục lục
            result = rules.PageStatus("soft404", f"nội dung y hệt trang mục lục {hub}")
        # chuyển hướng sang trang khác của cùng hãng → địa chỉ chuẩn là trang đích
        final = rules.normalize(self.code, page.final_url)
        canonical = final if result.status == "ok" and final else item.url
        category, tier = rules.category_and_tier(self.code, canonical, page.title)
        return {"url": item.url, "canonical_url": canonical, "found_via": item.found_via, "parent": item.parent,
                "depth": item.depth, "http_status": page.http_status, "final_url": page.final_url,
                "status": result.status, "reason": result.reason, "title": page.title, "h1": page.h1,
                "text_len": page.text_len, "fetch_method": page.method, "content_hash": page.content_hash, "group": rules.group_of(self.code, canonical),
                "category_guess": category, "tier_guess": tier, "aliases": []}

    def _same_as_seed(self, item: Item, page: Page) -> str | None:
        """URL trang mục lục có nội dung y hệt trang này (không phải chính nó)."""
        if not page.content_hash:
            return None
        for row in self.rows.values():
            is_seed = row["depth"] == 0 and row["url"] != item.url
            if is_seed and row.get("content_hash") == page.content_hash:
                return row["url"]
        return None

    def _add_alias(self, live_url: str, item: Item) -> None:
        row = self.rows[live_url]
        if item.url not in row["aliases"]:
            row["aliases"].append(item.url)
        if item.found_via == "sitemap":
            row["in_sitemap"] = True

    # ── ghi / đọc lại ──
    def _save(self, row: dict, links: list[str]) -> None:
        self.rows[row["url"]], self.links[row["url"]] = row, links
        _append(self.out, row)
        _append(self.links_out, {"url": row["url"], "links": links})

    def _load_previous(self) -> None:
        """--resume: dòng ghi sau thắng (trang lỗi mạng được mở lại)."""
        for row in _read_jsonl(self.out):
            self.rows[row["url"]] = row
        for entry in _read_jsonl(self.links_out):
            self.links[entry["url"]] = entry["links"]
        for row in self.rows.values():
            if row["status"] == "ok":
                self.live[rules.article_key(self.code, row["url"])] = row["url"]
                self.live.setdefault(rules.article_key(self.code, row["canonical_url"]), row["url"])
        if self.rows:
            logger.info("[%s] chạy tiếp: %d URL đã mở", self.code, len(self.rows))

    def _write_all(self) -> None:
        """Ghi lại gọn 1 dòng / URL (lúc chạy chỉ nối thêm; alias cập nhật sau khi trang đã ghi)."""
        for url in self.sitemap_urls:
            if url in self.rows:
                self.rows[url]["in_sitemap"] = True
        text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in self.rows.values())
        temp = self.out.with_suffix(".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(self.out)


def _retryable(row: dict) -> bool:
    """Lỗi mạng / 5xx (không phải 404) → lần chạy sau mở lại."""
    return row["status"] == "error" and (row["http_status"] == 0 or row["http_status"] >= 500)


def _append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ── tải trang ─────────────────────────────────────────────────────────────────────────────────────────────────

class Fetcher:
    """1 hãng, 1 trang một lúc. Không có retry khi bị chặn; lỗi mạng thử lại 1 lần."""

    def __init__(self, code: str):
        self.adapter = get_adapter(rules.AIRLINE[code])
        self.always_browser = code == "VJ"         # SkyJoy dùng adapter VJ nhưng là HTML tĩnh
        self._playwright = self._browser = None

    async def get(self, url: str) -> Page:
        for attempt in range(2):
            try:
                return await self._get_once(url)
            except Exception as error:  # noqa: BLE001 — lỗi mạng / quá giờ / trình duyệt
                logger.warning("%s ✗ %s: %s", url, type(error).__name__, str(error)[:120])
                if attempt == 0:
                    await asyncio.sleep(RETRY_WAIT_S)
        return Page(0, url, text="lỗi mạng / quá giờ")

    async def get_text(self, url: str) -> str:
        """File sitemap (không phải trang)."""
        response = await asyncio.to_thread(requests.get, url, headers=HEADERS, timeout=HTTP_TIMEOUT_S)
        if rules.is_blocked(response.status_code, "", ""):
            raise Blocked(f"HTTP {response.status_code} tại {url}")
        # máy chủ không ghi charset → requests đoán latin-1, slug có "đ" / "ứ" bị hỏng thành URL chết
        return response.content.decode("utf-8", "ignore") if response.ok else ""

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
            await self._playwright.stop()

    async def _get_once(self, url: str) -> Page:
        if self.always_browser or url in LOAD_MORE_SEEDS:
            return await self._get_browser(url)
        page = await asyncio.to_thread(self._get_static, url)
        # bị chặn / 404 → trả nguyên; chỉ mở trình duyệt khi trang sống mà ít chữ (menu / nội dung do JS vẽ)
        if page.http_status != 200 or rules.is_blocked(200, page.title, page.text) or page.text_len >= STATIC_MIN_TEXT:
            return page
        await asyncio.sleep(DELAY_S)
        return await self._get_browser(url)

    def _get_static(self, url: str) -> Page:
        response = requests.get(url, headers=HEADERS, timeout=HTTP_TIMEOUT_S)
        if response.status_code != 200:
            return Page(response.status_code, response.url)
        return self._parse(200, response.url, response.content.decode("utf-8", "ignore"), "static")

    async def _get_browser(self, url: str) -> Page:
        if self._browser is None:
            # import trong hàm: hãng tải tĩnh được thì không cần Playwright
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=True)
        context = await self._browser.new_context(locale="vi-VN", user_agent=USER_AGENT)
        try:
            tab = await context.new_page()
            await tab.route("**/*", block_heavy_resources)
            response = await tab.goto(url, wait_until="domcontentloaded", timeout=GOTO_TIMEOUT_MS)
            await self._wait_rendered(tab)
            if url in LOAD_MORE_SEEDS:
                await load_list_page(tab, url)
            return self._parse(response.status if response else 200, tab.url, await tab.content(), "browser")
        finally:
            await context.close()

    async def _wait_rendered(self, tab) -> None:
        for wait in (tab.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS),
                     tab.wait_for_function("() => document.querySelector('h1') || /\\/404\\/?$/.test(location.pathname)",
                                           timeout=RENDER_TIMEOUT_MS)):
            try:
                await wait
            except Exception:  # noqa: BLE001 — site có kết nối nền không "idle" / trang không có <h1>
                pass
        await tab.wait_for_timeout(AFTER_RENDER_MS)

    def _parse(self, status: int, final_url: str, html: str, method: str) -> Page:
        soup = BeautifulSoup(html, "lxml")
        links = [link["href"] for link in soup.find_all("a", href=True)]
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        h1 = soup.find("h1")
        h1_text = h1.get_text(" ", strip=True) if h1 else ""
        for tag in soup(["script", "style", "noscript", "template"]):
            tag.decompose()
        text = soup.get_text(" ", strip=True)
        main = [line.text for line in html_to_lines(html, self.adapter)[0]]
        content_hash = hashlib.sha1("\n".join(main).encode()).hexdigest()[:16] if main else ""
        return Page(status, final_url, title[:200], h1_text[:200], text, sum(map(len, main)), links, method, content_hash)


# ── sitemap VJ ────────────────────────────────────────────────────────────────────────────────────────────────

class SitemapReader:
    """Sitemap www.vietjetair.com (tiếng Việt: Page, List, faqs) → URL newweb đã lọc (rules.keep_sitemap_page)."""

    def __init__(self, fetcher: Fetcher, directory: Path | None = None):
        self.fetcher, self.directory = fetcher, directory

    async def vj_articles(self) -> list[str]:
        index = SITEMAP_LOC.findall(await self._read(VJ_SITEMAP))
        pages: list[str] = []
        for file_url in index:
            if VJ_SITEMAP_FILE.search(file_url):
                pages += SITEMAP_LOC.findall(await self._read(file_url))
        urls = sorted({url for raw in pages if (url := rules.normalize("VJ", raw))})
        sections = rules.sitemap_sections([url for url in urls if "/news/" in url])
        kept = [url for url in urls if rules.keep_sitemap_page(url, sections)]
        # bài khuyến cáo / cẩm nang có cả bản /news/ lẫn /pages/ → article_key bỏ trùng lúc mở
        logger.info("[VJ] sitemap: %d URL tiếng Việt → giữ %d", len(urls), len(kept))
        return kept

    async def skyjoy_pages(self) -> list[str]:
        raw = SITEMAP_LOC.findall(await self._read(SKYJOY_SITEMAP))
        urls = sorted({url for item in raw if (url := rules.normalize("SKYJOY", item))})
        return [url for url in urls if rules.denied_reason("SKYJOY", url) is None]

    async def _read(self, url: str) -> str:
        if self.directory:
            path = self.directory / url.replace("https://", "").replace("/", "_")
            if not path.exists():                        # file chỉ mục đã tải theo tên kiểu "<host>.sitemap.xml"
                path = self.directory / url.replace("https://", "").replace("/", ".")
            return path.read_text(encoding="utf-8", errors="ignore") if path.exists() else ""
        await asyncio.sleep(DELAY_S)
        return await self.fetcher.get_text(url)


if __name__ == "__main__":
    started = time.monotonic()
    code = main()
    print(f"Thời gian: {(time.monotonic() - started) / 60:.1f} phút")
    sys.exit(code)
