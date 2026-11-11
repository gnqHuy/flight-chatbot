"""
HTML → dòng chữ có cấu trúc. Hàm thuần (không DB, không đọc file); dùng chung cho bước fetch (đo độ dài nội dung),
extract, vision (chọn ảnh trong vùng chính) và inspect extract --debug.

  1. Dọn DOM (script, header/nav/footer, cookie…), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm] — prepare_soup.
     Link tới tài liệu (PDF/Word/Excel, /content/dam/ của VN) giữ dạng "tên (URL)" — keep_doc_links.
  2. Chọn vùng nội dung chính (MAIN_SELECTORS theo hãng → GENERIC_MAIN → body) — pick_main.
  3. Bỏ khối dùng chung của hãng (SHARED_BLOCKS) và khối toàn link trong vùng chính — drop_shared_blocks,
     drop_link_blocks.
  4. Duyệt cây → Line: "# tiêu đề", "- mục", bảng giữ nguyên dòng "| ô | ô |", nút accordion → "### câu hỏi".
"""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

from app.services.data_pipeline.config import MIN_TEXT_CHARS

# ── chọn vùng nội dung ────────────────────────────────────────────────────────────────────────────────────────
MAIN_SELECTORS = {
    "QH": ["#main-content", "#content"],
    "VN": ["main", "#main-content", ".root.responsivegrid"],
    # VJ (React + MUI): #root chứa cả header, menu, ô đặt vé; nội dung bài nằm trong lưới MUI có <h1>.
    # Class jss123 sinh ngẫu nhiên → dùng class MUI cố định. Trang không có <h1> trong lưới → main / #root như cũ.
    "VJ": [".MuiGrid-container:has(h1)", "main", "#root"],
}
GENERIC_MAIN = ["main", "[role=main]", "article", "#main-content", "#content", ".main-content"]
GENERIC_MAIN_MIN_CHARS = 100        # vùng chung (main/article…) ít chữ hơn → coi như không có
# Selector của hãng gần rỗng (< MIN_TEXT_CHARS) trong khi body nhiều chữ hơn hẳn (> 4 lần và > 600 ký tự)
# → selector không còn đúng với giao diện hiện tại → bỏ qua selector hãng.
BODY_MUCH_LARGER_FACTOR = 4
BODY_MUCH_LARGER_MIN_CHARS = 600

# Khối dùng chung (header, footer, form đánh giá, popup...) nằm BÊN TRONG vùng chính → bỏ, trừ khối chứa <h1>.
# VN (AEM): <main> chứa cả header/footer dưới dạng experience fragment; nội dung nằm ở container.responsivegrid.
SHARED_BLOCKS = {
    "VN": [".experiencefragment", ".cmp-experiencefragment",
           # popup "You are about to leave…"
           "[role=dialog]", "[aria-modal=true]", "[class*=modal]", "[class*=popup]"],
}
# Nhưng VN dùng experience fragment cho CẢ nội dung thật (vd điều kiện giá vé: site/fare-conditions/fare-DOM-buz/…
# 2–7 nghìn ký tự — trước đây bị bỏ hết → trang thành IMAGE_ONLY). Phân biệt bằng tên fragment trong đường dẫn
# /content/experience-fragments/…/site/<tên>/… ở phần tử con (khảo sát 629 trang VN 11/2026):
#   khung trang: headerLeft, header, header-lotusmile, NavigationPanelLotusmile_v1, footer (566–594 trang, cùng độ dài)
#   widget lặp lại: experience-fragment-more-support ("Liên hệ / chatbot NEO", 81 trang), hotel-redirect-popup
#   nội dung: fare-conditions/… (45 trang)
# Khối KHÔNG có đường dẫn fragment (form khảo sát "Quý khách có hài lòng…", ô đặt vé, form đăng nhập, tra PNR) → bỏ.
FRAGMENT_SELECTORS = {".experiencefragment", ".cmp-experiencefragment"}
FRAGMENT_PATH = re.compile(r"/content/experience-fragments/[^\"'\s,}]*?/site/([^/\"'\s,}]+)/")
CHROME_FRAGMENT = re.compile(r"header|footer|nav|menu|search|popup|more-support", re.I)

# ── dọn DOM ───────────────────────────────────────────────────────────────────────────────────────────────────
DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "canvas", "template", "select", "input", "textarea",
             "header", "nav", "footer"]
DROP_ROLES = re.compile(r"^(navigation|banner|contentinfo|search)$")
DROP_ATTR_RE = re.compile(r"(cookie|breadcrumb|social|share-|sharing|skip-link|back-to-top)", re.I)
ICON_YES = re.compile(r"(greensuccess|tick|check(?!-?in)|icon-yes|success)", re.I)
ICON_NO = re.compile(r"(redclose|cross|icon-no|close|x-mark)", re.I)
DECORATIVE_IMG = re.compile(r"(logo|icon|avatar|sprite|arrow)", re.I)        # không tính là ảnh nội dung
GENERIC_ALT = re.compile(r"(logo|icon|banner|image|ảnh|hình)", re.I)         # alt vô nghĩa → không giữ chữ
ALT_MIN_CHARS = 4                                                            # alt ngắn hơn → bỏ

