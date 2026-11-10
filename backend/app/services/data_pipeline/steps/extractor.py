"""
Bước 3 — Trích nội dung sạch từ HTML gốc.

So với content_extractor cũ (get_text cả trang, chỉ xoá <nav>/<header>/<footer>):
  1. Chọn vùng nội dung chính (selector theo hãng → <main>/[role=main]/article → body).
  2. HTML → text có cấu trúc: "# tiêu đề", "- mục", bảng giữ NGUYÊN DÒNG "| ô | ô |" (bản cũ tách mỗi ô
     1 dòng → mất liên hệ "7 kg" thuộc hạng vé nào), nút accordion → "### câu hỏi" ngay trên câu trả lời
     (bản cũ xoá phần bị ẩn), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm].
  3. Bỏ khối toàn link trong vùng chính (menu cạnh bên, "bài liên quan") — xem _drop_link_blocks.
  4. Gắn cờ: HUB (toàn link, không có câu hoàn chỉnh), EMPTY, IMAGE_ONLY, DUPLICATE (trùng nội dung).
  5. Link tới tài liệu (PDF/Word/Excel, /content/dam/ của VN) GIỮ NGUYÊN trong nội dung dạng "tên link (URL)"
     — tài liệu không được tải/trích riêng; chatbot đưa link cho người dùng mở.
Mỗi trang xử lý độc lập (cùng kết quả khi chạy 1 trang bằng try_extract hay cả kho).
"""
import hashlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup, NavigableString, Tag
from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    HUB_LINK_DENSITY, HUB_MAX_SENTENCES,
    IMAGE_ONLY_MAX_CHARS, MIN_TEXT_CHARS, CATEGORY_PRIORITY, VISION_CONCURRENCY, VISION_ENABLED, VISION_MODEL,
    VISION_CATEGORIES,
)
from app.services.data_pipeline.steps.fetcher import read_raw

logger = logging.getLogger(__name__)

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


def _drop_shared_blocks(main: Tag, code: str, apply: bool = True) -> list[tuple[str, int, str]]:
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


