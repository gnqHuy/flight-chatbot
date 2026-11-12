"""
Bước 2 — Tải HTML gốc của các URL active → file .gz trong KB_DIR (storage.py), trạng thái vào crawler_staging.

- HTML tĩnh trước (nhanh); quá ít chữ / bị chặn / site React (VJ) → mở bằng trình duyệt.
- Trong trình duyệt: bấm mở accordion ([aria-expanded=false], <details>) và bấm từng tab ([role=tab]) rồi
  gom nội dung MỌI tab vào cuối trang — nội dung tab ẩn thường không có trong DOM tới khi bấm.
  (Bản cũ XOÁ phần tử display:none → mất câu trả lời FAQ và tab Nội địa/Quốc tế.)
- Lưu HTML gốc → sửa extractor chạy lại thoải mái, không phải tải lại.
- Chạy tiếp được: URL đã có file thì bỏ qua (trừ --force), lỗi thì thử lại bằng --retry-errors.
Đọc: crawler_urls (đang bật, đúng loại).
Ghi: file HTML, crawler_staging (FETCHED / ERROR), crawler_urls.last_crawled_at.
"""
import asyncio
import logging
import os
import time
from datetime import datetime, timezone

import requests
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    BROWSER_AIRLINES, FETCH_CONCURRENCY, FETCH_DELAY_S, FETCH_TIMEOUT_S, HEADERS, MAX_EXPAND_CLICKS,
    PIPELINE_CATEGORIES, STATIC_MIN_TEXT,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import run_control
from app.services.data_pipeline.parsing import html_to_lines
from app.services.data_pipeline.storage import raw_path, write_raw

logger = logging.getLogger(__name__)

PAGE_HARD_TIMEOUT_S = 120                        # 1 trang trình duyệt (mở + bấm tab) quá lâu → bỏ, báo lỗi
BROWSER_GOTO_TIMEOUT_MS = FETCH_TIMEOUT_S * 2000  # trình duyệt chậm hơn HTTP tĩnh → gấp đôi FETCH_TIMEOUT_S
BROWSER_IDLE_TIMEOUT_MS = 8000                  # chờ mạng yên sau khi tải trang
EXPAND_TIMEOUT_S = 40                           # mở accordion + bấm từng tab (EXPAND_JS)
CONTEXT_CLOSE_TIMEOUT_S = 15
BLOCKED_RESOURCES = ("image", "media", "font")  # không cần để lấy chữ → tải nhanh hơn
DEFAULT_CONCURRENCY = 2                         # hãng không có trong FETCH_CONCURRENCY
DEFAULT_DELAY_S = 0.5                           # hãng không có trong FETCH_DELAY_S
PROGRESS_EVERY = 25                             # log tiến độ sau mỗi N trang

# JS chạy trong trang: mở accordion, gom nội dung từng tab. Không bấm <a href> thật (tránh chuyển trang),
# không bấm nút submit.
EXPAND_JS = """
async (maxClicks) => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const inChrome = (el) => !!el.closest('header, nav, footer, [role=navigation], [class*="menu"], [class*="Menu"]');
  document.querySelectorAll('details:not([open])').forEach(d => d.setAttribute('open', ''));
  let clicks = 0;
  const cand = [...document.querySelectorAll('[aria-expanded="false"]')]
      .filter(el => visible(el) && !inChrome(el) && !(el.tagName === 'A' && el.getAttribute('href')
                    && !el.getAttribute('href').startsWith('#')) && el.type !== 'submit');
  for (const el of cand) {
    if (clicks >= maxClicks) break;
    try { el.click(); clicks++; await sleep(120); } catch (e) {}
  }
  const panels = [];
  const tabs = [...document.querySelectorAll('[role="tab"]')].filter(t => visible(t) && !inChrome(t)).slice(0, 20);
  for (const t of tabs) {
    const href = t.getAttribute('href');
    if (t.tagName === 'A' && href && !href.startsWith('#')) continue;
    try {
      t.click(); await sleep(400);
      const label = (t.innerText || '').trim();
      document.querySelectorAll('[role="tabpanel"]').forEach(p => {
        if (visible(p) && p.innerText.trim()) panels.push('<section data-kb-tab="' + label.replace(/"/g, '')
            + '"><h3>' + label + '</h3>' + p.innerHTML + '</section>');
      });
    } catch (e) {}
  }
  if (panels.length) {
    // panel gốc chỉ chứa tab đang mở → xoá để không lặp nội dung (đã gom đủ mọi tab ở dưới)
    document.querySelectorAll('[role="tabpanel"]').forEach(p => p.remove());
    const box = document.createElement('div');
    box.setAttribute('data-kb-tabs', '1');
    box.innerHTML = panels.join('\\n');
    (document.querySelector('main') || document.body).appendChild(box);
  }
  return {clicks, tabs: tabs.length, panels: panels.length};
}
"""


