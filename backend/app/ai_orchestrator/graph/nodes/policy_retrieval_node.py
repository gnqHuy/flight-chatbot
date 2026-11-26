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

Câu hỏi về 1 chuyến cụ thể ("chuyến rẻ nhất có hành lý ký gửi không", hoặc compare_flights hợp lệ) và đã có kết quả
tìm vé (turn_facts.search_view found) → thêm phần [THÔNG TIN CHUYẾN KHÁCH HỎI] do CODE dựng từ vé Duffel trong Redis
(hạng vé, hành lý xách tay / ký gửi, đổi / hoàn) — trước đây LLM chỉ có quy định chung, không biết chuyến đó hạng gì.
"""

import logging
import re
import unicodedata
from dataclasses import asdict

from app.ai_orchestrator.graph import turn_facts
from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.core.constants import SUPPORTED_AIRLINES, SUPPORTED_AIRLINES_SET, ContextTag
from app.core.enums import ChatIntent
from app.services.airports import fold
from app.services.redis_service import redis_service
from app.utils.comparison_table import flight_summary_line
from app.utils.flight_view import FlightBrief, flight_key, resolve_references
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)
# câu nói về 1 chuyến / vé cụ thể (đã bỏ dấu, airports.fold) — kèm so sánh nhất ("rẻ nhất"…) mới tính
FLIGHT_WORDS = ("chuyen", "ve ")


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
    """Câu để TÌM: task.query_context (LLM đã tách khỏi câu nhiều ý, khách gõ không dấu thì model extract viết lại có dấu),
    thêm topic_keyword phía trước nếu có."""
    return _with_topic(task, question_text(task, state))


def build_question(task, state: ChatState) -> str:
    """Dòng "CÂU HỎI:" của context (final response đọc): như build_query nhưng giữ CÂU GỐC khách gõ — model extract có thể
    viết sai dấu / đổi từ khi viết lại."""
    return _with_topic(task, original_question(task, state))


def _with_topic(task, text: str) -> str:
    if task and task.entities and task.entities.topic_keyword:
        return f"{task.entities.topic_keyword}. {text}"
    return text


def question_text(task, state: ChatState) -> str:
    return (task.query_context if task else "") or state.get("user_message", "")


def original_question(task, state: ChatState) -> str:
    """Đoạn của user_message ứng với query_context (so sau bỏ dấu, hoa thường, khoảng trắng). Không tìm thấy (model đổi từ)
    → cả tin nhắn; không có tin nhắn → query_context."""
    context = question_text(task, state)
    message = unicodedata.normalize("NFC", state.get("user_message") or "")
    if not message.strip():
        return context
    # từng ký tự ↔ từng ký tự để vị trí tìm được cắt thẳng trên câu gốc (airports.fold cả câu thì lệch độ dài)
    plain = "".join((fold(char) or char)[0] for char in message)
    words = "".join((fold(char) or char)[0] for char in unicodedata.normalize("NFC", context)).split()
    pattern = r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)"
    match = re.search(pattern, plain) if words else None
    original = message[match.start():match.end()] if match else message
    return " ".join(original.split())                # 1 dòng: policy_by_airline đọc context theo dòng


async def policy_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.POLICY_QUESTION)
    query = build_query(task, state)
    # gọi qua tên module: test thay retrieval.retrieve / hybrid_search / arerank bằng hàm giả
    result = await retrieval.retrieve(query, POLICY_CATEGORIES, _target_airlines(task, state), detect_scope(query),
                                      question=build_question(task, state))
    output = {"node_results": [result.context], "tasks": remaining}
    asked = asked_flight_context(task, state)
    if asked:
        output["node_results"].append(asked)
    if result.trace is not None:                    # lỗi → không có "_trace" (giữ như trước khi tách)
        output["_trace"] = result.trace
    if result.status == "ok" and result.refs:
        output["policy_sources"] = [asdict(ref) for ref in result.refs]
    return output


def asked_flight_context(task, state: ChatState) -> str | None:
    """[THÔNG TIN CHUYẾN KHÁCH HỎI] cho các chuyến khách nhắc (compare_flights hợp lệ, hoặc "chuyến / vé" + so sánh
    nhất trên các chuyến khớp bộ lọc). Chưa có kết quả tìm vé / không nhắc chuyến nào / vé Redis hết hạn → None."""
    view = turn_facts.search_view(state)
    if view.status != turn_facts.SEARCH_FOUND:
        return None
    briefs = _asked_briefs(task, state, view)
    if not briefs:
        return None
    offers = redis_service.get_flight_offers(state.get("current_search_id")) or []
    flights = {flight.get("id"): flight for flight in offers}
    lines = [flight_summary_line(flights[brief.id]) for brief in briefs if brief.id in flights]
    if not lines:
        return None
    return f"{ContextTag.ASKED_FLIGHT}\n" + "\n".join(f"- {line}" for line in lines)


def _asked_briefs(task, state: ChatState, view: turn_facts.SearchView) -> list[FlightBrief]:
    targets = (state.get("action_targets") or {}).get("compare_flights") or []
    if targets:                                       # extract đã lọc: chỉ số hiệu có trong tin nhắn + kết quả tìm
        keys = {flight_key(target) for target in targets}
        return [brief for brief in view.matching if brief.legs and flight_key(brief.legs[0].flight_number) in keys]
    for text in ((task.query_context if task else ""), state.get("user_message", "")):
        if any(word in f"{fold(text)} " for word in FLIGHT_WORDS):
            picked = resolve_references(text, view.matching)
            if picked:
                return picked
    return []
