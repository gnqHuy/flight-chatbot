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

Generative UI: node KHÔNG tự gửi SHOW_SOURCES nữa — ghi policy_sources (mã đoạn [VN-1]… → trang) vào state,
final_response chọn thẻ nguồn theo dòng "NGUỒN:" LLM viết (chỉ trang LLM thực sự dùng — rag/sources.py).
"""

import logging
from dataclasses import asdict

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.core.constants import SUPPORTED_AIRLINES, SUPPORTED_AIRLINES_SET
from app.core.enums import ChatIntent
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)


def _current_task(state: ChatState):
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.POLICY_QUESTION), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    """Hãng của CHÍNH câu hỏi: entities của task → action_targets.compare_airlines. Không có → mọi hãng hỗ trợ
    (VN, VJ — retrieval tìm riêng từng hãng rồi gộp).

    KHÔNG lấy search_filters.preferred_airlines: đó là bộ lọc panel vé của lượt trước — khách đang lọc "chỉ VN" rồi hỏi
    "hành lý xách tay được bao nhiêu kg" thì vẫn phải trả lời cả 2 hãng, không âm thầm chỉ tìm VN."""
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None) \
        or (state.get("action_targets") or {}).get("compare_airlines") or []
    airlines = sorted({airline.upper() for airline in raw if airline and airline.upper() in SUPPORTED_AIRLINES_SET})
    return airlines or list(SUPPORTED_AIRLINES)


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
    if result.status == "ok" and result.refs:
        output["policy_sources"] = [asdict(ref) for ref in result.refs]
    return output
