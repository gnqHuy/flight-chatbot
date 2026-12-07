"""
Luồng khuyến mãi, bước 1 — tìm khuyến mãi đang chạy trên trang danh sách của từng hãng. KHÔNG đọc / ghi DB.

Mỗi hãng 1 phiên trình duyệt (context Playwright) → adapter.list_promos từng trang danh sách → chuẩn hoá URL →
loại (adapter.promo_exclude, khác website, không phải tiếng Việt) → bỏ trùng: CHỈ khi 2 mục cùng URL đã chuẩn hoá
(giữ bản đầu). Không so tiêu đề / nội dung giữa popup và trang.
Dùng ở promo/run.py.
"""
import logging
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.services.data_pipeline.airlines.base import AirlineAdapter, PromoItem, block_heavy_resources
from app.services.data_pipeline.airlines.registry import get_adapter
from app.services.data_pipeline.config import HEADERS

logger = logging.getLogger(__name__)

@dataclass
class AirlineDiscovery:
    """Kết quả tìm khuyến mãi của một hãng: bài đang chạy, bị loại, trùng, lỗi."""
    code: str
    pages: list[str]                                         # trang danh sách đã đọc
    found: int = 0                                           # tổng số thẻ / bài tìm thấy (trước khi lọc)
    live: list[PromoItem] = field(default_factory=list)      # sau khi loại + gộp trùng
    excluded: list[tuple[PromoItem, str]] = field(default_factory=list)   # (khuyến mãi, lý do)
    duplicates: list[PromoItem] = field(default_factory=list)            # cùng URL với 1 mục trước đó
    errors: list[str] = field(default_factory=list)          # trang danh sách lỗi

    @property
    def ok(self) -> bool:
        """Đọc được ít nhất 1 khuyến mãi và không trang nào lỗi → mới được tắt khuyến mãi không còn trên trang."""
        return bool(self.found) and not self.errors


async def discover(codes: list[str]) -> dict[str, AirlineDiscovery]:
    """Mở trình duyệt, đọc trang danh sách khuyến mãi của từng hãng."""
    # import trong hàm: Playwright nạp chậm, module này còn được import để dùng PromoItem / dataclass
    from playwright.async_api import async_playwright
    results = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            for code in codes:
                adapter = get_adapter(code)
                results[code] = await _discover_airline(browser, adapter)
        finally:
            await browser.close()
    return results


async def _discover_airline(browser, adapter: AirlineAdapter) -> AirlineDiscovery:
    """Đọc các trang danh sách của một hãng, loại và gộp trùng khuyến mãi."""
    list_pages = list(adapter.promo_list_pages)
    result = AirlineDiscovery(code=adapter.code, pages=list_pages)
    context = await browser.new_context(locale="vi-VN", user_agent=HEADERS["User-Agent"])
    items: list[PromoItem] = []
    try:
        for list_url in list_pages:
            page = await context.new_page()
            await page.route("**/*", block_heavy_resources)
            try:
                found = await adapter.list_promos(page, list_url)
                logger.info("[promo] %s: %s → %d khuyến mãi", adapter.code, list_url, len(found))
                items += found
            except Exception as e:  # noqa: BLE001 — 1 trang danh sách lỗi: ghi lại, hãng đó sẽ không tắt gì
                result.errors.append(f"{list_url}: {e.__class__.__name__}: {e}"[:300])
                logger.warning("[promo] %s: đọc %s lỗi: %s", adapter.code, list_url, e)
            finally:
                await page.close()
    finally:
        await context.close()
    result.found = len(items)
    select_live(adapter, items, result)
    return result


def select_live(adapter: AirlineAdapter, items: list[PromoItem], result: AirlineDiscovery) -> None:
    """Hàm thuần: chuẩn hoá → loại → bỏ trùng URL; ghi vào result.live / excluded / duplicates."""
    kept: list[PromoItem] = []
    for item in items:
        if item.kind == "page":
            item.url = adapter.normalize_url(item.url)
        reason = exclude_reason(adapter, item)
        if reason:
            result.excluded.append((item, reason))
        else:
            kept.append(item)
    result.live = _drop_same_url(kept, result.duplicates)


def exclude_reason(adapter: AirlineAdapter, item: PromoItem) -> str | None:
    """Lý do loại một khuyến mãi (website khác, không phải tiếng Việt, luật của hãng)."""
    if item.kind == "page":
        if urlsplit(item.url).netloc != adapter.host:
            return "website khác"
        if not adapter.is_vietnamese_url(item.url):
            return "không phải trang tiếng Việt"
    return adapter.promo_exclude(item.url, item.title)


def _drop_same_url(items: list[PromoItem], duplicates: list[PromoItem]) -> list[PromoItem]:
    """Bỏ các mục cùng URL, ghi vào danh sách trùng."""
    by_url: dict[str, PromoItem] = {}
    for item in items:
        if item.url in by_url:
            duplicates.append(item)
        else:
            by_url[item.url] = item
    return list(by_url.values())
