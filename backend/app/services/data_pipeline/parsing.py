"""
HTML → dòng chữ có cấu trúc (dùng chung cho fetch, extract, vision, inspect).

  1. Chọn vùng nội dung chính (MAIN_SELECTORS theo hãng → GENERIC_MAIN → body) — pick_main.
  2. Dọn DOM (script, header/nav/footer, cookie…), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm] — prepare_soup.
  3. Bỏ khối dùng chung của hãng (SHARED_BLOCKS) và khối toàn link trong vùng chính — drop_shared_blocks,
     drop_link_blocks. Link tới tài liệu (PDF/Word/Excel, /content/dam/ của VN) giữ dạng "tên (URL)" — keep_doc_links.
  4. Duyệt cây → Line: "# tiêu đề", "- mục", bảng giữ nguyên dòng "| ô | ô |", nút accordion → "### câu hỏi".
Hàm thuần: không đụng DB, không đọc file.
"""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

from app.services.data_pipeline.config import MIN_TEXT_CHARS

MAIN_SELECTORS = {
    "QH": ["#main-content", "#content"],
    "VN": ["main", "#main-content", ".root.responsivegrid"],
    # VJ (React + MUI): #root chứa cả header, menu, ô đặt vé; nội dung bài nằm trong lưới MUI có <h1>.
    # Class jss123 sinh ngẫu nhiên → dùng class MUI cố định. Trang không có <h1> trong lưới → main / #root như cũ.
    "VJ": [".MuiGrid-container:has(h1)", "main", "#root"],
}
# Khối dùng chung (header, footer, form đánh giá, popup...) nằm BÊN TRONG vùng chính → bỏ, trừ khối chứa <h1>.
# VN (AEM): <main> chứa cả header/footer dưới dạng experience fragment; nội dung nằm ở container.responsivegrid.
SHARED_BLOCKS = {
    "VN": [".experiencefragment", ".cmp-experiencefragment",
           "[role=dialog]", "[aria-modal=true]", "[class*=modal]", "[class*=popup]"],   # popup "You are about to leave…"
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


@dataclass
class Line:
    text: str
    link_chars: int = 0
    kind: str = "p"          # p | h | li | tr



def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


def pick_main(soup: BeautifulSoup, code: str) -> Tag:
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


def drop_shared_blocks(main: Tag, code: str, apply: bool = True) -> list[tuple[str, int, str]]:
    """Bỏ khối dùng chung của hãng trong vùng chính (SHARED_BLOCKS). Trả [(mô tả, số ký tự, đoạn đầu)] để debug."""
    out = []
    for sel in SHARED_BLOCKS.get(code, []):
        for el in main.select(sel):
            if getattr(el, "decomposed", False) or el.find("h1"):   # đã bỏ theo khối cha / chứa tiêu đề trang → giữ
                continue
            text = el.get_text(" ", strip=True)
            cls = ".".join((el.get("class") or [])[:3])
            out.append((f"{el.name}.{cls}", len(text), text[:60]))
            if apply:
                el.decompose()
    return out


def prepare_soup(soup: BeautifulSoup) -> int:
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


DOC_LINK = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)(?=$|[?#])|/content/dam/(?!.*\.(jpe?g|png|gif|svg|webp|mp4)(?=$|[?#]))",
                      re.I)


def keep_doc_links(soup: BeautifulSoup, base_url: str) -> int:
    """<a href="…pdf">Điều lệ vận chuyển</a> → chữ thường "Điều lệ vận chuyển (https://…pdf)".
    Thay thẻ <a> bằng chữ thường → không bị tính là link khi đo mật độ link (trang liệt kê biểu mẫu/tài liệu
    không bị coi là HUB)."""
    n = 0
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")) or not DOC_LINK.search(href):
            continue
        url = urljoin(base_url, href) if base_url else href
        text = _norm_ws(a.get_text(" ", strip=True)) or unquote(url.rstrip("/").rsplit("/", 1)[-1])
        a.replace_with(NavigableString(text if url in text else f"{text} ({url})"))
        n += 1
    return n


LINK_BLOCK_TAGS = ["nav", "aside", "ul", "ol", "div", "section"]
LINK_BLOCK_MIN_LINKS = 5           # khối có ≥ N link …
LINK_BLOCK_RATIO = 0.7             # … và chữ của link chiếm ≥ 70% chữ của khối → menu / "bài liên quan" / "xem thêm"


def drop_link_blocks(main: Tag, apply: bool = True) -> list[tuple[str, int, str]]:
    """Bỏ các khối toàn link nằm TRONG vùng nội dung chính (menu cạnh bên, "thông tin hữu ích", "bài liên quan").
    Chỉ bỏ khi phần còn lại vẫn đủ nội dung (≥ 2 × MIN_TEXT_CHARS) — trang mục lục giữ nguyên để bị đánh HUB.
    Trả [(mô tả khối, số ký tự, 60 ký tự đầu)] — dùng cho try_extract --debug."""
    total = len(main.get_text(" ", strip=True))
    picked: list[Tag] = []
    for el in main.find_all(LINK_BLOCK_TAGS):
        if any(p in picked for p in el.parents):
            continue                                   # đã nằm trong một khối bị bỏ
        links = el.find_all("a", href=True)
        if len(links) < LINK_BLOCK_MIN_LINKS:
            continue
        size = len(el.get_text(" ", strip=True))
        if not size or size > 0.8 * total:
            continue                                   # khối bao gần hết trang = chính nội dung
        link_chars = sum(len(a.get_text(" ", strip=True)) for a in links)
        if link_chars >= LINK_BLOCK_RATIO * size:
            picked.append(el)
    removed = sum(len(el.get_text(" ", strip=True)) for el in picked)
    if not picked or total - removed < 2 * MIN_TEXT_CHARS:
        return []
    out = []
    for el in picked:
        ident = el.name + ("#" + el["id"] if el.get("id") else "") + \
            ("." + ".".join(el.get("class", [])[:2]) if el.get("class") else "")
        out.append((ident, len(el.get_text(" ", strip=True)), _norm_ws(el.get_text(" ", strip=True))[:60]))
        if apply:
            el.decompose()
    return out


def html_to_lines(html: str, code: str, base_url: str = "") -> tuple[list[Line], int, str]:
    soup = BeautifulSoup(html, "lxml")
    title = _norm_ws(soup.title.get_text()) if soup.title else ""
    n_images = prepare_soup(soup)
    keep_doc_links(soup, base_url)
    main = pick_main(soup, code)
    drop_shared_blocks(main, code)
    drop_link_blocks(main)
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


def line_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()
