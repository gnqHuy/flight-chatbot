"""
app/ai_orchestrator/rag/qdrant_store.py — collection kho tri thức (chính sách + dịch vụ + khuyến mãi + ...).

1 collection, 2 loại vector đặt tên:
  "dense"  — AITeamVN/Vietnamese_Embedding (1024 chiều, cosine)
  "sparse" — BM25-like (rag/sparse.py), Qdrant tự tính IDF (Modifier.IDF)
Payload index để lọc nhanh theo hãng, loại, phạm vi, hạn hiệu lực.
"""
import os
from functools import lru_cache

from qdrant_client import AsyncQdrantClient, QdrantClient, models

from app.ai_orchestrator.rag.embeddings import EMBED_DIM

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
COLLECTION_NAME = os.getenv("KB_COLLECTION", "airline_kb_vi")
DENSE, SPARSE = "dense", "sparse"
KEYWORD_FIELDS = ("airline", "category", "scope")
INTEGER_FIELDS = ("url_id", "valid_until_int")


def _client_kwargs() -> dict:
    """Tham số kết nối Qdrant (máy chủ hoặc bộ nhớ trong)."""
    if QDRANT_URL == ":memory:":
        return {"location": ":memory:"}
    return {"url": QDRANT_URL}


@lru_cache(maxsize=1)
def get_client() -> QdrantClient:            # pipeline (sync)
    """Client Qdrant đồng bộ cho pipeline."""
    return QdrantClient(**_client_kwargs(), timeout=60)


@lru_cache(maxsize=1)
def get_async_client() -> AsyncQdrantClient:  # graph node (async)
    """Client Qdrant bất đồng bộ cho các node."""
    return AsyncQdrantClient(**_client_kwargs(), timeout=10)


def ensure_collection(client: QdrantClient | None = None) -> None:
    """Tạo collection có vector dense và sparse nếu chưa có."""
    client = client or get_client()
    if not client.collection_exists(COLLECTION_NAME):
        client.create_collection(
            COLLECTION_NAME,
            vectors_config={DENSE: models.VectorParams(size=EMBED_DIM, distance=models.Distance.COSINE)},
            sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
    for f in KEYWORD_FIELDS:
        client.create_payload_index(COLLECTION_NAME, field_name=f, field_schema=models.PayloadSchemaType.KEYWORD)
    for f in INTEGER_FIELDS:
        client.create_payload_index(COLLECTION_NAME, field_name=f, field_schema=models.PayloadSchemaType.INTEGER)