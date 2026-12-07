"""
Trang thử truy vấn (playground) của admin: chạy ĐÚNG lõi truy xuất của chatbot (rag/retrieval.retrieve) và,
nếu muốn, ĐÚNG hàm soạn câu trả lời (final_response_node.compose_reply) — không qua LangGraph, không ghi
chat_turn_logs / tin nhắn. Chỉ khác chatbot ở chỗ câu hỏi đi thẳng vào truy xuất (không qua bước tách intent):
query = nguyên câu admin gõ, hãng / category / phạm vi do admin chọn.
Đọc: Qdrant, model embed + rerank, flight_promotions; gọi OpenAI khi with_answer. Không ghi DB.
"""
import time
from dataclasses import asdict

from app.ai_orchestrator.graph.nodes import final_response_node
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.core import llm_models
from app.core.config import FINAL_MODEL

SCOPE_AUTO = "auto"        # như node: tự đoán nội địa / quốc tế từ câu hỏi
SCOPE_NONE = "none"        # không lọc phạm vi


async def search(query: str, airlines: list[str], categories: list[str] | None, scope: str = SCOPE_AUTO,
                 top_k: int | None = None, with_answer: bool = False) -> dict:
    """Chạy truy xuất như chatbot và (tuỳ chọn) soạn câu trả lời bằng đúng hàm của final_response."""
    categories = categories or list(POLICY_CATEGORIES)
    started = time.perf_counter()
    result = await retrieval.retrieve(query, categories, airlines, _scope_filter(query, scope), top_k)
    retrieval_ms = _ms_since(started)
    output = {
        "query": query, "categories": result.categories, "airlines": result.airlines, "scope": result.scope,
        "status": result.status, "context": result.context, "retrieval_ms": retrieval_ms,
        "candidates": [asdict(candidate) for candidate in result.candidates], "answer": None,
    }
    if with_answer:
        output["answer"] = await _answer(query, result.context, [asdict(ref) for ref in result.refs])
    return output


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _scope_filter(query: str, scope: str) -> str | None:
    """Phạm vi nội địa / quốc tế: tự đoán từ câu hỏi, bỏ lọc, hoặc theo lựa chọn của admin."""
    if scope == SCOPE_AUTO:
        return detect_scope(query)
    if scope == SCOPE_NONE:
        return None
    return scope


async def _answer(query: str, context: str, policy_sources: list[dict]) -> dict:
    """Câu trả lời của LLM chatbot trên đúng context này (không lịch sử, không bộ lọc tìm vé) + token / chi phí.
    Gọi ĐÚNG final_response_node.compose_reply (final-v2) với state chỉ có context này: chọn module, sinh riêng từng
    hãng khi ≥ 2 hãng, bỏ câu kết chung chung, mã đoạn "[VN-6]" → link nguồn; cited_sources = các mã LLM đã dẫn."""
    started = time.perf_counter()
    state = {"node_results": [context], "user_message": query, "policy_sources": policy_sources}
    reply = await final_response_node.compose_reply(state)
    tokens_in, tokens_out = token_usage(reply.message) if reply.message else (0, 0)
    return {"text": reply.text, "cited_sources": reply.cited_codes, "llm_calls": reply.llm_calls,
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cost_usd": round(token_cost(tokens_in, tokens_out), 6), "model": FINAL_MODEL,
            "latency_ms": _ms_since(started)}


def token_usage(message) -> tuple[int, int]:
    """Như trace_collector: usage_metadata, dự phòng response_metadata.token_usage (bản langchain-openai cũ)."""
    usage = getattr(message, "usage_metadata", None) or {}
    tokens_in, tokens_out = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    if not (tokens_in or tokens_out):
        legacy = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
        tokens_in, tokens_out = int(legacy.get("prompt_tokens", 0)), int(legacy.get("completion_tokens", 0))
    return tokens_in, tokens_out


def token_cost(tokens_in: int, tokens_out: int) -> float:
    """Chi phí USD của số token vào / ra với model trả lời."""
    # cùng bảng giá + cách khớp tên (dài nhất trước) với trace_collector — core/llm_models
    return llm_models.cost_usd(FINAL_MODEL, tokens_in, tokens_out)


def _ms_since(started: float) -> int:
    """Số mili giây kể từ mốc thời gian."""
    return int((time.perf_counter() - started) * 1000)
