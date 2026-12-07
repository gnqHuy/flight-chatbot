"""
Số liệu báo cáo pipeline cho trang admin (GET /admin/pipeline/report). CHỈ ĐỌC DB:
crawler_urls + crawler_staging (trạng thái từng URL đang bật), kb_chunks (số chunk / đã nạp Qdrant).
"""
from dataclasses import dataclass

from sqlalchemy import func
from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.kb_chunk import KbChunk


@dataclass
class ReportData:
    """Số liệu báo cáo trạng thái kho tri thức cho trang admin."""
    rows: list[tuple[str, str | None, str | None, int]]   # (category, status, skip_reason, số URL) — URL đang bật
    n_chunks: int
    n_indexed: int
    tokens: int
    needs_review: list[tuple[str, dict | None]]            # (url, validation)
    errors: list[tuple[str, str | None, str | None]]       # (url, error_stage, error_message)


def build_report(session: Session) -> ReportData:
    """Đếm URL theo trạng thái, số chunk, token, trang cần duyệt và trang lỗi."""
    return ReportData(
        rows=_status_counts(session),
        n_chunks=session.exec(select(func.count()).select_from(KbChunk)).one(),
        n_indexed=session.exec(select(func.count()).select_from(KbChunk)
                               .where(KbChunk.indexed_at.is_not(None))).one(),
        tokens=session.exec(select(func.coalesce(func.sum(CrawlerStaging.tokens_used), 0))).one(),
        needs_review=_needs_review_pages(session),
        errors=_error_pages(session),
    )


def _status_counts(session: Session) -> list[tuple[str, str | None, str | None, int]]:
    """Số URL đang bật theo (loại, trạng thái, lý do bỏ); URL chưa có staging → status None ("chưa tải")."""
    query = (select(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason, func.count())
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id, isouter=True)
             .where(CrawlerUrl.is_active == True)  # noqa: E712
             .group_by(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason))
    rows = [tuple(row) for row in session.exec(query).all()]
    # str(): status / reason có thể là None → so sánh được với chuỗi
    return sorted(rows, key=lambda row: (row[0], str(row[1]), str(row[2])))


def _needs_review_pages(session: Session) -> list[tuple[str, dict | None]]:
    """Các trang đang bật ở trạng thái NEEDS_REVIEW."""
    query = (select(CrawlerUrl.url, CrawlerStaging.validation)
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status == "NEEDS_REVIEW")
             .where(CrawlerUrl.is_active == True))  # noqa: E712
    return [tuple(row) for row in session.exec(query).all()]


def _error_pages(session: Session) -> list[tuple[str, str | None, str | None]]:
    """Các trang lỗi kèm bước và thông báo lỗi."""
    query = (select(CrawlerUrl.url, CrawlerStaging.error_stage, CrawlerStaging.error_message)
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status == "ERROR"))
    return [tuple(row) for row in session.exec(query).all()]
