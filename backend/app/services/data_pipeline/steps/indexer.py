"""
Bước 6 — kb_chunks → Qdrant (vector dense + sparse), đánh dấu INDEXED.

- Xoá point cũ của các URL được nạp lại trước khi upsert (số chunk có thể đổi) → không còn chunk mồ côi.
- Chunk đã hết hạn (khuyến mãi/thông báo có valid_until < hôm nay) không nạp; point hết hạn cũ bị dọn.
- ID point = kb_chunks.id (uuid5 theo url + thứ tự) → chạy lại không sinh bản trùng.
"""
import logging
from datetime import datetime, timezone

from qdrant_client import models
from sqlmodel import Session, select

from app.ai_orchestrator.rag.embeddings import EMBED_MODEL_NAME, embed_documents
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE, ensure_collection, get_client
from app.ai_orchestrator.rag.sparse import avg_len, doc_sparse
from app.core.constants import now
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.config import EMBED_BATCH
from app.services.data_pipeline.options import PipelineOptions

logger = logging.getLogger(__name__)


def today_int() -> int:
    return int(now().strftime("%Y%m%d"))


class Indexer:
    def __init__(self, session: Session, opts: PipelineOptions, run_id: str | None = None):
        self.s, self.run_id, self.codes = session, run_id, opts.airlines
        self.force, self.categories = opts.force, opts.categories       # None = mọi category
        self.stats = {"chunks": 0, "skipped_expired": 0, "pages": 0, "pruned_expired": 0}

    def run(self) -> dict:
        codes = self.codes
        client = get_client()
        ensure_collection(client)
        t = today_int()

        # dọn point đã hết hạn (khuyến mãi/thông báo qua hạn từ lần chạy trước)
        expired = models.Filter(must=[models.FieldCondition(key="valid_until_int", range=models.Range(lt=t))])
        self.stats["pruned_expired"] = client.count(COLLECTION_NAME, count_filter=expired).count
        if self.stats["pruned_expired"]:
            client.delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=expired))

        q = select(KbChunk).where(KbChunk.airline.in_(codes))
        if self.categories:
            q = q.where(KbChunk.category.in_(self.categories))
        if not self.force:
            q = q.where(KbChunk.indexed_at.is_(None))
        chunks = list(self.s.exec(q.order_by(KbChunk.url_id, KbChunk.chunk_index)).all())
        live = [c for c in chunks if c.meta.get("valid_until_int", 99991231) >= t]
        self.stats["skipped_expired"] = len(chunks) - len(live)
        url_ids = sorted({c.url_id for c in chunks})
        logger.info("[index] %d chunk cần nạp (%d trang), bỏ %d chunk đã hết hạn",
                    len(live), len(url_ids), self.stats["skipped_expired"])

        for i in range(0, len(url_ids), 200):      # xoá point cũ của các trang nạp lại
            client.delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=models.Filter(must=[
                models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids[i:i + 200]))])))

        # avgdl cho BM25: tính trên toàn bộ chunk của kho (không chỉ lô này) để trọng số ổn định
        all_texts = [c.embed_text for c in self.s.exec(select(KbChunk)).all()] or [c.embed_text for c in live]
        avgdl = avg_len(all_texts)
        stamp = datetime.now(timezone.utc)
        for i in range(0, len(live), EMBED_BATCH):
            batch = live[i:i + EMBED_BATCH]
            dense = embed_documents([c.embed_text for c in batch])
            points = []
            for c, vec in zip(batch, dense):
                idx, val = doc_sparse(c.embed_text, avgdl)
                payload = {**c.meta, "chunk_id": str(c.id), "text": c.text, "parent_text": c.parent_text}
                points.append(models.PointStruct(id=str(c.id), payload=payload, vector={
                    DENSE: vec, SPARSE: models.SparseVector(indices=idx, values=val)}))
            client.upsert(COLLECTION_NAME, points=points, wait=True)
            for c in batch:
                c.indexed_at, c.embed_model = stamp, EMBED_MODEL_NAME
                self.s.add(c)
            self.s.commit()
            self.stats["chunks"] += len(batch)
            if (i // EMBED_BATCH) % 20 == 0:
                logger.info("[index] %d/%d chunk", self.stats["chunks"], len(live))

        live_urls = {c.url_id for c in live}
        for st in self.s.exec(select(CrawlerStaging).where(CrawlerStaging.url_id.in_(url_ids))).all():
            if st.url_id in live_urls:
                st.status, st.indexed_at, st.skip_reason = "INDEXED", stamp, None
            else:                                   # mọi chunk đã hết hạn (khuyến mãi cũ) → không nạp
                st.status, st.skip_reason = "SKIPPED", "EXPIRED"
            st.pipeline_run_id = self.run_id or st.pipeline_run_id
            st.updated_at = datetime.now(timezone.utc)
            self.s.add(st)
            self.stats["pages"] += 1
        self.s.commit()
        logger.info("[index] %s", self.stats)
        return dict(self.stats)