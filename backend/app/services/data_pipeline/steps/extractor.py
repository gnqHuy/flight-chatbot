"""
Bước 3 — Trích nội dung sạch từ HTML gốc (HTML → dòng: phần dưới file này + adapter hãng; lọc, chỉ số, ghi DB).

So với content_extractor cũ (get_text cả trang, chỉ xoá <nav>/<header>/<footer>):
  1. Chọn vùng nội dung chính (adapter.main_content: selector theo hãng → <main>/[role=main]/article → body).
  2. HTML → text có cấu trúc: "# tiêu đề", "- mục", bảng giữ NGUYÊN DÒNG "| ô | ô |" (bản cũ tách mỗi ô
     1 dòng → mất liên hệ "7 kg" thuộc hạng vé nào), nút accordion → "### câu hỏi" ngay trên câu trả lời
     (bản cũ xoá phần bị ẩn), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm] (airlines/vj.py).
  3. Bỏ khối toàn link trong vùng chính (menu cạnh bên, "bài liên quan") — xem drop_link_blocks.
  4. Gắn cờ: HUB (toàn link, không có câu hoàn chỉnh), EMPTY, IMAGE_ONLY, DUPLICATE (trùng nội dung).
     IMAGE_ONLY (ít chữ, nhiều ảnh TRONG vùng chính) → chỉ SKIPPED, không đọc ảnh bằng LLM.
  5. Link tới tài liệu (PDF/Word/Excel, /content/dam/ của VN) GIỮ NGUYÊN trong nội dung dạng "tên link (URL)"
     — tài liệu không được tải/trích riêng; chatbot đưa link cho người dùng mở.
Mỗi trang xử lý độc lập (cùng kết quả khi chạy lại 1 URL ở /admin/kb hay cả kho).
Đọc: crawler_staging có html_path + file HTML. Ghi: crawler_staging (EXTRACTED / SKIPPED / ERROR, văn bản, chỉ số),
crawler_urls.title (nếu chưa có).

Phần 2 — HTML → dòng chữ có cấu trúc (DÙNG CHUNG mọi hãng). Phần riêng từng website (chọn vùng nội dung, bỏ khối
dùng chung, icon) nằm ở adapter (airlines/vn.py, vj.py) — hàm ở đây gọi qua adapter.

  1. adapter.clean(soup) — dọn riêng website (vd icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm]).
  2. Dọn DOM chung (script, header/nav/footer, cookie…), ảnh có alt ý nghĩa → chữ, link tài liệu → "tên (URL)".
  3. adapter.main_content(soup) — vùng nội dung chính (đã bỏ khối dùng chung của website).
  4. Bỏ khối toàn link trong vùng chính (menu cạnh bên, "bài liên quan").
  5. Duyệt cây → Line: "# tiêu đề", "- mục", bảng "| ô | ô |" (ô ghép tiêu đề cột: "| Hạng vé: Eco | Xách tay: 7 kg |";
     bảng dàn trang — 1 cột hoặc chứa bảng con — đọc như khối chữ, không in chữ bảng con 2 lần),
     nút accordion → "### câu hỏi"; FAQ VJ "## 1" + câu hỏi dòng dưới → "### câu hỏi".
  Tiêu đề trang (page_title): H1 → breadcrumb → tiêu đề đã có (final_urls) → <title>, bỏ câu chung của website.
Ảnh nội dung chỉ đếm TRONG vùng chính (ảnh banner / quảng cáo ngoài nội dung không làm trang thành IMAGE_ONLY).
Hàm thuần (không DB, không mạng); dùng ở fetch (đo độ dài nội dung), extract.
"""
from __future__ import annotations   # dataclass phía trên dùng kiểu khai báo phía dưới file

import hashlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    HUB_LINK_DENSITY, HUB_MAX_SENTENCES,
    IMAGE_ONLY_MAX_CHARS, MIN_TEXT_CHARS, CATEGORY_PRIORITY,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import runs
# import kiểu module (gọi registry.get_adapter lúc chạy): airlines/vn.py import ngược file này → tránh vòng
from app.services.data_pipeline.airlines import registry
from app.services.data_pipeline.storage import read_raw

if TYPE_CHECKING:                                   # chỉ để gợi ý kiểu — airlines.base import file này
    from app.services.data_pipeline.airlines.base import AirlineAdapter

logger = logging.getLogger(__name__)

SENT_SPLIT = re.compile(r"(?<=[.!?;:])\s+")
SENTENCE_MIN_WORDS = 8               # câu hoàn chỉnh (để phân biệt trang nội dung với trang mục lục / HUB)
LINK_LINE_RATIO = 0.8                # dòng có ≥ 80% chữ là link (mục menu) → không đếm câu
IMAGE_ONLY_MIN_IMAGES = 3            # ít chữ + ≥ 3 ảnh nội dung → IMAGE_ONLY (nội dung nằm trong ảnh)
VI_CHARS = re.compile(r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]", re.I)
NOT_VI_MIN_CHARS = 800               # chỉ xét "không phải tiếng Việt" khi trang đủ dài
VI_CHAR_MIN_RATIO = 0.005            # ký tự có dấu tiếng Việt < 0,5% → trang tiếng Anh lọt vào
LOWEST_PRIORITY = 9                  # category không có trong CATEGORY_PRIORITY
ERROR_MESSAGE_MAX_CHARS = 2000
# "Hành lý xách tay | Vietnam Airlines" → "Hành lý xách tay"
TITLE_SUFFIX = re.compile(r"\s*[|–-]\s*(Bamboo Airways|Vietjet Air|Vietnam Airlines).*$")
# câu chung của website trong <title> / H1 (không phải tên trang): "Vietjet Air | Bay là thích ngay! | Website chính thức",
# "Vietnam Airlines | <tên>", "<tên> | Bông Sen Vàng | Vietnam Airlines", "<tên> - SkyJoy"
SITE_TITLE_NOISE = [re.compile(pattern, re.I) for pattern in (
    r"^\s*Vietnam Airlines\s*\|\s*", r"\s*\|\s*Bông Sen Vàng\b.*$", r"\s*[|–-]\s*(Bamboo Airways|Vietjet Air|Vietnam Airlines|SkyJoy)\s*$",
    r"^\s*Vietjet Air\s*\|\s*Bay là thích ngay!.*$", r"^\s*Bay là thích ngay!.*$")]
# H1 / breadcrumb dùng chung cho cả một mục, không phải tên trang (VJ: mọi trang FAQ có H1 này)
GENERIC_TITLES = {"trung tâm phục vụ khách hàng", "trung tâm trợ giúp", "trang chủ"}
BREADCRUMB = "nav[aria-label*=readcrumb] li, ol.MuiBreadcrumbs-ol li, ol.breadcrumb li"
# tiêu đề mục chỉ là slug của URL ("### eligible-flight-and-miles-scheme") → không phải nội dung
SLUG_HEADING = re.compile(r"^#+ [a-z0-9]+(-[a-z0-9]+){2,}$")
WEAK_TITLE_MAX_CHARS = 2            # 3 → 2 (D1b): "ACB", "VIB" là tên ngân hàng thật
# câu thân bài đặt trong H1 (VN incorrect-personal-information: "Thông tin cá nhân bao gồm: tên, ngày sinh, email…"):
# sau ":" là danh sách viết thường (≥ 2 dấu phẩy). "Sân bay Chu Lai: Vị trí, cơ sở hạ tầng…" (viết hoa) là tiêu đề thật.
BODY_SENTENCE_MIN_COMMAS = 2
CAMEL_CASE = re.compile(r"[a-z][A-Z]")                   # "OMCTnC", "SeABank" — tên mã khi đứng 1 mình
CMS_PLACEHOLDER = re.compile(r"home ?page|detail page", re.I)   # "eNews HomePage", "common detail page" (mẫu AEM)
# từ không mang nghĩa riêng của trang khi so tiêu đề mới / cũ / slug (bỏ dấu)
TITLE_STOPWORDS = {"vietnam", "airlines", "vietjet", "air", "vna", "va", "cua", "cho", "tren", "voi", "the", "and", "of",
                   "vi", "vn", "page"}
