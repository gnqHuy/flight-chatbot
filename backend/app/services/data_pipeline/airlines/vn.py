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

from app.services.data_pipeline.airlines.base import AirlineAdapter, PromoItem, drop_widget_blocks, load_list_page

HOST = "www.vietnamairlines.com"
MAIN_SELECTORS = ["main", "#main-content", ".root.responsivegrid"]
# Khối dùng chung (header, footer, form đánh giá, popup...) nằm BÊN TRONG vùng chính → bỏ, trừ khối chứa <h1>.
SHARED_BLOCKS = [".experiencefragment", ".cmp-experiencefragment",
                 "[role=dialog]", "[aria-modal=true]", "[class*=modal]", "[class*=popup]"]   # popup "You are about to leave…"
FRAGMENT_SELECTORS = {".experiencefragment", ".cmp-experiencefragment"}
FRAGMENT_PATH = re.compile(r"/content/experience-fragments/[^\"'\s,}]*?/site/([^/\"'\s,}]+)/")
CHROME_FRAGMENT = re.compile(r"header|footer|nav|menu|search|popup|more-support", re.I)

# ô tìm chuyến bay cuối các bài cẩm nang sân bay (38 trang, 25/11/2026) — chỉ còn dòng tiêu đề sau khi bỏ form
WIDGET_TITLES = ["Tìm chuyến bay"]
# dòng giao diện lặp ≥ 5 trang (link "Tìm hiểu thêm…" mất URL khi trích, nút liên hệ chi nhánh, banner ứng dụng) —
# người dùng duyệt bỏ 26/11/2026 (chạy thử D1). Câu hỏi FAQ / câu hướng dẫn lặp ở help-desk là NỘI DUNG → không ở đây
# (steps/shared_faq cắt theo bài).
BOILERPLATE_LINES = [
    "Liên hệ với các chi nhánh của Vietnam Airlines",
    "- Liên hệ với các chi nhánh của Vietnam Airlines .",
    "Ứng dụng di động Vietnam Airlines_PC",
    "Tìm hiểu thêm Làm thủ tục tại Kiosk",
    "- Tìm hiểu thêm Làm thủ tục tại sân bay .",
    "Tìm hiểu thêm Quy định giấy tờ cho phụ nữ mang thai .",
    "Tìm hiểu thêm về Vận chuyển động vật cảnh .",
    "Tìm hiểu thêm Điều kiện cho người đi cùng trẻ em .",
    "common detail page",              # chữ mẫu AEM đầu 206 trang (D1c 27/11/2026)
    "- 1",                             # nút phân trang / chấm carousel (51 trang; "- 2", "Trang", "/ 1" chưa bỏ)
    "Mục lục",                         # nhãn mục lục đầu bài (25 trang)
]
# Trang khuyến mãi VN (/vi-vn/<slug>, /vi-sg/<slug>…): ô đặt vé "### 1 Hành khách, Phổ thông expand_more" + dòng
# "expand_more" (chữ của icon mũi tên) — người dùng duyệt bỏ 28/11/2026 (run khuyến mãi: 33 dòng ở các trang khuyến
# mãi; số "1" làm máy kiểm số báo thiếu → mua-som-gia-tot NEEDS_REVIEW nhầm). Số khách / hạng thay đổi → so theo mẫu.
PROMO_PAGE = re.compile(r"vietnamairlines\.com/vi-[a-z]{2}/", re.I)
PROMO_BOILERPLATE_LINES = ["expand_more"]
PROMO_BOILERPLATE_PATTERNS = (re.compile(r"(#+ )?\d+ hành khách, .+ expand_more"),)
# Ép IMAGE_ONLY, người dùng duyệt 27/11/2026, sửa lý do 28/11/2026: phần chữ trùng
# buy-tickets-other-products/fare-conditions/taxes-fee-charges-surcharges (đã FORMATTED, chi tiết ở 2 trang con);
# ảnh Thue-Phi-Phuthu.jpg chỉ là banner (bộ lọc ảnh D2 chấm KHÔNG) — không phải bảng thuế / phí
IMAGE_ONLY_REQUIRED = {"travel-information/DOT/taxes-fee-charges-surcharges": "trùng nội dung trang chính; ảnh là banner"}
# Không IMAGE_ONLY dù ít chữ + ≥ 3 ảnh (người dùng duyệt 27/11/2026): trang về HUB như trước khi bỏ phân trang
IMAGE_ONLY_EXCEPTIONS = {"vn/vi/ticket-purchase-contact": "4 ảnh là ảnh đại diện của thẻ link"}
# Trung tâm trợ giúp: mỗi trang = bài của nó + "Câu hỏi thường gặp" gồm bài của các trang cùng chủ đề
FAQ_GROUP = re.compile(r"/help-desk/common-topics/([^/]+)", re.I)
FAQ_INDEX = re.compile(r"/help-desk/common-topics/[^/]+$", re.I)      # trang mục lục của nhóm

