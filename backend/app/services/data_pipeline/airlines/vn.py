"""
Vietnam Airlines — www.vietnamairlines.com (Adobe AEM, HTML tĩnh có đủ nội dung; trang ít chữ → fetcher mở trình duyệt).

Cấu trúc trang: <main> chứa CẢ khung trang (header, footer, popup) lẫn nội dung, mỗi khối là 1 "experience fragment"
(.experiencefragment) — nội dung thật cũng có thể nằm trong fragment (điều kiện giá vé: site/fare-conditions/…).
Phân biệt bằng tên fragment trong đường dẫn /content/experience-fragments/…/site/<tên>/… (khảo sát 629 trang 11/2026):
  khung trang: headerLeft, header, header-lotusmile, NavigationPanelLotusmile_v1, footer (566–594 trang, cùng độ dài)
  widget lặp lại: experience-fragment-more-support ("Liên hệ / chatbot NEO", 81 trang), hotel-redirect-popup
  nội dung: fare-conditions/… (45 trang)
Fragment KHÔNG có đường dẫn (form khảo sát, ô đặt vé, đăng nhập, tra PNR) → bỏ.
(Chỉ lấy .cmp-vna-rte thì thiếu chữ ở 61/300 trang và dính chữ khung trang ở 134/300 — đo 11/2026 → giữ cách này.)

Khuyến mãi (trang danh sách monthly-offers, promotion-calendar) — CHỈ 2 nguồn:
  1. .cmp-promotion-list[data-promotion] → JSON promotionList, mỗi thẻ đúng 1 mục:
       có link (ctaDirect)  → page: tải trang đó
       không link (popup)   → inline: nội dung popup "Xem chi tiết" (shortDescription) thành 1 tài liệu,
                              URL …/monthly-offers#<slug>, HTML dựng sẵn (bỏ bước tải)
  2. thẻ a.promotion-calendar-card__cta trên lịch khuyến mãi → page.
Bỏ trùng duy nhất theo URL đã chuẩn hoá (promo/discover.py).
"""
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from app.services.data_pipeline.airlines.base import AirlineAdapter, PromoItem, load_list_page

HOST = "www.vietnamairlines.com"
MAIN_SELECTORS = ["main", "#main-content", ".root.responsivegrid"]
# Khối dùng chung (header, footer, form đánh giá, popup...) nằm BÊN TRONG vùng chính → bỏ, trừ khối chứa <h1>.
SHARED_BLOCKS = [".experiencefragment", ".cmp-experiencefragment",
                 "[role=dialog]", "[aria-modal=true]", "[class*=modal]", "[class*=popup]"]   # popup "You are about to leave…"
FRAGMENT_SELECTORS = {".experiencefragment", ".cmp-experiencefragment"}
FRAGMENT_PATH = re.compile(r"/content/experience-fragments/[^\"'\s,}]*?/site/([^/\"'\s,}]+)/")
CHROME_FRAGMENT = re.compile(r"header|footer|nav|menu|search|popup|more-support", re.I)

VI_PATH = re.compile(r"^/(vn/vi|vi(?:-[a-z]{2})?)(/|$)", re.I)   # /vn/vi/…; trang đích khuyến mãi /vi-vn/…, /vi-sg/…
NOT_PAGE = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|svg|webp|html?)$|/(login|logout|payment|checkout)(/|$)",
                      re.I)

PROMO_PAGES = ["https://www.vietnamairlines.com/vn/vi/monthly-offers",
               "https://www.vietnamairlines.com/vn/vi/promotion/promotion-calendar"]
# Không phải chương trình giảm giá vé: trang bán vé theo chặng, ưu đãi hội viên / nhóm khách riêng
PROMO_EXCLUDE = [(re.compile(r"v[eé]-m[aá]y-bay-đ[eế]n|v%C3%A9-m%C3%A1y-bay-%C4%91%E1%BA%BFn", re.I), "trang vé theo chặng"),
                 (re.compile(r"from-vietnam-to-anywhere", re.I), "trang vé theo chặng"),
                 (re.compile(r"lotusmiles-offers", re.I), "ưu đãi hội viên Lotusmiles"),
                 (re.compile(r"/LotuSociety/", re.I), "LotuSociety"),
                 (re.compile(r"special-offers-for-senior", re.I), "ưu đãi người cao tuổi"),
                 (re.compile(r"nhom-lon-gia-nho", re.I), "vé đoàn")]
VN_TZ = timezone(timedelta(hours=7))           # ngày áp dụng ghi trong trang popup theo giờ Việt Nam
SLUG_MAX_CHARS = 80