# nút phân trang / chấm carousel: "- <", "- …", "- 2", "- >", "Trang", "/ 2" — chỉ bỏ DÃY ≥ 2 dòng liền nhau
# ("- …" đứng riêng là dấu … cuối danh sách nội dung, vd bài đồ cấm mang lên máy bay của VJ)
PAGER_LINE = re.compile(r"^(- (\d{1,3}|\.\.\.|…|<|>)|Trang|/ \d{1,4})$")
PAGER_MIN_RUN = 2
TOC_LABEL = "mục lục"               # VN: "Mục lục" + danh sách link tới các mục của chính bài
LEAD_MIN_WORDS = 3                   # dòng đầu làm tiêu đề dự phòng: ít nhất 3 từ
LEAD_MAX_CHARS = 80
NUMBER_HEADING = re.compile(r"^#+ \d{1,3}$")             # FAQ VJ: "## 1", câu hỏi nằm ở dòng dưới
LAYOUT_COLUMNS = 1                                        # bảng ≤ 1 cột = khung dàn trang, không phải bảng dữ liệu
HEADER_MAX_CHARS = 60                                     # ô tiêu đề cột không in đậm: ngắn, không có số
HEADER_MIN_COLUMNS = 3                                    # 2 cột không in đậm thường là bảng "nhãn | giá trị"
REPROCESSED_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")   # đã qua extract (dùng khi force)


@dataclass
class Page:
    """Một trang đang extract: dòng chữ, số ảnh, tiêu đề, lỗi."""
    staging: CrawlerStaging
    url_row: CrawlerUrl
    lines: list[Line] = field(default_factory=list)
    n_images: int = 0
    image_only_exempt: bool = False
    image_only_forced: bool = False
    title: str = ""                  # tiêu đề chọn được (choose_title) — tên nhóm FAQ khi là trang mục lục
    error: str | None = None


@dataclass
class Extraction:
    """Kết quả extract một trang: văn bản và chỉ số."""
    page: Page
    text: str | None                 # None khi đọc / tách HTML lỗi
    info: dict                       # text_len, link_density, n_sentences, n_images, reason (+ hash)


@dataclass
class PageExtraction:
    """Kết quả trích 1 trang (hàm thuần extract_page — bước extract và chạy thử scripts/knowledge_base/05_dry_run_extract dùng chung)."""
    title: str
    text: str
    info: dict                       # như clean_and_measure


def extract_page(html: str, adapter: "AirlineAdapter", base_url: str = "", known_title: str = "") -> PageExtraction:
    """HTML 1 trang → tiêu đề + văn bản sạch + chỉ số. known_title: tiêu đề đã có (crawler_urls.title).
    (Không gồm bước cắt FAQ dùng chung — bước đó cần cả nhóm trang, xem steps/shared_faq.)"""
    lines, n_images, _ = html_to_lines(html, adapter, base_url)
    text, info = clean_and_measure(lines, n_images, adapter.image_only_exempt(base_url),
                                   adapter.image_only_forced(base_url))
    return PageExtraction(choose_title(html, known_title, lines, base_url, adapter).title, text, info)


@dataclass
class TitleChoice:
    """Tiêu đề chọn được, nguồn của nó và lý do cần xem lại."""
    title: str
    source: str              # adapter | h1 | breadcrumb | known | title_tag | heading | first_line | faq_index
    review: str = ""         # lý do người cần xem lại ("" = ổn)


def page_title(html: str, known_title: str = "", lines: list[Line] | None = None, url: str = "") -> str:
    """Tiêu đề kho của trang."""
    return choose_title(html, known_title, lines, url).title


def choose_title(html: str, known_title: str = "", lines: list[Line] | None = None, url: str = "",
                 adapter: "AirlineAdapter | None" = None) -> TitleChoice:
    """H1 → breadcrumb (mục cuối) → tiêu đề đã có → <title> → tiêu đề mục / dòng đầu tiên của nội dung; bỏ câu chung
    của website, tiêu đề dùng chung cả mục, slug, tiêu đề vô nghĩa ("15", "children", "TBCS" = tên trang trong URL), câu
    thân bài đặt trong H1. Không có gì tốt → lấy cái đầu tiên không rỗng (vd trang mục lục FAQ chỉ có tên chung).
    Rồi kiểm với tiêu đề cũ (_keep_old_title). adapter.fixed_title (tiêu đề ghi tay / dựng từ URL) đứng trước tất cả."""
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.find("h1")
    lead_source, lead_text = first_lead(lines or [])
    fixed = adapter.fixed_title(url, clean_title(h1.get_text(" ", strip=True)) if h1 else "", lead_text) if adapter else None
    if fixed:
        return TitleChoice(fixed, "adapter")
    raw = [("h1", h1.get_text(" ", strip=True) if h1 else ""), ("breadcrumb", breadcrumb_title(soup)),
           ("known", known_title), ("title_tag", soup.title.get_text(" ", strip=True) if soup.title else ""),
           (lead_source, lead_text)]
    candidates = [(source, clean_title(text)) for source, text in raw]
    choice = _first_good_title(candidates, url)
    old = clean_title(known_title)
    return _keep_old_title(choice, old, url) or _keep_more_specific_old(choice, old) or choice


def _first_good_title(candidates: list[tuple[str, str]], url: str) -> TitleChoice:
    """Ứng viên tiêu đề tốt đầu tiên; không có thì ứng viên đầu tiên có chữ."""
    for source, title in candidates:
        if title and title.lower() not in GENERIC_TITLES and not _weak_title(title, url):
            return TitleChoice(title, source, _title_note(source, title, dict(candidates)))
    for source, title in candidates:
        if title:
            return TitleChoice(title, source, "không có tiêu đề tốt (slug / số / tên chung)")
    return TitleChoice("", "", "không có tiêu đề")


def _title_note(source: str, title: str, candidates: dict[str, str]) -> str:
    """Tiêu đề chọn được nhưng nên xem: lấy từ dòng nội dung, hoặc H1 không chung từ nào với breadcrumb (H1 có thể
    là câu banner / chép nhầm của website, vd fare-Others-pre; breadcrumb có thể là mục cha — không tự chọn)."""
    if source == "first_line":
        return "lấy từ dòng đầu nội dung"
    breadcrumb = candidates.get("breadcrumb", "")
    if source == "h1" and breadcrumb and breadcrumb.lower() not in GENERIC_TITLES and not shares_word(title, breadcrumb):
        return f"H1 không chung từ với breadcrumb «{breadcrumb}»"
    return ""


def _keep_old_title(choice: TitleChoice, old: str, url: str) -> TitleChoice | None:
    """Tiêu đề mới không chung từ nội dung nào với tiêu đề cũ và slug, mà tiêu đề cũ là tên thật (không phải slug / số /
    tên chung) → nhiều khả năng lấy nhầm khối khác (banner, "Thông tin liên quan"…) → giữ tiêu đề cũ, ghi lý do."""
    if not old or old == choice.title or old.lower() in GENERIC_TITLES or _weak_title(old, url):
        return None
    if shares_word(choice.title, old + " " + _url_slug(url)):
        return None
    return TitleChoice(old, "known", f"giữ tiêu đề cũ — tiêu đề mới «{choice.title}» ({choice.source}) "
                                     "không chung từ với tiêu đề cũ / slug")


def _keep_more_specific_old(choice: TitleChoice, old: str) -> TitleChoice | None:
    """Breadcrumb VN của trang không nằm trong menu là mục CHA ("Chi phí nâng hạng" → "Nâng hạng"): tiêu đề mới từ
    breadcrumb có từ nội dung là tập con thật sự của tiêu đề cũ → tiêu đề cũ cụ thể hơn, giữ."""
    if choice.source != "breadcrumb" or not old:
        return None
    new_words, old_words = _content_words(choice.title), _content_words(old)
    return TitleChoice(old, "known") if new_words and new_words < old_words else None


def _weak_title(title: str, url: str = "") -> bool:
    """Tiêu đề do CMS sinh, không phải tên trang: slug, chỉ có số, quá ngắn, 1 từ ASCII viết thường ("children"),
    tên trang trong URL ("Sacombank_cobrand", "TBCS", "eNews HomePage"), câu thân bài ("… bao gồm: tên, ngày sinh…")."""
    return bool(SLUG_HEADING.match(f"# {title}") or title.isdigit() or len(title) <= WEAK_TITLE_MAX_CHARS
                or re.fullmatch(r"[a-z]+", title) or _is_body_sentence(title) or _is_page_name(title, url)
                or _is_cms_placeholder(title))


def _is_body_sentence(title: str) -> bool:
    """Tiêu đề có thực ra là câu thân bài kiểu "…: a, b, c" không."""
    rest = title.split(":", 1)[1].strip() if ":" in title else ""
    return bool(rest) and rest[0].islower() and rest.count(",") >= BODY_SENTENCE_MIN_COMMAS


