"""
app/services/data_pipeline/ingest/policy_ingester.py
"""
import logging
import uuid

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from qdrant_client import models
from sqlmodel import Session

from app.ai_orchestrator.rag.embeddings import embed_documents
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, ensure_collection, get_client
from app.repositories.crawler_staging_repo import CrawlerStagingRepository

logger = logging.getLogger(__name__)
NAMESPACE = uuid.UUID("6f1c2a52-6f0e-4f7e-9a3b-6c1f0d2b9e11")
AIRLINE_NAMES = {"VN": "Vietnam Airlines", "VJ": "Vietjet Air", "QH": "Bamboo Airways"}

class PolicyDBIngester:
    def __init__(self, session: Session):
        self.session = session
        self.staging_repo = CrawlerStagingRepository(session)
        self.header_splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=[("#", "h1"), ("##", "h2"), ("###", "h3")], strip_headers=False)
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1200, chunk_overlap=150, separators=["\n## ", "\n### ", "\n- ", "\n\n", "\n", ". ", " "])

    def _chunks(self, markdown: str) -> list[tuple[str, str]]:
        """Trả về [(section_path, text)]."""
        docs = self.text_splitter.split_documents(self.header_splitter.split_text(markdown))
        out = []
        for d in docs:
            text = d.page_content.strip()
            if len(text) < 40:
                continue
            section = " > ".join(d.metadata[k] for k in ("h1", "h2", "h3") if d.metadata.get(k))
            out.append((section, text))
        return out

    def ingest_to_vector_db(self, run_id: str | None = None) -> int:
        ensure_collection()
        client = get_client()
        total = 0
        for task in self.staging_repo.get_formatted_tasks(pipeline_run_id=run_id) or []:
            meta = task.metadata_dict or {}
            url, airline = meta.get("source_url", ""), meta.get("airline", "UNKNOWN")
            chunks = self._chunks(task.markdown_content or "")
            if not chunks:
                continue
            header = f"[{AIRLINE_NAMES.get(airline, airline)} | {meta.get('category', '')}]"
            texts = [f"{header} {section}\n{text}" if section else f"{header}\n{text}" for section, text in chunks]
            try:
                vectors = embed_documents(texts)
                client.delete(COLLECTION_NAME, points_selector=models.FilterSelector(filter=models.Filter(
                    must=[models.FieldCondition(key="source_url", match=models.MatchValue(value=url))])))
                client.upsert(COLLECTION_NAME, points=[
                    models.PointStruct(
                        id=str(uuid.uuid5(NAMESPACE, f"{url}#{i}")),
                        vector=vec,
                        payload={"content": text, "section": section, "airline": airline,
                                 "category": meta.get("category", ""), "source_url": url,
                                 "title": meta.get("title", ""), "crawled_at": str(getattr(task, "created_at", ""))},
                    )
                    for i, ((section, _), text, vec) in enumerate(zip(chunks, texts, vectors))
                ])
                self.staging_repo.mark_as_ingested(task.id)
                self.session.commit()
                total += len(texts)
            except Exception:
                self.session.rollback()
                logger.exception("Ingest lỗi: %s", url)
        logger.info("Đã nạp %d chunks vào Qdrant", total)
        return total
