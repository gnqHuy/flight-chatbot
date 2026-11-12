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
"""

import logging

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app.ai_orchestrator.graph.state import ChatState
from app.ai_orchestrator.rag.kb_search import PROMO_CATEGORIES, hybrid_search
from app.core.constants import SUPPORTED_AIRLINES_SET, ContextTag, now, now_str
from app.core.enums import ChatIntent
from app.database.database import engine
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


def _load_promos(url_ids: list[int]) -> dict[int, FlightPromotion]:
    """Trả cả dòng ẩn (hidden) — để node bỏ luôn chunk của khuyến mãi bị ẩn, phòng khi Qdrant chưa kịp cập nhật."""
    with Session(engine) as s:
        rows = s.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(url_ids))).all()
        return {r.url_id: r for r in rows}


def _drop_hidden(order: list[int], promos: dict[int, FlightPromotion]) -> list[int]:
    return [uid for uid in order if not (promos.get(uid) and promos[uid].hidden)]


def _fmt(d) -> str:
    return d.strftime("%d/%m/%Y") if d else "không ghi"


async def promo_retrieval_node(state: ChatState) -> dict:
    task = _current_task(state)
    remaining = consume_task(state.get("tasks"), ChatIntent.PROMO_SEARCH)
    query = (task.query_context if task else "") or state.get("user_message", "")
    if task and task.entities and task.entities.topic_keyword:
        query = f"{task.entities.topic_keyword}. {query}"
    airlines = _target_airlines(task, state)

    try:
        hits = await hybrid_search(query, PROMO_CATEGORIES, airlines, limit=20)
        order: list[int] = []
        chunks: dict[int, list[dict]] = {}
        for h in hits:                                # gom theo chương trình (1 trang = 1 chương trình)
            p = h.payload or {}
            uid = p.get("url_id")
            if uid is None:
                continue
            if uid not in chunks:
                order.append(uid)
                chunks[uid] = []
            chunks[uid].append(p)
        promos = await run_in_threadpool(_load_promos, order) if order else {}
        order = _drop_hidden(order, promos)[:TOP_K]
    except Exception:  # noqa: BLE001
        logger.exception("Promo retrieval lỗi")
        return {"node_results": [f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố."],
                "tasks": remaining}

    today = now().date()
    if not order:
        scope = f" của hãng {', '.join(airlines)}" if airlines else ""
        return {"node_results": [f"{ContextTag.SYS_NOT_FOUND}: Hiện chưa có chương trình khuyến mãi còn hạn{scope}."],
                "tasks": remaining, "_trace": {"retrieved": []}}

    lines = [ContextTag.PROMO_INFO, f"- CÂU HỎI: {query}", f"- NGÀY HỆ THỐNG: {now_str()}"]
    for i, uid in enumerate(order, 1):
        ps = chunks[uid]
        first = ps[0]
        pr = promos.get(uid)
        if pr:
            status = ""
            if pr.booking_start_date and pr.booking_start_date > today:
                status = f" (SẮP MỞ BÁN từ {_fmt(pr.booking_start_date)})"
            elif not pr.booking_end_date and not pr.travel_end_date:
                status = " (trang không ghi hạn — nhắc khách kiểm tra lại trên website hãng)"
            routes = ", ".join(f"{r.get('from') or '?'}→{r.get('to') or '?'}" for r in pr.routes or [])
            lines += [f"\n▶ {i}. [{first.get('airline')}] {pr.promo_name}{status}",
                      f"   - Ưu đãi: {pr.discount_text or '—'}",
                      f"   - Mã code: {pr.promo_code or 'Tự động áp dụng'}",
                      f"   - Thời gian đặt vé: {_fmt(pr.booking_start_date)} – {_fmt(pr.booking_end_date)}",
                      f"   - Thời gian bay: {_fmt(pr.travel_start_date)} – {_fmt(pr.travel_end_date)}"]
            if routes or pr.markets:
                lines.append(f"   - Áp dụng: {routes or ', '.join(pr.markets)}")
            lines.append(f"   - Điều kiện: {pr.conditions or '—'}")
        else:
            lines.append(f"\n▶ {i}. [{first.get('airline')}] {first.get('title')}")
        extra = [p.get("text") for p in ps if p.get("section") != "Thông tin chương trình"][:2]
        if extra:
            lines.append("   - Chi tiết: " + " ".join(extra)[:800])
        lines.append(f"   - Link chi tiết: {first.get('source_url')}")
    trace = {"retrieved": [{"chunk_id": p.get("chunk_id"), "airline": p.get("airline"), "section": p.get("section"),
                            "url": p.get("source_url"), "category": "promotion", "dense": None, "rerank": None,
                            "used": True} for uid in order for p in chunks[uid][:1]]}
    return {"node_results": ["\n".join(lines)], "tasks": remaining, "_trace": trace}