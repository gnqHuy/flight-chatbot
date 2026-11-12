"""
Giao diện adapter của 1 website hãng bay — MỌI logic riêng website nằm trong airlines/<hãng>.py, pipeline chỉ gọi
qua get_adapter(code) (registry.py). Chỉ hỗ trợ VN, VJ; KHÔNG có adapter "chung" cho hãng khác.

Adapter trả lời các câu hỏi:
  URL         normalize_url, is_vietnamese_url, needs_browser, categorize (luật riêng; None → luật chung)
  nội dung    clean (dọn riêng trước khi trích), main_content = pick_main(main_selectors) + drop_shared_blocks
              (khối dùng chung của website nằm trong vùng chính)
  khuyến mãi  promo_list_pages, list_promos (đọc 1 trang danh sách bằng trình duyệt), promo_exclude

Trình duyệt (cuối file): Thao tác trình duyệt (Playwright) dùng chung khi adapter đọc trang danh sách khuyến mãi: mở trang, chờ mạng yên,
cuộn + bấm "Xem thêm" để lộ hết thẻ. Phiên trình duyệt do promo/discover.py mở (1 phiên / hãng, dùng lại).
"""
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

@dataclass
class PromoItem:
    """1 khuyến mãi tìm được trên trang danh sách."""
    url: str
    title: str
    kind: str = "page"                  # page: có trang riêng (tải như thường) | inline: nội dung nằm sẵn trong JSON
    inline_html: str | None = None      # inline: HTML dựng sẵn từ JSON (ghi thẳng vào KB_DIR, bỏ bước tải)
    published_at: datetime | None = None
    source: str = ""                    # nguồn trên trang danh sách (vd "promotionList", "calendar", "api")


class AirlineAdapter:
    code: str = ""
    host: str = ""                      # host chuẩn (URL lưu DB đều dùng host này)
    main_selectors: list[str] = []      # vùng nội dung chính, thử lần lượt (xem steps/extractor.pick_main)
    promo_list_pages: list[str] = []

    # ── URL ──
    def normalize_url(self, url: str) -> str:
        """https, host chuẩn, bỏ query / #… / "/" cuối. Adapter đổi thêm alias host nếu có."""
        parts = urlsplit(url.strip())
        path = parts.path.rstrip("/") or "/"
        return urlunsplit(("https", self.canonical_host(parts.netloc.lower()), path, "", ""))

    def canonical_host(self, host: str) -> str:
        return host

    def is_vietnamese_url(self, url: str) -> bool:
        raise NotImplementedError

    def needs_browser(self, url: str) -> bool:
        return False

    def categorize(self, url: str, title: str) -> str | None:
        """Luật phân loại riêng website; None → dùng luật chung (steps/importer.py)."""
        return None

    # ── nội dung ──
    def clean(self, soup: BeautifulSoup) -> None:
        """Dọn riêng website, chạy TRƯỚC bước dọn DOM chung (steps/extractor.py)."""

    def main_content(self, soup: BeautifulSoup) -> Tag:
        # import trong hàm: steps/extractor import airlines.registry (→ file này) → import ở đầu file sẽ vòng
        from app.services.data_pipeline.steps.extractor import pick_main
        main = pick_main(soup, self.main_selectors)
        self.drop_shared_blocks(main)
        return main

    def drop_shared_blocks(self, main: Tag, apply: bool = True) -> list[tuple[str, int, str]]:
        """Bỏ khối dùng chung (header / popup…) còn nằm trong vùng chính. Trả (mô tả, số ký tự, đoạn đầu) để debug."""
        return []

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        """page: trang Playwright (phiên trình duyệt dùng lại cho cả hãng). Trả khuyến mãi trên 1 trang danh sách."""
        raise NotImplementedError

    def promo_exclude(self, url: str, title: str) -> str | None:
        """Lý do bỏ 1 khuyến mãi (không phải chương trình giảm giá vé thật) — None = giữ."""
        return None

# ════ Trình duyệt: mở trang danh sách khuyến mãi ══════════════════════════════════════════════════════════════════════

LOAD_MORE = re.compile(r"xem thêm|tải thêm|load more|see more|view more", re.I)
MAX_LOAD_MORE_ROUNDS = 15            # mỗi vòng: cuộn cuối trang + bấm "Xem thêm" 1 lần
PAGE_TIMEOUT_MS = 60000
SETTLE_TIMEOUT_MS = 5000             # chờ mạng yên sau mỗi lần cuộn / bấm (SPA tải thêm thẻ)
CLICK_TIMEOUT_MS = 3000
BLOCKED_RESOURCES = ("image", "media", "font")   # không cần để đọc link / JSON → tải nhanh hơn


async def load_list_page(page, url: str) -> str:
    """Mở trang danh sách, lộ hết thẻ → HTML đã render."""
    await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
    await settle(page)
    for _ in range(MAX_LOAD_MORE_ROUNDS):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await settle(page)
        button = page.locator("button, a, [role=button]").filter(has_text=LOAD_MORE).first
        try:
            if not await button.is_visible():
                break
            await button.click(timeout=CLICK_TIMEOUT_MS)
        except Exception:  # noqa: BLE001 — hết nút / nút không bấm được → đã lộ hết thẻ
            break
    return await page.content()


async def settle(page) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    except Exception:  # noqa: BLE001 — site có kết nối nền không bao giờ "idle"
        pass


def block_heavy_resources(route):
    if route.request.resource_type in BLOCKED_RESOURCES:
        return route.abort()
    return route.continue_()
