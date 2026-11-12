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

Đợt admin 4: lõi tìm + rerank + dựng context tách sang rag/retrieval.py (dùng chung với trang thử truy vấn
của admin). Node chỉ còn: đọc task → dựng câu truy vấn, hãng, phạm vi → retrieve() → trả node_results.

Generative UI (đợt A-1): các trang chứa chunk ĐÃ đưa cho LLM → thẻ SHOW_SOURCES (tối đa 3, bỏ trùng URL).
"""

import logging

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.ai_orchestrator.rag.sources import sources_from_candidates
from app.core.constants import SUPPORTED_AIRLINES_SET
from app.core.enums import ChatIntent
from app.schemas.ui_actions import new_sources
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)


def _current_task(state: ChatState):
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.POLICY_QUESTION), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None)         or (state.get("action_targets") or {}).get("compare_airlines")         or (state.get("search_filters") or {}).get("preferred_airlines") or []
    return sorted({a.upper() for a in raw if a and a.upper() in SUPPORTED_AIRLINES_SET})


def build_query(task, state: ChatState) -> str:
    """task.query_context (LLM đã tách khỏi câu nhiều ý), thêm topic_keyword phía trước nếu có."""
    query = (task.query_context if task else "") or state.get("user_message", "")
    if task and task.entities and task.entities.topic_keyword:
        query = f"{task.entities.topic_keyword}. {query}"
    return query


async def policy_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.POLICY_QUESTION)
    query = build_query(task, state)
    # gọi qua tên module: test thay retrieval.retrieve / hybrid_search / arerank bằng hàm giả
    result = await retrieval.retrieve(query, POLICY_CATEGORIES, _target_airlines(task, state), detect_scope(query))
    output = {"node_results": [result.context], "tasks": remaining}
    if result.trace is not None:                    # lỗi → không có "_trace" (giữ như trước khi tách)
        output["_trace"] = result.trace
    sources = sources_from_candidates(result.candidates) if result.status == "ok" else []
    if sources:
        output["ui_actions"] = [new_sources(sources)]
    return output
