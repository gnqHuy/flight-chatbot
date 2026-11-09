"""
Bước 3 — Trích nội dung sạch từ HTML/PDF gốc.

So với content_extractor cũ (get_text cả trang, chỉ xoá <nav>/<header>/<footer>):
  1. Chọn vùng nội dung chính (selector theo hãng → <main>/[role=main]/article → body).
  2. HTML → text có cấu trúc: "# tiêu đề", "- mục", bảng giữ NGUYÊN DÒNG "| ô | ô |" (bản cũ tách mỗi ô
     1 dòng → mất liên hệ "7 kg" thuộc hạng vé nào), nút accordion → "### câu hỏi" ngay trên câu trả lời
     (bản cũ xoá phần bị ẩn), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm].
  3. Lọc boilerplate THEO TẦN SUẤT: dòng xuất hiện ở >30% số trang cùng hãng = menu/footer → xoá.
     Không phụ thuộc selector, không hỏng khi site đổi giao diện.
  4. Gắn cờ: HUB (toàn link, không có câu hoàn chỉnh), EMPTY, IMAGE_ONLY, DUPLICATE (trùng nội dung).
  5. PDF: pymupdf, bỏ header/footer lặp ở mỗi trang.
Chạy 2 lượt cho mỗi hãng: lượt 1 parse mọi trang để thống kê tần suất dòng, lượt 2 lọc + gắn cờ + ghi DB.
"""
import hashlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from bs4 import BeautifulSoup, NavigableString, Tag
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.kb.config import (
    BOILERPLATE_DF, BOILERPLATE_DF_HEADING, BOILERPLATE_MIN_PAGES, HUB_LINK_DENSITY, HUB_MAX_SENTENCES,
    IMAGE_ONLY_MAX_CHARS, MIN_TEXT_CHARS, TIER_PRIORITY,
)
from app.services.data_pipeline.kb.fetcher import read_raw

logger = logging.getLogger(__name__)

MAIN_SELECTORS = {
    "QH": ["#main-content", "#content"],
    "VN": ["main", "#main-content", ".root.responsivegrid"],
    "VJ": ["main", "#root"],
}
GENERIC_MAIN = ["main", "[role=main]", "article", "#main-content", "#content", ".main-content"]
DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "canvas", "template", "select", "input", "textarea",
             "header", "nav", "footer"]
DROP_ATTR_RE = re.compile(r"(cookie|breadcrumb|social|share-|sharing|skip-link|back-to-top)", re.I)
HEADINGS = {f"h{i}": i for i in range(1, 7)}
BLOCKS = {"p", "div", "section", "article", "main", "aside", "ul", "ol", "dl", "dt", "dd", "blockquote", "figure",
          "figcaption", "form", "details", "table", "tbody", "thead", "tfoot", "tr", "center", "address", "pre"}
ICON_YES = re.compile(r"(greensuccess|tick|check(?!-?in)|icon-yes|success)", re.I)
ICON_NO = re.compile(r"(redclose|cross|icon-no|close|x-mark)", re.I)
SENT_SPLIT = re.compile(r"(?<=[.!?;:])\s+")
VI_CHARS = re.compile(r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]", re.I)


@dataclass
class Line:
    text: str
    link_chars: int = 0
    kind: str = "p"          # p | h | li | tr


@dataclass
class Page:
    staging: CrawlerStaging
    url: CrawlerUrl
    lines: list[Line] = field(default_factory=list)
    n_images: int = 0
    is_pdf: bool = False
    error: str | None = None


# ── HTML → dòng có cấu trúc ──────────────────────────────────────────────────

def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


def _pick_main(soup: BeautifulSoup, code: str) -> Tag:
    """Chọn vùng nội dung chính.

    - Selector riêng của hãng: lấy phần tử NHIỀU CHỮ NHẤT trong các phần tử khớp (trang SPA có thể có nhiều
      <main>, cái đầu tiên có khi chỉ là thanh tiêu đề), và vẫn tin dùng khi ít chữ — để trang chỉ có ảnh
      bị đánh IMAGE_ONLY đúng.
    - Ngoại lệ: vùng đó gần như rỗng trong khi phần còn lại của trang có nhiều chữ hơn hẳn → selector không
      còn đúng với giao diện hiện tại → lấy body (menu/footer sẽ bị bộ lọc tần suất bỏ).
    """
    def size(el) -> int:
        return len(el.get_text(" ", strip=True))

    body = soup.body or soup
    for sel in MAIN_SELECTORS.get(code, []):
        els = [e for e in soup.select(sel) if size(e)]
        if els:
            el = max(els, key=size)
            if size(el) < MIN_TEXT_CHARS and size(body) > max(4 * size(el), 600):
                break
            return el
    for sel in GENERIC_MAIN:
        el = soup.select_one(sel)
        if el and size(el) > 100:
            return el
    return body


