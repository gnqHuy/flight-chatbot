"""
Soát 1 URL cho trang admin /admin/kb — CHỈ ĐỌC, trả dataclass.

    trace_url   1 URL qua mọi bước: HTML gốc → text extract → JSON format → chunk → dòng flight_promotions →
                log pipeline_events nhắc tới URL + vì sao NEEDS_REVIEW

"Vì sao NEEDS_REVIEW" (review): so văn bản extract với kết quả format — độ dài, tỉ lệ, kết quả kiểm tra (lưu trong
DB và tính lại bằng hàm hiện tại), các section và các dòng gốc có vẻ không có trong kết quả (LLM bỏ phần nào).
Đọc: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_events + file HTML gốc (.gz).
"""
from __future__ import annotations   # dataclass phía trên dùng kiểu khai báo phía dưới file

import re
from dataclasses import dataclass, field

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.database.models.pipeline_run import PipelineEvent
from app.services.data_pipeline.steps.formatter import validate
from app.services.data_pipeline.storage import read_raw

RAW_HTML_MAX_BYTES = 200_000       # HTML trang hãng có thể vài MB → trả tối đa ~200 KB cho trình duyệt
EVENTS_LIMIT = 50                  # số log gần nhất nhắc tới URL


@dataclass
class RawHtml:
    """HTML gốc đã tải của một URL (có thể bị cắt)."""
    path: str | None
    html: str | None               # đã giải nén, cắt RAW_HTML_MAX_BYTES
    size: int                      # số byte thật của file (sau giải nén)
    truncated: bool
    error: str | None = None       # không đọc được file (đã xoá / đổi máy…)


@dataclass
class UrlTrace:
    """Toàn bộ dữ liệu của một URL qua các bước pipeline."""
    url_row: CrawlerUrl
    staging: CrawlerStaging | None
    raw: RawHtml
    review: PageReview | None                  # chỉ khi đã có kết quả format
    chunks: list[KbChunk]
    promotion: FlightPromotion | None
    events: list[PipelineEvent] = field(default_factory=list)


def trace_url(session: Session, url_id: int) -> UrlTrace | None:
    """Gom dữ liệu của một URL: staging, HTML gốc, kết quả kiểm tra, chunk, khuyến mãi, log."""
    url_row = session.get(CrawlerUrl, url_id)
    if url_row is None:
        return None
    staging = url_row.staging
    chunks = session.exec(select(KbChunk).where(KbChunk.url_id == url_id).order_by(KbChunk.chunk_index)).all()
    promotion = session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_id)).first()
    return UrlTrace(url_row=url_row, staging=staging,
                    raw=read_raw_html(staging.html_path if staging else None),
                    review=review(staging, url_row) if staging and staging.formatted else None,
                    chunks=list(chunks), promotion=promotion, events=_events_about(session, url_row.url))


def read_raw_html(path: str | None) -> RawHtml:
    """Đọc HTML gốc đã nén, cắt bớt nếu quá dài."""
    if not path:
        return RawHtml(path=None, html=None, size=0, truncated=False)
    try:
        data = read_raw(path)
    except OSError as e:
        return RawHtml(path=path, html=None, size=0, truncated=False, error=f"{e.__class__.__name__}: {e}")
    cut = data[:RAW_HTML_MAX_BYTES]
    return RawHtml(path=path, html=cut.decode("utf-8", errors="replace"), size=len(data),
                   truncated=len(data) > RAW_HTML_MAX_BYTES)


def _events_about(session: Session, url: str) -> list[PipelineEvent]:
    """Log nhắc tới URL (lỗi fetch / format, kết quả ngắn…) — mới nhất trước."""
    query = (select(PipelineEvent).where(PipelineEvent.message.contains(url))
             .order_by(PipelineEvent.id.desc()).limit(EVENTS_LIMIT))
    return list(session.exec(query).all())

# ════ Vì sao trang bị NEEDS_REVIEW ════════════════════════════════════════════════════════════════════════════════════

WORD = re.compile(r"[0-9a-zà-ỹđ]{3,}")
LOST_LINE_MIN_WORDS = 6        # dòng gốc ngắn hơn (tiêu đề, nhãn) → không xét
LOST_LINE_MAX_SHARED = 0.5     # < 50% số từ của dòng gốc có trong kết quả → coi như LLM bỏ dòng đó


@dataclass
class PageReview:
    """Kết quả kiểm tra lại trang đã format: vì sao NEEDS_REVIEW."""
    url: str
    status: str
    saved_issues: list | None        # validation.issues lưu trong DB
    issues: list                     # tính lại bằng validate() hiện tại
    prompt: str | None               # PROMPT_VERSION lúc format
    src_len: int
    out_len: int
    length_ratio: float | None
    is_substantive: bool | None
    sections: list[tuple[list[str], str]]   # (path, text)
    lost_lines: list[str]            # dòng gốc có < 50% số từ xuất hiện trong kết quả


def review(staging: CrawlerStaging, url_row: CrawlerUrl) -> PageReview:
    """Kiểm tra lại trang đã format bằng validate hiện tại và tìm dòng bị mất."""
    source, doc = staging.extracted_text or "", staging.formatted or {}
    sections = doc.get("sections", [])
    output = "\n".join(section["text"] for section in sections)
    validation = validate(source, doc, staging.title or "")
    saved = staging.validation or {}
    return PageReview(url=url_row.url, status=staging.status, saved_issues=saved.get("issues"),
                      issues=validation["issues"], prompt=saved.get("prompt"), src_len=len(source),
                      out_len=len(output), length_ratio=validation["length_ratio"],
                      is_substantive=doc.get("is_substantive"),
                      sections=[(section.get("path") or [], section["text"]) for section in sections],
                      lost_lines=_lost_lines(source, output))


def _lost_lines(source: str, output: str) -> list[str]:
    """Các dòng nguồn mà phần lớn từ không còn trong kết quả format."""
    output_words = _words(output)
    lost = []
    for line in source.split("\n"):
        words = _words(line)
        if len(words) >= LOST_LINE_MIN_WORDS and len(words & output_words) / len(words) < LOST_LINE_MAX_SHARED:
            lost.append(line.strip())
    return lost


def _words(text: str) -> set[str]:
    """Tập từ viết thường của văn bản."""
    return set(WORD.findall(text.lower()))