# ── tiêu đề (fixed_title) — đường dẫn sau /vn/vi/, chữ thường ──
# người dùng duyệt 27/11/2026 (danh sách "tiêu đề cần xem" của chạy thử D1b)
TITLE_OVERRIDES = {"additional-services/sky-pass": "Sky Pass", "feed-back": "Góp ý",
                   "lotusmiles/redeem-miles/buy-and-transfer": "Mua & chuyển nhượng dặm"}
TITLE_PREFIX_LEAD = {"lotusmiles/co-branded-cards/acb": "ACB"}           # "ACB – " + dòng đầu nội dung
# Thông tin chuyến bay Mỹ (D.O.T): <title> của cả nhóm chép sai ("Tiêu Chuẩn Hành Lý Miễn Cước" ở general-info…) →
# không dùng tiêu đề cũ; H1 khớp nghĩa slug → H1, không thì nghĩa của slug
DOT_PATH = "travel-information/dot/"
DOT_SLUG_TITLES = {"general-info": "Thông tin chung", "special-service-charges": "Phí dịch vụ đặc biệt",
                   "taxes-fee-charges-surcharges": "Thuế, phí, lệ phí và phụ thu",
                   "baggage-allowance": "Hành lý miễn cước", "excess-baggage": "Hành lý tính cước"}
# Điều kiện giá vé: H1 của vài trang chép từ trang khác (fare-Others-pre ghi "Nội địa", fare-VN-Others-pre ghi
# "Châu Âu/Úc") → tiêu đề dựng từ mã trong URL: fare-<khu vực>-<hạng>[-popup]
FARE_TYPE = re.compile(r"/fare-types/fare-(?P<region>[a-z-]+?)-(?P<cabin>buz|eco|pre)(-popup)?$", re.I)
FARE_CABINS = {"buz": "Thương gia", "eco": "Phổ thông", "pre": "Phổ thông đặc biệt"}
FARE_REGIONS = {
    "dom": "nội địa Việt Nam", "au": "từ Úc", "cn": "từ Trung Quốc", "eu": "từ châu Âu", "jp": "từ Nhật Bản",
    "kr": "từ Hàn Quốc", "ru": "từ Nga", "tw": "từ Đài Loan", "us": "từ Mỹ",
    "sea": "từ Đông Nam Á / các quốc gia còn lại (trừ Việt Nam)", "other-nea": "từ Hồng Kông, Macao",
    "others": "từ các điểm khác",
    "vn-eu-au": "từ Việt Nam đi châu Âu / Úc", "vn-hk-tw": "từ Việt Nam đi Hồng Kông, Đài Loan",
    "vn-nea": "từ Việt Nam đi Đông Bắc Á (trừ Hồng Kông, Đài Loan)", "vn-sea": "từ Việt Nam đi Đông Nam Á",
    "vn-us": "từ Việt Nam đi Mỹ", "vn-others": "từ Việt Nam đi các nước khác",
}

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
    """Adapter website Vietnam Airlines (AEM)."""
    code = "VN"
    host = HOST
    promo_list_pages = PROMO_PAGES
    main_selectors = MAIN_SELECTORS
    boilerplate_lines = BOILERPLATE_LINES
    image_only_required = IMAGE_ONLY_REQUIRED
    image_only_exceptions = IMAGE_ONLY_EXCEPTIONS

    def boilerplate_for(self, url: str) -> list[str]:
        """Dòng giao diện cần bỏ, thêm dòng riêng của trang khuyến mãi."""
        if PROMO_PAGE.search(url):
            return self.boilerplate_lines + PROMO_BOILERPLATE_LINES
        return self.boilerplate_lines

    def boilerplate_patterns_for(self, url: str) -> tuple[re.Pattern, ...]:
        """Mẫu regex dòng giao diện riêng của trang khuyến mãi."""
        return PROMO_BOILERPLATE_PATTERNS if PROMO_PAGE.search(url) else ()

    def canonical_host(self, host: str) -> str:
        """Đưa vietnamairlines.com về host chuẩn có www."""
        return HOST if host in ("vietnamairlines.com", HOST) else host

    def is_vietnamese_url(self, url: str) -> bool:
        """Đường dẫn có tiền tố ngôn ngữ tiếng Việt."""
        return bool(VI_PATH.match(urlsplit(url).path))

    def clean(self, soup: BeautifulSoup) -> None:
        """Bỏ các khối widget theo tiêu đề (vd "Tìm chuyến bay")."""
        drop_widget_blocks(soup, WIDGET_TITLES)

    def faq_group(self, url: str) -> str | None:
        """Nhóm câu hỏi thường gặp của trang help-desk."""
        match = FAQ_GROUP.search(urlsplit(url).path)
        return match.group(1).lower() if match else None

    def faq_index(self, url: str) -> bool:
        """Trang có phải trang mục lục của nhóm câu hỏi thường gặp không."""
        return bool(FAQ_INDEX.search(urlsplit(url).path.rstrip("/")))

    def fixed_title(self, url: str, h1: str, lead: str) -> str | None:
        """Tiêu đề ghi tay hoặc dựng từ URL cho các trang có tiêu đề gốc sai."""
        path = VI_PATH.sub("", urlsplit(url).path.rstrip("/")).lower()
        if path in TITLE_OVERRIDES:
            return TITLE_OVERRIDES[path]
        if path in TITLE_PREFIX_LEAD and lead:
            return f"{TITLE_PREFIX_LEAD[path]} – {lead}"
        if path.startswith(DOT_PATH):
            return dot_title(path[len(DOT_PATH):], h1)
        return fare_type_title(url)

    def drop_shared_blocks(self, main: Tag) -> None:
        """Bỏ khối dùng chung trong vùng chính (giữ khối chứa <h1> và fragment nội dung)."""
        for selector in SHARED_BLOCKS:
            for el in main.select(selector):
                if getattr(el, "decomposed", False) or el.find("h1"):   # đã bỏ theo khối cha / chứa tiêu đề trang
                    continue
                if selector in FRAGMENT_SELECTORS and is_content_fragment(el):
                    continue
                el.decompose()

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        """Danh sách khuyến mãi trên trang danh sách VN."""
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
        """Khuyến mãi từ một mục JSON: có link thì là trang, không thì là tài liệu inline từ popup."""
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
        """URL trang khuyến mãi đã chuẩn hoá; link không hợp lệ hoặc ngoài website → None."""
        raw = raw.strip()
        if not raw or raw.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            return None
        url = self.normalize_url(urljoin(base, raw))
        if urlsplit(url).netloc != HOST or not self.is_vietnamese_url(url) or NOT_PAGE.search(urlsplit(url).path):
            return None
        return url

    def promo_exclude(self, url: str, title: str) -> str | None:
        """Lý do loại khuyến mãi theo URL (trang vé theo chặng, hội viên…), không loại thì None."""
        return next((reason for pattern, reason in PROMO_EXCLUDE if pattern.search(url)), None)