class VietnamAirlines(AirlineAdapter):
    code = "VN"
    host = HOST
    promo_list_pages = PROMO_PAGES
    main_selectors = MAIN_SELECTORS

    def canonical_host(self, host: str) -> str:
        return HOST if host in ("vietnamairlines.com", HOST) else host

    def is_vietnamese_url(self, url: str) -> bool:
        return bool(VI_PATH.match(urlsplit(url).path))

    def drop_shared_blocks(self, main: Tag, apply: bool = True) -> list[tuple[str, int, str]]:
        """Bỏ khối dùng chung trong vùng chính (giữ khối chứa <h1> và fragment nội dung). Trả mô tả để debug."""
        # import trong hàm: steps/extractor import airlines.registry → vn (file này) → import ở đầu file sẽ vòng
        from app.services.data_pipeline.steps.extractor import DEBUG_SNIPPET_CHARS
        dropped = []
        for selector in SHARED_BLOCKS:
            for el in main.select(selector):
                if getattr(el, "decomposed", False) or el.find("h1"):   # đã bỏ theo khối cha / chứa tiêu đề trang
                    continue
                if selector in FRAGMENT_SELECTORS and is_content_fragment(el):
                    continue
                text = el.get_text(" ", strip=True)
                classes = ".".join((el.get("class") or [])[:3])
                dropped.append((f"{el.name}.{classes}", len(text), text[:DEBUG_SNIPPET_CHARS]))
                if apply:
                    el.decompose()
        return dropped

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        html = await load_list_page(page, list_url)
        return self.parse_promo_page(html, page.url, datetime.now(timezone.utc))

    def parse_promo_page(self, html: str, base: str, now: datetime) -> list[PromoItem]:
        """Hàm thuần (test offline bằng HTML đã lưu): JSON promotionList + thẻ lịch khuyến mãi."""
        soup = BeautifulSoup(html, "lxml")
        items: list[PromoItem] = []
        for block in soup.select(".cmp-promotion-list[data-promotion]"):
            try:
                data = json.loads(block["data-promotion"])
            except ValueError:
                continue
            for entry in data.get("promotionList") or []:
                if isinstance(entry, dict) and is_active(entry, now):
                    items += self._from_promotion_entry(entry, base)
        for card in soup.select("a.promotion-calendar-card__cta"):
            url = self._promo_url(card.get("href") or "", base)
            if url:
                items.append(PromoItem(url=url, title=_card_title(card), source="calendar"))
        return items

    def _from_promotion_entry(self, entry: dict, base: str) -> list[PromoItem]:
        title = re.sub(r"\s+", " ", entry.get("title") or "").strip()
        link = self._promo_url(entry.get("ctaDirect") or "", base)
        if link:
            return [PromoItem(url=link, title=title, source="promotionList")]
        inline = _inline_html(entry, title)
        if not inline:
            return []
        list_page = re.sub(r"[?#].*$", "", base).rstrip("/")
        return [PromoItem(url=f"{list_page}#{slugify(title)}", title=title, kind="inline", inline_html=inline,
                          source="promotionList")]

    def _promo_url(self, raw: str, base: str) -> str | None:
        raw = raw.strip()
        if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            return None
        url = self.normalize_url(urljoin(base, raw))
        if urlsplit(url).netloc != HOST or not self.is_vietnamese_url(url) or NOT_PAGE.search(urlsplit(url).path):
            return None
        return url

    def promo_exclude(self, url: str, title: str) -> str | None:
        return next((reason for pattern, reason in PROMO_EXCLUDE if pattern.search(url)), None)


# ── experience fragment ───────────────────────────────────────────────────────────────────────────────────────

def is_content_fragment(el: Tag) -> bool:
    """Fragment chứa nội dung trang (không phải khung trang / widget): có đường dẫn fragment, và không tên fragment nào
    thuộc CHROME_FRAGMENT. Không có đường dẫn → coi là widget (form, ô đặt vé) → False."""
    names = fragment_names(el)
    return bool(names) and not any(CHROME_FRAGMENT.search(name) for name in names)


def fragment_names(el: Tag) -> set[str]:
    """Tên các experience fragment (đoạn sau /site/) trong thuộc tính của phần tử và mọi phần tử con."""
    names: set[str] = set()
    for node in [el, *el.find_all(True)]:
        for value in node.attrs.values():
            text = " ".join(value) if isinstance(value, list) else str(value)
            if "/content/experience-fragments/" in text:
                names.update(FRAGMENT_PATH.findall(text))
    return names


# ── khuyến mãi: JSON promotionList ────────────────────────────────────────────────────────────────────────────

def is_active(entry: dict, now: datetime) -> bool:
    """JSON chứa cả khuyến mãi đã hết hạn / chưa tới ngày hiển thị → bỏ."""
    end, show_from = _iso(entry.get("effectiveEndDate")), _iso(entry.get("displayStartDate"))
    return not (end and end < now) and not (show_from and show_from > now)


def _inline_html(entry: dict, title: str) -> str | None:
    """Nội dung popup "Xem chi tiết" (shortDescription) → 1 trang HTML riêng; popup không có chữ → None."""
    body = entry.get("shortDescription") or entry.get("content") or ""
    if not title or not BeautifulSoup(body, "html.parser").get_text(strip=True):
        return None
    header = _applies_paragraph(entry)
    return (f"<!DOCTYPE html><html lang='vi'><head><meta charset='utf-8'><title>{escape(title)}</title></head>"
            f"<body><main><h1>{escape(title)}</h1>{header}{body}</main></body></html>")


def _applies_paragraph(entry: dict) -> str:
    """'<p>Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy</p>' (giờ VN) — chunker đọc dòng này khi LLM không điền ngày."""
    dates = [value.astimezone(VN_TZ).strftime("%d/%m/%Y")
             for value in (_iso(entry.get("effectiveStartDate")), _iso(entry.get("effectiveEndDate"))) if value]
    return f"<p>Thời gian áp dụng: {' – '.join(dates)}</p>" if dates else ""


def _card_title(card: Tag) -> str:
    box = card.find_parent(class_=re.compile("promotion-calendar-card")) or card
    heading = box.find(re.compile("^h[1-6]$"))
    return re.sub(r"\s+", " ", (heading or box).get_text(" ", strip=True))[:200]


def _iso(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def slugify(text: str) -> str:
    """Tiêu đề → slug không dấu ("Ưu đãi thẻ ABC" → "uu-dai-the-abc") — giữ y như cũ: URL popup đã lưu DB."""
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX_CHARS] or "khuyen-mai"
