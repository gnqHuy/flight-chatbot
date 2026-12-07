"""
Bước 2 — Tải HTML gốc của các URL active → file .gz trong KB_DIR (storage.py), trạng thái vào crawler_staging.

- HTML tĩnh trước (nhanh); quá ít chữ / adapter.needs_browser (VJ: React) → mở bằng trình duyệt. VJ chỉ tải từ newweb
  (host chuẩn của adapter): www trả /404 cho các đường dẫn lồng của newweb.
- Trang hỏng: /404 hoặc khung trang 404 dù HTTP 200 → ERROR, error_stage "soft404" (page_checks — chung với discover).
- Lỗi mạng / quá giờ / 5xx → thử lại 2 lần giãn dần; vẫn lỗi → ERROR, error_stage "network" (lần chạy sau tải lại).
  MAX_NETWORK_ERRORS trang lỗi mạng liên tiếp → dừng hãng (mất mạng: không đốt hết hàng đợi thành ERROR).
- 403 / 429 / captcha → DỪNG hãng, ghi stats["stopped"], không thử cách khác. Trang bị chặn không ghi gì → tải lại sau.
- Trang ít chữ (hoặc lượt cũ là IMAGE_ONLY) → tải thêm ảnh nội dung (steps/page_images).
- Trong trình duyệt: bấm mở accordion ([aria-expanded=false], <details>) và bấm từng tab ([role=tab]) rồi
  gom nội dung MỌI tab vào cuối trang — nội dung tab ẩn thường không có trong DOM tới khi bấm.
  (Bản cũ XOÁ phần tử display:none → mất câu trả lời FAQ và tab Nội địa/Quốc tế.)
- Lưu HTML gốc → sửa extractor chạy lại thoải mái, không phải tải lại.
- Chạy tiếp được: URL đã có file hoặc đã lỗi fetch / soft404 thì bỏ qua (trừ force — vd chạy lại 1 URL ở /admin/kb).
Đọc: crawler_urls (đang bật, đúng loại).
Ghi: file HTML, ảnh + danh sách ảnh, crawler_staging (FETCHED / ERROR), crawler_urls.last_crawled_at.
"""
import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    FETCH_CONCURRENCY, FETCH_DELAY_S, FETCH_RETRY_WAITS_S, FETCH_TIMEOUT_S, HEADERS, MAX_EXPAND_CLICKS,
    MAX_NETWORK_ERRORS, MIN_TEXT_CHARS, PIPELINE_CATEGORIES, STATIC_MIN_TEXT,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import page_checks, runs
from app.services.data_pipeline.airlines.base import AirlineAdapter, block_heavy_resources
from app.services.data_pipeline.airlines.registry import get_adapter
from app.services.data_pipeline.steps import page_images
from app.services.data_pipeline.steps.extractor import IMAGE_ONLY_MIN_IMAGES, content_images, main_text_len
from app.services.data_pipeline.storage import raw_path, write_image_list, write_raw

logger = logging.getLogger(__name__)

PAGE_HARD_TIMEOUT_S = 120                        # 1 trang trình duyệt (mở + bấm tab) quá lâu → bỏ, báo lỗi
BROWSER_GOTO_TIMEOUT_MS = FETCH_TIMEOUT_S * 2000  # trình duyệt chậm hơn HTTP tĩnh → gấp đôi FETCH_TIMEOUT_S
BROWSER_IDLE_TIMEOUT_MS = 8000                  # chờ mạng yên sau khi tải trang
# mạng yên KHÔNG có nghĩa nội dung đã hiện (VJ: API đổ bài sau) → chờ thêm thẻ <h1> hoặc trang bị chuyển về /404; trang
# không có <h1> thì hết giờ rồi đi tiếp. 25/11/2026: thiếu bước này, 3 trang VJ lưu khung rỗng
H1_TIMEOUT_MS = 10_000
H1_READY_JS = "() => document.querySelector('h1') || /[/]404[/]?$/.test(location.pathname)"
AFTER_H1_MS = 1200                              # có <h1> rồi nội dung bài còn đổ thêm
EXPAND_TIMEOUT_S = 40                           # mở accordion + bấm từng tab (EXPAND_JS)
CONTEXT_CLOSE_TIMEOUT_S = 15
DEFAULT_CONCURRENCY = 2                         # hãng không có trong FETCH_CONCURRENCY
DEFAULT_DELAY_S = 0.5                           # hãng không có trong FETCH_DELAY_S
PROGRESS_EVERY = 25                             # log tiến độ sau mỗi N trang
# đã qua extract — opts.refresh: tải lại nhưng giữ trạng thái này để extract so content_hash (không đổi → khỏi format)
PROCESSED_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")
PERMANENT_ERROR_STAGES = ("fetch", "soft404")   # 404, không phải HTML… → không tải lại hàng loạt; "network" thì tải lại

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


