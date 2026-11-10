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
import time
from dataclasses import dataclass

from qdrant_client import models

from app.ai_orchestrator.graph.nodes import policy_retrieval_node as pol
from app.ai_orchestrator.rag import embeddings as emb
from app.ai_orchestrator.rag import kb_search as kbs
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE
from app.ai_orchestrator.rag.sparse import query_sparse, tokens

POLICY_CATEGORIES = kbs.POLICY_CATEGORIES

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


async def search(q: str, airlines: list[str] | None, categories: list[str], top: int) -> SearchResult:
    scope = kbs.detect_scope(q)
    hits = await kbs.hybrid_search(q, categories, airlines, scope, limit=30)
    if not hits:
        return SearchResult(q, scope, 0, [])
    texts = [(h.payload or {}).get("text", "") for h in hits]
    ranked = await emb.arerank(q, texts, top)
    return SearchResult(q, scope, len(hits), [Hit(rank, score, i + 1, hits[i].payload or {}, texts[i])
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


async def trace(q: str, airline: str | None, top: int) -> TraceResult:
    t_all = time.perf_counter()
    airlines = [airline] if airline else None
    sec: dict[str, float] = {}

    scope = kbs.detect_scope(q)
    flt = kbs.build_filter(kbs.POLICY_CATEGORIES, airlines, scope)
    toks = sorted(set(tokens(q)))
    idx, val = query_sparse(q)

    t = time.perf_counter()
    vec = await kbs.aembed_query(q)
    sec["embed"] = time.perf_counter() - t

    client = kbs.get_async_client()
    t = time.perf_counter()
    dense = (await client.query_points(COLLECTION_NAME, query=vec, using=DENSE, query_filter=flt,
                                       limit=top, with_payload=True)).points
    sec["dense"] = time.perf_counter() - t

    t = time.perf_counter()
    sparse = (await client.query_points(COLLECTION_NAME, query=models.SparseVector(indices=idx, values=val),
                                        using=SPARSE, query_filter=flt, limit=top, with_payload=True)).points \
        if idx else []
    sec["sparse"] = time.perf_counter() - t

    t = time.perf_counter()
    hits = await kbs.hybrid_search(q, kbs.POLICY_CATEGORIES, airlines, scope, limit=pol.CANDIDATES)
    sec["hybrid"] = time.perf_counter() - t
    d_rank = {str(h.id): i for i, h in enumerate(dense, 1)}
    s_rank = {str(h.id): i for i, h in enumerate(sparse, 1)}

    seen, uniq = set(), []
    for h in hits:
        c = ((h.payload or {}).get("text") or "").strip()
        if c and c not in seen:
            seen.add(c)
            uniq.append(h)
    t = time.perf_counter()
    ranked = await pol.arerank(q, [h.payload["text"] for h in uniq], len(uniq))
    sec["rerank"] = time.perf_counter() - t
    chosen = [i for i, s in ranked[: pol.TOP_K] if s >= pol.MIN_RERANK_SCORE] or [i for i, _ in ranked[:2]]

    t = time.perf_counter()
    state = {"tasks": [], "user_message": q,
             "search_filters": {"preferred_airlines": [airline]} if airline else {}}
    out = await pol.policy_retrieval_node(state)
    sec["node"] = time.perf_counter() - t
    sec["total"] = time.perf_counter() - t_all

    best = uniq[ranked[0][0]].payload if ranked else {}
    return TraceResult(
        q=q, airline=airline, top=top, scope=scope, airlines=airlines, categories=list(kbs.POLICY_CATEGORIES),
        tokens=toks, dim=len(vec), vec_head=list(vec[:4]),
        dense=[TraceRow(h.score, h.payload or {}) for h in dense],
        sparse=[TraceRow(h.score, h.payload or {},
                         matched=sorted(set(toks) & set(tokens((h.payload or {}).get("text", ""))))) for h in sparse],
        n_hybrid=len(hits),
        hybrid=[TraceRow(h.score, h.payload or {}, dense_rank=d_rank.get(str(h.id)), sparse_rank=s_rank.get(str(h.id)))
                for h in hits[:top]],
        n_unique=len(uniq),
        rerank=[TraceRow(s, uniq[i].payload or {}, hybrid_index=i, used=i in chosen) for i, s in ranked[:top]],
        top_k=pol.TOP_K, min_score=pol.MIN_RERANK_SCORE,
        context=(out.get("node_results") or [""])[0],
        top1=best or {}, top1_score=ranked[0][1] if ranked else None, n_used=len(chosen), seconds=sec)
