"""
app/ai_orchestrator/graph/nodes/policy_retrieval_node.py
"""
import logging
from collections import defaultdict

from qdrant_client import models

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.embeddings import aembed_query, arerank
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_async_client
from app.core.constants import SUPPORTED_AIRLINES_SET, ContextTag
from app.core.enums import ChatIntent
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)
CANDIDATES = 30
TOP_K = 6
MIN_RERANK_SCORE = 0.05  # dưới ngưỡng coi như không liên quan; tinh chỉnh theo bộ eval


def _current_task(state: ChatState):
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.POLICY_QUESTION), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None) \
        or (state.get("action_targets") or {}).get("compare_airlines") \
        or (state.get("search_filters") or {}).get("preferred_airlines") or []
    return sorted({a.upper() for a in raw if a and a.upper() in SUPPORTED_AIRLINES_SET})


async def policy_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.POLICY_QUESTION)
    query = (task.query_context if task else "") or state.get("user_message", "")
    if task and task.entities and task.entities.topic_keyword:
        query = f"{task.entities.topic_keyword}. {query}"
    airlines = _target_airlines(task, state)

    try:
        qfilter = models.Filter(must=[models.FieldCondition(
            key="airline", match=models.MatchAny(any=airlines))]) if airlines else None
        res = await get_async_client().query_points(
            COLLECTION_NAME, query=await aembed_query(query), query_filter=qfilter,
            limit=CANDIDATES, with_payload=True)
        hits = res.points
        if not hits:
            return {"node_results": [f"{ContextTag.SYS_NOT_FOUND}: Chưa có dữ liệu chính sách cho câu hỏi này."],
                    "tasks": remaining}

        # dedupe theo nội dung trước khi rerank
        seen, uniq = set(), []
        for h in hits:
            c = (h.payload or {}).get("content", "").strip()
            if c and c not in seen:
                seen.add(c)
                uniq.append(h)
        ranked = await arerank(query, [h.payload["content"] for h in uniq], TOP_K)
        chosen = [uniq[i] for i, s in ranked if s >= MIN_RERANK_SCORE] or [uniq[i] for i, _ in ranked[:2]]
    except Exception:
        logger.exception("Policy retrieval lỗi")
        return {"node_results": [f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu chính sách đang gặp sự cố."],
                "tasks": remaining}

    grouped = defaultdict(list)
    for h in chosen:
        p = h.payload
        grouped[p.get("airline", "?")].append(p)

    lines = [ContextTag.POLICY_INFO, f"CÂU HỎI: {query}"]
    if airlines and set(grouped) != set(airlines):
        missing = set(airlines) - set(grouped)
        if missing:
            lines.append(f"(Không tìm thấy dữ liệu cho hãng: {', '.join(sorted(missing))} — nói rõ với khách.)")
    for airline, items in grouped.items():
        lines.append(f"\n▶ HÃNG {airline}:")
        for i, p in enumerate(items, 1):
            section = p.get("section") or p.get("title") or ""
            lines.append(f"  [{airline}-{i}] {section}\n  {p.get('content', '')}\n  Nguồn: {p.get('source_url', '')}")
    return {"node_results": ["\n".join(lines)], "tasks": remaining}
