"""Số liệu báo cáo pipeline (chỉ đọc DB). Định dạng in: render.report_text."""
from dataclasses import dataclass

from sqlalchemy import func
from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.kb_chunk import KbChunk


@dataclass
class ReportData:
    rows: list[tuple[str, str | None, str | None, int]]   # (category, status, skip_reason, số URL) — URL đang bật
    n_chunks: int
    n_indexed: int
    tokens: int
    needs_review: list[tuple[str, dict | None]]            # (url, validation)
    errors: list[tuple[str, str | None, str | None]]       # (url, error_stage, error_message)


def build_report(s: Session) -> ReportData:
    rows = s.exec(select(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason, func.count())
                  .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id, isouter=True)
                  .where(CrawlerUrl.is_active == True)  # noqa: E712
                  .group_by(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason)).all()
    n_chunks = s.exec(select(func.count()).select_from(KbChunk)).one()
    n_idx = s.exec(select(func.count()).select_from(KbChunk).where(KbChunk.indexed_at.is_not(None))).one()
    tokens = s.exec(select(func.coalesce(func.sum(CrawlerStaging.tokens_used), 0))).one()
    review = s.exec(select(CrawlerUrl.url, CrawlerStaging.validation).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "NEEDS_REVIEW")
        .where(CrawlerUrl.is_active == True)).all()  # noqa: E712
    errors = s.exec(select(CrawlerUrl.url, CrawlerStaging.error_stage, CrawlerStaging.error_message).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "ERROR")).all()
    return ReportData(rows=sorted((tuple(r) for r in rows), key=lambda r: (r[0], str(r[1]), str(r[2]))),
                      n_chunks=n_chunks, n_indexed=n_idx, tokens=tokens,
                      needs_review=[tuple(r) for r in review], errors=[tuple(r) for r in errors])
