"""
app/ai_orchestrator/graph/nodes/policy_retrieval_node.py — BẢN SỬA

Lỗi bản cũ:
  - KHÔNG trả về "tasks" → task POLICY_QUESTION không bao giờ bị xoá → route_tasks gọi lại node này
    mãi đến GraphRecursionError. Mọi câu hỏi chính sách đều lỗi (đã tái hiện bằng LangGraph thật).
  - Dùng toàn bộ user_message làm query: câu "tìm vé HN-SG mai và cho hỏi hành lý xách tay VJ" sẽ embed
    cả phần tìm vé → kết quả nhiễu. Phải dùng task.query_context (LLM đã tách sẵn).
  - Chỉ lọc theo compare_airlines; bỏ qua preferred_airlines/entities của chính task.
  - top-k = 3–5, không rerank → recall thấp với câu hỏi chính sách nhiều điều kiện.
  - qdrant_client.search() đã deprecated (dùng query_points).

Đợt 2 (pipeline kho tri thức mới):
  - Tìm hybrid (dense + sparse BM25, RRF) thay vì chỉ dense → bắt được từ khoá cụ thể (SkyBoss, 23kg...).
  - Chỉ tìm trong các loại chính sách/dịch vụ/thủ tục (không lẫn cẩm nang du lịch, khuyến mãi);
    lọc phạm vi nội địa/quốc tế theo câu hỏi; bỏ nội dung đã hết hạn.
  - Đưa cho LLM đoạn cha (parent_text) của chunk khi có → đủ các điều kiện liền kề.
"""

import logging
from collections import defaultdict

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.embeddings import arerank
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope, hybrid_search
from app.core.constants import SUPPORTED_AIRLINES_SET, ContextTag
from app.core.enums import ChatIntent
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)
CANDIDATES = 30
TOP_K = 6
MIN_RERANK_SCORE = 0.05  # dưới ngưỡng coi như không liên quan; tinh chỉnh theo bộ eval
CATEGORY_NOTE = {"notice": "thông báo", "travel_tip": "cẩm nang", "service": "dịch vụ/FAQ", "loyalty": "hội viên",
             "airport_guide": "sân bay"}


def _current_task(state: ChatState):
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.POLICY_QUESTION), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None) \
        or (state.get("action_targets") or {}).get("compare_airlines") \
        or (state.get("search_filters") or {}).get("preferred_airlines") or []
    return sorted({a.upper() for a in raw if a and a.upper() in SUPPORTED_AIRLINES_SET})


def _context_text(p: dict) -> str:
    return p.get("parent_text") or p.get("text") or ""


async def policy_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.POLICY_QUESTION)
    query = (task.query_context if task else "") or state.get("user_message", "")
    if task and task.entities and task.entities.topic_keyword:
        query = f"{task.entities.topic_keyword}. {query}"
    airlines = _target_airlines(task, state)
    scope = detect_scope(query)

    try:
        hits = await hybrid_search(query, POLICY_CATEGORIES, airlines, scope, limit=CANDIDATES)
        if not hits and scope:                       # lọc phạm vi quá chặt → thử lại không lọc
            hits = await hybrid_search(query, POLICY_CATEGORIES, airlines, None, limit=CANDIDATES)
        if not hits:
            return {"node_results": [f"{ContextTag.SYS_NOT_FOUND}: Chưa có dữ liệu chính sách cho câu hỏi này."],
                    "tasks": remaining, "_trace": {"retrieved": []}}

        seen, uniq = set(), []                       # bỏ trùng theo nội dung trước khi rerank
        for h in hits:
            c = ((h.payload or {}).get("text") or "").strip()
            if c and c not in seen:
                seen.add(c)
                uniq.append(h)
        ranked = await arerank(query, [h.payload["text"] for h in uniq], TOP_K)
        chosen = [uniq[i] for i, s in ranked if s >= MIN_RERANK_SCORE] or [uniq[i] for i, _ in ranked[:2]]
        rerank_score = {i: s for i, s in ranked}
        chosen_ids = {id(h) for h in chosen}
        top = max((float(h.score) for h in uniq), default=1.0) or 1.0
        trace = {"retrieved": [  # đọc bởi trace_collector — tab Trace ("dense" = điểm hybrid RRF, chuẩn hoá 0–1)
            {"chunk_id": str(h.id), "airline": (h.payload or {}).get("airline"),
             "section": (h.payload or {}).get("section"), "url": (h.payload or {}).get("source_url"),
             "category": (h.payload or {}).get("category"), "dense": round(float(h.score) / top, 4),
             "rerank": round(rerank_score[i], 4) if i in rerank_score else None, "used": id(h) in chosen_ids}
            for i, h in enumerate(uniq)]}
    except Exception:  # noqa: BLE001
        logger.exception("Policy retrieval lỗi")
        return {"node_results": [f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu chính sách đang gặp sự cố."],
                "tasks": remaining}

    grouped, used_ctx = defaultdict(list), set()
    for h in chosen:
        p = h.payload
        ctx = _context_text(p)
        if ctx in used_ctx:                          # 2 chunk cùng đoạn cha → chỉ đưa 1 lần
            continue
        used_ctx.add(ctx)
        grouped[p.get("airline", "?")].append(p)

    lines = [ContextTag.POLICY_INFO, f"CÂU HỎI: {query}"]
    if scope:
        lines.append(f"(Câu hỏi về chặng {'quốc tế' if scope == 'international' else 'nội địa'}.)")
    if airlines:
        missing = set(airlines) - set(grouped)
        if missing:
            lines.append(f"(Không tìm thấy dữ liệu cho hãng: {', '.join(sorted(missing))} — nói rõ với khách.)")
    for airline, items in grouped.items():
        lines.append(f"\n▶ HÃNG {airline}:")
        for i, p in enumerate(items, 1):
            where = " > ".join(x for x in [p.get("title"), p.get("section")] if x)
            note = CATEGORY_NOTE.get(p.get("category"), "")
            lines.append(f"  [{airline}-{i}] {where}{f' ({note})' if note else ''}\n  {_context_text(p)}"
                         f"\n  Nguồn: {p.get('source_url', '')}")
    return {"node_results": ["\n".join(lines)], "tasks": remaining, "_trace": trace}