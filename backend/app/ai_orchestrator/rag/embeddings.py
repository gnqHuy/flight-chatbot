"""
app/ai_orchestrator/rag/embeddings.py
"""
import asyncio
import logging
import os
from functools import lru_cache

logger = logging.getLogger(__name__)

EMBED_MODEL_NAME = os.getenv("EMBED_MODEL", "AITeamVN/Vietnamese_Embedding")
RERANK_MODEL_NAME = os.getenv("RERANK_MODEL", "AITeamVN/Vietnamese_Reranker")
EMBED_DIM = 1024


@lru_cache(maxsize=1)
def get_embedder():
    from sentence_transformers import SentenceTransformer
    logger.info("Loading embedding model %s ...", EMBED_MODEL_NAME)
    model = SentenceTransformer(EMBED_MODEL_NAME, device=os.getenv("EMBED_DEVICE"))
    model.max_seq_length = 1024
    return model


@lru_cache(maxsize=1)
def get_reranker():
    from sentence_transformers import CrossEncoder
    logger.info("Loading reranker %s ...", RERANK_MODEL_NAME)
    return CrossEncoder(RERANK_MODEL_NAME, max_length=1024, device=os.getenv("EMBED_DEVICE"))


def embed_documents(texts: list[str], batch_size: int = 16) -> list[list[float]]:
    vecs = get_embedder().encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                 show_progress_bar=len(texts) > 200)
    return vecs.tolist()


async def aembed_query(text: str) -> list[float]:
    """Encode trong thread pool để không chặn event loop."""
    vec = await asyncio.to_thread(get_embedder().encode, text, normalize_embeddings=True)
    return vec.tolist()


async def arerank(query: str, docs: list[str], top_k: int) -> list[tuple[int, float]]:
    """Trả về [(index_trong_docs, score)] đã sắp xếp giảm dần."""
    if not docs:
        return []
    scores = await asyncio.to_thread(get_reranker().predict, [(query, d) for d in docs])
    ranked = sorted(enumerate(scores), key=lambda x: float(x[1]), reverse=True)
    return [(i, float(s)) for i, s in ranked[:top_k]]
