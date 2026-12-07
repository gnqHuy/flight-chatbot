"""
Tìm kiếm hybrid trên kho tri thức: dense + sparse, gộp bằng RRF ngay trong Qdrant, lọc theo loại/hãng/phạm vi/hạn.

Dùng chung cho policy_retrieval_node và promo_retrieval_node.
"""
import re

from qdrant_client import models

from app.ai_orchestrator.rag.embeddings import aembed_query
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE, get_async_client
from app.ai_orchestrator.rag.sparse import query_sparse
from app.core.constants import now

POLICY_CATEGORIES = ["policy", "service", "travel_tip", "notice", "loyalty", "airport_guide"]
PROMO_CATEGORIES = ["promotion"]
DESTINATION_CATEGORIES = ["destination"]

_INTL = re.compile(r"quốc tế|nước ngoài|international|đi (hàn|nhật|úc|thái|singapore|đài loan|mỹ|châu âu)", re.I)
_DOM = re.compile(r"nội địa|trong nước|domestic", re.I)


def detect_scope(query: str) -> str | None:
    """Câu hỏi nói rõ nội địa / quốc tế → lọc chunk theo phạm vi (giữ cả chunk 'both'/'unknown')."""
    intl, dom = bool(_INTL.search(query or "")), bool(_DOM.search(query or ""))
    if intl and not dom:
        return "international"
    if dom and not intl:
        return "domestic"
    return None


def build_filter(categories: list[str], airlines: list[str] | None = None, scope: str | None = None) -> models.Filter:
    """Bộ lọc Qdrant theo loại trang, hãng, phạm vi, hạn hiệu lực và bỏ chunk bị ẩn."""
    today = int(now().strftime("%Y%m%d"))
    must = [models.FieldCondition(key="category", match=models.MatchAny(any=categories)),
            models.FieldCondition(key="valid_until_int", range=models.Range(gte=today))]
    if airlines:
        must.append(models.FieldCondition(key="airline", match=models.MatchAny(any=airlines)))
    if scope:
        must.append(models.FieldCondition(key="scope", match=models.MatchAny(any=[scope, "both", "unknown"])))
    # admin ẩn khuyến mãi / tắt URL (data_pipeline/promo/sync.py). must_not: chunk không có key "hidden"
    # (dữ liệu cũ) vẫn được trả về
    hidden = models.FieldCondition(key="hidden", match=models.MatchValue(value=True))
    return models.Filter(must=must, must_not=[hidden])


async def hybrid_search(query: str, categories: list[str], airlines: list[str] | None = None,
                        scope: str | None = None, limit: int = 30, candidates: int = 40,
                        query_vector: list[float] | None = None) -> list:
    """query_vector: vector dense đã embed sẵn (retrieval tìm nhiều nhóm hãng / thử lại không lọc phạm vi với CÙNG
    câu hỏi → embed 1 lần); None → embed tại đây."""
    flt = build_filter(categories, airlines, scope)
    idx, val = query_sparse(query)
    dense = query_vector if query_vector is not None else await aembed_query(query)
    prefetch = [models.Prefetch(query=dense, using=DENSE, filter=flt, limit=candidates)]
    if idx:
        prefetch.append(models.Prefetch(query=models.SparseVector(indices=idx, values=val), using=SPARSE,
                                        filter=flt, limit=candidates))
    # Lấy HẾT điểm sau gộp (≤ tổng các nhánh prefetch) rồi tự sắp (−điểm, id) và cắt `limit`: RRF hay hoà điểm
    # (đo 24/11/2026: 24/50 điểm hoà) và Qdrant trả các điểm hoà theo thứ tự khác nhau MỖI lần gọi, kể cả đổi tập
    # điểm ở ranh giới top-`limit` → bỏ trùng / rerank / chọn chunk lệch giữa 2 lần chạy cùng câu. Dense, sparse
    # riêng từng nhánh vẫn ổn định → điểm RRF ổn định, chỉ cần thứ tự phụ cố định.
    res = await get_async_client().query_points(
        COLLECTION_NAME, prefetch=prefetch, query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=candidates * len(prefetch), with_payload=True)
    return sorted(res.points, key=_score_then_id)[:limit]


def _score_then_id(point) -> tuple[float, str]:
    """Khoá sắp xếp ổn định: điểm giảm dần rồi theo id."""
    return -float(point.score), str(point.id)