"""
Bước 6 — kb_chunks → Qdrant (vector dense + sparse), đánh dấu INDEXED.

- Xoá point cũ của các URL được nạp lại trước khi upsert (số chunk có thể đổi) → không còn chunk mồ côi.
- Chunk đã hết hạn (khuyến mãi/thông báo có valid_until < hôm nay) không nạp; point hết hạn cũ bị dọn.
- ID point = kb_chunks.id (uuid5 theo url + thứ tự) → chạy lại không sinh bản trùng.
Đọc: kb_chunks (chưa nạp, hoặc tất cả khi force). Ghi: Qdrant, kb_chunks.indexed_at / embed_model,
crawler_staging (INDEXED / SKIPPED EXPIRED).
"""
import logging
from datetime import datetime, timezone

from qdrant_client import models
from sqlmodel import Session, select, update

# embed_documents gọi qua tên trong module này: test thay indexer.embed_documents bằng hàm giả
from app.ai_orchestrator.rag.embeddings import EMBED_MODEL_NAME, embed_documents
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE, ensure_collection, get_client
from app.ai_orchestrator.rag.sparse import avg_len, doc_sparse
from app.core.constants import now
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.config import EMBED_BATCH, NO_EXPIRY
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline import runs

logger = logging.getLogger(__name__)

DELETE_BATCH_URLS = 200              # xoá point cũ: mỗi lệnh delete lọc tối đa 200 url_id
PROGRESS_EVERY_BATCHES = 20


def today_int() -> int:
    """Ngày hôm nay dạng số YYYYMMDD."""
    return int(now().strftime("%Y%m%d"))


