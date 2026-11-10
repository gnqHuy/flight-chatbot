"""
Bước 2 — Tải HTML gốc của các URL active → file .gz trong KB_DIR, trạng thái vào crawler_staging.

- HTML tĩnh trước (nhanh); quá ít chữ / bị chặn / site React (VJ) → mở bằng trình duyệt.
- Trong trình duyệt: bấm mở accordion ([aria-expanded=false], <details>) và bấm từng tab ([role=tab]) rồi
  gom nội dung MỌI tab vào cuối trang — nội dung tab ẩn thường không có trong DOM tới khi bấm.
  (Bản cũ XOÁ phần tử display:none → mất câu trả lời FAQ và tab Nội địa/Quốc tế.)
- Lưu HTML gốc → sửa extractor chạy lại thoải mái, không phải tải lại.
- Chạy tiếp được: URL đã có file thì bỏ qua (trừ --force), lỗi thì thử lại bằng --retry-errors.
"""
import asyncio
import gzip
import hashlib
import logging
import os
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    BROWSER_AIRLINES, FETCH_CONCURRENCY, FETCH_DELAY_S, FETCH_TIMEOUT_S, HEADERS, KB_DIR, MAX_EXPAND_CLICKS,
    PIPELINE_CATEGORIES, STATIC_MIN_TEXT,
)

logger = logging.getLogger(__name__)
PAGE_HARD_TIMEOUT_S = 120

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


def raw_path(code: str, url: str, ext: str) -> str:
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
    return os.path.join(KB_DIR, "raw", code, f"{h}.{ext}.gz")


def read_raw(path: str) -> bytes:
    with gzip.open(path, "rb") as f:
        return f.read()


def _write_raw(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wb", compresslevel=6) as f:
        f.write(data)
    os.replace(tmp, path)


def _text_len(html: str, code: str) -> int:
    """Số ký tự của VÙNG NỘI DUNG (cùng cách bước extract chọn), không phải cả trang: trang VN có header/footer
    hàng nghìn chữ trong HTML tĩnh dù nội dung chính chỉ render bằng JS → đếm cả trang sẽ không mở trình duyệt."""
    from app.services.data_pipeline.steps.extractor import html_to_lines   # import muộn: extractor import fetcher
    lines, _, _ = html_to_lines(html, code)
    return sum(len(line.text) for line in lines)


def _static_get(url: str) -> tuple[int, str, bytes, str]:
    r = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT_S, allow_redirects=True)
    return r.status_code, r.url, r.content, r.headers.get("content-type", "")


# Host chỉ trả về khung trang (không có nội dung) → tải bản tương ứng trên host chính, cùng đường dẫn.
# newweb.vietjetair.com: site thử nghiệm của VJ, trang nào cũng trả tiêu đề trang chủ + ~400 ký tự menu;
# www.vietjetair.com cùng path có đủ nội dung (kiểm tra 11/2026: điều lệ vận chuyển 959 vs 62.880 ký tự).
FETCH_HOST_ALIAS = {"newweb.vietjetair.com": "www.vietjetair.com"}


def fetch_url(url: str) -> str:
    """URL thật sẽ tải (đổi host theo FETCH_HOST_ALIAS)."""
    for bad, good in FETCH_HOST_ALIAS.items():
        url = url.replace(f"://{bad}/", f"://{good}/", 1)
    return url


