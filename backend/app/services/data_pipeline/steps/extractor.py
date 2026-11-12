"""
Bước 3 — Trích nội dung sạch từ HTML gốc (HTML → dòng: parsing.py; ở đây: lọc, chỉ số, ghi DB).

So với content_extractor cũ (get_text cả trang, chỉ xoá <nav>/<header>/<footer>):
  1. Chọn vùng nội dung chính (selector theo hãng → <main>/[role=main]/article → body).
  2. HTML → text có cấu trúc: "# tiêu đề", "- mục", bảng giữ NGUYÊN DÒNG "| ô | ô |" (bản cũ tách mỗi ô
     1 dòng → mất liên hệ "7 kg" thuộc hạng vé nào), nút accordion → "### câu hỏi" ngay trên câu trả lời
     (bản cũ xoá phần bị ẩn), icon ✓/✗ của VJ → [Bao gồm]/[Không bao gồm].
  3. Bỏ khối toàn link trong vùng chính (menu cạnh bên, "bài liên quan") — xem parsing.drop_link_blocks.
  4. Gắn cờ: HUB (toàn link, không có câu hoàn chỉnh), EMPTY, IMAGE_ONLY, DUPLICATE (trùng nội dung).
  5. Link tới tài liệu (PDF/Word/Excel, /content/dam/ của VN) GIỮ NGUYÊN trong nội dung dạng "tên link (URL)"
     — tài liệu không được tải/trích riêng; chatbot đưa link cho người dùng mở.
Mỗi trang xử lý độc lập (cùng kết quả khi chạy 1 trang bằng inspect extract hay cả kho).
Đọc: crawler_staging có html_path + file HTML. Ghi: crawler_staging (EXTRACTED / SKIPPED / ERROR, văn bản, chỉ số),
crawler_urls.title (nếu chưa có).
"""
import asyncio
import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import (
    HUB_LINK_DENSITY, HUB_MAX_SENTENCES,
    IMAGE_ONLY_MAX_CHARS, MIN_TEXT_CHARS, CATEGORY_PRIORITY, VISION_CONCURRENCY, VISION_ENABLED, VISION_MODEL,
    VISION_CATEGORIES,
)
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import run_control
from app.services.data_pipeline.parsing import Line, html_to_lines, line_key
from app.services.data_pipeline.steps import vision   # gọi vision.transcribe qua module: test thay hàm giả
from app.services.data_pipeline.storage import read_raw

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
REPROCESSED_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")   # đã qua extract (dùng khi --force)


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
        # huỷ / tiến độ theo HÃNG: mỗi hãng commit 1 lần ở cuối, đọc ảnh (vision) chạy song song trong hãng
        for number, code in enumerate(self.codes):
            run_control.raise_if_cancelled(self.run_id)
            self._extract_airline(code)
            run_control.report_progress(self.run_id, "extract", number + 1, len(self.codes))
        logger.info("[extract] %s", dict(self.stats))
        return dict(self.stats)

    def _extract_airline(self, code: str) -> None:
        pages = self._load(code)
        logger.info("[extract] %s: %d trang", code, len(pages))
        results = [self._measure(page) for page in pages]
        # trang chỉ có ảnh ở loại quan trọng → đọc chữ trong ảnh (vision.py)
        if VISION_ENABLED:
            self._read_images(code, results)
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
            if staging.locked:                  # admin đã sửa text tay → không extract đè (kể cả --force)
                continue
            pages.append(self._parse(Page(staging, url_row), code))
        return pages

    def _parse(self, page: Page, code: str) -> Page:
        """Đọc file HTML → dòng; lỗi ghi vào page.error. Lấy <title> làm tiêu đề URL nếu chưa có."""
        try:
            html = read_raw(page.staging.html_path).decode("utf-8", "ignore")
            page.lines, page.n_images, title = html_to_lines(html, code, page.staging.final_url or page.url_row.url)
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

    # ── đọc ảnh ───────────────────────────────────────────────────────────────────────────────────────────────

    def _read_images(self, code: str, results: list[Extraction]) -> None:
        """IMAGE_ONLY + loại trong VISION_CATEGORIES + sẽ được ghi → chép chữ từ ảnh nội dung bằng LLM thị giác."""
        todo = [result for result in results if self._needs_vision(result)]
        if not todo:
            return
        logger.info("[extract] %s: %d trang chỉ có ảnh → đọc ảnh bằng %s", code, len(todo), VISION_MODEL)
        limit = asyncio.Semaphore(VISION_CONCURRENCY)

        async def transcribe_page(result: Extraction):
            page = result.page
            async with limit:
                html = read_raw(page.staging.html_path).decode("utf-8", "ignore")
                base_url = page.staging.final_url or page.url_row.url
                image_urls = vision.content_image_urls(html, code, base_url)
                return result, await vision.transcribe(image_urls, page.url_row.title or "", base_url)

        async def transcribe_all():
            return await asyncio.gather(*(transcribe_page(result) for result in todo), return_exceptions=True)

        for outcome in asyncio.run(transcribe_all()):
            if isinstance(outcome, Exception):
                logger.warning("[extract] đọc ảnh lỗi: %s", outcome)
                continue
            result, (text, tokens, n_images) = outcome
            self._apply_image_text(result, text, tokens, n_images)

    def _needs_vision(self, result: Extraction) -> bool:
        return (result.info.get("reason") == "IMAGE_ONLY"
                and result.page.url_row.category in VISION_CATEGORIES
                and self._should_write(result.page.staging))

    def _apply_image_text(self, result: Extraction, text: str, tokens: int, n_images: int) -> None:
        """Có chữ chép từ ảnh → thay văn bản trang, bỏ lý do IMAGE_ONLY."""
        url = result.page.url_row.url
        self.stats["vision_tokens"] += tokens
        if not text:
            logger.info("[extract] đọc ảnh: không có thông tin — %s (%d ảnh)", url, n_images)
            return
        non_empty_lines = [line for line in text.splitlines() if line.strip()]
        result.text = text
        result.info = {**result.info, "reason": None, "text_len": len(text), "n_sentences": len(non_empty_lines)}
        self.stats["vision_pages"] += 1
        logger.info("[extract] đọc ảnh ✓ %s — %d ảnh, %d ký tự, %d token", url, n_images, len(text), tokens)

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
        # --force mà nội dung không đổi và trang đã đi tiếp → giữ trạng thái (không format lại tốn LLM)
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
