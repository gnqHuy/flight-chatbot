"""
Trang thử truy vấn (playground) của admin: chạy ĐÚNG lõi truy xuất của chatbot (rag/retrieval.retrieve) và,
nếu muốn, ĐÚNG hàm soạn câu trả lời (final_response_node.generate_reply) — không qua LangGraph, không ghi
chat_turn_logs / tin nhắn. Chỉ khác chatbot ở chỗ câu hỏi đi thẳng vào truy xuất (không qua bước tách intent):
query = nguyên câu admin gõ, hãng / category / phạm vi do admin chọn.
Đọc: Qdrant, model embed + rerank, flight_promotions; gọi OpenAI khi with_answer. Ghi: eval_cases (save_eval_case).
"""
import time
from dataclasses import asdict

from sqlmodel import Session

from app.ai_orchestrator.graph.nodes import final_response_node
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.core.config import CHAT_MODEL
from app.database.models.admin_models import EvalCase
from app.services.tracing.trace_collector import PRICES

SCOPE_AUTO = "auto"        # như node: tự đoán nội địa / quốc tế từ câu hỏi
SCOPE_NONE = "none"        # không lọc phạm vi
PLAYGROUND_SOURCE = "playground"


async def search(query: str, airlines: list[str], categories: list[str] | None, scope: str = SCOPE_AUTO,
                 top_k: int | None = None, with_answer: bool = False) -> dict:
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
        output["answer"] = await _answer(query, result.context)
    return output


def save_eval_case(session: Session, question: str, airline: str | None, category: str | None,
                   expected_urls: list[str], reference_answer: str | None) -> EvalCase:
    case = EvalCase(question=question, airline=airline, category=category, expected_urls=expected_urls,
                    reference_answer=reference_answer, source=PLAYGROUND_SOURCE)
    session.add(case)
    session.commit()
    session.refresh(case)
    return case


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _scope_filter(query: str, scope: str) -> str | None:
    if scope == SCOPE_AUTO:
        return detect_scope(query)
    if scope == SCOPE_NONE:
        return None
    return scope


async def _answer(query: str, context: str) -> dict:
    """Câu trả lời của LLM chatbot trên đúng context này (không lịch sử, không bộ lọc tìm vé) + token / chi phí."""
    started = time.perf_counter()
    message = await final_response_node.generate_reply(context, query)
    tokens_in, tokens_out = token_usage(message)
    return {"text": message.content, "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cost_usd": round(token_cost(tokens_in, tokens_out), 6), "model": CHAT_MODEL, "latency_ms": _ms_since(started)}


def token_usage(message) -> tuple[int, int]:
    """Như trace_collector: usage_metadata, dự phòng response_metadata.token_usage (bản langchain-openai cũ)."""
    usage = getattr(message, "usage_metadata", None) or {}
    tokens_in, tokens_out = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    if not (tokens_in or tokens_out):
        legacy = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
        tokens_in, tokens_out = int(legacy.get("prompt_tokens", 0)), int(legacy.get("completion_tokens", 0))
    return tokens_in, tokens_out


def token_cost(tokens_in: int, tokens_out: int) -> float:
    # tên model dài nhất khớp trước (gpt-4o-mini trước gpt-4o), giống trace_collector
    price = next((p for name, p in sorted(PRICES.items(), key=lambda x: -len(x[0])) if CHAT_MODEL.startswith(name)), None)
    if not price:
        return 0.0
    return tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1]


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
