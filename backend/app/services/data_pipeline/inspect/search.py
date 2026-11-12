"""
Thử tìm kiếm trên kho đã index (không ghi DB / Qdrant).

search — giống node chatbot: hybrid dense + sparse → rerank; trả thứ hạng sau rerank, điểm rerank, thứ hạng hybrid.
trace  — chạy truy vấn của node chính sách (policy_retrieval_node) và giữ lại TỪNG BƯỚC:
    1. Chuẩn bị:  câu hỏi → phạm vi (nội địa/quốc tế), hãng, bộ lọc Qdrant
    2. Từ khoá:   token sparse (BM25) của câu hỏi
    3. Embed:     vector dense (thời gian, số chiều)
    4. Dense:     top-N chỉ theo vector ngữ nghĩa (điểm cosine)
    5. Sparse:    top-N chỉ theo từ khoá (điểm BM25) + token nào khớp trong chunk
    6. Hybrid:    gộp RRF (đúng hàm hybrid_search của node) + thứ hạng ở dense / sparse
    7. Rerank:    cross-encoder chấm lại, ngưỡng MIN_RERANK_SCORE, chọn TOP_K
    8. Node:      chạy policy_retrieval_node thật → đoạn ngữ cảnh đưa cho LLM trả lời
"""
import contextlib
import time
from dataclasses import dataclass

from qdrant_client import models

from app.ai_orchestrator.graph.nodes import policy_retrieval_node as pol
from app.ai_orchestrator.rag import retrieval   # hằng số chọn chunk của node (lõi tách ra đây)
from app.ai_orchestrator.rag import embeddings as emb
from app.ai_orchestrator.rag import kb_search as kbs
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE
from app.ai_orchestrator.rag.sparse import query_sparse, tokens

POLICY_CATEGORIES = kbs.POLICY_CATEGORIES
SEARCH_CANDIDATES = 30           # số ứng viên hybrid đưa vào rerank (inspect search)

# (hãng, câu hỏi) — viết theo nội dung các trang policy trong mẫu 30 trang
SAMPLE_QUESTIONS = [
    ("VN", "Trẻ em dưới 2 tuổi mua vé online được tính giá bao nhiêu?"),
    ("VN", "Đặt vé trực tuyến được tối đa bao nhiêu hành khách một lần?"),
    ("VN", "Muốn hoàn vé tự nguyện thì làm thế nào?"),
    ("VN", "Làm thủ tục trực tuyến bằng ứng dụng VNeID như thế nào?"),
    ("VN", "Sky Sofa là gì, mua ở đâu?"),
    ("VN", "Nôi cho em bé trên máy bay áp dụng cho bé bao nhiêu kg?"),
    ("VJ", "Chuyến bay bị hủy thì được bồi thường bao nhiêu tiền?"),
    ("VJ", "Chuyến bay chậm 3 tiếng thì hành khách được phục vụ gì?"),
    ("VJ", "Bảo hiểm hành lý HDI giá bao nhiêu?"),
    ("VJ", "Hành lý bị thất lạc ở sân bay thì phải làm gì?"),
    ("VJ", "Người cao tuổi có được ưu đãi giá vé không?"),
    ("VJ", "Mua trước hành lý ký gửi như thế nào?"),
    ("QH", "Phụ nữ mang thai đi máy bay cần điều kiện gì?"),
    ("QH", "Trẻ em đi một mình có được không?"),
    ("QH", "Hành lý xách tay được mang bao nhiêu kg?"),
    ("QH", "Hoàn vé về E-voucher mất bao lâu?"),
    ("QH", "Phòng chờ thương gia của Bamboo ở đâu?"),
    ("QH", "Mua vé bằng tiền và điểm thưởng như thế nào?"),
    (None, "Hành lý đặc biệt như dụng cụ thể thao gửi thế nào?"),
    (None, "Chuyến bay quốc tế bị hủy được bồi thường bao nhiêu?"),
]


def load_models() -> float:
    """Nạp model embed + rerank trước (để thời gian từng câu không tính lần nạp). Trả số giây."""
    t = time.perf_counter()
    emb.get_embedder()
    emb.get_reranker()
    return time.perf_counter() - t


# ── search ────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Hit:
    rank: int                # thứ hạng sau rerank (1 = tốt nhất)
    score: float             # điểm rerank
    hybrid_rank: int         # thứ hạng trước rerank (1-based)
    payload: dict
    text: str


@dataclass
class SearchResult:
    q: str
    scope: str | None
    n_candidates: int
    hits: list[Hit]



async def search(question: str, airlines: list[str] | None, categories: list[str], top: int) -> SearchResult:
    scope = kbs.detect_scope(question)
    hits = await kbs.hybrid_search(question, categories, airlines, scope, limit=SEARCH_CANDIDATES)
    if not hits:
        return SearchResult(question, scope, 0, [])
    texts = [(hit.payload or {}).get("text", "") for hit in hits]
    ranked = await emb.arerank(question, texts, top)
    return SearchResult(question, scope, len(hits),
                        [Hit(rank, score, i + 1, hits[i].payload or {}, texts[i])
                         for rank, (i, score) in enumerate(ranked, 1)])


# ── trace ─────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class TraceRow:
    score: float
    payload: dict
    dense_rank: int | None = None    # (hybrid) hạng ở danh sách dense đã lấy, None = ngoài top
    sparse_rank: int | None = None
    matched: list[str] | None = None  # (sparse) token của câu hỏi có trong chunk
    hybrid_index: int | None = None   # (rerank) vị trí trong danh sách hybrid đã bỏ trùng (0-based)
    used: bool = False                # (rerank) được chọn đưa vào ngữ cảnh