class Indexer:
    """Bước index: embed chunk và nạp vào Qdrant (dense + sparse BM25)."""
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        """Nhận tham số lần chạy."""
        self.session, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories       # None = mọi category
        self.url_ids = opts.url_ids                                     # None = mọi URL
        self.stats = {"chunks": 0, "skipped_expired": 0, "pages": 0, "pruned_expired": 0}

    def run(self) -> dict:
        """Xoá point hết hạn và point cũ của trang nạp lại, rồi nạp chunk còn hiệu lực."""
        client = get_client()
        ensure_collection(client)
        today = today_int()
        self._prune_expired_points(client, today)

        chunks = self._chunks_to_index()
        live = [chunk for chunk in chunks if chunk.meta.get("valid_until_int", NO_EXPIRY) >= today]
        self.stats["skipped_expired"] = len(chunks) - len(live)
        url_ids = sorted({chunk.url_id for chunk in chunks})
        logger.info("[index] %d chunk cần nạp (%d trang), bỏ %d chunk đã hết hạn",
                    len(live), len(url_ids), self.stats["skipped_expired"])

        _delete_points_of_urls(client, url_ids)       # xoá point cũ của các trang nạp lại
        stamp = datetime.now(timezone.utc)
        # ghi nhớ TRƯỚC khi nạp: sau mỗi commit object chunk hết hạn, đọc lại url_id = 1 câu SELECT / chunk
        live_url_order = [chunk.url_id for chunk in live]
        uploaded = self._upload(client, live, stamp)
        if uploaded < len(live):
            self._stop_after_cancel(url_ids, live_url_order, uploaded, stamp)      # ném RunCancelled
        self._mark_pages(url_ids, set(live_url_order), stamp)
        logger.info("[index] %s", self.stats)
        return dict(self.stats)

    def _prune_expired_points(self, client, today: int) -> None:
        """Dọn point đã hết hạn (khuyến mãi/thông báo qua hạn từ lần chạy trước)."""
        expired = models.Filter(must=[models.FieldCondition(key="valid_until_int", range=models.Range(lt=today))])
        self.stats["pruned_expired"] = client.count(COLLECTION_NAME, count_filter=expired).count
        if self.stats["pruned_expired"]:
            client.delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=expired))

    def _chunks_to_index(self) -> list[KbChunk]:
        """Các chunk cần index trong phạm vi lần chạy."""
        query = select(KbChunk).where(KbChunk.airline.in_(self.codes))
        if self.categories:
            query = query.where(KbChunk.category.in_(self.categories))
        if self.url_ids is not None:
            query = query.where(KbChunk.url_id.in_(self.url_ids))
        if not self.force:
            query = query.where(KbChunk.indexed_at.is_(None))
        return list(self.session.exec(query.order_by(KbChunk.url_id, KbChunk.chunk_index)).all())

    def _upload(self, client, live: list[KbChunk], stamp: datetime) -> int:
        """Nạp theo lô EMBED_BATCH, commit mỗi lô. Trả số chunk đã nạp (< len(live) nếu admin huỷ giữa chừng)."""
        # avgdl cho BM25: tính trên toàn bộ chunk của kho (không chỉ lô này) để trọng số ổn định
        all_texts = [chunk.embed_text for chunk in self.session.exec(select(KbChunk)).all()]
        avgdl = avg_len(all_texts or [chunk.embed_text for chunk in live])
        for start in range(0, len(live), EMBED_BATCH):
            if runs.cancel_requested(self.run_id):
                return start
            batch = live[start:start + EMBED_BATCH]
            client.upsert(COLLECTION_NAME, points=_points(batch, avgdl), wait=True)
            for chunk in batch:
                chunk.indexed_at, chunk.embed_model = stamp, EMBED_MODEL_NAME
                self.session.add(chunk)
            self.session.commit()
            self.stats["chunks"] += len(batch)
            runs.report_progress(self.run_id, "index", self.stats["chunks"], len(live))
            if (start // EMBED_BATCH) % PROGRESS_EVERY_BATCHES == 0:
                logger.info("[index] %d/%d chunk", self.stats["chunks"], len(live))
        return len(live)

    def _stop_after_cancel(self, url_ids: list[int], live_url_order: list[int], uploaded: int,
                           stamp: datetime) -> None:
        """Huỷ giữa lúc nạp: lô có thể cắt ngang 1 trang (nạp được một nửa số chunk của trang).

        Trang nạp ĐỦ → INDEXED như thường. Trang chưa đủ → xoá dấu indexed_at của MỌI chunk trong trang: lần chạy
        sau thấy trang chưa nạp → xoá point cũ của trang rồi nạp lại cả trang. Nếu để nguyên dấu (nhất là khi
        force: chunk mang dấu của lần nạp trước) thì lần sau bỏ qua trang, mà point đã bị xoá ở đầu lần này
        → trang mất khỏi Qdrant.
        live_url_order: url_id của từng chunk trong live (theo url_id, chunk_index → chunk 1 trang nằm liền nhau)."""
        not_finished = set(live_url_order[uploaded:])
        complete = set(live_url_order[:uploaded]) - not_finished
        if not_finished:
            self.session.exec(update(KbChunk).where(KbChunk.url_id.in_(not_finished)).values(indexed_at=None))
            self.session.commit()
        expired_only = set(url_ids) - set(live_url_order)          # trang chỉ còn chunk hết hạn: xử lý như thường
        self._mark_pages(sorted(complete | expired_only), complete, stamp)
        logger.info("[index] huỷ: %d trang đã nạp đủ, %d trang để lần chạy sau", len(complete), len(not_finished))
        raise runs.RunCancelled("Đã huỷ theo yêu cầu")

    def _mark_pages(self, url_ids: list[int], live_url_ids: set[int], stamp: datetime) -> None:
        """Trang có chunk còn hạn → INDEXED; mọi chunk đã hết hạn (khuyến mãi cũ) → SKIPPED EXPIRED."""
        for staging in self.session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id.in_(url_ids))).all():
            if staging.url_id in live_url_ids:
                staging.status, staging.indexed_at, staging.skip_reason = "INDEXED", stamp, None
            else:
                staging.status, staging.skip_reason = "SKIPPED", "EXPIRED"
            staging.pipeline_run_id = self.run_id or staging.pipeline_run_id
            staging.updated_at = datetime.now(timezone.utc)
            self.session.add(staging)
            self.stats["pages"] += 1
        self.session.commit()


def _points(batch: list[KbChunk], avgdl: float) -> list[models.PointStruct]:
    """Chunk → point Qdrant: vector dense (embed) + sparse (BM25), payload = meta + text + parent_text."""
    dense_vectors = embed_documents([chunk.embed_text for chunk in batch])
    points = []
    for chunk, dense in zip(batch, dense_vectors):
        indices, values = doc_sparse(chunk.embed_text, avgdl)
        payload = {**chunk.meta, "chunk_id": str(chunk.id), "text": chunk.text, "parent_text": chunk.parent_text}
        points.append(models.PointStruct(id=str(chunk.id), payload=payload, vector={
            DENSE: dense, SPARSE: models.SparseVector(indices=indices, values=values)}))
    return points


def _delete_points_of_urls(client, url_ids: list[int]) -> None:
    """Xoá mọi point Qdrant của các URL, theo lô."""
    for start in range(0, len(url_ids), DELETE_BATCH_URLS):
        url_filter = models.Filter(must=[models.FieldCondition(
            key="url_id", match=models.MatchAny(any=url_ids[start:start + DELETE_BATCH_URLS]))])
        client.delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=url_filter))
