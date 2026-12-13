"""
Truy vấn cho tab Kho tri thức của admin (CHỈ ĐỌC): danh sách URL kèm trạng thái pipeline, hàng chờ xem lại,
payload 1 chunk (trace hội thoại → bấm 1 dòng "Nguồn tri thức đã truy xuất").
Đọc: crawler_urls, airlines, crawler_staging, kb_chunks; Qdrant (kho chatbot đang đọc — alias KB_COLLECTION).
"""
from dataclasses import dataclass

from sqlalchemy import func, or_
from sqlmodel import Session, select

from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.kb_chunk import KbChunk

NO_STAGING = "NONE"                 # lọc status=NONE: URL chưa tải lần nào (chưa có crawler_staging)
# Lý do cần người xem: trang bị đánh dấu nghi sai, hoặc bị bỏ mà có thể nội dung vẫn đáng nạp.
# Không gồm DUPLICATE (đã có bản gốc) và EXPIRED (khuyến mãi hết hạn) — bỏ là đúng.
REVIEW_SKIP_REASONS = ("IMAGE_ONLY", "EMPTY", "HUB", "LLM_EMPTY", "NOT_VIETNAMESE")
REVIEW_ITEMS_PER_GROUP = 200


@dataclass
class UrlFilters:
    """Điều kiện lọc danh sách URL của kho tri thức."""
    airline: str | None = None
    category: str | None = None
    status: str | None = None        # crawler_staging.status, hoặc NO_STAGING
    reason: str | None = None        # crawler_staging.skip_reason
    active: bool | None = None
    locked: bool | None = None       # đã sửa text tay (crawler_staging.locked)
    q: str | None = None             # tìm trong url / tiêu đề


def list_urls(session: Session, filters: UrlFilters, page: int, size: int) -> tuple[list[dict], int]:
    """Trả (các dòng của trang `page`, tổng số dòng khớp bộ lọc)."""
    query = _filtered(_url_rows_query(), filters)
    total = session.exec(select(func.count()).select_from(query.subquery())).one()
    rows = session.exec(query.order_by(CrawlerUrl.id).offset((page - 1) * size).limit(size)).all()
    return [_url_row_json(*row) for row in rows], total


def review_queue(session: Session) -> list[dict]:
    """URL đang bật cần người xem, nhóm theo lý do: NEEDS_REVIEW, ERROR, các lý do bỏ trong REVIEW_SKIP_REASONS."""
    needs_review = CrawlerStaging.status.in_(["NEEDS_REVIEW", "ERROR"])
    skipped = (CrawlerStaging.status == "SKIPPED") & CrawlerStaging.skip_reason.in_(REVIEW_SKIP_REASONS)
    query = (_url_rows_query().where(CrawlerUrl.is_active == True)  # noqa: E712
             .where(or_(needs_review, skipped)).order_by(CrawlerUrl.id))
    groups: dict[str, list[dict]] = {}
    for row in session.exec(query).all():
        item = _url_row_json(*row)
        groups.setdefault(_review_reason(row[2]), []).append(item)
    return [{"reason": reason, "count": len(items), "items": items[:REVIEW_ITEMS_PER_GROUP]}
            for reason, items in sorted(groups.items(), key=lambda group: -len(group[1]))]


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _url_rows_query():
    """Câu truy vấn URL kèm mã hãng, staging và số chunk."""
    chunk_counts = (select(KbChunk.url_id, func.count().label("n_chunks"))
                    .group_by(KbChunk.url_id).subquery())
    return (select(CrawlerUrl, Airline.code, CrawlerStaging, chunk_counts.c.n_chunks)
            .join(Airline, Airline.id == CrawlerUrl.airline_id)
            .outerjoin(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id)
            .outerjoin(chunk_counts, chunk_counts.c.url_id == CrawlerUrl.id))


def _filtered(query, filters: UrlFilters):
    """Thêm điều kiện lọc theo hãng, loại trang, trạng thái, lý do, khoá, từ khoá."""
    if filters.airline:
        query = query.where(Airline.code == filters.airline.upper())
    if filters.category:
        query = query.where(CrawlerUrl.category == filters.category)
    if filters.status == NO_STAGING:
        query = query.where(CrawlerStaging.id.is_(None))
    elif filters.status:
        query = query.where(CrawlerStaging.status == filters.status)
    if filters.reason:
        query = query.where(CrawlerStaging.skip_reason == filters.reason)
    if filters.active is not None:
        query = query.where(CrawlerUrl.is_active == filters.active)
    if filters.locked is True:
        query = query.where(CrawlerStaging.locked == True)  # noqa: E712
    elif filters.locked is False:
        query = query.where(or_(CrawlerStaging.id.is_(None), CrawlerStaging.locked == False))  # noqa: E712
    if filters.q:
        pattern = f"%{filters.q}%"
        query = query.where(or_(CrawlerUrl.url.ilike(pattern), CrawlerUrl.title.ilike(pattern)))
    return query


def _review_reason(staging: CrawlerStaging) -> str:
    """Lý do để nhóm trang trong hàng chờ duyệt."""
    if staging.status == "SKIPPED":
        return staging.skip_reason
    if staging.status == "ERROR":
        return f"ERROR_{(staging.error_stage or 'unknown').upper()}"
    return staging.status


def _url_row_json(url_row: CrawlerUrl, airline_code: str, staging: CrawlerStaging | None,
                  n_chunks: int | None) -> dict:
    """Một URL kèm trạng thái pipeline dạng JSON cho trang admin."""
    return {"id": url_row.id, "url": url_row.url, "title": url_row.title, "airline": airline_code,
            "category": url_row.category, "kind": url_row.kind, "is_active": url_row.is_active,
            "status": staging.status if staging else None,
            "skip_reason": staging.skip_reason if staging else None,
            "error_stage": staging.error_stage if staging else None,
            "text_len": staging.text_len if staging else None,
            "n_chunks": n_chunks or 0,
            "locked": bool(staging and staging.locked),
            "updated_at": staging.updated_at if staging else url_row.updated_at}


def chunk_payload(chunk_id: str) -> dict | None:
    """Payload hiện tại của 1 point Qdrant (id point = chunk_id ghi trong trace). Không còn trong kho → None.

    Đọc bản ĐANG có trong kho, không phải bản lúc lượt chat chạy: trace chỉ lưu id + điểm, không lưu nội dung.
    """
    points = get_client().retrieve(COLLECTION_NAME, ids=[chunk_id], with_payload=True, with_vectors=False)
    return points[0].payload if points else None
