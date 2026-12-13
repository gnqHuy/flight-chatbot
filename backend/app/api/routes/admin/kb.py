"""
Tab Kho tri thức — URL, trace từng URL, sửa text tay, chạy lại, hàng chờ xem lại. Prefix /api/v1/admin/kb.

Mọi thao tác CHẠY LẠI đi qua hàng đợi pipeline (đợt 1): chỉ ghi dòng QUEUED, worker chạy; đang có run khác → 409.
Quyền admin gắn ở router gốc (routes/admin/__init__.py); thao tác ghi gọi audit().
Đọc / ghi: crawler_urls, crawler_staging, kb_chunks (meta), pipeline_runs, audit_logs (+ Qdrant payload khi tắt URL).
Đọc Qdrant: payload 1 chunk theo id (trang trace hội thoại).
"""
import logging
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, select

from app.api.permissions import AdminUser
from app.api.routes.admin.pipeline import enqueue_or_409
from app.core.enums import UrlCategory
from app.database.database import get_session
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.services.admin import kb as kb_queries
from app.services.admin.audit import audit
from app.services.data_pipeline import runs, storage
from app.services.data_pipeline.config import kb_rerun_enabled
from app.services.data_pipeline.promo import sync as promo_sync
from app.services.data_pipeline.inspect import UrlTrace, trace_url

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/kb")
DB = Annotated[Session, Depends(get_session)]

URLS_DEFAULT_SIZE, URLS_MAX_SIZE = 50, 200
MANUAL_TEXT_MAX_CHARS = 200_000          # text tay dài hơn trang thật dài nhất nhiều lần → chặn dán nhầm cả file


# ── body ──────────────────────────────────────────────────────────────────────────────────────────────────────

class AddUrlsRequest(BaseModel):
    """Body thêm URL vào kho tri thức."""
    airline_code: str
    urls: list[str] = Field(min_length=1)
    category: UrlCategory = UrlCategory.POLICY


class UrlPatch(BaseModel):
    """Body bật / tắt URL hoặc đổi loại trang."""
    is_active: Optional[bool] = None
    category: Optional[UrlCategory] = None


class RerunRequest(BaseModel):
    """Bước bắt đầu khi chạy lại một URL."""
    from_stage: Literal["fetch", "extract", "format", "chunk"]


class ManualText(BaseModel):
    """Nội dung nhập tay thay cho trang tải về."""
    text: str = Field(min_length=1, max_length=MANUAL_TEXT_MAX_CHARS)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        """Từ chối nội dung chỉ có khoảng trắng."""
        if not text.strip():
            raise ValueError("text rỗng")
        return text


# ── xem ───────────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/urls")
def list_urls(db: DB, airline: Optional[str] = None, category: Optional[str] = None,
              status_filter: Annotated[Optional[str], Query(alias="status",
                                                            description="trạng thái staging, NONE = chưa tải")] = None,
              reason: Optional[str] = None, active: Optional[bool] = None, locked: Optional[bool] = None,
              q: Optional[str] = None,
              page: Annotated[int, Query(ge=1)] = 1,
              size: Annotated[int, Query(ge=1, le=URLS_MAX_SIZE)] = URLS_DEFAULT_SIZE):
    """Danh sách URL của kho tri thức kèm trạng thái pipeline, có lọc và phân trang."""
    filters = kb_queries.UrlFilters(airline=airline, category=category, status=status_filter, reason=reason,
                                    active=active, locked=locked, q=q)
    items, total = kb_queries.list_urls(db, filters, page, size)
    return {"items": items, "total": total, "page": page, "size": size}


@router.get("/urls/{url_id}")
def get_url_trace(url_id: int, db: DB):
    """Toàn bộ dữ liệu của một URL qua các bước pipeline."""
    trace = trace_url(db, url_id)
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có URL này")
    return _trace_json(trace)