def _is_cms_placeholder(text: str) -> bool:
    """Chữ có phải chữ mẫu của CMS (không có chữ Việt) không."""
    return not VI_CHARS.search(text) and bool(CMS_PLACEHOLDER.search(text))


def _is_page_name(title: str, url: str) -> bool:
    """Tiêu đề = tên trang AEM trong URL, viết kiểu mã: có - / _ ("Sacombank_cobrand", "1-aeroflot"), hoặc 1 từ toàn
    hoa / toàn thường / hoa giữa từ ("TBCS", "children", "OMCTnC"). Tên có khoảng trắng ("Sky Sofa", "GOLD PLUS",
    "eSIM Kolet", "Mua SkyPoint") và "Lotustar" không tính."""
    if not url or VI_CHARS.search(title):
        return False
    if _compact(title) != _compact(_url_slug(url)):
        return False
    if re.search(r"[-_]", title):
        return True
    return " " not in title and (title.isupper() or title.islower() or bool(CAMEL_CASE.search(title)))


def _url_slug(url: str) -> str:
    """Đoạn cuối đường dẫn URL đã giải mã."""
    return unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])


def _compact(text: str) -> str:
    """Chỉ giữ chữ thường và số."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def shares_word(title: str, other: str) -> bool:
    """Hai chuỗi có chung từ nội dung nào không."""
    return bool(_content_words(title) & _content_words(other))


def _content_words(text: str) -> set[str]:
    """Từ nội dung (bỏ dấu, chữ thường; tách cả "SeABank-corporate", "eNewsHomePage"); bỏ từ chung (tên hãng, hư từ)."""
    text = CAMEL_CASE.sub(lambda match: match.group(0)[0] + " " + match.group(0)[1], text)
    words = re.findall(r"[a-z0-9]+", strip_accents(text.lower()))
    return {word for word in words if len(word) > 1 and word not in TITLE_STOPWORDS}


def strip_accents(text: str) -> str:
    """Bỏ dấu tiếng Việt (kể cả đ → d)."""
    text = unicodedata.normalize("NFD", text)
    return "".join(char for char in text if unicodedata.category(char) != "Mn").replace("đ", "d").replace("Đ", "D")


def first_heading(lines: list[Line]) -> str:
    """Chữ của tiêu đề đầu tiên trong các dòng."""
    return next((line.text.lstrip("# ") for line in lines if line.kind == "h"), "")


def first_lead(lines: list[Line]) -> tuple[str, str]:
    """Tiêu đề dự phòng = phần tử ĐẦU TIÊN có nghĩa của nội dung: tiêu đề mục ("### Aeroflot - SU" ở trang 1-aeroflot)
    hoặc dòng chữ đầu (trang không có tiêu đề mục, vd book-menu/children) → ("heading" | "first_line", chữ)."""
    for index, line in enumerate(lines):
        if line.kind == "h":
            return "heading", line.text.lstrip("# ")
        if _meaningful(line):
            return "first_line", _lead_text(line.text, lines[index + 1:])
    return "heading", ""


def _meaningful(line: Line) -> bool:
    """Dòng chữ tiếng Việt thật: bỏ dòng mẫu AEM ("common detail page"), dấu [Bao gồm] / [Không bao gồm], link."""
    text = line.text.lstrip("- ")
    return (line.kind in ("p", "li") and len(text.split()) >= LEAD_MIN_WORDS and line.link_chars < len(text) / 2
            and bool(VI_CHARS.search(text)) and not text.startswith(("http", "[")))


def _lead_text(text: str, following: list[Line]) -> str:
    """Dòng đầu làm tiêu đề: cắt ở "(" / hết câu / LEAD_MAX_CHARS. Dòng IN HOA tiếp nối dòng IN HOA (tiêu đề văn bản
    xuống dòng: "ĐIỀU KHOẢN VÀ ĐIỀU KIỆN" / "CHƯƠNG TRÌNH ĐỔI ĐIỂM …") → ghép lại."""
    text = text.lstrip("- ")
    if text.isupper() and following and following[0].text.isupper():
        text = f"{text} {following[0].text}"
    text = re.split(r"\s*\(|(?<=[.:;!?])\s", text, maxsplit=1)[0].rstrip(".:;")
    if len(text) <= LEAD_MAX_CHARS:
        return text
    return text[:LEAD_MAX_CHARS].rsplit(" ", 1)[0] + "…"


def breadcrumb_title(soup: BeautifulSoup) -> str:
    """Mục cuối của breadcrumb. VN: mục hiện tại là nút mở danh sách anh em — tên ở aria-label của nút; trong danh
    sách thả xuống cũng có [itemprop=name] nhưng là tên trang ANH EM (lỗi D1: "Châu Úc" → "Xuất hóa đơn VAT điện tử" =
    mục đầu danh sách) → aria-label trước. VJ: MUI Breadcrumbs."""
    # bỏ dấu phân cách (aria-hidden) và mục của danh sách thả xuống lồng trong mục hiện tại (VN)
    items = [item for item in soup.select(BREADCRUMB)
             if item.get("aria-hidden") != "true" and item.find_parent("li") is None]
    if not items:
        return ""
    last = items[-1]
    labelled = last.select_one("[aria-label]")
    if labelled is not None and labelled.get("aria-label", "").strip():
        return labelled["aria-label"]
    named = last.select_one("[itemprop=name]")
    return (named or last).get_text(" ", strip=True)


def clean_title(title: str) -> str:
    """Bỏ phần tên website / ký tự thừa trong tiêu đề."""
    title = norm_ws(title or "")
    for pattern in SITE_TITLE_NOISE:
        title = pattern.sub("", title)
    return title.strip(" |–-")


def content_hash(text: str) -> str:
    """Hash nội dung để phát hiện trang trùng / không đổi."""
    return _content_hash(text)


def clean_and_measure(lines: list[Line], n_images: int, image_only_exempt: bool = False,
                      image_only_forced: bool = False) -> tuple[str, dict]:
    """Dòng đã tách của 1 trang → (văn bản sạch, chỉ số + lý do bỏ nếu có). Hàm thuần, không đụng DB.
    image_only_exempt / image_only_forced: trang trong danh sách ngoại lệ / ép IMAGE_ONLY của adapter."""
    lines = _drop_repeated_lines(lines)
    total, density, sentences = _metrics(lines)
    text = _render(lines)
    # tỉ lệ chữ có dấu chỉ xét phần NGOÀI bảng: bảng tên thành phố / mã / số (bảng cộng dặm VN) không phải tiếng Anh
    prose = "\n".join(line.text for line in lines if line.kind != "tr")
    return text, {"text_len": total, "link_density": round(density, 3), "n_sentences": sentences,
                  "n_images": n_images,
                  "reason": "IMAGE_ONLY" if image_only_forced
                  else _skip_reason(prose, total, density, sentences, 0 if image_only_exempt else n_images)}


class Extractor:
    """Bước extract: HTML gốc → văn bản sạch, chọn tiêu đề, đánh dấu trang bị bỏ."""
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        """Nhận tham số lần chạy."""
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories     # None = mọi category (cả promotion)
        self.url_ids = opts.url_ids                                   # None = mọi URL
        self.stats: Counter = Counter()

    def run(self) -> dict:
        """Extract lần lượt từng hãng, báo tiến độ và kiểm tra huỷ giữa các hãng."""
        # huỷ / tiến độ theo HÃNG: mỗi hãng commit 1 lần ở cuối
        for number, code in enumerate(self.codes):
            runs.raise_if_cancelled(self.run_id)
            self._extract_airline(code)
            runs.report_progress(self.run_id, "extract", number + 1, len(self.codes))
        logger.info("[extract] %s", dict(self.stats))
        return dict(self.stats)

    def _extract_airline(self, code: str) -> None:
        """Extract mọi trang của một hãng: tách FAQ dùng chung, đo, chọn bản chính khi trùng, ghi DB."""
        pages = self._load(code)
        logger.info("[extract] %s: %d trang", code, len(pages))
        self._cut_shared_faq(code, pages)
        results = [self._measure(page) for page in pages]
        canonical = _canonical_by_hash(results)
        now = datetime.now(timezone.utc)
        for result in results:
            if self._should_write(result.page.staging):
                self._write(result, canonical, now)
        self.session.commit()

    # ── đọc + đo ──────────────────────────────────────────────────────────────────────────────────────────────

    def _load(self, code: str) -> list[Page]:
        """Đọc và tách dòng các trang của hãng thuộc phạm vi lần chạy."""
        pages = []
        for staging, url_row in self._html_rows(code):
            if self.categories and url_row.category not in self.categories:
                continue
            if self.url_ids is not None and url_row.id not in self.url_ids:
                continue
            pages.append(self._parse(Page(staging, url_row), code))
        return pages

    def _html_rows(self, code: str) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        """Trang đang dùng của hãng có HTML gốc, chưa khoá (chưa lọc theo category / url_ids của lượt chạy)."""
        query = (select(CrawlerStaging, CrawlerUrl)
                 .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                 .where(CrawlerStaging.html_path.is_not(None))
                 .where(CrawlerUrl.is_active == True))  # noqa: E712
        rows = []
        for staging, url_row in self.session.exec(query).all():
            if url_row.airline.code != code:
                continue
            if staging.fetch_method == "pdf" or url_row.kind == "document":   # tài liệu tải từ bản cũ → bỏ qua
                continue
            if staging.locked:                  # admin đã sửa text tay → không extract đè (kể cả force)
                continue
            rows.append((staging, url_row))
        return rows

    # ── FAQ dùng chung (steps/shared_faq) ─────────────────────────────────────────────────────────────────────

    def _cut_shared_faq(self, code: str, pages: list[Page]) -> None:
        """Cắt FAQ dùng chung theo nhóm trang. Trang cùng nhóm không có trong lượt chạy (lọc url_ids / category) vẫn
        được đọc để so (KHÔNG ghi) — chạy lại 1 URL ra cùng kết quả như chạy cả kho."""
        # import trong hàm: shared_faq import Line / strip_accents từ file này → import ở đầu file sẽ vòng
        from app.services.data_pipeline.steps import shared_faq
        adapter = registry.get_adapter(code)
        groups = self._faq_groups(adapter, pages)
        if not groups:
            return
        context = self._faq_context(code, adapter, groups, {page.url_row.id for page in pages})
        for key, members in groups.items():
            group = members + context.get(key, [])
            before = {page.url_row.url: page.lines for page in group}
            index = next((page for page in group if adapter.faq_index(page.url_row.url)), None)
            index_url = index.url_row.url if index else None
            result = shared_faq.cut_shared_faq(before, adapter.faq_heading, index_url, index.title if index else "")
            dropped_index = index_url if index_url in result.titles else None
            lost = shared_faq.lost_segments(before, result.lines, adapter.faq_heading, dropped_index)
            if lost:                           # không được xảy ra — giữ nguyên nhóm, báo lỗi
                logger.warning("[extract] FAQ %s: cắt làm mất %d đoạn — giữ nguyên nhóm", key, len(lost))
                continue
            for page in members:
                page.lines = result.lines[page.url_row.url]
                if page.url_row.url in result.titles:
                    page.title = result.titles[page.url_row.url]
            self.stats["faq_shared_questions"] += len(result.placements)

    @staticmethod
    def _faq_groups(adapter: "AirlineAdapter", pages: list[Page]) -> dict[str, list[Page]]:
        """Gom các trang theo nhóm câu hỏi thường gặp."""
        groups: dict[str, list[Page]] = {}
        for page in pages:
            key = None if page.error else adapter.faq_group(page.url_row.url)
            if key:
                groups.setdefault(key, []).append(page)
        return groups

    def _faq_context(self, code: str, adapter: "AirlineAdapter", groups: dict[str, list[Page]],
                     loaded_ids: set[int]) -> dict[str, list[Page]]:
        """Trang cùng nhóm chưa nạp → Page chỉ có dòng (không cập nhật tiêu đề, không ghi)."""
        context: dict[str, list[Page]] = {}
        for staging, url_row in self._html_rows(code):
            key = adapter.faq_group(url_row.url)
            if key not in groups or url_row.id in loaded_ids:
                continue
            page = Page(staging, url_row)
            try:
                html = read_raw(staging.html_path).decode("utf-8", "ignore")
                base_url = staging.final_url or url_row.url
                page.lines = html_to_lines(html, adapter, base_url)[0]
                page.title = choose_title(html, url_row.title or "", page.lines, base_url, adapter).title
            except Exception as e:  # noqa: BLE001 — trang so sánh lỗi: bỏ qua, không làm hỏng lượt chạy
                logger.warning("[extract] FAQ: không đọc được %s: %s", url_row.url, e)
                continue
            context.setdefault(key, []).append(page)
        return context

    def _parse(self, page: Page, code: str) -> Page:
        """Đọc file HTML → dòng + tiêu đề (choose_title); lỗi ghi vào page.error."""
        try:
            adapter = registry.get_adapter(code)
            html = read_raw(page.staging.html_path).decode("utf-8", "ignore")
            base_url = page.staging.final_url or page.url_row.url
            page.lines, page.n_images, _ = html_to_lines(html, adapter, base_url)
            page.image_only_exempt = adapter.image_only_exempt(base_url)
            page.image_only_forced = adapter.image_only_forced(base_url)
            # tiêu đề cũ = crawler_urls.title (lúc discover, import ghi đè) — chỉ để so; tiêu đề kho ghi ở staging.title
            choice = choose_title(html, page.url_row.title or "", page.lines, base_url, adapter)
            page.title = choice.title
            if choice.review:
                logger.info("[extract] tiêu đề cần xem: %s — %s", page.url_row.url, choice.review)
        except Exception as e:  # noqa: BLE001
            page.error = f"{e.__class__.__name__}: {e}"
        return page

    @staticmethod
    def _measure(page: Page) -> Extraction:
        """Làm sạch và đo chỉ số của trang."""
        if page.error:
            return Extraction(page, None, {})
        text, info = clean_and_measure(page.lines, page.n_images, page.image_only_exempt, page.image_only_forced)
        return Extraction(page, text, info)

    # ── ghi ───────────────────────────────────────────────────────────────────────────────────────────────────

    def _should_write(self, staging: CrawlerStaging) -> bool:
        """Có ghi kết quả extract cho trang này không."""
        if self.force:
            return True
        return staging.status == "FETCHED" or (staging.status == "ERROR" and staging.error_stage == "extract")

    def _write(self, result: Extraction, canonical: dict[str, Page], now: datetime) -> None:
        """Ghi kết quả extract hoặc lỗi vào staging."""
        page, staging = result.page, result.page.staging
        if page.error:
            staging.status, staging.error_stage = "ERROR", "extract"
            staging.error_message = page.error[:ERROR_MESSAGE_MAX_CHARS]
            self.stats["error"] += 1
        else:
            self._write_extraction(result, canonical, now)
        staging.pipeline_run_id = self.run_id or staging.pipeline_run_id
        staging.updated_at = now
        self.session.add(staging)

    def _write_extraction(self, result: Extraction, canonical: dict[str, Page], now: datetime) -> None:
        """Ghi văn bản, chỉ số và trạng thái (EXTRACTED / SKIPPED) vào staging."""
        page, staging, info = result.page, result.page.staging, result.info
        content_hash = info.get("hash") or _content_hash(result.text or "")
        # force mà nội dung không đổi và trang đã đi tiếp → giữ trạng thái (không format lại tốn LLM)
        unchanged = self.force and staging.content_hash == content_hash and staging.status in REPROCESSED_STATES
        staging.extracted_text, staging.content_hash = result.text, content_hash
        staging.title = page.title or None
        staging.text_len, staging.link_density = info["text_len"], info["link_density"]
        staging.n_sentences, staging.n_images = info["n_sentences"], info["n_images"]
        staging.extracted_at, staging.error_stage, staging.error_message = now, None, None
        staging.duplicate_of_url_id = None
        reason = info.get("reason")
        original = canonical.get(content_hash)
        if not reason and original is not None and original.url_row.id != page.url_row.id:
            reason = "DUPLICATE"
            staging.duplicate_of_url_id = original.url_row.id
        if reason:
            staging.status, staging.skip_reason = "SKIPPED", reason
            self.stats[f"skip_{reason}"] += 1
        elif not unchanged:
            staging.status, staging.skip_reason = "EXTRACTED", None
            self.stats["extracted"] += 1
        else:
            self.stats["unchanged"] += 1


# ── hàm thuần ─────────────────────────────────────────────────────────────────────────────────────────────────

def _drop_repeated_lines(lines: list[Line]) -> list[Line]:
    """Bỏ dòng trùng liền nhau (menu render 2 lần, tab lặp tiêu đề)."""
    kept = []
    for i, line in enumerate(lines):
        if i == 0 or line_key(line.text) != line_key(lines[i - 1].text):
            kept.append(line)
    return kept


def _metrics(lines: list[Line]) -> tuple[int, float, int]:
    """(tổng ký tự, tỉ lệ ký tự nằm trong link, số câu hoàn chỉnh — bỏ tiêu đề, hàng bảng, dòng toàn link)."""
    total = sum(len(line.text) for line in lines)
    link_chars = sum(line.link_chars for line in lines)
    sentences = 0
    for line in lines:
        if line.kind in ("h", "tr") or line.link_chars >= len(line.text) * LINK_LINE_RATIO:
            continue
        parts = SENT_SPLIT.split(line.text.lstrip("- "))
        sentences += sum(1 for part in parts if len(part.split()) >= SENTENCE_MIN_WORDS)
    return total, (link_chars / total if total else 0.0), sentences


def _render(lines: list[Line]) -> str:
    """Nối dòng thành văn bản; thêm 1 dòng trống trước mỗi tiêu đề."""
    out = []
    for line in lines:
        if line.kind == "h" and out and out[-1] != "":
            out.append("")
        out.append(line.text)
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _skip_reason(prose: str, total: int, density: float, sentences: int, n_images: int) -> str | None:
    """prose: chữ ngoài bảng (xét tiếng Việt)."""
    if total < IMAGE_ONLY_MAX_CHARS and n_images >= IMAGE_ONLY_MIN_IMAGES:
        return "IMAGE_ONLY"
    if total < MIN_TEXT_CHARS:
        return "EMPTY"
    if density > HUB_LINK_DENSITY and sentences < HUB_MAX_SENTENCES:
        return "HUB"
    if len(prose) > NOT_VI_MIN_CHARS and len(VI_CHARS.findall(prose)) < len(prose) * VI_CHAR_MIN_RATIO:
        return "NOT_VIETNAMESE"
    return None


def _content_hash(text: str) -> str:
    """SHA-256 của nội dung đã chuẩn hoá từng dòng."""
    return hashlib.sha256(line_key(text).encode()).hexdigest()


def _canonical_by_hash(results: list[Extraction]) -> dict[str, Page]:
    """Trùng nội dung: mỗi hash giữ 1 trang theo canonical_rank. Ghi info["hash"] cho trang hợp lệ (dùng lại khi ghi DB)."""
    groups: dict[str, list[Page]] = {}
    for result in results:
        if result.text and not result.info.get("reason"):
            content_hash = _content_hash(result.text)
            result.info["hash"] = content_hash
            groups.setdefault(content_hash, []).append(result.page)
    return {content_hash: min(pages, key=_canonical_order) for content_hash, pages in groups.items()}


def _canonical_order(page: Page) -> tuple:
    """Thứ hạng chọn bản giữ lại khi nhiều trang trùng nội dung."""
    url_row = page.url_row
    preferred = registry.get_adapter(url_row.airline.code).prefers_in_duplicates(url_row.url)
    return canonical_rank(url_row.url, page.staging.final_url, url_row.tier, url_row.orphan, url_row.category, url_row.id,
                          preferred)


def canonical_rank(url: str, final_url: str | None, tier: int | None, orphan: bool, category: str = "",
                   row_id: int = 0, preferred: bool = False) -> tuple:
    """Khoá chọn bản GIỮ trong nhóm trùng nội dung (nhỏ hơn = giữ), người dùng duyệt 27/11/2026 (D1d):
    0. adapter.duplicate_preferred (ghi tay, vd VJ faqs-travel-care thay trang faq gốc);
    1. không chuyển hướng (final_url == url) — trước đó DOT/baggage-allowance (chuyển hướng về
       travel-information/baggage/…) thắng trang chính vì URL ngắn hơn;
    2. tầng nhỏ hơn (tier; chưa có → theo category); 3. có trang khác dẫn link tới (orphan = False);
    4. URL ngắn hơn; 5. id nhỏ hơn (cố định kết quả)."""
    if tier is None:
        tier = CATEGORY_PRIORITY.get(category, LOWEST_PRIORITY)
    return (not preferred, is_redirected(url, final_url), tier, bool(orphan), len(url), row_id)


def is_redirected(url: str, final_url: str | None) -> bool:
    """final_url khác url (bỏ giao thức, "/" cuối, hoa thường — AEM của VN không phân biệt hoa thường)."""
    if not final_url:
        return False
    def key(address: str) -> str:
        """URL đã bỏ giao thức, "/" cuối, viết thường."""
        return address.split("://", 1)[-1].rstrip("/").lower()
    return key(url) != key(final_url)

# ════ HTML → dòng (dùng chung mọi hãng) ═══════════════════════════════════════════════════════════════════════════════

# ── chọn vùng nội dung (dùng chung cho selector của adapter) ──────────────────────────────────────────────────
GENERIC_MAIN = ["main", "[role=main]", "article", "#main-content", "#content", ".main-content"]
GENERIC_MAIN_MIN_CHARS = 100        # vùng chung (main/article…) ít chữ hơn → coi như không có
# Selector của hãng gần rỗng (< MIN_TEXT_CHARS) trong khi body nhiều chữ hơn hẳn (> 4 lần và > 600 ký tự)
# → selector không còn đúng với giao diện hiện tại → bỏ qua selector hãng.
BODY_MUCH_LARGER_FACTOR = 4
BODY_MUCH_LARGER_MIN_CHARS = 600

# ── dọn DOM ───────────────────────────────────────────────────────────────────────────────────────────────────
DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "canvas", "template", "select", "input", "textarea",
             "header", "nav", "footer"]
DROP_ROLES = re.compile(r"^(navigation|banner|contentinfo|search)$")
DROP_ATTR_RE = re.compile(r"(cookie|breadcrumb|social|share-|sharing|skip-link|back-to-top)", re.I)
DECORATIVE_IMG = re.compile(r"(logo|icon|avatar|sprite|arrow)", re.I)        # không tính là ảnh nội dung
# icon chia sẻ / mạng xã hội (VJ: social-facebook.svg, social-twitter.svg cạnh mọi bài tin) — theo tên ảnh hoặc link bao
# ngoài. Trước D1c bị đếm là ảnh nội dung → bài khuyến cáo Cambodia / Kazakhstan (1 mã QR + 2 icon) thành IMAGE_ONLY.
SOCIAL_IMG = re.compile(r"facebook|twitter|zalo|instagram|youtube|tiktok|linkedin|messenger|pinterest|weixin|wechat|"
                        r"social|share", re.I)
GENERIC_ALT = re.compile(r"(logo|icon|banner|image|ảnh|hình)", re.I)         # alt vô nghĩa → không giữ chữ
ALT_MIN_CHARS = 4                                                            # alt ngắn hơn → bỏ
IMAGE_MARK = "kb-img"               # thẻ rỗng đánh dấu chỗ ảnh nội dung → đếm ảnh sau khi đã chọn vùng chính
IMAGE_KIND = "img"                  # dòng chữ đọc từ ảnh (D2a): luật phân trang / dòng giao diện không đụng tới

DOC_LINK = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)(?=$|[?#])|/content/dam/(?!.*\.(jpe?g|png|gif|svg|webp|mp4)(?=$|[?#]))",
                      re.I)

# ── khối toàn link ────────────────────────────────────────────────────────────────────────────────────────────
LINK_BLOCK_TAGS = ["nav", "aside", "ul", "ol", "div", "section"]
LINK_BLOCK_MIN_LINKS = 5           # khối có ≥ N link …
LINK_BLOCK_RATIO = 0.7             # … và chữ của link chiếm ≥ 70% chữ của khối → menu / "bài liên quan" / "xem thêm"
LINK_BLOCK_MAX_SHARE = 0.8         # khối bao > 80% chữ của vùng chính = chính nội dung → không bỏ

# ── duyệt cây ─────────────────────────────────────────────────────────────────────────────────────────────────
HEADINGS = {f"h{i}": i for i in range(1, 7)}
BLOCKS = {"p", "div", "section", "article", "main", "aside", "ul", "ol", "dl", "dt", "dd", "blockquote", "figure",
          "figcaption", "form", "details", "table", "tbody", "thead", "tfoot", "tr", "center", "address", "pre"}
SKIPPED_STRINGS = ("Comment", "Doctype", "CData", "ProcessingInstruction")
ACCORDION_MIN_CHARS = 15           # nút accordion = câu hỏi; nút ngắn ("Xem thêm") bỏ


@dataclass
class Line:
    """Một dòng chữ tách từ HTML kèm loại và số ký tự nằm trong link."""
    text: str
    link_chars: int = 0
    kind: str = "p"          # p | h | li | tr | img (chữ đọc từ ảnh)


@dataclass
class ContentImage:
    """1 ảnh nội dung trong vùng chính (chưa tải)."""
    src: str                 # địa chỉ tuyệt đối
    alt: str = ""
    css_class: str = ""


def html_to_lines(html: str, adapter: "AirlineAdapter", base_url: str = "",
                  image_blocks: dict[str, tuple[str, str]] | None = None) -> tuple[list[Line], int, str]:
    """HTML 1 trang → (các dòng của vùng nội dung, số ảnh nội dung trong vùng chính CHƯA có chữ, <title>).
    image_blocks (D2a): địa chỉ ảnh → (tên file, chữ đọc từ ảnh) → chèn ĐÚNG chỗ ảnh "[ẢNH: <file>] … [/ẢNH]"."""
    soup = BeautifulSoup(html, "lxml")
    title = norm_ws(soup.title.get_text()) if soup.title else ""
    main, images = _prepare(soup, adapter, base_url)
    marks = main.find_all(IMAGE_MARK)
    image_lines = _image_lines(marks, images, image_blocks or {})
    n_images = len(marks) - len(image_lines)
    walker = _LineWalker(image_lines)
    walker.walk(main)
    walker.flush()
    # nội dung tab do fetcher gom vào [data-kb-tabs] có thể nằm ngoài vùng main đã chọn
    if not main.select_one("[data-kb-tabs]"):
        tab_box = soup.select_one("[data-kb-tabs]")
        if tab_box:
            walker.walk(tab_box)
            walker.flush()
    lines = merge_numbered_questions(drop_slug_headings(walker.lines))
    lines = drop_redundant_toc(drop_pagination(lines))      # trước drop_boilerplate: cần dòng "Mục lục", dãy đủ dài
    lines = drop_boilerplate(lines, adapter.boilerplate_for(base_url), adapter.boilerplate_patterns_for(base_url))
    lines = add_page_notes(lines, adapter.page_notes(base_url))
    return lines, n_images, title


def _image_lines(marks: list[Tag], images: list[ContentImage],
                 blocks: dict[str, tuple[str, str]]) -> dict[str, list[Line]]:
    """data-i của thẻ ảnh → dòng chèn vào (chỉ ảnh có chữ)."""
    out: dict[str, list[Line]] = {}
    for mark in marks:
        block = blocks.get(images[int(mark["data-i"])].src)
        if block is None:
            continue
        name, text = block
        body = [Line(line.rstrip(), 0, IMAGE_KIND) for line in text.strip().splitlines() if line.strip()]
        out[mark["data-i"]] = [Line(f"[ẢNH: {name}]", 0, IMAGE_KIND), *body, Line("[/ẢNH]", 0, IMAGE_KIND)]
    return out


def drop_pagination(lines: list[Line]) -> list[Line]:
    """Bỏ dãy ≥ PAGER_MIN_RUN dòng nút phân trang liền nhau (người dùng duyệt 27/11/2026)."""
    kept: list[Line] = []
    run: list[Line] = []
    for line in lines + [Line("")]:                     # dòng rỗng cuối: xả dãy đang gom
        if line.kind != IMAGE_KIND and PAGER_LINE.match(line.text.strip()):
            run.append(line)
            continue
        if len(run) < PAGER_MIN_RUN:
            kept.extend(run)
        run = []
        if line.text:
            kept.append(line)
    return kept


def drop_redundant_toc(lines: list[Line]) -> list[Line]:
    """Danh sách ngay dưới "Mục lục": bỏ khi MỌI mục trùng 1 tiêu đề có thật phía sau trong trang (lặp lại tiêu đề);
    còn 1 mục không có tiêu đề tương ứng (vd "Thông tin liên quan" — khối link đã bỏ) → giữ cả danh sách."""
    out = list(lines)
    for index in range(len(out) - 1, -1, -1):
        if out[index].text.strip().lower() != TOC_LABEL:
            continue
        end = index + 1
        while end < len(out) and out[end].kind == "li":
            end += 1
        items = [line_key(line.text.lstrip("- ")) for line in out[index + 1:end]]
        headings = {line_key(line.text.lstrip("# ")) for line in out[end:] if line.kind == "h"}
        if items and all(item in headings for item in items):
            del out[index + 1:end]
    return out


def drop_boilerplate(lines: list[Line], boilerplate: list[str], patterns: tuple = ()) -> list[Line]:
    """Bỏ dòng giao diện lặp nhiều trang do người dùng duyệt (adapter.boilerplate_lines, so line_key; mẫu có phần
    thay đổi — adapter.boilerplate_patterns_for — so re.fullmatch trên line_key)."""
    keys = {line_key(text) for text in boilerplate}
    return [line for line in lines if line.kind == IMAGE_KIND or not _is_boilerplate(line_key(line.text), keys,
                                                                                     patterns)]


def _is_boilerplate(key: str, keys: set[str], patterns: tuple) -> bool:
    """Dòng có phải dòng giao diện cần bỏ không."""
    return key in keys or any(pattern.fullmatch(key) for pattern in patterns)


def add_page_notes(lines: list[Line], notes: list[str]) -> list[Line]:
    """Dòng ghi chú của adapter (vd "Ngày đăng: …" của khuyến cáo VJ) đặt ngay sau tiêu đề H1 đầu trang (không có
    H1 → đầu trang)."""
    if not notes:
        return lines
    note_lines = [Line(note) for note in notes]
    position = 1 if lines and lines[0].kind == "h" and lines[0].text.startswith("# ") else 0
    return lines[:position] + note_lines + lines[position:]


def merge_numbered_questions(lines: list[Line]) -> list[Line]:
    """FAQ VJ: "## 1" rồi câu hỏi ở dòng dưới → "### <câu hỏi>" (đúng dạng luật 8 của prompt format)."""
    merged: list[Line] = []
    skip_next = False
    for index, line in enumerate(lines):
        if skip_next:
            skip_next = False
            continue
        following = lines[index + 1] if index + 1 < len(lines) else None
        if line.kind == "h" and NUMBER_HEADING.match(line.text) and following is not None and following.kind == "p":
            merged.append(Line("### " + following.text, following.link_chars, "h"))
            skip_next = True
        else:
            merged.append(line)
    return merged


def drop_slug_headings(lines: list[Line]) -> list[Line]:
    """Bỏ các tiêu đề mục chỉ là slug."""
    return [line for line in lines if not (line.kind == "h" and SLUG_HEADING.match(line.text))]


def prepare_main(soup: BeautifulSoup, adapter: "AirlineAdapter", base_url: str = "") -> Tag:
    """Bước 1–4 (dọn DOM → chọn vùng chính → bỏ khối toàn link)."""
    return _prepare(soup, adapter, base_url)[0]


def content_images(html: str, adapter: "AirlineAdapter", base_url: str) -> list[ContentImage]:
    """Ảnh nội dung nằm trong vùng chính (ảnh banner / quảng cáo ngoài nội dung, logo, icon không tính)."""
    main, images = _prepare(BeautifulSoup(html, "lxml"), adapter, base_url)
    return [images[int(mark["data-i"])] for mark in main.find_all(IMAGE_MARK)]


def _prepare(soup: BeautifulSoup, adapter: "AirlineAdapter", base_url: str) -> tuple[Tag, list[ContentImage]]:
    """Dọn DOM, thay ảnh, giữ link tài liệu, lấy vùng nội dung chính."""
    adapter.clean(soup)
    drop_page_chrome(soup)
    images = replace_images(soup, base_url)
    keep_doc_links(soup, base_url)
    main = adapter.main_content(soup)
    drop_link_blocks(main)
    return main, images


def main_text_len(html: str, adapter: "AirlineAdapter") -> int:
    """Số ký tự vùng nội dung (fetch: HTML tĩnh quá ít chữ → mở bằng trình duyệt)."""
    lines, _, _ = html_to_lines(html, adapter)
    return sum(len(line.text) for line in lines)


def line_key(text: str) -> str:
    """Khoá so trùng dòng / nội dung: chữ thường, gộp khoảng trắng."""
    return re.sub(r"\s+", " ", text.lower()).strip()


# ── dọn DOM ───────────────────────────────────────────────────────────────────────────────────────────────────

def drop_page_chrome(soup: BeautifulSoup) -> None:
    """Bỏ script/style/header/nav/footer, phần tử role điều hướng, và phần tử có id/class kiểu cookie, breadcrumb…"""
    for tag in soup(DROP_TAGS):
        tag.decompose()
    for tag in soup.find_all(attrs={"role": DROP_ROLES}):
        tag.decompose()
    for tag in soup.find_all(True):
        if tag.attrs is None:                          # đã bị bỏ cùng khối cha ở vòng trước
            continue
        ident = " ".join([tag.get("id") or "", " ".join(tag.get("class") or [])])
        if ident.strip() and DROP_ATTR_RE.search(ident):
            tag.decompose()


def replace_images(soup: BeautifulSoup, base_url: str = "") -> list[ContentImage]:
    """Ảnh có alt ý nghĩa → chữ alt; còn lại bỏ. Ảnh nội dung (không phải logo / icon) để lại thẻ đánh dấu
    IMAGE_MARK (không có chữ) → html_to_lines đếm ảnh trong vùng chính. Trả danh sách ảnh; thẻ chỉ giữ số thứ tự
    (data-i), KHÔNG giữ địa chỉ: adapter VN đọc mọi thuộc tính để nhận khung trang, địa chỉ ảnh sẽ làm nó nhầm."""
    images: list[ContentImage] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or "") + " " + " ".join(img.get("class") or [])
        alt = norm_ws(img.get("alt") or "")
        is_content = not (DECORATIVE_IMG.search(src) or _is_social_image(img, src))
        replacement = []
        if is_content:
            replacement.append(soup.new_tag(IMAGE_MARK, attrs={"data-i": str(len(images))}))
            images.append(ContentImage(_image_src(img, base_url), alt, " ".join(img.get("class") or [])))
        if len(alt) >= ALT_MIN_CHARS and not GENERIC_ALT.search(alt):
            replacement.append(NavigableString(f" {alt} "))
        if replacement:
            img.replace_with(*replacement)
        else:
            img.decompose()
    return images


def _is_social_image(img: Tag, src: str) -> bool:
    """Ảnh có phải icon mạng xã hội (theo tên ảnh hoặc link bao ngoài) không."""
    link = img.find_parent("a")
    return bool(SOCIAL_IMG.search(src) or (link is not None and SOCIAL_IMG.search(link.get("href") or "")))


def _image_src(img: Tag, base_url: str) -> str:
    """Địa chỉ ảnh thật: ảnh tải chậm để địa chỉ ở data-src / srcset, src chỉ là ảnh giữ chỗ (data:…)."""
    src = img.get("src") or ""
    if not src or src.startswith("data:"):
        src = img.get("data-src") or img.get("data-lazy-src") or ""
    if not src and img.get("srcset"):
        src = img["srcset"].split(",")[-1].split()[0]      # srcset xếp nhỏ → lớn
    return urljoin(base_url, src.strip()) if src else ""


def keep_doc_links(soup: BeautifulSoup, base_url: str) -> int:
    """<a href="…pdf">Điều lệ vận chuyển</a> → chữ thường "Điều lệ vận chuyển (https://…pdf)".
    Thay thẻ <a> bằng chữ thường → không bị tính là link khi đo mật độ link (trang liệt kê biểu mẫu/tài liệu
    không bị coi là HUB)."""
    n_replaced = 0
    for link in soup.find_all("a", href=True):
        href = link["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")) or not DOC_LINK.search(href):
            continue
        url = urljoin(base_url, href) if base_url else href
        file_name = unquote(url.rstrip("/").rsplit("/", 1)[-1])
        text = norm_ws(link.get_text(" ", strip=True)) or file_name
        link.replace_with(NavigableString(text if url in text else f"{text} ({url})"))
        n_replaced += 1
    return n_replaced


# ── chọn vùng nội dung (adapter gọi) ──────────────────────────────────────────────────────────────────────────

def pick_main(soup: BeautifulSoup, selectors: list[str]) -> Tag:
    """Vùng nội dung chính theo selector của website.

    - Lấy phần tử NHIỀU CHỮ NHẤT trong các phần tử khớp (trang SPA có thể có nhiều <main>, cái đầu tiên có khi
      chỉ là thanh tiêu đề), và vẫn tin dùng khi ít chữ — để trang chỉ có ảnh bị đánh IMAGE_ONLY đúng.
    - Ngoại lệ: vùng đó gần như rỗng trong khi phần còn lại của trang có nhiều chữ hơn hẳn → selector không
      còn đúng với giao diện hiện tại → thử vùng chung (main/article…) rồi body.
    """
    body = soup.body or soup
    for selector in selectors:
        candidates = [el for el in soup.select(selector) if text_size(el)]
        if not candidates:
            continue
        largest = max(candidates, key=text_size)
        if _selector_looks_outdated(largest, body):
            break
        return largest
    for selector in GENERIC_MAIN:
        el = soup.select_one(selector)
        if el and text_size(el) > GENERIC_MAIN_MIN_CHARS:
            return el
    return body


def _selector_looks_outdated(main: Tag, body: Tag) -> bool:
    """Vùng chính quá ít chữ so với cả trang — selector có thể đã lỗi thời."""
    main_size = text_size(main)
    body_size = text_size(body)
    return main_size < MIN_TEXT_CHARS and body_size > max(BODY_MUCH_LARGER_FACTOR * main_size,
                                                          BODY_MUCH_LARGER_MIN_CHARS)


def text_size(el) -> int:
    """Số ký tự chữ của phần tử."""
    return len(el.get_text(" ", strip=True))


# ── bỏ khối toàn link trong vùng chính ────────────────────────────────────────────────────────────────────────

def drop_link_blocks(main: Tag) -> None:
    """Bỏ các khối toàn link nằm TRONG vùng nội dung chính (menu cạnh bên, "thông tin hữu ích", "bài liên quan").
    Chỉ bỏ khi phần còn lại vẫn đủ nội dung (≥ 2 × MIN_TEXT_CHARS) — trang mục lục giữ nguyên để bị đánh HUB."""
    total = text_size(main)
    blocks = _link_heavy_blocks(main, total)
    removed = sum(text_size(el) for el in blocks)
    if not blocks or total - removed < 2 * MIN_TEXT_CHARS:
        return
    for el in blocks:
        el.decompose()


def _link_heavy_blocks(main: Tag, total: int) -> list[Tag]:
    """Khối ngoài cùng có ≥ LINK_BLOCK_MIN_LINKS link và chữ link ≥ LINK_BLOCK_RATIO chữ của khối."""
    picked: list[Tag] = []
    for el in main.find_all(LINK_BLOCK_TAGS):
        if any(parent in picked for parent in el.parents):
            continue                                   # đã nằm trong một khối bị bỏ
        links = el.find_all("a", href=True)
        if len(links) < LINK_BLOCK_MIN_LINKS:
            continue
        size = text_size(el)
        if not size or size > LINK_BLOCK_MAX_SHARE * total:
            continue                                   # khối bao gần hết trang = chính nội dung
        link_chars = sum(len(link.get_text(" ", strip=True)) for link in links)
        if link_chars >= LINK_BLOCK_RATIO * size:
            picked.append(el)
    return picked


# ── duyệt cây → dòng ──────────────────────────────────────────────────────────────────────────────────────────

class _LineWalker:
    """Duyệt cây DOM → danh sách Line. Chữ rời (text, <a>, thẻ inline) gom vào bộ đệm, gặp khối / tiêu đề / bảng /
    danh sách thì xả bộ đệm thành 1 dòng."""

    def __init__(self, image_lines: dict[str, list[Line]] | None = None):
        """Khởi tạo bộ duyệt với chữ ảnh đã đọc (nếu có)."""
        self.image_lines = image_lines or {}          # data-i của thẻ ảnh → dòng chữ ảnh (D2a)
        self.lines: list[Line] = []
        self._buffer: list[str] = []
        self._buffer_link_chars = 0

    def flush(self) -> None:
        """Đưa phần chữ đang gom thành một dòng."""
        text = norm_ws(" ".join(self._buffer))
        if text:
            self.lines.append(Line(text, min(self._buffer_link_chars, len(text))))
        self._buffer, self._buffer_link_chars = [], 0

    def walk(self, node) -> None:
        """Duyệt các con của node, gom chữ thành dòng."""
        for child in list(node.children):
            if isinstance(child, NavigableString):
                self._add_string(child)
            elif isinstance(child, Tag):
                self._add_tag(child)

    def _add_string(self, string: NavigableString) -> None:
        """Gom chữ thường (bỏ comment, script…)."""
        if string.__class__.__name__ in SKIPPED_STRINGS:
            return
        text = str(string)
        if text.strip():
            self._buffer.append(text)

    def _add_tag(self, tag: Tag) -> None:
        """Xử lý thẻ theo loại: tiêu đề, accordion, bảng, danh sách, ảnh, khối."""
        name = tag.name
        if name in HEADINGS:
            self._add_heading(tag)
        elif _is_toggle(tag):
            self._add_toggle(tag)
        elif name == "table":
            self._add_table(tag)
        elif name in ("ul", "ol"):
            self._add_list(tag)
        elif name == "li":
            self.flush()
            self._add_list_item(tag, "- ")
        elif name == "br":
            self.flush()
        elif name == IMAGE_MARK:
            lines = self.image_lines.get(tag.get("data-i", ""))
            if lines:
                self.flush()
                self.lines.extend(lines)
        elif name == "a":
            text, link_chars = _inline(tag)
            if text:
                self._buffer.append(text)
                self._buffer_link_chars += link_chars
            self._add_nested_images(tag)
        elif name in BLOCKS:
            self.flush()
            self.walk(tag)
            self.flush()
        else:
            self.walk(tag)

    def _add_heading(self, tag: Tag) -> None:
        """Thêm dòng tiêu đề Markdown."""
        self.flush()
        text, _ = _inline(tag)
        if text:
            self.lines.append(Line("#" * HEADINGS[tag.name] + " " + text, 0, "h"))
        self._add_nested_images(tag)

    def _add_nested_images(self, tag: Tag) -> None:
        """Ảnh có chữ (D2a) nằm trong thẻ chỉ lấy chữ gộp (<a>, mục danh sách, tiêu đề, nút accordion) → chèn chữ ảnh
        ngay sau thẻ. Chạy thử D2e: 18 ảnh thực đơn vikkafe nằm trong <a> → chữ ảnh bị bỏ, trang vẫn IMAGE_ONLY."""
        if not self.image_lines:
            return
        for mark in tag.find_all(IMAGE_MARK):
            lines = self.image_lines.get(mark.get("data-i", ""))
            if lines:
                self.flush()
                self.lines.extend(lines)

    def _add_toggle(self, tag: Tag) -> None:
        """Thêm tiêu đề của accordion / nút mở rộng."""
        text, _ = _inline(tag)
        self.flush()
        if len(text) >= ACCORDION_MIN_CHARS:
            self.lines.append(Line("### " + text, 0, "h"))
        self._add_nested_images(tag)

    def _add_table(self, table: Tag) -> None:
        """Bảng dữ liệu: mỗi hàng 1 dòng "| ô | ô |", ô ghép tiêu đề cột ("Hạng vé: Eco") — giữ liên hệ giữa các ô
        (vd "7 kg" thuộc hạng vé nào) ngay cả khi chunk cắt rời hàng khỏi dòng tiêu đề.
        Bảng dàn trang (1 cột, hoặc chứa bảng con — email template của VN lồng tới 8 tầng) → đọc từng ô như khối chữ.
        Bản cũ duyệt find_all("tr") cả bảng con và lấy get_text cả ô → chữ bảng con in lại ở mỗi tầng."""
        self.flush()
        rows = own_rows(table)
        cells = [row.find_all(["td", "th"], recursive=False) for row in rows]
        if table.find("table") is not None or max((len(row) for row in cells), default=0) <= LAYOUT_COLUMNS:
            for row in cells:
                for cell in row:
                    self.flush()
                    self.walk(cell)
                    self.flush()
            return
        header = table_header(table, rows, cells)
        if header is not None and any(len(row) != len(header.labels) for row in cells):
            header = None   # ô gộp (colspan): nhãn không khớp cột → giữ bảng như cũ, không mất chữ của hàng tiêu đề
        for row, row_cells in zip(rows, cells):
            if header is not None and row is header.row:
                continue
            texts = [_inline(cell) for cell in row_cells]
            labels = header.labels if header is not None else [""] * len(texts)
            parts = [(f"{label}: {text}" if label and text != label else text, link_chars)
                     for label, (text, link_chars) in zip(labels, texts) if text]
            if parts:
                self.lines.append(Line("| " + " | ".join(text for text, _ in parts) + " |",
                                       sum(link_chars for _, link_chars in parts), "tr"))
        if header is not None and len(rows) == 1:
            self.lines.append(Line("| " + " | ".join(label for label in header.labels if label) + " |", 0, "tr"))

    def _add_list(self, list_tag: Tag) -> None:
        """Thêm các mục danh sách, danh sách con thụt lề một mức."""
        self.flush()
        for item in list_tag.find_all("li", recursive=False):
            nested_lists = [sub.extract() for sub in item.find_all(["ul", "ol"], recursive=False)]
            self._add_list_item(item, "- ")
            for nested in nested_lists:               # danh sách con: thụt lề 1 mức
                for sub_item in nested.find_all("li", recursive=False):
                    self._add_list_item(sub_item, "  - ")

    def _add_list_item(self, item: Tag, prefix: str) -> None:
        """Thêm một mục danh sách."""
        text, link_chars = _inline(item)
        if text:
            self.lines.append(Line(prefix + text, link_chars, "li"))
        self._add_nested_images(item)


@dataclass
class TableHeader:
    """Hàng tiêu đề của bảng và nhãn từng cột."""
    row: Tag
    labels: list[str]                # theo cột; ô góc trống → ""


def own_rows(table: Tag) -> list[Tag]:
    """Hàng của CHÍNH bảng này (không gồm hàng của bảng con)."""
    return [row for row in table.find_all("tr") if row.find_parent("table") is table]


def table_header(table: Tag, rows: list[Tag], cells: list[list[Tag]]) -> TableHeader | None:
    """Hàng tiêu đề cột: hàng cuối của <thead>, hàng đầu toàn <th>, hàng đầu in đậm, hoặc hàng đầu ≥ 3 ô ngắn không có
    số (bảng 2 cột không in đậm thường là "nhãn | giá trị" → không coi là tiêu đề)."""
    if len(rows) < 2:
        return None
    head_rows = [row for row in rows if row.find_parent("thead") is not None]
    row = head_rows[-1] if head_rows else rows[0]
    row_cells = row.find_all(["td", "th"], recursive=False)
    labels = [_inline(cell)[0] for cell in row_cells]
    if not any(labels):
        return None
    if head_rows or all(cell.name == "th" for cell in row_cells) or all(_is_bold(cell) for cell in row_cells if _inline(cell)[0]):
        return TableHeader(row, labels)
    looks_like_labels = all(len(label) <= HEADER_MAX_CHARS and not re.search(r"\d", label) for label in labels)
    if len(labels) >= HEADER_MIN_COLUMNS and looks_like_labels and all(labels[1:]):
        return TableHeader(row, labels)
    return None


def _is_bold(cell: Tag) -> bool:
    """Chữ của ô gần như toàn bộ nằm trong <strong> / <b>."""
    total = len(cell.get_text(strip=True))
    bold = sum(len(tag.get_text(strip=True)) for tag in cell.find_all(["strong", "b"]) if not tag.find_parent(["strong", "b"]))
    return total > 0 and bold >= 0.8 * total


def _is_toggle(tag: Tag) -> bool:
    """Nút / tiêu đề accordion: <button>, <summary>, hoặc phần tử có aria-controls + aria-expanded."""
    return tag.name in ("button", "summary") or bool(tag.get("aria-controls") and tag.get("aria-expanded") is not None)


def _inline(el: Tag) -> tuple[str, int]:
    """Text 1 phần tử (gộp 1 dòng) + số ký tự nằm trong link."""
    text = norm_ws(el.get_text(" ", strip=True))
    if el.name == "a":
        link_chars = len(text)
    else:
        link_chars = sum(len(norm_ws(link.get_text(" ", strip=True))) for link in el.find_all("a"))
    return text, min(link_chars, len(text))


def norm_ws(text: str) -> str:
    """Chuẩn hoá Unicode NFC (dấu tiếng Việt dựng sẵn) + gộp khoảng trắng."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()