DOC_LINK = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)(?=$|[?#])|/content/dam/(?!.*\.(jpe?g|png|gif|svg|webp|mp4)(?=$|[?#]))",
                      re.I)


def _keep_doc_links(soup: BeautifulSoup, base_url: str) -> int:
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


def _drop_link_blocks(main: Tag, apply: bool = True) -> list[tuple[str, int, str]]:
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
    n_images = _prepare(soup)
    _keep_doc_links(soup, base_url)
    main = _pick_main(soup, code)
    _drop_shared_blocks(main, code)
    _drop_link_blocks(main)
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

def clean_and_measure(lines: list[Line], n_images: int) -> tuple[str, dict]:
    """Dòng đã tách của 1 trang → (văn bản sạch, chỉ số + lý do bỏ nếu có). Hàm thuần, không đụng DB."""
    # bỏ dòng trùng liền nhau (menu render 2 lần, tab lặp tiêu đề)
    lines = [l for i, l in enumerate(lines) if i == 0 or _key(l.text) != _key(lines[i - 1].text)]
    total, density, sentences = _metrics(lines)
    text = _render(lines)
    reason = None
    if total < IMAGE_ONLY_MAX_CHARS and n_images >= 3:
        reason = "IMAGE_ONLY"
    elif total < MIN_TEXT_CHARS:
        reason = "EMPTY"
    elif density > HUB_LINK_DENSITY and sentences < HUB_MAX_SENTENCES:
        reason = "HUB"
    elif total > 800 and len(VI_CHARS.findall(text)) < total * 0.005:
        reason = "NOT_VIETNAMESE"
    return text, {"text_len": total, "link_density": round(density, 3), "n_sentences": sentences,
                  "n_images": n_images, "reason": reason}


class Extractor:
    def __init__(self, session: Session, run_id: str | None = None, force: bool = False,
                 categories: set[str] | None = None):
        self.s, self.run_id, self.force, self.categories = session, run_id, force, categories
        self.stats: Counter = Counter()

    def _load(self, code: str) -> list[Page]:
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.html_path.is_not(None)).where(CrawlerUrl.is_active == True))  # noqa: E712
        pages = []
        for st, u in self.s.exec(q).all():
            if u.airline.code != code or (self.categories and u.category not in self.categories):
                continue
            if st.fetch_method == "pdf" or u.kind == "document":   # tài liệu tải từ bản cũ → bỏ qua
                continue
            p = Page(st, u)
            try:
                data = read_raw(st.html_path)
                p.lines, p.n_images, title = html_to_lines(data.decode("utf-8", "ignore"), code,
                                                           st.final_url or u.url)
                if title and not u.title:
                    u.title = re.sub(r"\s*[|–-]\s*(Bamboo Airways|Vietjet Air|Vietnam Airlines).*$", "", title)
                    self.s.add(u)
            except Exception as e:  # noqa: BLE001
                p.error = f"{e.__class__.__name__}: {e}"
            pages.append(p)
        return pages

    def _vision(self, code: str, results: list) -> list:
        """IMAGE_ONLY + loại trong VISION_CATEGORIES + sẽ được ghi → chép chữ từ ảnh nội dung bằng LLM thị giác."""
        import asyncio

        from app.services.data_pipeline.steps.vision import content_image_urls, transcribe
        todo = [i for i, (p, text, info) in enumerate(results)
                if info.get("reason") == "IMAGE_ONLY" and p.url.category in VISION_CATEGORIES and self._should_write(p.staging)]
        if not todo:
            return results
        logger.info("[extract] %s: %d trang chỉ có ảnh → đọc ảnh bằng %s", code, len(todo), VISION_MODEL)
        sem = asyncio.Semaphore(VISION_CONCURRENCY)

        async def one(i):
            p = results[i][0]
            async with sem:
                html = read_raw(p.staging.html_path).decode("utf-8", "ignore")
                base = p.staging.final_url or p.url.url
                urls = content_image_urls(html, code, base)
                return i, await transcribe(urls, p.url.title or "", base)

        async def run_all():
            return await asyncio.gather(*(one(i) for i in todo), return_exceptions=True)

        out = list(results)
        for res in asyncio.run(run_all()):
            if isinstance(res, Exception):
                logger.warning("[extract] đọc ảnh lỗi: %s", res)
                continue
            i, (text, tokens, n_img) = res
            p, _, info = out[i]
            self.stats["vision_tokens"] += tokens
            if text:
                lines = [l for l in text.splitlines() if l.strip()]
                out[i] = (p, text, {**info, "reason": None, "text_len": len(text), "n_sentences": len(lines)})
                self.stats["vision_pages"] += 1
                logger.info("[extract] đọc ảnh ✓ %s — %d ảnh, %d ký tự, %d token", p.url.url, n_img, len(text), tokens)
            else:
                logger.info("[extract] đọc ảnh: không có thông tin — %s (%d ảnh)", p.url.url, n_img)
        return out

    def _should_write(self, st: CrawlerStaging) -> bool:
        if self.force:
            return True
        return st.status == "FETCHED" or (st.status == "ERROR" and st.error_stage == "extract")

    def run(self, codes: list[str]) -> dict:
        for code in codes:
            pages = self._load(code)
            logger.info("[extract] %s: %d trang", code, len(pages))
            results = []
            for p in pages:
                if p.error:
                    results.append((p, None, {}))
                    continue
                text, info = clean_and_measure(p.lines, p.n_images)
                results.append((p, text, info))

            # trang chỉ có ảnh ở loại quan trọng → đọc chữ trong ảnh (vision.py)
            if VISION_ENABLED:
                results = self._vision(code, results)

            # trùng nội dung: giữ bản có loại ưu tiên cao nhất / URL ngắn nhất
            groups: dict[str, list] = {}
            for p, text, info in results:
                if text and not info.get("reason"):
                    h = hashlib.sha256(_key(text).encode()).hexdigest()
                    info["hash"] = h
                    groups.setdefault(h, []).append(p)
            canonical = {h: min(ps, key=lambda p: (CATEGORY_PRIORITY.get(p.url.category, 9), len(p.url.url), p.url.id))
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