@router.get("/chunks/{chunk_id}")
def get_chunk(chunk_id: UUID):
    """Payload 1 chunk trong Qdrant (nội dung + metadata) — bấm 1 dòng "Nguồn tri thức đã truy xuất" ở trace.

    id point = uuid5 chunk_id (indexer) nên kiểu UUID: id sai định dạng → 422 thay vì lỗi từ Qdrant.
    """
    try:
        payload = kb_queries.chunk_payload(str(chunk_id))
    except Exception as error:     # Qdrant tắt / mất kết nối: báo rõ cho trang admin thay vì 500 chung chung
        logger.warning("Không đọc được chunk %s từ Qdrant: %s", chunk_id, error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Không đọc được Qdrant") from error
    if payload is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chunk không còn trong kho (có thể đã index lại)")
    return {"chunk_id": str(chunk_id), "collection": kb_queries.COLLECTION_NAME, "payload": payload}


@router.get("/review-queue")
def review_queue(db: DB):
    """Các trang NEEDS_REVIEW, nhóm theo lý do."""
    groups = kb_queries.review_queue(db)
    return {"groups": groups, "total": sum(group["count"] for group in groups)}


# ── sửa URL ───────────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/urls", status_code=status.HTTP_201_CREATED)
def add_urls(body: AddUrlsRequest, db: DB, user: AdminUser):
    """Thêm URL mới vào kho tri thức, bỏ qua URL trùng."""
    _require_kb_edit(body.category.value)
    try:
        result = storage.add_urls(db, body.airline_code, body.urls, body.category.value)
    except storage.UnknownAirlineError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    audit(db, user.id, "kb.url.add", target=body.airline_code.upper(), added=result.added, ids=result.ids,
          category=body.category.value)
    return {"added": result.added, "skipped": result.skipped, "ids": result.ids}


@router.patch("/urls/{url_id}")
def patch_url(url_id: int, body: UrlPatch, db: DB, user: AdminUser):
    """Bật / tắt URL hoặc đổi loại trang, đồng bộ trạng thái ẩn chunk."""
    url_row = _get_url_or_404(db, url_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Không có trường nào để sửa")
    if "category" in changes:           # đổi category chỉ có tác dụng khi chạy lại từ chunk → khoá cùng chạy lại
        _require_kb_edit(None)
    before = {"is_active": url_row.is_active, "category": url_row.category}
    if "category" in changes:
        url_row.category = changes["category"].value
    if "is_active" in changes:
        url_row.is_active = changes["is_active"]
    db.add(url_row)
    db.commit()
    qdrant_synced = None
    if "is_active" in changes:          # tắt URL → chatbot không dùng chunk của nó nữa (không xoá dữ liệu)
        qdrant_synced = promo_sync.update_url_payload(db, url_id, {"hidden": _url_hidden(db, url_row)})
    audit(db, user.id, "kb.url.update", target=str(url_id), before=before,
          after={"is_active": url_row.is_active, "category": url_row.category})
    note = "Đổi category: chạy lại từ chunk để chunk / Qdrant mang category mới." if "category" in changes else None
    return {"id": url_id, "is_active": url_row.is_active, "category": url_row.category,
            "qdrant_synced": qdrant_synced, "note": note}


@router.put("/urls/{url_id}/manual-text")
def put_manual_text(url_id: int, body: ManualText, db: DB, user: AdminUser):
    """Ghi nội dung nhập tay cho URL và khoá URL khỏi fetch / extract."""
    url_row = _get_url_or_404(db, url_id)
    _require_kb_edit(url_row.category)
    staging = storage.write_manual_text(db, url_row, body.text, user_id=user.id)
    db.commit()
    audit(db, user.id, "kb.url.manual_text", target=str(url_id), text_len=len(body.text))
    return {"id": url_id, "status": staging.status, "locked": staging.locked, "text_len": staging.text_len,
            "hint": "Chạy lại từ format (POST /urls/{id}/rerun {from_stage: format}) để nạp nội dung mới."}


@router.post("/urls/{url_id}/unlock")
def unlock_url(url_id: int, db: DB, user: AdminUser):
    """Bỏ khoá nội dung nhập tay của URL."""
    url_row = _get_url_or_404(db, url_id)
    _require_kb_edit(url_row.category)
    if url_row.staging is None or not url_row.staging.locked:
        raise HTTPException(status.HTTP_409_CONFLICT, "URL này không bị khoá")
    storage.unlock(url_row.staging)
    db.add(url_row.staging)
    db.commit()
    audit(db, user.id, "kb.url.unlock", target=str(url_id))
    return {"id": url_id, "locked": False}


@router.post("/urls/{url_id}/rerun", status_code=status.HTTP_201_CREATED)
def rerun_url(url_id: int, body: RerunRequest, db: DB, user: AdminUser):
    """Xếp hàng chạy lại pipeline cho một URL từ bước chỉ định."""
    url_row = _get_url_or_404(db, url_id)
    return enqueue_or_409(db, user, storage.rerun_params(url_row, body.from_stage), action="kb.url.rerun",
                          target=str(url_id))


@router.post("/urls/{url_id}/approve-review", status_code=status.HTTP_201_CREATED)
def approve_review(url_id: int, db: DB, user: AdminUser):
    """Duyệt trang NEEDS_REVIEW và xếp hàng chunk + index trang đó."""
    url_row = _get_url_or_404(db, url_id)
    if url_row.staging is None or url_row.staging.status != "NEEDS_REVIEW":
        raise HTTPException(status.HTTP_409_CONFLICT, "URL này không ở trạng thái NEEDS_REVIEW")
    return enqueue_or_409(db, user, storage.approve_review_params(url_row), action="kb.url.approve_review",
                          target=str(url_id))


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _require_kb_edit(category: str | None) -> None:
    """Thêm URL / text tay / mở khoá / đổi category chỉ có tác dụng khi chạy lại pipeline → khoá cùng chạy lại
    (config.kb_rerun_enabled), trừ URL khuyến mãi (category=None: luôn khoá khi đang khoá)."""
    if kb_rerun_enabled() or category == runs.PROMOTION_CATEGORY:
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, runs.BLOCKED_MESSAGE)


def _get_url_or_404(db: Session, url_id: int) -> CrawlerUrl:
    """Lấy URL theo id hoặc trả 404."""
    url_row = db.get(CrawlerUrl, url_id)
    if url_row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có URL này")
    return url_row


def _url_hidden(db: Session, url_row: CrawlerUrl) -> bool:
    """URL có đang bị ẩn khỏi kết quả truy xuất không."""
    promo = db.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_row.id)).first()
    return promo_sync.is_hidden(url_row.is_active, bool(promo and promo.hidden))