@dataclass
class TraceResult:
    q: str
    airline: str | None
    top: int
    scope: str | None
    airlines: list[str] | None
    categories: list[str]
    tokens: list[str]
    dim: int
    vec_head: list[float]
    dense: list[TraceRow]
    sparse: list[TraceRow]
    n_hybrid: int
    hybrid: list[TraceRow]           # hybrid[:top]
    n_unique: int
    rerank: list[TraceRow]           # ranked[:top]
    top_k: int
    min_score: float
    context: str                     # ngữ cảnh node đưa cho LLM
    top1: dict                       # payload chunk rerank #1
    top1_score: float | None
    n_used: int
    seconds: dict[str, float]        # embed, dense, sparse, hybrid, rerank, node, total


async def trace(question: str, airline: str | None, top: int) -> TraceResult:
    started = time.perf_counter()
    timer = _Timer()
    airlines = [airline] if airline else None
    scope = kbs.detect_scope(question)
    query_filter = kbs.build_filter(kbs.POLICY_CATEGORIES, airlines, scope)
    query_tokens = sorted(set(tokens(question)))
    sparse_indices, sparse_values = query_sparse(question)

    with timer("embed"):
        vector = await kbs.aembed_query(question)
    client = kbs.get_async_client()
    with timer("dense"):
        dense = (await client.query_points(COLLECTION_NAME, query=vector, using=DENSE, query_filter=query_filter,
                                           limit=top, with_payload=True)).points
    with timer("sparse"):
        sparse = await _sparse_hits(client, sparse_indices, sparse_values, query_filter, top)
    with timer("hybrid"):
        hits = await kbs.hybrid_search(question, kbs.POLICY_CATEGORIES, airlines, scope,
                                       limit=retrieval.POLICY_CANDIDATES)
    unique = _unique_by_text(hits)
    with timer("rerank"):
        ranked = await retrieval.arerank(question, [hit.payload["text"] for hit in unique], len(unique))
    chosen = _chosen_indices(ranked)
    with timer("node"):
        node_output = await pol.policy_retrieval_node(_node_state(question, airline))
    timer.seconds["total"] = time.perf_counter() - started

    best = unique[ranked[0][0]].payload if ranked else {}
    return TraceResult(
        q=question, airline=airline, top=top, scope=scope, airlines=airlines,
        categories=list(kbs.POLICY_CATEGORIES), tokens=query_tokens, dim=len(vector), vec_head=list(vector[:4]),
        dense=[TraceRow(hit.score, hit.payload or {}) for hit in dense],
        sparse=[TraceRow(hit.score, hit.payload or {}, matched=_matched_tokens(query_tokens, hit)) for hit in sparse],
        n_hybrid=len(hits), hybrid=_hybrid_rows(hits[:top], dense, sparse),
        n_unique=len(unique),
        rerank=[TraceRow(score, unique[i].payload or {}, hybrid_index=i, used=i in chosen)
                for i, score in ranked[:top]],
        top_k=retrieval.POLICY_TOP_K, min_score=retrieval.MIN_RERANK_SCORE,
        context=(node_output.get("node_results") or [""])[0],
        top1=best or {}, top1_score=ranked[0][1] if ranked else None, n_used=len(chosen), seconds=timer.seconds)


class _Timer:
    """with timer("bước"): … → timer.seconds["bước"] = số giây."""

    def __init__(self):
        self.seconds: dict[str, float] = {}

    @contextlib.contextmanager
    def __call__(self, step: str):
        started = time.perf_counter()
        yield
        self.seconds[step] = time.perf_counter() - started


async def _sparse_hits(client, indices: list[int], values: list[float], query_filter, top: int) -> list:
    if not indices:                      # câu hỏi không ra token sparse nào → không gọi Qdrant
        return []
    vector = models.SparseVector(indices=indices, values=values)
    return (await client.query_points(COLLECTION_NAME, query=vector, using=SPARSE, query_filter=query_filter,
                                      limit=top, with_payload=True)).points


def _unique_by_text(hits: list) -> list:
    """Bỏ chunk trùng nội dung (cùng text) và chunk rỗng — như node chính sách làm trước khi rerank."""
    seen, unique = set(), []
    for hit in hits:
        text = ((hit.payload or {}).get("text") or "").strip()
        if text and text not in seen:
            seen.add(text)
            unique.append(hit)
    return unique


def _chosen_indices(ranked: list[tuple[int, float]]) -> list[int]:
    """Như node: TOP_K chunk có điểm ≥ MIN_RERANK_SCORE; không chunk nào đạt → lấy 2 chunk đầu."""
    chosen = [i for i, score in ranked[: retrieval.POLICY_TOP_K] if score >= retrieval.MIN_RERANK_SCORE]
    return chosen or [i for i, _ in ranked[:2]]


def _node_state(question: str, airline: str | None) -> dict:
    return {"tasks": [], "user_message": question,
            "search_filters": {"preferred_airlines": [airline]} if airline else {}}


def _matched_tokens(query_tokens: list[str], hit) -> list[str]:
    return sorted(set(query_tokens) & set(tokens((hit.payload or {}).get("text", ""))))


def _hybrid_rows(hits: list, dense: list, sparse: list) -> list[TraceRow]:
    """Mỗi chunk hybrid kèm hạng của nó ở danh sách dense / sparse (None = ngoài top đã lấy)."""
    dense_rank = {str(hit.id): rank for rank, hit in enumerate(dense, 1)}
    sparse_rank = {str(hit.id): rank for rank, hit in enumerate(sparse, 1)}
    return [TraceRow(hit.score, hit.payload or {}, dense_rank=dense_rank.get(str(hit.id)),
                     sparse_rank=sparse_rank.get(str(hit.id))) for hit in hits]