class FetchError(RuntimeError):
    """Tải 1 trang thất bại; status = mã HTTP nếu có."""
    stage = "fetch"                                # crawler_staging.error_stage

    def __init__(self, msg: str, status: int | None = None):
        """Giữ mã HTTP của lỗi tải."""
        super().__init__(msg)
        self.status = status


class Soft404Error(FetchError):
    """HTTP 200 nhưng là trang "không tìm thấy"."""
    stage = "soft404"


class NetworkFetchError(FetchError):
    """Lỗi mạng / quá giờ / 5xx sau khi đã thử lại — tạm thời, lần chạy sau tải lại."""
    stage = "network"


class BlockedError(RuntimeError):
    """Hãng chặn (403 / 429 / captcha) → dừng hãng, không né."""


@dataclass
class AirlineState:
    """Trạng thái tải của 1 hãng trong lần chạy."""
    network_errors: int = 0                        # liên tiếp
    stopped: str = ""                              # lý do dừng hãng (rỗng = chạy tiếp)


class Fetcher:
    """Tải các URL cần tải của opts.airlines (các hãng song song), ghi file HTML + crawler_staging."""

    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        """Nhận tham số lần chạy."""
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force = opts.force
        self.refresh = opts.refresh                  # run promo: tải lại trang đã có, giữ trạng thái đã xử lý
        self.only_ids = opts.only_ids                # luồng khuyến mãi: chỉ tải các URL này
        self.url_ids = opts.url_ids                  # admin chọn: chỉ các URL này
        # fetch: None = PIPELINE_CATEGORIES (các bước sau: None = không lọc) — xem options.py
        self.categories = set(opts.categories or PIPELINE_CATEGORIES)
        self._playwright = self._browser = None
        self._browser_lock = asyncio.Lock()          # nhiều trang cùng cần trình duyệt → chỉ mở 1 lần
        self.stats = {"static": 0, "browser": 0, "error": 0, "skipped_existing": 0}
        self.airline_states: dict[str, AirlineState] = {}
        self.done, self.total = 0, 0                 # mọi hãng cộng lại — cho progress trên trang admin

    async def run(self) -> dict:
        """Tải các URL cần tải, theo từng hãng, rồi đóng trình duyệt."""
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
        runs.raise_if_cancelled(self.run_id)
        return dict(self.stats)

    async def download(self, url: str, code: str) -> tuple[int, str, bytes, str]:
        """Tải 1 trang, KHÔNG đụng DB → (http_status, final_url, html_bytes, "static" | "browser").
        Lỗi mạng / quá giờ / 5xx → thử lại sau FETCH_RETRY_WAITS_S; vẫn lỗi → NetworkFetchError.
        404, trang không phải HTML → FetchError; khung trang 404 → Soft404Error; bị chặn → BlockedError (không thử lại)."""
        adapter = get_adapter(code)
        target = on_canonical_host(adapter, url)
        for wait in (*FETCH_RETRY_WAITS_S, None):
            try:
                return await self._download_once(target, adapter)
            except Exception as error:  # noqa: BLE001 — lọc lỗi tạm thời ngay dưới, lỗi khác ném tiếp
                if not is_transient(error):
                    raise
                message = str(error) or type(error).__name__
                if wait is None:
                    raise NetworkFetchError(message, getattr(error, "status", None)) from error
                logger.info("[fetch] %s: %s → thử lại sau %.0f s", target, message[:120], wait)
                await asyncio.sleep(wait)
        raise AssertionError("không tới đây: vòng trên luôn trả hoặc ném")

    async def _download_once(self, url: str, adapter: AirlineAdapter) -> tuple[int, str, bytes, str]:
        """HTML tĩnh trước; adapter.needs_browser (VJ) hoặc trang ít chữ → Playwright (bấm mở accordion/tab)."""
        if not adapter.needs_browser(url):
            status, final_url, data, content_type = await asyncio.to_thread(_static_get, url)
            check_http_status(status, url)
            if "html" not in (content_type or "html").lower():
                raise FetchError(f"không phải trang HTML ({content_type}) — tài liệu không được xử lý riêng", status)
            if main_text_len(data.decode("utf-8", "ignore"), adapter) >= STATIC_MIN_TEXT:
                check_page(url, status, final_url, data, adapter)
                return status, final_url, data, "static"
            await asyncio.sleep(FETCH_DELAY_S.get(adapter.code, DEFAULT_DELAY_S))   # lần tải thứ 2 của cùng trang cũng giãn
        status, final_url, data = await self._render(url, adapter)
        if adapter.needs_browser(url) and looks_unrendered(data, final_url, adapter):
            logger.info("[fetch] %s: gần như rỗng → mở lại 1 lần", url)
            await asyncio.sleep(FETCH_DELAY_S.get(adapter.code, DEFAULT_DELAY_S))
            status, final_url, data = await self._render(url, adapter)
        return status, final_url, data, "browser"

    async def _render(self, url: str, adapter: AirlineAdapter) -> tuple[int, str, bytes]:
        """Tải trang bằng trình duyệt và kiểm tra trang hợp lệ."""
        status, final_url, data = await asyncio.wait_for(self._browser_fetch(url), PAGE_HARD_TIMEOUT_S)
        check_http_status(status, url)
        if not data:
            raise FetchError("trang rỗng", status)
        check_page(url, status, final_url, data, adapter)
        return status, final_url, data

    async def close(self) -> None:
        """Đóng trình duyệt nếu đang mở."""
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
        """Các URL đang bật cần tải trong phạm vi lần chạy."""
        query = (select(CrawlerUrl)
                 .where(CrawlerUrl.is_active == True)  # noqa: E712
                 .where(CrawlerUrl.category.in_(self.categories))
                 .order_by(CrawlerUrl.id))
        todo = []
        for url_row in self.session.exec(query).all():
            if url_row.kind in ("document", "inline"):  # tài liệu: không tải riêng (link giữ trong trang);
                continue                                # inline: khuyến mãi lấy từ JSON, HTML đã ghi sẵn (promo/run.py)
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
        return todo

    def _already_done(self, staging: CrawlerStaging | None) -> bool:
        """Đã tải (file còn) hoặc đã lỗi fetch → bỏ qua; force → tải lại hết.
        Trang admin đã sửa text tay (locked) → luôn bỏ qua, kể cả force: tải lại sẽ đổi trạng thái / lỗi đè lên."""
        if staging is not None and staging.locked:
            return True
        if staging is None or self.force or self.refresh:
            return False
        if staging.status == "ERROR" and staging.error_stage in PERMANENT_ERROR_STAGES:
            return True             # lỗi tải (404, chặn…) không thử lại hàng loạt — chạy lại từng URL ở /admin/kb
        return bool(staging.html_path and os.path.exists(staging.html_path))

    # ── tải ───────────────────────────────────────────────────────────────────────────────────────────────────

    async def _fetch_airline(self, code: str, url_rows: list[CrawlerUrl]) -> None:
        """Tải các URL của 1 hãng: tối đa FETCH_CONCURRENCY trang cùng lúc, nghỉ FETCH_DELAY_S sau mỗi trang."""
        limit = asyncio.Semaphore(FETCH_CONCURRENCY.get(code, DEFAULT_CONCURRENCY))
        state = self.airline_states.setdefault(code, AirlineState())
        done = 0
        started = time.monotonic()

        async def fetch_with_limit(url_row):
            """Tải một URL trong giới hạn song song, nghỉ giữa các trang."""
            nonlocal done
            async with limit:
                if runs.cancel_requested(self.run_id) or state.stopped:
                    return
                await self._fetch_one(url_row, code)
                await asyncio.sleep(FETCH_DELAY_S.get(code, DEFAULT_DELAY_S))
            done += 1
            self.done += 1
            runs.report_progress(self.run_id, "fetch", self.done, self.total)
            if done % PROGRESS_EVERY == 0 or done == len(url_rows):
                pages_per_minute = done / max(time.monotonic() - started, 1) * 60
                logger.info("[fetch] %s: %d/%d (%.0f trang/phút) | %s", code, done, len(url_rows), pages_per_minute,
                            self.stats)

        await asyncio.gather(*(fetch_with_limit(url_row) for url_row in url_rows))
        if state.stopped:
            left = len(url_rows) - done
            self.stats.setdefault("stopped", {})[code] = f"{state.stopped} — còn {left} URL chưa tải"
            logger.error("[fetch] DỪNG %s: %s (còn %d URL chưa tải)", code, state.stopped, left)

    async def _fetch_one(self, url_row: CrawlerUrl, code: str) -> None:
        """Tải một URL, lưu HTML gốc, ảnh (nếu cần) và trạng thái staging."""
        url, state = url_row.url, self.airline_states.setdefault(code, AirlineState())
        previous_skip = url_row.staging.skip_reason if url_row.staging else None
        try:
            status, final_url, data, method = await self.download(url, code)
            path = raw_path(code, url, "html")
            write_raw(path, data)
            self.save_staging(url_row, status=self._status_after_fetch(url_row.staging), http_status=status, final_url=final_url, fetch_method=method,
                              html_path=path, fetched_at=datetime.now(timezone.utc), error_stage=None,
                              error_message=None, skip_reason=None)
            url_row.last_crawled_at = datetime.now(timezone.utc)
            self.session.add(url_row)
            self.session.commit()
            self.stats[method] += 1
            state.network_errors = 0
            await self._fetch_images_safely(code, url, final_url, data, previous_skip)
        except BlockedError as e:
            state.stopped = state.stopped or str(e)     # không ghi staging: trang chưa tải, lần sau thử lại
        except Exception as e:  # noqa: BLE001
            self._count_network_error(state, e)
            self.stats["error"] += 1
            stage = getattr(e, "stage", "fetch")
            if stage != "fetch":
                self.stats[stage] = self.stats.get(stage, 0) + 1
            message = str(e) or e.__class__.__name__
            logger.warning("[fetch] %s ✗ %s", url, message[:200])
            if self._status_after_fetch(url_row.staging) != "FETCHED":
                return              # refresh: lỗi tải lại tạm thời → giữ bản đã xử lý (chunk vẫn dùng được)
            self.save_staging(url_row, status="ERROR", error_stage=stage, error_message=message[:2000],
                              http_status=getattr(e, "status", None))
            self.session.commit()

    def _count_network_error(self, state: AirlineState, error: Exception) -> None:
        """Đếm lỗi mạng LIÊN TIẾP (5xx không tính: máy chủ vẫn trả lời) → đủ MAX_NETWORK_ERRORS thì dừng hãng."""
        if not isinstance(error, NetworkFetchError) or error.status is not None:
            state.network_errors = 0
            return
        state.network_errors += 1
        if state.network_errors >= MAX_NETWORK_ERRORS:
            state.stopped = state.stopped or f"{state.network_errors} trang lỗi mạng liên tiếp"

    async def _fetch_images_safely(self, code: str, url: str, final_url: str, data: bytes,
                                   previous_skip: str | None) -> None:
        """Trang đã lưu xong → lỗi ảnh chỉ ghi log, không biến trang thành ERROR (riêng bị chặn thì vẫn dừng hãng)."""
        try:
            await self._fetch_images(code, url, final_url, data, previous_skip)
        except BlockedError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.warning("[fetch] ảnh của %s ✗ %s", url, str(error)[:200])

    async def _fetch_images(self, code: str, url: str, final_url: str, data: bytes, previous_skip: str | None) -> None:
        """Trang ít chữ / lượt cũ IMAGE_ONLY → tải ảnh trong vùng chính, ghi danh sách ảnh cạnh file HTML."""
        adapter, html = get_adapter(code), data.decode("utf-8", "ignore")
        if not page_images.wants_images(main_text_len(html, adapter), previous_skip):
            return
        saved = []
        for image in page_images.candidates(content_images(html, adapter, final_url)):
            try:
                result = await asyncio.to_thread(page_images.download_image, image)
            except page_images.ImageBlocked as blocked:
                # kho ảnh ngoài (S3…) không cho tải → bỏ ảnh; chính website hãng chặn → dừng như trang
                if urlsplit(blocked.src).netloc == adapter.host:
                    raise BlockedError(str(blocked)) from blocked
                continue
            if result:
                saved.append(result)
            await asyncio.sleep(FETCH_DELAY_S.get(code, DEFAULT_DELAY_S))
        write_image_list(code, url, page_images.as_dicts(saved))
        self.stats["images"] = self.stats.get("images", 0) + len(saved)

    def _status_after_fetch(self, staging: CrawlerStaging | None) -> str:
        """Trạng thái sau khi tải: giữ trạng thái đã xử lý khi chỉ làm mới, không thì FETCHED."""
        if self.refresh and staging is not None and staging.status in PROCESSED_STATES:
            return staging.status
        return "FETCHED"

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
        """Mở trang bằng Playwright và lấy HTML đã dựng."""
        browser = await self._get_browser()
        context = await browser.new_context(locale="vi-VN", user_agent=HEADERS["User-Agent"])
        try:
            page = await context.new_page()
            await page.route("**/*", block_heavy_resources)
            response = await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_GOTO_TIMEOUT_MS)
            try:
                await page.wait_for_load_state("networkidle", timeout=BROWSER_IDLE_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 — site có kết nối nền không bao giờ "idle"
                pass
            try:
                await page.wait_for_function(H1_READY_JS, timeout=H1_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 — trang không có <h1>
                pass
            await page.wait_for_timeout(AFTER_H1_MS)
            try:
                await asyncio.wait_for(page.evaluate(EXPAND_JS, MAX_EXPAND_CLICKS), timeout=EXPAND_TIMEOUT_S)
            except Exception:  # noqa: BLE001 — không mở được accordion / tab: vẫn lấy HTML đang có
                pass
            html = await page.content()
            return (response.status if response else 200), page.url, html.encode("utf-8")
        finally:
            await asyncio.wait_for(context.close(), timeout=CONTEXT_CLOSE_TIMEOUT_S)


def on_canonical_host(adapter: AirlineAdapter, url: str) -> str:
    """Đổi sang host chuẩn của hãng (VJ: newweb), giữ nguyên đường dẫn."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(netloc=adapter.canonical_host(parts.netloc.lower())))


def is_transient(error: Exception) -> bool:
    """Lỗi tạm thời đáng thử lại: mất mạng, quá giờ, trình duyệt lỗi, máy chủ 5xx."""
    if isinstance(error, FetchError):
        return (error.status or 0) >= 500
    is_browser_error = type(error).__module__.startswith("playwright")     # không import Playwright khi chỉ tải tĩnh
    return is_browser_error or isinstance(error, (requests.ConnectionError, requests.Timeout, asyncio.TimeoutError,
                                                  requests.exceptions.ChunkedEncodingError))


def check_http_status(status: int | None, url: str) -> None:
    """Báo lỗi khi mã HTTP là bị chặn hoặc lỗi."""
    if status in page_checks.BLOCK_STATUS:
        raise BlockedError(f"HTTP {status} tại {url}")
    if status is None or status >= 400:
        raise FetchError(f"HTTP {status}", status)


def check_page(url: str, status: int, final_url: str, data: bytes, adapter: AirlineAdapter) -> None:
    """Trang chặn bot → BlockedError; trang 404 trá hình → Soft404Error. Trang ít chữ vẫn nhận (extract tự đánh EMPTY)."""
    html = data.decode("utf-8", "ignore")
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    h1 = soup.find("h1")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    if page_checks.is_blocked(status, title, soup.get_text(" ", strip=True)):
        raise BlockedError(f"trang chặn bot tại {url} ({title[:60]})")
    result = page_checks.page_status(url, status, final_url, title, h1.get_text(" ", strip=True) if h1 else "",
                                     main_text_len(html, adapter))
    if result.status == "soft404":
        raise Soft404Error(result.reason, status)


def looks_unrendered(data: bytes, final_url: str, adapter: AirlineAdapter) -> bool:
    """Vùng chính gần như không chữ và cũng không phải trang toàn ảnh → có thể chụp trước khi nội dung hiện."""
    html = data.decode("utf-8", "ignore")
    if main_text_len(html, adapter) >= MIN_TEXT_CHARS:
        return False
    return len(page_images.candidates(content_images(html, adapter, final_url))) < IMAGE_ONLY_MIN_IMAGES


def _static_get(url: str) -> tuple[int, str, bytes, str]:
    """Tải trang tĩnh bằng requests."""
    response = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT_S, allow_redirects=True)
    return response.status_code, response.url, response.content, response.headers.get("content-type", "")