def _prepare(soup: BeautifulSoup) -> int:
    """Dọn DOM; trả số ảnh nội dung (không tính icon/logo)."""
    for t in soup(DROP_TAGS):
        t.decompose()
    for t in soup.find_all(attrs={"role": re.compile(r"^(navigation|banner|contentinfo|search)$")}):
        t.decompose()
    for t in soup.find_all(True):
        if t.attrs is None:
            continue
        ident = " ".join([t.get("id") or "", " ".join(t.get("class") or [])])
        if ident.strip() and DROP_ATTR_RE.search(ident):
            t.decompose()
    n_images = 0
    for img in soup.find_all("img"):
        src = (img.get("src") or "") + " " + " ".join(img.get("class") or [])
        alt = _norm_ws(img.get("alt") or "")
        if ICON_YES.search(src):
            img.replace_with(NavigableString(" [Bao gồm] "))
        elif ICON_NO.search(src):
            img.replace_with(NavigableString(" [Không bao gồm] "))
        else:
            if not re.search(r"(logo|icon|avatar|sprite|arrow)", src, re.I):
                n_images += 1
            if len(alt) > 3 and not re.search(r"(logo|icon|banner|image|ảnh|hình)", alt, re.I):
                img.replace_with(NavigableString(f" {alt} "))
            else:
                img.decompose()
    return n_images


def _inline(el: Tag) -> tuple[str, int]:
    """Text 1 phần tử (gộp 1 dòng) + số ký tự nằm trong link."""
    text = _norm_ws(el.get_text(" ", strip=True))
    link = sum(len(_norm_ws(a.get_text(" ", strip=True))) for a in el.find_all("a"))
    if el.name == "a":
        link = len(text)
    return text, min(link, len(text))


class _Walker:
    def __init__(self):
        self.lines: list[Line] = []
        self.buf: list[str] = []
        self.buf_link = 0

    def flush(self):
        text = _norm_ws(" ".join(self.buf))
        if text:
            self.lines.append(Line(text, min(self.buf_link, len(text))))
        self.buf, self.buf_link = [], 0

    def walk(self, node):
        for ch in list(node.children):
            if isinstance(ch, NavigableString):
                if ch.__class__.__name__ in ("Comment", "Doctype", "CData", "ProcessingInstruction"):
                    continue
                s = str(ch)
                if s.strip():
                    self.buf.append(s)
                continue
            if not isinstance(ch, Tag):
                continue
            name = ch.name
            if name in HEADINGS:
                self.flush()
                text, _ = _inline(ch)
                if text:
                    self.lines.append(Line("#" * HEADINGS[name] + " " + text, 0, "h"))
            elif name in ("button", "summary") or (ch.get("aria-controls") and ch.get("aria-expanded") is not None):
                text, _ = _inline(ch)
                self.flush()
                if len(text) >= 15:            # nút accordion = câu hỏi; nút ngắn ("Xem thêm") bỏ
                    self.lines.append(Line("### " + text, 0, "h"))
            elif name == "table":
                self.flush()
                for tr in ch.find_all("tr"):
                    cells = [_inline(c) for c in tr.find_all(["td", "th"], recursive=False)]
                    cells = [c for c in cells if c[0]]
                    if cells:
                        self.lines.append(Line("| " + " | ".join(c[0] for c in cells) + " |",
                                               sum(c[1] for c in cells), "tr"))
            elif name in ("ul", "ol"):
                self.flush()
                for li in ch.find_all("li", recursive=False):
                    nested = [n.extract() for n in li.find_all(["ul", "ol"], recursive=False)]
                    text, link = _inline(li)
                    if text:
                        self.lines.append(Line("- " + text, link, "li"))
                    for n in nested:              # danh sách con: thụt lề 1 mức
                        for sub in n.find_all("li", recursive=False):
                            t, lk = _inline(sub)
                            if t:
                                self.lines.append(Line("  - " + t, lk, "li"))
            elif name == "li":
                self.flush()
                text, link = _inline(ch)
                if text:
                    self.lines.append(Line("- " + text, link, "li"))
            elif name == "br":
                self.flush()
            elif name == "a":
                text, link = _inline(ch)
                if text:
                    self.buf.append(text)
                    self.buf_link += link
            elif name in BLOCKS:
                self.flush()
                self.walk(ch)
                self.flush()
            else:
                self.walk(ch)