DOC_LINK = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)(?=$|[?#])|/content/dam/(?!.*\.(jpe?g|png|gif|svg|webp|mp4)(?=$|[?#]))",
                      re.I)

# ── khối toàn link ────────────────────────────────────────────────────────────────────────────────────────────
LINK_BLOCK_TAGS = ["nav", "aside", "ul", "ol", "div", "section"]
LINK_BLOCK_MIN_LINKS = 5           # khối có ≥ N link …
LINK_BLOCK_RATIO = 0.7             # … và chữ của link chiếm ≥ 70% chữ của khối → menu / "bài liên quan" / "xem thêm"
LINK_BLOCK_MAX_SHARE = 0.8         # khối bao > 80% chữ của vùng chính = chính nội dung → không bỏ
DEBUG_SNIPPET_CHARS = 60           # đoạn đầu khối bị bỏ, trả về để inspect extract --debug in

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


def html_to_lines(html: str, code: str, base_url: str = "") -> tuple[list[Line], int, str]:
    """HTML 1 trang → (các dòng của vùng nội dung, số ảnh nội dung, <title>)."""
    soup = BeautifulSoup(html, "lxml")
    title = _norm_ws(soup.title.get_text()) if soup.title else ""
    n_images = prepare_soup(soup)
    keep_doc_links(soup, base_url)
    main = pick_main(soup, code)
    drop_shared_blocks(main, code)
    drop_link_blocks(main)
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


def line_key(text: str) -> str:
    """Khoá so trùng dòng / nội dung: chữ thường, gộp khoảng trắng."""
    return re.sub(r"\s+", " ", text.lower()).strip()


# ── 1. dọn DOM ────────────────────────────────────────────────────────────────────────────────────────────────

def prepare_soup(soup: BeautifulSoup) -> int:
    """Dọn DOM; trả số ảnh nội dung (không tính icon/logo)."""
    _drop_page_chrome(soup)
    return _replace_images(soup)


def _drop_page_chrome(soup: BeautifulSoup) -> None:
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


def _replace_images(soup: BeautifulSoup) -> int:
    """Icon ✓/✗ → chữ [Bao gồm]/[Không bao gồm]; ảnh có alt ý nghĩa → chữ alt; còn lại bỏ. Trả số ảnh nội dung."""
    n_images = 0
    for img in soup.find_all("img"):
        src = (img.get("src") or "") + " " + " ".join(img.get("class") or [])
        alt = _norm_ws(img.get("alt") or "")
        if ICON_YES.search(src):
            img.replace_with(NavigableString(" [Bao gồm] "))
            continue
        if ICON_NO.search(src):
            img.replace_with(NavigableString(" [Không bao gồm] "))
            continue
        if not DECORATIVE_IMG.search(src):
            n_images += 1
        if len(alt) >= ALT_MIN_CHARS and not GENERIC_ALT.search(alt):
            img.replace_with(NavigableString(f" {alt} "))
        else:
            img.decompose()
    return n_images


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
        text = _norm_ws(link.get_text(" ", strip=True)) or file_name
        link.replace_with(NavigableString(text if url in text else f"{text} ({url})"))
        n_replaced += 1
    return n_replaced


# ── 2. chọn vùng nội dung ─────────────────────────────────────────────────────────────────────────────────────

def pick_main(soup: BeautifulSoup, code: str) -> Tag:
    """Chọn vùng nội dung chính.

    - Selector riêng của hãng: lấy phần tử NHIỀU CHỮ NHẤT trong các phần tử khớp (trang SPA có thể có nhiều
      <main>, cái đầu tiên có khi chỉ là thanh tiêu đề), và vẫn tin dùng khi ít chữ — để trang chỉ có ảnh
      bị đánh IMAGE_ONLY đúng.
    - Ngoại lệ: vùng đó gần như rỗng trong khi phần còn lại của trang có nhiều chữ hơn hẳn → selector không
      còn đúng với giao diện hiện tại → lấy body (menu/footer sẽ bị bộ lọc tần suất bỏ).
    """
    body = soup.body or soup
    for selector in MAIN_SELECTORS.get(code, []):
        candidates = [el for el in soup.select(selector) if _text_size(el)]
        if not candidates:
            continue
        largest = max(candidates, key=_text_size)
        if _selector_looks_outdated(largest, body):
            break
        return largest
    for selector in GENERIC_MAIN:
        el = soup.select_one(selector)
        if el and _text_size(el) > GENERIC_MAIN_MIN_CHARS:
            return el
    return body


def _selector_looks_outdated(main: Tag, body: Tag) -> bool:
    main_size = _text_size(main)
    body_size = _text_size(body)
    return main_size < MIN_TEXT_CHARS and body_size > max(BODY_MUCH_LARGER_FACTOR * main_size,
                                                          BODY_MUCH_LARGER_MIN_CHARS)


def _text_size(el) -> int:
    return len(el.get_text(" ", strip=True))


# ── 3. bỏ khối trong vùng chính ───────────────────────────────────────────────────────────────────────────────

def drop_shared_blocks(main: Tag, code: str, apply: bool = True) -> list[tuple[str, int, str]]:
    """Bỏ khối dùng chung của hãng trong vùng chính (SHARED_BLOCKS). Trả [(mô tả, số ký tự, đoạn đầu)] để debug."""
    dropped = []
    for selector in SHARED_BLOCKS.get(code, []):
        for el in main.select(selector):
            if getattr(el, "decomposed", False) or el.find("h1"):   # đã bỏ theo khối cha / chứa tiêu đề trang → giữ
                continue
            if selector in FRAGMENT_SELECTORS and is_content_fragment(el):
                continue
            text = el.get_text(" ", strip=True)
            classes = ".".join((el.get("class") or [])[:3])
            dropped.append((f"{el.name}.{classes}", len(text), text[:DEBUG_SNIPPET_CHARS]))
            if apply:
                el.decompose()
    return dropped


def is_content_fragment(el: Tag) -> bool:
    """Experience fragment chứa nội dung trang (không phải khung trang / widget): có đường dẫn fragment, và không
    tên fragment nào thuộc CHROME_FRAGMENT. Không có đường dẫn → coi là widget (form, ô đặt vé) → False."""
    names = fragment_names(el)
    return bool(names) and not any(CHROME_FRAGMENT.search(name) for name in names)


def fragment_names(el: Tag) -> set[str]:
    """Tên các experience fragment (đoạn sau /site/) xuất hiện trong thuộc tính của phần tử và mọi phần tử con."""
    names: set[str] = set()
    for node in [el, *el.find_all(True)]:
        for value in node.attrs.values():
            text = " ".join(value) if isinstance(value, list) else str(value)
            if "/content/experience-fragments/" in text:
                names.update(FRAGMENT_PATH.findall(text))
    return names


def drop_link_blocks(main: Tag, apply: bool = True) -> list[tuple[str, int, str]]:
    """Bỏ các khối toàn link nằm TRONG vùng nội dung chính (menu cạnh bên, "thông tin hữu ích", "bài liên quan").
    Chỉ bỏ khi phần còn lại vẫn đủ nội dung (≥ 2 × MIN_TEXT_CHARS) — trang mục lục giữ nguyên để bị đánh HUB.
    Trả [(mô tả khối, số ký tự, 60 ký tự đầu)] — dùng cho inspect extract --debug."""
    total = _text_size(main)
    blocks = _link_heavy_blocks(main, total)
    removed = sum(_text_size(el) for el in blocks)
    if not blocks or total - removed < 2 * MIN_TEXT_CHARS:
        return []
    dropped = []
    for el in blocks:
        snippet = _norm_ws(el.get_text(" ", strip=True))[:DEBUG_SNIPPET_CHARS]
        dropped.append((_block_ident(el), _text_size(el), snippet))
        if apply:
            el.decompose()
    return dropped


def _link_heavy_blocks(main: Tag, total: int) -> list[Tag]:
    """Khối ngoài cùng có ≥ LINK_BLOCK_MIN_LINKS link và chữ link ≥ LINK_BLOCK_RATIO chữ của khối."""
    picked: list[Tag] = []
    for el in main.find_all(LINK_BLOCK_TAGS):
        if any(parent in picked for parent in el.parents):
            continue                                   # đã nằm trong một khối bị bỏ
        links = el.find_all("a", href=True)
        if len(links) < LINK_BLOCK_MIN_LINKS:
            continue
        size = _text_size(el)
        if not size or size > LINK_BLOCK_MAX_SHARE * total:
            continue                                   # khối bao gần hết trang = chính nội dung
        link_chars = sum(len(link.get_text(" ", strip=True)) for link in links)
        if link_chars >= LINK_BLOCK_RATIO * size:
            picked.append(el)
    return picked


def _block_ident(el: Tag) -> str:
    """tag#id.class1.class2 — mô tả khối cho debug."""
    ident = el.name
    if el.get("id"):
        ident += "#" + el["id"]
    if el.get("class"):
        ident += "." + ".".join(el.get("class", [])[:2])
    return ident


# ── 4. duyệt cây → dòng ───────────────────────────────────────────────────────────────────────────────────────

class _LineWalker:
    """Duyệt cây DOM → danh sách Line. Chữ rời (text, <a>, thẻ inline) gom vào bộ đệm, gặp khối / tiêu đề / bảng /
    danh sách thì xả bộ đệm thành 1 dòng."""

    def __init__(self):
        self.lines: list[Line] = []
        self._buffer: list[str] = []
        self._buffer_link_chars = 0

    def flush(self) -> None:
        text = _norm_ws(" ".join(self._buffer))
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
    text = _norm_ws(el.get_text(" ", strip=True))
    if el.name == "a":
        link_chars = len(text)
    else:
        link_chars = sum(len(_norm_ws(link.get_text(" ", strip=True))) for link in el.find_all("a"))
    return text, min(link_chars, len(text))


def _norm_ws(text: str) -> str:
    """Chuẩn hoá Unicode NFC (dấu tiếng Việt dựng sẵn) + gộp khoảng trắng."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()
