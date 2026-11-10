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
Mỗi trang xử lý độc lập (cùng kết quả khi chạy 1 trang bằng try_extract hay cả kho).
"""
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
from app.services.data_pipeline.parsing import Line, html_to_lines, line_key
from app.services.data_pipeline.storage import read_raw

logger = logging.getLogger(__name__)

SENT_SPLIT = re.compile(r"(?<=[.!?;:])\s+")
VI_CHARS = re.compile(r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]", re.I)


@dataclass
class Page:
    staging: CrawlerStaging
    url: CrawlerUrl
    lines: list[Line] = field(default_factory=list)
    n_images: int = 0
    error: str | None = None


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
    lines = [l for i, l in enumerate(lines) if i == 0 or line_key(l.text) != line_key(lines[i - 1].text)]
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
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        self.s, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories     # None = mọi category (cả promotion)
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

    def run(self) -> dict:
        for code in self.codes:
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
                    h = hashlib.sha256(line_key(text).encode()).hexdigest()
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
                    h = info.get("hash") or hashlib.sha256(line_key(text or "").encode()).hexdigest()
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