# Host chỉ trả về khung trang (không có nội dung) → tải bản tương ứng trên host chính, cùng đường dẫn.
# newweb.vietjetair.com: site thử nghiệm của VJ, trang nào cũng trả tiêu đề trang chủ + ~400 ký tự menu;
# www.vietjetair.com cùng path có đủ nội dung (kiểm tra 11/2026: điều lệ vận chuyển 959 vs 62.880 ký tự).
FETCH_HOST_ALIAS = {"newweb.vietjetair.com": "www.vietjetair.com"}


class FetchError(RuntimeError):
    """Tải 1 trang thất bại; status = mã HTTP nếu có."""

    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class Fetcher:
    """Tải các URL cần tải của opts.airlines (các hãng song song), ghi file HTML + crawler_staging.

    Dùng lại ở inspect/extract: download() (không đụng DB), save_staging(), close()."""

    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.retry_errors, self.limit = opts.force, opts.retry_errors, opts.limit
        self.only_ids = opts.only_ids                # --sample / run promo: chỉ tải các URL này
        self.url_ids = opts.url_ids                  # admin / --url-id: chỉ các URL này
        # fetch: None = PIPELINE_CATEGORIES (các bước sau: None = không lọc) — xem options.py
        self.categories = set(opts.categories or PIPELINE_CATEGORIES)
        self._playwright = self._browser = None
        self._browser_lock = asyncio.Lock()          # nhiều trang cùng cần trình duyệt → chỉ mở 1 lần
        self.stats = {"static": 0, "browser": 0, "error": 0, "skipped_existing": 0}
        self.done, self.total = 0, 0                 # mọi hãng cộng lại — cho progress trên trang admin

    async def run(self) -> dict:
        todo = self._urls_to_fetch()
        self.total = len(todo)
        logger.info("[fetch] cần tải %d URL (bỏ qua %d đã có)", len(todo), self.stats["skipped_existing"])
        by_airline: dict[str, list[CrawlerUrl]] = {}
        for url_row in todo:
            by_airline.setdefault(url_row.airline.code, []).append(url_row)
        try:
            # các hãng chạy song song (mỗi hãng giới hạn riêng)
            await asyncio.gather(*(self._fetch_airline(code, url_rows) for code, url_rows in by_airline.items()))
        finally:
            await self.close()
        # huỷ: các task chưa bắt đầu đã tự bỏ qua, trang đang tải dở đã xong & commit → giờ mới dừng hẳn.
        # KHÔNG ném lỗi trong task: gather ném ngay → close() đóng trình duyệt khi task khác còn dùng → ghi nhầm ERROR
        run_control.raise_if_cancelled(self.run_id)
        return dict(self.stats)

    async def download(self, url: str, code: str) -> tuple[int, str, bytes, str]:
        """Tải 1 trang, KHÔNG đụng DB → (http_status, final_url, html_bytes, "static" | "browser").
        HTML tĩnh trước; hãng SPA (VJ) hoặc trang ít chữ / bị chặn → Playwright (bấm mở accordion/tab).
        Lỗi → FetchError (kèm mã HTTP nếu có). Host trong FETCH_HOST_ALIAS được đổi sang host chính."""
        url = fetch_url(url)
        method, status, final_url, data = None, None, url, b""
        if code not in BROWSER_AIRLINES:
            status, final_url, data, content_type = await asyncio.to_thread(_static_get, url)
            if status in (404, 410):
                raise FetchError(f"HTTP {status}", status)
            if status == 200 and "html" not in (content_type or "html").lower():
                raise FetchError(f"không phải trang HTML ({content_type}) — tài liệu không được xử lý riêng", status)
            method = "static"
            if status != 200 or _text_len(data.decode("utf-8", "ignore"), code) < STATIC_MIN_TEXT:
                method = None  # ít chữ / bị chặn → thử trình duyệt
        if method is None:
            status, final_url, data = await asyncio.wait_for(self._browser_fetch(url), PAGE_HARD_TIMEOUT_S)
            method = "browser"
        if status is None or status >= 400 or not data:
            raise FetchError(f"HTTP {status}", status)
        return status, final_url, data, method

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
            await self._playwright.stop()
            self._browser = self._playwright = None

    def save_staging(self, url_row: CrawlerUrl, **fields) -> CrawlerStaging:
        """Tạo / cập nhật dòng crawler_staging của URL với các cột cho trước (chưa commit)."""
        staging = url_row.staging or CrawlerStaging(url_id=url_row.id)
        for name, value in fields.items():
            setattr(staging, name, value)
        staging.pipeline_run_id = self.run_id or staging.pipeline_run_id
        staging.updated_at = datetime.now(timezone.utc)
        self.session.add(staging)
        return staging

    # ── chọn URL cần tải ──────────────────────────────────────────────────────────────────────────────────────

    def _urls_to_fetch(self) -> list[CrawlerUrl]:
        query = (select(CrawlerUrl)
                 .where(CrawlerUrl.is_active == True)  # noqa: E712
                 .where(CrawlerUrl.category.in_(self.categories))
                 .order_by(CrawlerUrl.id))
        todo = []
        for url_row in self.session.exec(query).all():
            if url_row.kind in ("document", "inline"):  # tài liệu: không tải riêng (link giữ trong trang);
                continue                                # inline: khuyến mãi lấy từ JSON, HTML đã ghi sẵn (promo_lists)
            if url_row.airline.code not in self.codes:
                continue
            if self.only_ids is not None and url_row.id not in self.only_ids:
                continue
            if self.url_ids is not None and url_row.id not in self.url_ids:
                continue
            if self._already_done(url_row.staging):
                self.stats["skipped_existing"] += 1
                continue
            todo.append(url_row)
        return todo[: self.limit] if self.limit else todo

    def _already_done(self, staging: CrawlerStaging | None) -> bool:
        """Đã tải (file còn) hoặc đã lỗi fetch (trừ --retry-errors) → bỏ qua; --force → tải lại hết.
        Trang admin đã sửa text tay (locked) → luôn bỏ qua, kể cả --force: tải lại sẽ đổi trạng thái / lỗi đè lên."""
        if staging is not None and staging.locked:
            return True
        if staging is None or self.force:
            return False
        if staging.status == "ERROR" and staging.error_stage == "fetch":
            return not self.retry_errors
        return bool(staging.html_path and os.path.exists(staging.html_path))

    # ── tải ───────────────────────────────────────────────────────────────────────────────────────────────────

    async def _fetch_airline(self, code: str, url_rows: list[CrawlerUrl]) -> None:
        """Tải các URL của 1 hãng: tối đa FETCH_CONCURRENCY trang cùng lúc, nghỉ FETCH_DELAY_S sau mỗi trang."""
        limit = asyncio.Semaphore(FETCH_CONCURRENCY.get(code, DEFAULT_CONCURRENCY))
        done = 0
        started = time.monotonic()

        async def fetch_with_limit(url_row):
            nonlocal done
            async with limit:
                if run_control.cancel_requested(self.run_id):
                    return
                await self._fetch_one(url_row, code)
                await asyncio.sleep(FETCH_DELAY_S.get(code, DEFAULT_DELAY_S))
            done += 1
            self.done += 1
            run_control.report_progress(self.run_id, "fetch", self.done, self.total)
            if done % PROGRESS_EVERY == 0 or done == len(url_rows):
                pages_per_minute = done / max(time.monotonic() - started, 1) * 60
                logger.info("[fetch] %s: %d/%d (%.0f trang/phút) | %s", code, done, len(url_rows), pages_per_minute,
                            self.stats)

        await asyncio.gather(*(fetch_with_limit(url_row) for url_row in url_rows))

    async def _fetch_one(self, url_row: CrawlerUrl, code: str) -> None:
        url = url_row.url
        try:
            status, final_url, data, method = await self.download(url, code)
            path = raw_path(code, url, "html")
            write_raw(path, data)
            self.save_staging(url_row, status="FETCHED", http_status=status, final_url=final_url, fetch_method=method,
                              html_path=path, fetched_at=datetime.now(timezone.utc), error_stage=None,
                              error_message=None, skip_reason=None)
            url_row.last_crawled_at = datetime.now(timezone.utc)
            self.session.add(url_row)
            self.session.commit()
            self.stats[method] += 1
        except Exception as e:  # noqa: BLE001
            self.stats["error"] += 1
            message = str(e) or e.__class__.__name__
            logger.warning("[fetch] %s ✗ %s", url, message[:200])
            self.save_staging(url_row, status="ERROR", error_stage="fetch", error_message=message[:2000],
                              http_status=getattr(e, "status", None))
            self.session.commit()

    async def _get_browser(self):
        """Trình duyệt dùng chung, chỉ mở khi có trang đầu tiên cần đến."""
        async with self._browser_lock:
            if self._browser is None:
                # import trong hàm: phần lớn trang tải tĩnh, nhiều lần chạy không cần Playwright
                from playwright.async_api import async_playwright
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(headless=True)
            return self._browser

    async def _browser_fetch(self, url: str) -> tuple[int, str, bytes]:
        browser = await self._get_browser()
        context = await browser.new_context(locale="vi-VN", user_agent=HEADERS["User-Agent"])
        try:
            page = await context.new_page()
            await page.route("**/*", _block_heavy_resources)
            response = await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_GOTO_TIMEOUT_MS)
            try:
                await page.wait_for_load_state("networkidle", timeout=BROWSER_IDLE_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 — site có kết nối nền không bao giờ "idle"
                pass
            try:
                info = await asyncio.wait_for(page.evaluate(EXPAND_JS, MAX_EXPAND_CLICKS), timeout=EXPAND_TIMEOUT_S)
                logger.debug("[fetch] mở rộng %s: %s", url, info)
            except Exception as e:  # noqa: BLE001
                logger.debug("[fetch] mở rộng lỗi %s: %s", url, e)
            html = await page.content()
            return (response.status if response else 200), page.url, html.encode("utf-8")
        finally:
            await asyncio.wait_for(context.close(), timeout=CONTEXT_CLOSE_TIMEOUT_S)


def fetch_url(url: str) -> str:
    """URL thật sẽ tải (đổi host theo FETCH_HOST_ALIAS)."""
    for alias_host, main_host in FETCH_HOST_ALIAS.items():
        url = url.replace(f"://{alias_host}/", f"://{main_host}/", 1)
    return url


def _static_get(url: str) -> tuple[int, str, bytes, str]:
    response = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT_S, allow_redirects=True)
    return response.status_code, response.url, response.content, response.headers.get("content-type", "")


def _text_len(html: str, code: str) -> int:
    """Số ký tự của VÙNG NỘI DUNG (cùng cách bước extract chọn), không phải cả trang: trang VN có header/footer
    hàng nghìn chữ trong HTML tĩnh dù nội dung chính chỉ render bằng JS → đếm cả trang sẽ không mở trình duyệt."""
    lines, _, _ = html_to_lines(html, code)
    return sum(len(line.text) for line in lines)


def _block_heavy_resources(route):
    if route.request.resource_type in BLOCKED_RESOURCES:
        return route.abort()
    return route.continue_()
