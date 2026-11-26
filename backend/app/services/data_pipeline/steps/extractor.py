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
  5. Duyệt cây → Line: "# tiêu đề", "- mục", bảng "| ô | ô |", nút accordion → "### câu hỏi".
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
from urllib.parse import unquote, urljoin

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
REPROCESSED_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")   # đã qua extract (dùng khi force)


@dataclass
class Page:
    staging: CrawlerStaging
    url_row: CrawlerUrl
    lines: list[Line] = field(default_factory=list)
    n_images: int = 0
    error: str | None = None


@dataclass
class Extraction:
    page: Page
    text: str | None                 # None khi đọc / tách HTML lỗi
    info: dict                       # text_len, link_density, n_sentences, n_images, reason (+ hash)


def clean_and_measure(lines: list[Line], n_images: int) -> tuple[str, dict]:
    """Dòng đã tách của 1 trang → (văn bản sạch, chỉ số + lý do bỏ nếu có). Hàm thuần, không đụng DB."""
    lines = _drop_repeated_lines(lines)
    total, density, sentences = _metrics(lines)
    text = _render(lines)
    return text, {"text_len": total, "link_density": round(density, 3), "n_sentences": sentences,
                  "n_images": n_images, "reason": _skip_reason(text, total, density, sentences, n_images)}


class Extractor:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories     # None = mọi category (cả promotion)
        self.url_ids = opts.url_ids                                   # None = mọi URL
        self.stats: Counter = Counter()

    def run(self) -> dict:
        # huỷ / tiến độ theo HÃNG: mỗi hãng commit 1 lần ở cuối
        for number, code in enumerate(self.codes):
            runs.raise_if_cancelled(self.run_id)
            self._extract_airline(code)
            runs.report_progress(self.run_id, "extract", number + 1, len(self.codes))
        logger.info("[extract] %s", dict(self.stats))
        return dict(self.stats)

    def _extract_airline(self, code: str) -> None:
        pages = self._load(code)
        logger.info("[extract] %s: %d trang", code, len(pages))
        results = [self._measure(page) for page in pages]
        canonical = _canonical_by_hash(results)
        now = datetime.now(timezone.utc)
        for result in results:
            if self._should_write(result.page.staging):
                self._write(result, canonical, now)
        self.session.commit()

    # ── đọc + đo ──────────────────────────────────────────────────────────────────────────────────────────────

    def _load(self, code: str) -> list[Page]:
        query = (select(CrawlerStaging, CrawlerUrl)
                 .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                 .where(CrawlerStaging.html_path.is_not(None))
                 .where(CrawlerUrl.is_active == True))  # noqa: E712
        pages = []
        for staging, url_row in self.session.exec(query).all():
            if url_row.airline.code != code:
                continue
            if self.categories and url_row.category not in self.categories:
                continue
            if self.url_ids is not None and url_row.id not in self.url_ids:
                continue
            if staging.fetch_method == "pdf" or url_row.kind == "document":   # tài liệu tải từ bản cũ → bỏ qua
                continue
            if staging.locked:                  # admin đã sửa text tay → không extract đè (kể cả force)
                continue
            pages.append(self._parse(Page(staging, url_row), code))
        return pages

    def _parse(self, page: Page, code: str) -> Page:
        """Đọc file HTML → dòng; lỗi ghi vào page.error. Lấy <title> làm tiêu đề URL nếu chưa có."""
        try:
            html = read_raw(page.staging.html_path).decode("utf-8", "ignore")
            base_url = page.staging.final_url or page.url_row.url
            page.lines, page.n_images, title = html_to_lines(html, registry.get_adapter(code), base_url)
            if title and not page.url_row.title:
                page.url_row.title = TITLE_SUFFIX.sub("", title)
                self.session.add(page.url_row)
        except Exception as e:  # noqa: BLE001
            page.error = f"{e.__class__.__name__}: {e}"
        return page

    @staticmethod
    def _measure(page: Page) -> Extraction:
        if page.error:
            return Extraction(page, None, {})
        text, info = clean_and_measure(page.lines, page.n_images)
        return Extraction(page, text, info)

    # ── ghi ───────────────────────────────────────────────────────────────────────────────────────────────────

    def _should_write(self, staging: CrawlerStaging) -> bool:
        if self.force:
            return True
        return staging.status == "FETCHED" or (staging.status == "ERROR" and staging.error_stage == "extract")

    def _write(self, result: Extraction, canonical: dict[str, Page], now: datetime) -> None:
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
        page, staging, info = result.page, result.page.staging, result.info
        content_hash = info.get("hash") or _content_hash(result.text or "")
        # force mà nội dung không đổi và trang đã đi tiếp → giữ trạng thái (không format lại tốn LLM)
        unchanged = self.force and staging.content_hash == content_hash and staging.status in REPROCESSED_STATES
        staging.extracted_text, staging.content_hash = result.text, content_hash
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


