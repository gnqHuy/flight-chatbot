"""
Giao diện adapter của 1 website hãng bay — MỌI logic riêng website nằm trong airlines/<hãng>.py, pipeline chỉ gọi
qua get_adapter(code) (registry.py). Chỉ hỗ trợ VN, VJ; KHÔNG có adapter "chung" cho hãng khác.

drop_widget_blocks (dùng trong clean của adapter): bỏ khối widget nhận ra bằng tiêu đề ("Tin liên quan", "Tìm chuyến bay").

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
    """Lớp cơ sở chứa mọi logic riêng website của một hãng (URL, dọn HTML, khuyến mãi)."""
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
        """Host chuẩn thay cho host bí danh của hãng."""
        return host

    def is_vietnamese_url(self, url: str) -> bool:
        """URL có phải trang tiếng Việt không."""
        raise NotImplementedError

    def needs_browser(self, url: str) -> bool:
        """Trang có cần mở bằng trình duyệt (nội dung dựng bằng JS) không."""
        return False

    def categorize(self, url: str, title: str) -> str | None:
        """Luật phân loại riêng website; None → dùng luật chung (steps/importer.py)."""
        return None

    # ── nội dung ──
    def clean(self, soup: BeautifulSoup) -> None:
        """Dọn riêng website, chạy TRƯỚC bước dọn DOM chung (steps/extractor.py)."""

    def main_content(self, soup: BeautifulSoup) -> Tag:
        """Vùng nội dung chính của trang, đã bỏ các khối dùng chung."""
        # import trong hàm: steps/extractor import airlines.registry (→ file này) → import ở đầu file sẽ vòng
        from app.services.data_pipeline.steps.extractor import pick_main
        main = pick_main(soup, self.main_selectors)
        self.drop_shared_blocks(main)
        return main

    def drop_shared_blocks(self, main: Tag) -> None:
        """Bỏ khối dùng chung (header / popup…) còn nằm trong vùng chính."""

    # dòng giao diện lặp nhiều trang, người dùng đã duyệt bỏ (so nguyên dòng, chữ thường) — steps/extractor.drop_boilerplate
    boilerplate_lines: list[str] = []
    # trang nhiều ảnh nhưng chữ đủ ý → không gắn IMAGE_ONLY: đoạn nhận ra URL (mã bài…) → lý do
    image_only_exceptions: dict[str, str] = {}
    # ngược lại: chữ không đủ ý, nội dung thật nằm trong ảnh → luôn IMAGE_ONLY (đọc ảnh ở D2): đoạn URL → lý do
    image_only_required: dict[str, str] = {}
    faq_heading: str = "câu hỏi thường gặp"     # tiêu đề mục FAQ cuối trang (steps/shared_faq)

    # trùng nội dung: trang được giữ trước luật chung (steps/extractor.canonical_rank) — đoạn URL → lý do
    duplicate_preferred: dict[str, str] = {}

    def boilerplate_for(self, url: str) -> list[str]:
        """Dòng giao diện bỏ cho 1 trang (adapter thêm theo host / mục, vd chân trang SkyJoy)."""
        return self.boilerplate_lines

    def boilerplate_patterns_for(self, url: str) -> tuple[re.Pattern, ...]:
        """Mẫu dòng giao diện có phần thay đổi (số khách, hạng…) — so line_key (chữ thường, gộp khoảng trắng) với
        re.fullmatch. Mặc định không có."""
        return ()

    def prefers_in_duplicates(self, url: str) -> bool:
        """URL có phải bản được giữ khi trùng nội dung không."""
        return url_ends_with_any(url, self.duplicate_preferred)

    def image_only_exempt(self, url: str) -> bool:
        """URL có được miễn đánh dấu IMAGE_ONLY không."""
        return url_ends_with_any(url, self.image_only_exceptions)

    def image_only_forced(self, url: str) -> bool:
        """URL có bị ép đánh dấu IMAGE_ONLY không."""
        return url_ends_with_any(url, self.image_only_required)

    def page_notes(self, url: str) -> list[str]:
        """Dòng ghi chú thêm vào đầu nội dung (sau H1), vd ngày đăng bài."""
        return []

    def fixed_title(self, url: str, h1: str, lead: str) -> str | None:
        """Tiêu đề do adapter quyết (ghi tay đã duyệt / dựng từ URL); None = luật chung (extractor.choose_title).
        h1: H1 đã bỏ câu chung của website; lead: tiêu đề mục / dòng đầu nội dung (extractor.first_lead)."""
        return None

    def faq_group(self, url: str) -> str | None:
        """Nhóm trang dùng chung 1 danh sách câu hỏi thường gặp (steps/shared_faq cắt theo bài); None = không thuộc nhóm."""
        return None

    def faq_index(self, url: str) -> bool:
        """Trang mục lục của nhóm FAQ (nhận các câu hỏi không có trang riêng)."""
        return False

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        """page: trang Playwright (phiên trình duyệt dùng lại cho cả hãng). Trả khuyến mãi trên 1 trang danh sách."""
        raise NotImplementedError

    def promo_exclude(self, url: str, title: str) -> str | None:
        """Lý do bỏ 1 khuyến mãi (không phải chương trình giảm giá vé thật) — None = giữ."""
        return None

def url_ends_with_any(url: str, keys) -> bool:
    """Khoá danh sách ghi tay = ĐUÔI URL (mã bài VJ, đường dẫn VN), không phân biệt hoa thường — so "nằm trong" sẽ bắt
    nhầm trang con (ticket-purchase-contact → ticket-purchase-contact/agency)."""
    tail = url.rstrip("/").lower()
    return any(tail.endswith(key.lower().rstrip("/")) for key in keys)


# ════ Widget nhận ra bằng tiêu đề ═══════════════════════════════════════════════════════════════════════════════════

WIDGET_MAX_SHARE = 0.4               # khối widget chiếm ≤ 40% chữ của vùng chứa bài; lớn hơn = đã leo tới chính bài viết
WIDGET_HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def drop_widget_blocks(soup: BeautifulSoup, titles: list[str]) -> int:
    """Bỏ khối có tiêu đề đúng bằng 1 trong titles (so chữ thường). Khối = tổ tiên lớn nhất của tiêu đề mà chưa chứa
    <h1> và chưa quá WIDGET_MAX_SHARE chữ của trang (VJ: "Tin liên quan" → hộp trượt bài viết, không leo lên bài chính)."""
    wanted = {title.lower() for title in titles}
    page_size = len((soup.body or soup).get_text(" ", strip=True)) or 1
    dropped = 0
    for heading in soup.find_all(WIDGET_HEADINGS):
        if getattr(heading, "decomposed", False) or heading.get_text(" ", strip=True).lower() not in wanted:
            continue
        block = heading
        for parent in heading.parents:
            if parent.name in ("body", "html", "[document]") or parent.find("h1") is not None:
                break
            if len(parent.get_text(" ", strip=True)) > WIDGET_MAX_SHARE * page_size:
                break
            block = parent
        block.decompose()
        dropped += 1
    return dropped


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
    """Chờ trang tải xong mạng nền, quá giờ thì bỏ qua."""
    try:
        await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    except Exception:  # noqa: BLE001 — site có kết nối nền không bao giờ "idle"
        pass


def block_heavy_resources(route):
    """Chặn tải ảnh / font / media để mở trang nhanh hơn."""
    if route.request.resource_type in BLOCKED_RESOURCES:
        return route.abort()
    return route.continue_()