class FetchError(RuntimeError):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class Fetcher:
    def __init__(self, session: Session, run_id: str | None = None, force: bool = False,
                 retry_errors: bool = False, limit: int | None = None, only_ids: set[int] | None = None,
                 categories: set[str] | None = None):
        self.s, self.run_id, self.force, self.retry_errors, self.limit = session, run_id, force, retry_errors, limit
        self.only_ids = only_ids                     # --sample / run promo: chỉ tải các URL này
        self.categories = set(categories or PIPELINE_CATEGORIES)
        self._pw = self._browser = None
        self._browser_lock = asyncio.Lock()
        self.stats = {"static": 0, "browser": 0, "error": 0, "skipped_existing": 0}

    # ── chọn URL cần tải ─────────────────────────────────────────────────────
    def _todo(self, codes: list[str]) -> list[CrawlerUrl]:
        q = (select(CrawlerUrl).where(CrawlerUrl.is_active == True)  # noqa: E712
             .where(CrawlerUrl.category.in_(self.categories)).order_by(CrawlerUrl.id))
        out = []
        for u in self.s.exec(q).all():
            if u.kind in ("document", "inline"):     # tài liệu: không tải riêng (link giữ trong trang);
                continue                             # inline: khuyến mãi lấy từ JSON, HTML đã ghi sẵn (promo_lists)
            if u.airline.code not in codes or (self.only_ids is not None and u.id not in self.only_ids):
                continue
            st = u.staging
            if st and not self.force:
                if st.status == "ERROR" and st.error_stage == "fetch":
                    if not self.retry_errors:
                        self.stats["skipped_existing"] += 1
                        continue
                elif st.html_path and os.path.exists(st.html_path):
                    self.stats["skipped_existing"] += 1
                    continue
            out.append(u)
        return out[: self.limit] if self.limit else out

    # ── trình duyệt (dùng chung, mở khi cần) ────────────────────────────────
    async def _get_browser(self):
        async with self._browser_lock:
            if self._browser is None:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(headless=True)
            return self._browser

    async def _browser_fetch(self, url: str) -> tuple[int, str, bytes]:
        browser = await self._get_browser()
        ctx = await browser.new_context(locale="vi-VN", user_agent=HEADERS["User-Agent"])
        try:
            page = await ctx.new_page()
            await page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font")
                             else r.continue_())
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=FETCH_TIMEOUT_S * 2000)
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:  # noqa: BLE001 — site có kết nối nền không bao giờ "idle"
                pass
            try:
                info = await asyncio.wait_for(page.evaluate(EXPAND_JS, MAX_EXPAND_CLICKS), timeout=40)
                logger.debug("[fetch] mở rộng %s: %s", url, info)
            except Exception as e:  # noqa: BLE001
                logger.debug("[fetch] mở rộng lỗi %s: %s", url, e)
            html = await page.content()
            return (resp.status if resp else 200), page.url, html.encode("utf-8")
        finally:
            await asyncio.wait_for(ctx.close(), timeout=15)

    # ── 1 URL ────────────────────────────────────────────────────────────────
    async def download(self, url: str, code: str) -> tuple[int, str, bytes, str]:
        """Tải 1 trang, KHÔNG đụng DB → (http_status, final_url, html_bytes, "static" | "browser").
        HTML tĩnh trước; hãng SPA (VJ) hoặc trang ít chữ / bị chặn → Playwright (bấm mở accordion/tab).
        Lỗi → FetchError (kèm mã HTTP nếu có). Host trong FETCH_HOST_ALIAS được đổi sang host chính."""
        url = fetch_url(url)
        method, status, final_url, data = None, None, url, b""
        if code not in BROWSER_AIRLINES:
            status, final_url, data, ctype = await asyncio.to_thread(_static_get, url)
            if status in (404, 410):
                raise FetchError(f"HTTP {status}", status)
            if status == 200 and "html" not in (ctype or "html").lower():
                raise FetchError(f"không phải trang HTML ({ctype}) — tài liệu không được xử lý riêng", status)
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
            await self._pw.stop()
            self._browser = self._pw = None

    async def _one(self, u: CrawlerUrl, code: str) -> None:
        url = u.url
        try:
            status, final_url, data, method = await self.download(url, code)
            path = raw_path(code, url, "html")
            _write_raw(path, data)
            self._save(u, status="FETCHED", http_status=status, final_url=final_url, fetch_method=method,
                       html_path=path, fetched_at=datetime.now(timezone.utc), error_stage=None,
                       error_message=None, skip_reason=None)
            u.last_crawled_at = datetime.now(timezone.utc)
            self.s.add(u)
            self.s.commit()
            self.stats[method] += 1
        except Exception as e:  # noqa: BLE001
            self.stats["error"] += 1
            msg = str(e) or e.__class__.__name__
            logger.warning("[fetch] %s ✗ %s", url, msg[:200])
            self._save(u, status="ERROR", error_stage="fetch", error_message=msg[:2000],
                       http_status=getattr(e, "status", None))
            self.s.commit()

    def _save(self, u: CrawlerUrl, **fields) -> CrawlerStaging:
        st = u.staging or CrawlerStaging(url_id=u.id)
        for k, v in fields.items():
            setattr(st, k, v)
        st.pipeline_run_id = self.run_id or st.pipeline_run_id
        st.updated_at = datetime.now(timezone.utc)
        self.s.add(st)
        return st

    async def _airline(self, code: str, urls: list[CrawlerUrl]) -> None:
        sem = asyncio.Semaphore(FETCH_CONCURRENCY.get(code, 2))
        done = 0
        t0 = time.monotonic()

        async def job(u):
            nonlocal done
            async with sem:
                await self._one(u, code)
                await asyncio.sleep(FETCH_DELAY_S.get(code, 0.5))
            done += 1
            if done % 25 == 0 or done == len(urls):
                rate = done / max(time.monotonic() - t0, 1) * 60
                logger.info("[fetch] %s: %d/%d (%.0f trang/phút) | %s", code, done, len(urls), rate, self.stats)

        await asyncio.gather(*(job(u) for u in urls))

    async def run(self, codes: list[str]) -> dict:
        todo = self._todo(codes)
        logger.info("[fetch] cần tải %d URL (bỏ qua %d đã có)", len(todo), self.stats["skipped_existing"])
        by_code: dict[str, list] = {}
        for u in todo:
            by_code.setdefault(u.airline.code, []).append(u)
        try:
            # các hãng chạy song song (mỗi hãng giới hạn riêng)
            await asyncio.gather(*(self._airline(c, us) for c, us in by_code.items()))
        finally:
            if self._browser:
                await self._browser.close()
                await self._pw.stop()
        return dict(self.stats)