def html_to_lines(html: str, code: str) -> tuple[list[Line], int, str]:
    soup = BeautifulSoup(html, "lxml")
    title = _norm_ws(soup.title.get_text()) if soup.title else ""
    n_images = _prepare(soup)
    main = _pick_main(soup, code)
    w = _Walker()
    w.walk(main)
    w.flush()
    # nội dung tab do fetcher gom vào [data-kb-tabs] có thể nằm ngoài vùng main đã chọn
    if not main.select_one("[data-kb-tabs]"):
        box = soup.select_one("[data-kb-tabs]")
        if box:
            w.walk(box)
            w.flush()
    return w.lines, n_images, title


def pdf_to_lines(data: bytes) -> list[Line]:
    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    pages = [[_norm_ws(l) for l in p.get_text("text").splitlines() if _norm_ws(l)] for p in doc]
    # header/footer: chỉ xét dòng ở MÉP trang (2 đầu + 2 cuối; trang < 10 dòng: 1 + 1), lặp ở ≥ 50% số trang:
    # lặp nguyên văn, hoặc là dòng số trang ("Trang 3/12", "Page 3"). Giữa trang không bao giờ bị xoá.
    if len(pages) >= 2:
        page_no = re.compile(r"(trang|page)\s*\d+|^\d+\s*/\s*\d+$|^- ?\d+ ?-$", re.I)

        def edges(pg):
            k = 2 if len(pg) >= 10 else 1
            return set(range(min(k, len(pg)))) | set(range(max(0, len(pg) - k), len(pg)))

        def key(l):
            return re.sub(r"\d+", "#", l) if page_no.search(l) else l

        df: Counter = Counter()
        for pg in pages:
            for k in {key(pg[i]) for i in edges(pg)}:
                df[k] += 1
        repeated = {k for k, c in df.items() if c >= max(2, len(pages) * 0.5)}
        pages = [[l for i, l in enumerate(pg) if not (i in edges(pg) and key(l) in repeated)] for pg in pages]
    return [Line(l) for pg in pages for l in pg]


# ── chỉ số chất lượng ────────────────────────────────────────────────────────

def _metrics(lines: list[Line]) -> tuple[int, float, int]:
    total = sum(len(l.text) for l in lines)
    link = sum(l.link_chars for l in lines)
    sentences = 0
    for l in lines:
        if l.kind in ("h", "tr") or l.link_chars >= len(l.text) * 0.8:
            continue
        sentences += sum(1 for s in SENT_SPLIT.split(l.text.lstrip("- ")) if len(s.split()) >= 8)
    return total, (link / total if total else 0.0), sentences


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def _render(lines: list[Line]) -> str:
    out = []
    for l in lines:
        if l.kind == "h" and out and out[-1] != "":
            out.append("")
        out.append(l.text)
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── bước extract ─────────────────────────────────────────────────────────────

