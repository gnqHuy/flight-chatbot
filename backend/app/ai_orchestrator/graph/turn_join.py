"""
Điểm gặp của 2 nhánh song song (graph/flight_graph.py) — final_response gọi trước khi soạn câu trả lời.

Nhánh vé (search → filter → analyze, tuần tự) và nhánh tri thức (policy, promo) chạy cùng lúc nên:
  - node_results được nối theo thứ tự node XONG trước → mỗi lần chạy một khác. Sắp lại theo thứ tự cố định: phần chung
    + nhánh vé giữ nguyên thứ tự (trong nhánh vẫn tuần tự), rồi chính sách → chuyến khách hỏi → khuyến mãi. Câu mẫu
    (response_templates) và context LLM đọc theo thứ tự này → cùng câu hỏi, cùng prompt.
  - [THÔNG TIN CHUYẾN KHÁCH HỎI] cần kết quả tìm vé của CHÍNH lượt này → dựng ở đây (sau khi nhánh vé xong) từ
    state.policy_tasks, không còn dựng trong policy_retrieval.
Đọc state: node_results, policy_tasks (+ những gì asked_flight_context đọc: last_search, current_search_id, Redis).
"""
from app.ai_orchestrator.graph.nodes.policy_retrieval_node import asked_flight_context
from app.ai_orchestrator.rag import retrieval
from app.core.constants import ContextTag

# (đầu chuỗi do node tri thức sinh, thứ hạng) — đúng chuỗi hằng số node ghi (như response_templates.classify_part).
# Phần không khớp (extract, nhánh vé, ngoài phạm vi) = hạng 0, giữ thứ tự gốc.
KNOWLEDGE_RANKS = (
    (ContextTag.POLICY_INFO, 1),
    (retrieval.POLICY_NOT_FOUND, 1),
    (retrieval.POLICY_ERROR, 1),
    (ContextTag.ASKED_FLIGHT, 2),
    (ContextTag.PROMO_INFO, 3),
    (retrieval.PROMO_NOT_FOUND_PREFIX, 3),
    (retrieval.PROMO_ERROR, 3),
)
OTHER_RANK = 0


def joined_node_results(state: dict) -> list[str]:
    """node_results của lượt sau khi gặp nhau: thêm phần chuyến khách hỏi, sắp theo thứ tự cố định (sort ổn định)."""
    parts = [part for part in state.get("node_results") or [] if part]
    for part in asked_flight_parts(state):
        if part not in parts:
            parts.append(part)
    return sorted(parts, key=part_rank)


def asked_flight_parts(state: dict) -> list[str]:
    """[THÔNG TIN CHUYẾN KHÁCH HỎI] cho từng câu hỏi chính sách của lượt (không nhắc chuyến / chưa có vé → bỏ)."""
    parts = []
    for task in state.get("policy_tasks") or []:
        asked = asked_flight_context(task, state)
        if asked and asked not in parts:
            parts.append(asked)
    return parts


def part_rank(part: str) -> int:
    """Thứ hạng của 1 phần node_results khi sắp lại (nhỏ đứng trước)."""
    for prefix, rank in KNOWLEDGE_RANKS:
        if part.startswith(prefix):
            return rank
    return OTHER_RANK
