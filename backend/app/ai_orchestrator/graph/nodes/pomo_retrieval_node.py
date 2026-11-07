"""
app/ai_orchestrator/graph/nodes/pomo_retrieval_node.py
"""
import logging

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, or_, select

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.vector_store import shared_embeddings
from app.core.constants import SUPPORTED_AIRLINES_SET, ContextTag, now, now_str
from app.core.enums import ChatIntent
from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.flight_promotion import FlightPromotion
from app.utils.helpers import consume_task, intent_of

logger = logging.getLogger(__name__)
TOP_K = 5


def _current_task(state: ChatState):
    return next((t for t in state.get("tasks") or [] if intent_of(t) == ChatIntent.PROMO_SEARCH), None)


def _target_airlines(task, state: ChatState) -> list[str]:
    ent = task.entities if task else None
    raw = ((ent.compare_airlines or ent.preferred_airlines) if ent else None) \
        or (state.get("action_targets") or {}).get("compare_airlines") \
        or (state.get("search_filters") or {}).get("preferred_airlines") or []
    return sorted({a.upper() for a in raw if a and a.upper() in SUPPORTED_AIRLINES_SET})


def _query_promos(query_vector: list[float], airlines: list[str]) -> list[FlightPromotion]:
    today = now().date()
    with Session(engine) as session:
        stmt = select(FlightPromotion).where(
            or_(FlightPromotion.booking_end_date == None, FlightPromotion.booking_end_date >= today),
            or_(FlightPromotion.booking_start_date == None, FlightPromotion.booking_start_date <= today),
        )
        if airlines:
            ids = session.exec(select(Airline.id).where(Airline.code.in_(airlines))).all()
            if not ids:
                return []
            stmt = stmt.where(FlightPromotion.airline_id.in_(ids))
        stmt = stmt.order_by(FlightPromotion.embedding.cosine_distance(query_vector)).limit(TOP_K)
        return list(session.exec(stmt).all())


async def promo_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.PROMO_SEARCH)
    query = (task.query_context if task else "") or state.get("user_message", "")
    if task and task.entities and task.entities.topic_keyword:
        query = f"{task.entities.topic_keyword}. {query}"
    airlines = _target_airlines(task, state)

    try:
        vector = await shared_embeddings.aembed_query(query)
        docs = await run_in_threadpool(_query_promos, vector, airlines)
    except Exception:
        logger.exception("Promo retrieval lỗi")
        return {"node_results": [f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố."],
                "tasks": remaining}

    if not docs:
        scope = f" của hãng {', '.join(airlines)}" if airlines else ""
        return {"node_results": [f"{ContextTag.SYS_NOT_FOUND}: Hiện chưa có chương trình khuyến mãi còn hạn{scope}."],
                "tasks": remaining}

    lines = [ContextTag.PROMO_INFO, f"- CÂU HỎI: {query}", f"- NGÀY HỆ THỐNG: {now_str()}"]
    for i, p in enumerate(docs, 1):
        end = p.booking_end_date.strftime("%d/%m/%Y") if p.booking_end_date else "Không giới hạn"
        lines += [
            f"\n▶ {i}. {p.promo_name}",
            f"   - Mã code: {p.promo_code or 'Tự động áp dụng'}",
            f"   - Hạn đặt: {end}",
            f"   - Nội dung: {p.description}",
            f"   - Điều kiện: {p.conditions}",
            f"   - Link chi tiết: {p.url}",
        ]
    return {"node_results": ["\n".join(lines)], "tasks": remaining}