class Extractor:
    def __init__(self, session: Session, run_id: str | None = None, force: bool = False):
        self.s, self.run_id, self.force = session, run_id, force
        self.stats: Counter = Counter()

    def _load(self, code: str) -> list[Page]:
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.html_path.is_not(None)).where(CrawlerUrl.is_active == True))  # noqa: E712
        pages = []
        for st, u in self.s.exec(q).all():
            if u.airline.code != code:
                continue
            p = Page(st, u, is_pdf=st.fetch_method == "pdf")
            try:
                data = read_raw(st.html_path)
                if p.is_pdf:
                    p.lines = pdf_to_lines(data)
                else:
                    p.lines, p.n_images, title = html_to_lines(data.decode("utf-8", "ignore"), code)
                    if title and not u.title:
                        u.title = re.sub(r"\s*[|–-]\s*(Bamboo Airways|Vietjet Air|Vietnam Airlines).*$", "", title)
                        self.s.add(u)
            except Exception as e:  # noqa: BLE001
                p.error = f"{e.__class__.__name__}: {e}"
            pages.append(p)
        return pages

    @staticmethod
    def _boilerplate(pages: list[Page]) -> set[str]:
        html_pages = [p for p in pages if not p.is_pdf and not p.error]
        n = len(html_pages)
        if n < BOILERPLATE_MIN_PAGES:
            return set()
        df: Counter = Counter()
        for p in html_pages:
            for key in {_key(l.text) for l in p.lines}:
                df[key] += 1
        bp = set()
        for key, c in df.items():
            is_heading = key.startswith("#")
            if c >= max(3, n * (BOILERPLATE_DF_HEADING if is_heading else BOILERPLATE_DF)) and len(key) < 300:
                bp.add(key)
        return bp

    def _should_write(self, st: CrawlerStaging) -> bool:
        if self.force:
            return True
        return st.status == "FETCHED" or (st.status == "ERROR" and st.error_stage == "extract")

    def run(self, codes: list[str]) -> dict:
        for code in codes:
            pages = self._load(code)
            bp = self._boilerplate(pages)
            logger.info("[extract] %s: %d trang, %d dòng boilerplate", code, len(pages), len(bp))
            results = []
            for p in pages:
                if p.error:
                    results.append((p, None, {}))
                    continue
                lines = [l for l in p.lines if _key(l.text) not in bp]
                # bỏ dòng trùng liền nhau (menu render 2 lần, tab lặp tiêu đề)
                lines = [l for i, l in enumerate(lines) if i == 0 or _key(l.text) != _key(lines[i - 1].text)]
                total, density, sentences = _metrics(lines)
                text = _render(lines)
                info = {"text_len": total, "link_density": round(density, 3), "n_sentences": sentences,
                        "n_images": p.n_images}
                reason = None
                if p.is_pdf:
                    reason = "EMPTY" if total < MIN_TEXT_CHARS else None
                elif total < IMAGE_ONLY_MAX_CHARS and p.n_images >= 3:
                    reason = "IMAGE_ONLY"
                elif total < MIN_TEXT_CHARS:
                    reason = "EMPTY"
                elif density > HUB_LINK_DENSITY and sentences < HUB_MAX_SENTENCES:
                    reason = "HUB"
                elif total > 800 and len(VI_CHARS.findall(text)) < total * 0.005:
                    reason = "NOT_VIETNAMESE"
                results.append((p, text, {**info, "reason": reason}))

            # trùng nội dung: giữ bản có tầng ưu tiên cao nhất / URL ngắn nhất
            groups: dict[str, list] = {}
            for p, text, info in results:
                if text and not info.get("reason"):
                    h = hashlib.sha256(_key(text).encode()).hexdigest()
                    info["hash"] = h
                    groups.setdefault(h, []).append(p)
            canonical = {h: min(ps, key=lambda p: (TIER_PRIORITY.get(p.url.tier, 9), len(p.url.url), p.url.id))
                         for h, ps in groups.items()}

            now = datetime.now(timezone.utc)
            for p, text, info in results:
                st = p.staging
                if not self._should_write(st):
                    continue
                if p.error:
                    st.status, st.error_stage, st.error_message = "ERROR", "extract", p.error[:2000]
                    self.stats["error"] += 1
                else:
                    h = info.get("hash") or hashlib.sha256(_key(text or "").encode()).hexdigest()
                    unchanged = (self.force and st.content_hash == h
                                 and st.status in ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED"))
                    st.extracted_text, st.content_hash = text, h
                    st.text_len, st.link_density = info["text_len"], info["link_density"]
                    st.n_sentences, st.n_images = info["n_sentences"], info["n_images"]
                    st.extracted_at, st.error_stage, st.error_message = now, None, None
                    st.duplicate_of_url_id = None
                    reason = info.get("reason")
                    if not reason and canonical.get(h) is not None and canonical[h].url.id != p.url.id:
                        reason = "DUPLICATE"
                        st.duplicate_of_url_id = canonical[h].url.id
                    if reason:
                        st.status, st.skip_reason = "SKIPPED", reason
                        self.stats[f"skip_{reason}"] += 1
                    elif not unchanged:
                        st.status, st.skip_reason = "EXTRACTED", None
                        self.stats["extracted"] += 1
                    else:
                        self.stats["unchanged"] += 1
                st.pipeline_run_id = self.run_id or st.pipeline_run_id
                st.updated_at = now
                self.s.add(st)
            self.s.commit()
        logger.info("[extract] %s", dict(self.stats))
        return dict(self.stats)