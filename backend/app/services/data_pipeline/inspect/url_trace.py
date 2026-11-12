"""
"Trace" 1 URL qua mọi bước pipeline cho trang admin (CHỈ ĐỌC): HTML gốc → text extract → JSON format →
các chunk → dòng flight_promotions → log pipeline_events nhắc tới URL.

Phân tích "vì sao NEEDS_REVIEW" dùng lại inspect/pages.review (cùng logic với `inspect page`).
Đọc: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_events + file HTML gốc (.gz).
"""
from dataclasses import dataclass, field

from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.database.models.pipeline_run import PipelineEvent
from app.services.data_pipeline.inspect.pages import PageReview, review
from app.services.data_pipeline.storage import read_raw

RAW_HTML_MAX_BYTES = 200_000       # HTML trang hãng có thể vài MB → trả tối đa ~200 KB cho trình duyệt
EVENTS_LIMIT = 50                  # số log gần nhất nhắc tới URL


@dataclass
class RawHtml:
    path: str | None
    html: str | None               # đã giải nén, cắt RAW_HTML_MAX_BYTES
    size: int                      # số byte thật của file (sau giải nén)
    truncated: bool
    error: str | None = None       # không đọc được file (đã xoá / đổi máy…)


@dataclass
class UrlTrace:
    url_row: CrawlerUrl
    staging: CrawlerStaging | None
    raw: RawHtml
    review: PageReview | None                  # chỉ khi đã có kết quả format
    chunks: list[KbChunk]
    promotion: FlightPromotion | None
    events: list[PipelineEvent] = field(default_factory=list)


def trace_url(session: Session, url_id: int) -> UrlTrace | None:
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