def _trace_json(trace: UrlTrace) -> dict:
    """Đổi dữ liệu trace của một URL thành JSON cho trang admin."""
    url_row, staging, review = trace.url_row, trace.staging, trace.review
    return {
        "url": {"id": url_row.id, "url": url_row.url, "title": url_row.title, "category": url_row.category,
                "kind": url_row.kind, "is_active": url_row.is_active,
                "airline": url_row.airline.code if url_row.airline else None},
        "staging": staging.model_dump(exclude={"extracted_text", "formatted"}) if staging else None,
        "raw_html": {"source_url": url_row.url, "path": trace.raw.path, "html": trace.raw.html,
                     "size": trace.raw.size, "truncated": trace.raw.truncated, "error": trace.raw.error},
        "extracted_text": staging.extracted_text if staging else None,
        "formatted": staging.formatted if staging else None,
        "review": None if review is None else {
            "issues": review.issues, "saved_issues": review.saved_issues, "prompt": review.prompt,
            "src_len": review.src_len, "out_len": review.out_len, "length_ratio": review.length_ratio,
            "is_substantive": review.is_substantive, "lost_lines": review.lost_lines},
        "chunks": [{"id": str(chunk.id), "chunk_index": chunk.chunk_index, "section_path": chunk.section_path,
                    "text": chunk.text, "embed_text": chunk.embed_text, "valid_until": chunk.valid_until,
                    "hidden": bool(chunk.meta.get("hidden")), "indexed_at": chunk.indexed_at}
                   for chunk in trace.chunks],
        "promotion": trace.promotion.model_dump() if trace.promotion else None,
        "events": [{"id": event.id, "run_id": event.run_id, "ts": event.ts, "level": event.level,
                    "stage": event.stage, "message": event.message} for event in trace.events],
    }