def _skip_reason(text: str, total: int, density: float, sentences: int, n_images: int) -> str | None:
    if total < IMAGE_ONLY_MAX_CHARS and n_images >= IMAGE_ONLY_MIN_IMAGES:
        return "IMAGE_ONLY"
    if total < MIN_TEXT_CHARS:
        return "EMPTY"
    if density > HUB_LINK_DENSITY and sentences < HUB_MAX_SENTENCES:
        return "HUB"
    if total > NOT_VI_MIN_CHARS and len(VI_CHARS.findall(text)) < total * VI_CHAR_MIN_RATIO:
        return "NOT_VIETNAMESE"
    return None


def _content_hash(text: str) -> str:
    return hashlib.sha256(line_key(text).encode()).hexdigest()


def _canonical_by_hash(results: list[Extraction]) -> dict[str, Page]:
    """Trùng nội dung: mỗi hash giữ 1 trang — loại ưu tiên cao nhất, rồi URL ngắn nhất, rồi id nhỏ nhất.
    Ghi info["hash"] cho trang hợp lệ (dùng lại khi ghi DB)."""
    groups: dict[str, list[Page]] = {}
    for result in results:
        if result.text and not result.info.get("reason"):
            content_hash = _content_hash(result.text)
            result.info["hash"] = content_hash
            groups.setdefault(content_hash, []).append(result.page)
    return {content_hash: min(pages, key=_canonical_order) for content_hash, pages in groups.items()}


def _canonical_order(page: Page) -> tuple[int, int, int]:
    return CATEGORY_PRIORITY.get(page.url_row.category, LOWEST_PRIORITY), len(page.url_row.url), page.url_row.id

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
GENERIC_ALT = re.compile(r"(logo|icon|banner|image|ảnh|hình)", re.I)         # alt vô nghĩa → không giữ chữ
ALT_MIN_CHARS = 4                                                            # alt ngắn hơn → bỏ
IMAGE_MARK = "kb-img"               # thẻ rỗng đánh dấu chỗ ảnh nội dung → đếm ảnh sau khi đã chọn vùng chính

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
    text: str
    link_chars: int = 0
    kind: str = "p"          # p | h | li | tr


@dataclass
class ContentImage:
    """1 ảnh nội dung trong vùng chính (chưa tải)."""
    src: str                 # địa chỉ tuyệt đối
    alt: str = ""
    css_class: str = ""


def html_to_lines(html: str, adapter: "AirlineAdapter", base_url: str = "") -> tuple[list[Line], int, str]:
    """HTML 1 trang → (các dòng của vùng nội dung, số ảnh nội dung trong vùng chính, <title>)."""
    soup = BeautifulSoup(html, "lxml")
    title = norm_ws(soup.title.get_text()) if soup.title else ""
    main = prepare_main(soup, adapter, base_url)
    n_images = len(main.find_all(IMAGE_MARK))
    walker = _LineWalker()
    walker.walk(main)
    walker.flush()
    # nội dung tab do fetcher gom vào [data-kb-tabs] có thể nằm ngoài vùng main đã chọn
    if not main.select_one("[data-kb-tabs]"):
        tab_box = soup.select_one("[data-kb-tabs]")
        if tab_box:
            walker.walk(tab_box)
            walker.flush()
    return walker.lines, n_images, title


