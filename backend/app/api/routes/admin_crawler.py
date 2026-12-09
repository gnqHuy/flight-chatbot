"""Thêm URL thủ công vào crawler_urls (ngoài danh sách tự tìm) — route cũ, giữ cho client đang dùng.

Dùng chung hàm với POST /admin/kb/urls (data_pipeline/storage.add_urls). Trường `tier` của request giờ là category
(cột crawler_urls.tier đã đổi tên thành category).
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from app.database.database import get_session
from app.schemas.crawler import BulkUrlCreateRequest
from app.services.data_pipeline import runs, storage
from app.services.data_pipeline.config import kb_rerun_enabled

router = APIRouter(prefix="/urls", tags=["Crawler Urls"])


@router.post("/bulk")
def add_crawler_urls_bulk(request: BulkUrlCreateRequest, session: Session = Depends(get_session)):
    """Thêm nhiều URL cho một hãng, bỏ qua URL trùng."""
    # khoá cùng chạy lại pipeline (như POST /admin/kb/urls): URL mới chỉ vào kho khi chạy pipeline
    if not kb_rerun_enabled() and request.tier.value != runs.PROMOTION_CATEGORY:
        raise HTTPException(status_code=403, detail=runs.BLOCKED_MESSAGE)
    try:
        result = storage.add_urls(session, request.airline_code, request.urls, request.tier.value)
    except storage.UnknownAirlineError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"status": "success",
            "message": f"Đã thêm {result.added} link. Bỏ qua {result.skipped} link trùng.",
            "data": {"added": result.added, "skipped": result.skipped}}
