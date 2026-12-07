"""
app/ai_orchestrator/graph/nodes/pomo_retrieval_node.py — BẢN SỬA

Lỗi bản cũ:
  - Dùng CURRENT_TIME cứng (15/05/2026) để lọc khuyến mãi hết hạn → sai trên production.
  - Query = toàn bộ user_message (câu nhiều ý bị nhiễu) → dùng task.query_context.
  - Mã hãng không tồn tại trong DB → bộ lọc hãng bị bỏ qua ÂM THẦM → trả khuyến mãi của hãng khác.
  - Lọc theo booking_end_date nhưng không lọc booking_start_date (khuyến mãi chưa mở bán vẫn hiện).
  - Embedding OpenAI + query DB sync chạy trực tiếp trong node → chặn event loop.

Đợt 2 (pipeline kho tri thức mới):
  - Bỏ pgvector + embedding OpenAI (text-embedding-3-small): khuyến mãi nằm chung collection Qdrant
    (category=promotion), cùng model embedding với chính sách → chỉ còn 1 model, không gọi API OpenAI để embed.
  - Hybrid search + lọc hãng + bỏ chương trình hết hạn ngay trong Qdrant; thông tin có cấu trúc (mã, ngày,
    chặng) lấy từ bảng flight_promotions theo url_id.
  - Khuyến mãi không ghi hạn → báo khách kiểm tra lại trên website hãng (không coi là còn hạn mãi mãi).

Đợt admin 4: lõi tìm + gom chương trình + dựng context tách sang rag/retrieval.py (dùng chung với trang thử
truy vấn của admin). Admin ẩn khuyến mãi → retrieval bỏ chương trình đó.

Câu TÌM = query_context của task (khách gõ không dấu thì model extract viết lại có dấu); dòng "- CÂU HỎI:" của context giữ
câu gốc khách gõ (graph/question_text, như node policy — bản viết lại có thể sai dấu / đổi từ).

Generative UI (đợt A-1): chương trình có dòng flight_promotions → thẻ SHOW_PROMO_CARD trong tin nhắn (đã bỏ bản
ẩn; trường admin sửa tay đã nằm trong cột).
"""

import logging

from app.ai_orchestrator.graph import question_text
from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag import retrieval
from app.ai_orchestrator.rag.kb_search import PROMO_CATEGORIES
from app.core.constants import SUPPORTED_AIRLINES, SUPPORTED_AIRLINES_SET
from app.core.enums import ChatIntent
from app.schemas.ui_actions import new_promo_card
from app.utils.promo_injector import promo_card_item
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)
PROMO_IN_MESSAGE = "message"


def _current_task(state: ChatState):
    """Tác vụ hỏi khuyến mãi đầu tiên trong hàng đợi."""
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.PROMO_SEARCH), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    """Hãng của CHÍNH câu hỏi: entities của task → action_targets.compare_airlines. Không có → mọi hãng hỗ trợ
    (VN, VJ — retrieval tìm riêng từng hãng, chia suất chương trình).

    KHÔNG lấy search_filters.preferred_airlines: đó là bộ lọc panel vé của lượt trước — khách đang lọc "chỉ VN" rồi hỏi
    "đang có khuyến mãi gì" thì vẫn phải thấy khuyến mãi của cả 2 hãng (giống policy_retrieval_node)."""
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None) \
        or (state.get("action_targets") or {}).get("compare_airlines") or []
    airlines = sorted({airline.upper() for airline in raw if airline and airline.upper() in SUPPORTED_AIRLINES_SET})
    return airlines or list(SUPPORTED_AIRLINES)


# tên công khai: services/chat_stream hiện dòng trạng thái "Đang tra cứu … VN, VJ" đúng hãng node tìm
target_airlines = _target_airlines
current_task = _current_task


async def promo_retrieval_node(state: ChatState) -> dict:
    """Node khuyến mãi: truy xuất chương trình đang chạy và gắn thẻ khuyến mãi vào tin nhắn."""
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.PROMO_SEARCH)
    query = question_text.search_query(task, state)
    # gọi qua tên module: test thay retrieval.retrieve / hybrid_search / load_promotions bằng hàm giả
    result = await retrieval.retrieve(query, PROMO_CATEGORIES, _target_airlines(task, state),
                                      question=question_text.question_line(task, state))
    output = {"node_results": [result.context], "tasks": remaining}
    if result.trace is not None:                    # lỗi → không có "_trace" (giữ như trước khi tách)
        output["_trace"] = result.trace
    if result.programs:
        cards = [promo_card_item(promo, airline) for airline, promo in result.programs]
        output["ui_actions"] = [new_promo_card(PROMO_IN_MESSAGE, cards)]
    return output