def prepare_main(soup: BeautifulSoup, adapter: "AirlineAdapter", base_url: str = "") -> Tag:
    """Bước 1–4 (dọn DOM → chọn vùng chính → bỏ khối toàn link)."""
    return _prepare(soup, adapter, base_url)[0]


def content_images(html: str, adapter: "AirlineAdapter", base_url: str) -> list[ContentImage]:
    """Ảnh nội dung nằm trong vùng chính (ảnh banner / quảng cáo ngoài nội dung, logo, icon không tính)."""
    main, images = _prepare(BeautifulSoup(html, "lxml"), adapter, base_url)
    return [images[int(mark["data-i"])] for mark in main.find_all(IMAGE_MARK)]


def _prepare(soup: BeautifulSoup, adapter: "AirlineAdapter", base_url: str) -> tuple[Tag, list[ContentImage]]:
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
        is_content = not DECORATIVE_IMG.search(src)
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
    main_size = text_size(main)
    body_size = text_size(body)
    return main_size < MIN_TEXT_CHARS and body_size > max(BODY_MUCH_LARGER_FACTOR * main_size,
                                                          BODY_MUCH_LARGER_MIN_CHARS)


def text_size(el) -> int:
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

    def __init__(self):
        self.lines: list[Line] = []
        self._buffer: list[str] = []
        self._buffer_link_chars = 0

    def flush(self) -> None:
        text = norm_ws(" ".join(self._buffer))
        if text:
            self.lines.append(Line(text, min(self._buffer_link_chars, len(text))))
        self._buffer, self._buffer_link_chars = [], 0

    def walk(self, node) -> None:
        for child in list(node.children):
            if isinstance(child, NavigableString):
                self._add_string(child)
            elif isinstance(child, Tag):
                self._add_tag(child)

    def _add_string(self, string: NavigableString) -> None:
        if string.__class__.__name__ in SKIPPED_STRINGS:
            return
        text = str(string)
        if text.strip():
            self._buffer.append(text)

    def _add_tag(self, tag: Tag) -> None:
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
        elif name == "a":
            text, link_chars = _inline(tag)
            if text:
                self._buffer.append(text)
                self._buffer_link_chars += link_chars
        elif name in BLOCKS:
            self.flush()
            self.walk(tag)
            self.flush()
        else:
            self.walk(tag)

    def _add_heading(self, tag: Tag) -> None:
        self.flush()
        text, _ = _inline(tag)
        if text:
            self.lines.append(Line("#" * HEADINGS[tag.name] + " " + text, 0, "h"))

    def _add_toggle(self, tag: Tag) -> None:
        text, _ = _inline(tag)
        self.flush()
        if len(text) >= ACCORDION_MIN_CHARS:
            self.lines.append(Line("### " + text, 0, "h"))

    def _add_table(self, table: Tag) -> None:
        """Mỗi hàng 1 dòng "| ô | ô |" — giữ liên hệ giữa các ô (vd "7 kg" thuộc hạng vé nào)."""
        self.flush()
        for row in table.find_all("tr"):
            cells = [_inline(cell) for cell in row.find_all(["td", "th"], recursive=False)]
            cells = [(text, link_chars) for text, link_chars in cells if text]
            if cells:
                self.lines.append(Line("| " + " | ".join(text for text, _ in cells) + " |",
                                       sum(link_chars for _, link_chars in cells), "tr"))

    def _add_list(self, list_tag: Tag) -> None:
        self.flush()
        for item in list_tag.find_all("li", recursive=False):
            nested_lists = [sub.extract() for sub in item.find_all(["ul", "ol"], recursive=False)]
            self._add_list_item(item, "- ")
            for nested in nested_lists:               # danh sách con: thụt lề 1 mức
                for sub_item in nested.find_all("li", recursive=False):
                    self._add_list_item(sub_item, "  - ")

    def _add_list_item(self, item: Tag, prefix: str) -> None:
        text, link_chars = _inline(item)
        if text:
            self.lines.append(Line(prefix + text, link_chars, "li"))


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