# ── experience fragment ───────────────────────────────────────────────────────────────────────────────────────

def dot_title(slug: str, h1: str) -> str | None:
    """Tiêu đề trang DOT: H1 nếu khớp nghĩa slug, không thì nghĩa slug."""
    # import trong hàm: steps/extractor import airlines.registry (→ file này) → import ở đầu file sẽ vòng
    from app.services.data_pipeline.steps.extractor import shares_word
    meaning = DOT_SLUG_TITLES.get(slug)
    if h1 and (meaning is None or shares_word(h1, meaning)):
        return h1
    return meaning


def fare_type_title(url: str) -> str | None:
    """"Điều kiện giá vé – hạng <hạng> – <khu vực>" từ mã URL; mã khu vực lạ → None (luật chung)."""
    match = FARE_TYPE.search(urlsplit(url).path.rstrip("/"))
    if not match or match.group("region").lower() not in FARE_REGIONS:
        return None
    return (f"Điều kiện giá vé – hạng {FARE_CABINS[match.group('cabin').lower()]} – "
            f"{FARE_REGIONS[match.group('region').lower()]}")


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
    """Tiêu đề của thẻ khuyến mãi trên lịch."""
    box = card.find_parent(class_=re.compile("promotion-calendar-card")) or card
    heading = box.find(re.compile("^h[1-6]$"))
    return re.sub(r"\s+", " ", (heading or box).get_text(" ", strip=True))[:200]


def _iso(value) -> datetime | None:
    """Đọc thời điểm ISO 8601, lỗi thì None."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def slugify(text: str) -> str:
    """Tiêu đề → slug không dấu ("Ưu đãi thẻ ABC" → "uu-dai-the-abc") — giữ y như cũ: URL popup đã lưu DB."""
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX_CHARS] or "khuyen-mai"
