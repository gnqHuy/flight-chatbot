"""
Chunk nào chatbot KHÔNG được thấy, và cập nhật ngay payload Qdrant khi admin đổi (không chờ chạy lại index).

Luật: chunk ẩn khi URL bị tắt (crawler_urls.is_active = false) HOẶC khuyến mãi của URL bị ẩn
(flight_promotions.hidden). Ghi ở 2 nơi:
  - kb_chunks.meta["hidden"]  → lần index sau (kể cả --force) vẫn mang cờ này lên Qdrant;
  - payload Qdrant "hidden"   → kb_search lọc must_not hidden = true.
Chunk chưa từng có cờ (dữ liệu cũ) → không có key "hidden" → vẫn hiện như trước.
Đọc / ghi: kb_chunks (meta), Qdrant (set_payload theo url_id).
"""
import logging

from sqlmodel import Session, select

from app.database.models.kb_chunk import KbChunk

logger = logging.getLogger(__name__)


def is_hidden(url_is_active: bool, promo_hidden: bool) -> bool:
    return (not url_is_active) or promo_hidden


def update_url_payload(session: Session, url_id: int, payload: dict) -> bool:
    """Gộp `payload` vào meta mọi chunk của URL (commit) + set_payload trên Qdrant.
    Trả False nếu Qdrant lỗi / chưa chạy (DB vẫn đã cập nhật — chạy lại index của URL sẽ đẩy lên)."""
    for chunk in session.exec(select(KbChunk).where(KbChunk.url_id == url_id)).all():
        chunk.meta = {**chunk.meta, **payload}           # gán dict mới: SQLAlchemy mới thấy JSONB đổi
        session.add(chunk)
    session.commit()
    try:
        set_qdrant_payload(url_id, payload)
    except Exception as e:  # noqa: BLE001
        logger.warning("Không cập nhật được payload Qdrant của url_id=%s: %s", url_id, e)
        return False
    return True


def set_qdrant_payload(url_id: int, payload: dict) -> None:
    # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi admin ẩn / sửa
    from qdrant_client import models

    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
    url_filter = models.Filter(must=[models.FieldCondition(key="url_id", match=models.MatchValue(value=url_id))])
    get_client().set_payload(COLLECTION_NAME, payload=payload, points=models.FilterSelector(filter=url_filter))
