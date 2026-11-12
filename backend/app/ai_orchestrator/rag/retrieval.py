"""
Lõi truy xuất kho tri thức, dùng chung cho node chatbot và trang thử truy vấn (playground) của admin:

    result = await retrieve(query, categories, airlines, scope, top_k)
    result.candidates   → MỌI ứng viên (điểm hybrid, điểm rerank, có được dùng không)
    result.context      → đúng đoạn văn node đưa cho LLM (node_results)
    result.trace        → khoá "_trace" của node (trace_collector ghi vào chat_turn_logs.retrieved)

2 luồng (giữ nguyên hành vi của node trước khi tách):
  - chính sách (mọi category trừ promotion): hybrid 30 ứng viên → bỏ trùng nội dung → rerank → chọn
    chunk ≥ MIN_RERANK_SCORE (không có thì lấy 2 chunk đầu) → gom theo hãng, đưa parent_text.
  - khuyến mãi (categories == ["promotion"]): hybrid 20 ứng viên → gom theo chương trình (url_id) → bỏ
    chương trình admin ẩn → 5 chương trình đầu, thông tin có cấu trúc lấy từ flight_promotions.
Đọc: Qdrant (hybrid_search), model rerank, flight_promotions.
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app.ai_orchestrator.rag.embeddings import arerank
from app.ai_orchestrator.rag.kb_search import PROMO_CATEGORIES, hybrid_search
from app.core.constants import ContextTag, now, now_str
from app.database.database import engine
from app.database.models.flight_promotion import FlightPromotion

logger = logging.getLogger(__name__)

# ── chính sách ──
POLICY_CANDIDATES = 30
POLICY_TOP_K = 6
MIN_RERANK_SCORE = 0.05  # dưới ngưỡng coi như không liên quan; tinh chỉnh theo bộ eval
POLICY_FALLBACK_CHUNKS = 2   # không chunk nào qua ngưỡng → vẫn đưa 2 chunk rerank cao nhất
CATEGORY_NOTE = {"notice": "thông báo", "travel_tip": "cẩm nang", "service": "dịch vụ/FAQ", "loyalty": "hội viên",
                 "airport_guide": "sân bay"}
# ── khuyến mãi ──
PROMO_CANDIDATES = 20
PROMO_TOP_K = 5
PROMO_CARD_SECTION = "Thông tin chương trình"     # chunk thẻ tóm tắt do chunker dựng — không lặp lại ở "Chi tiết"
PROMO_EXTRA_CHUNKS = 2
PROMO_EXTRA_MAX_CHARS = 800

POLICY_NOT_FOUND = f"{ContextTag.SYS_NOT_FOUND}: Chưa có dữ liệu chính sách cho câu hỏi này."
POLICY_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu chính sách đang gặp sự cố."
PROMO_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố."


@dataclass
class Candidate:
    chunk_id: str
    airline: str | None
    category: str | None
    url: str | None
    title: str | None
    section: str | None
    text: str
    parent_text: str | None
    url_id: int | None
    hybrid: float               # điểm RRF chuẩn hoá 0–1 theo ứng viên cao nhất (trace gọi là "dense")
    rerank: float | None        # luồng khuyến mãi không rerank → None
    used: bool                  # có nằm trong context đưa cho LLM không


@dataclass
class RetrievalResult:
    query: str
    categories: list[str]
    airlines: list[str]
    scope: str | None           # phạm vi THỰC SỰ dùng khi tìm (có thể đã bỏ lọc vì không ra kết quả)
    status: str                 # ok | not_found | error
    context: str
    candidates: list[Candidate] = field(default_factory=list)
    trace: dict | None = None   # None: lỗi → node không gửi "_trace" (giữ như trước)
    # luồng khuyến mãi: (mã hãng, dòng flight_promotions) của các chương trình đưa vào context, theo thứ tự
    # → node dựng thẻ SHOW_PROMO_CARD (chương trình chưa có dòng flight_promotions không có thẻ)
    programs: list[tuple[str, FlightPromotion]] = field(default_factory=list)


async def retrieve(query: str, categories: list[str], airlines: list[str], scope: str | None = None,
                   top_k: int | None = None) -> RetrievalResult:
    """categories == ["promotion"] → luồng khuyến mãi; còn lại → luồng chính sách (scope chỉ dùng ở đây)."""
    if list(categories) == PROMO_CATEGORIES:
        return await _retrieve_promotions(query, airlines, top_k or PROMO_TOP_K)
    return await _retrieve_policy(query, list(categories), airlines, scope, top_k or POLICY_TOP_K)


# ── chính sách ────────────────────────────────────────────────────────────────────────────────────────────────

async def _retrieve_policy(query: str, categories: list[str], airlines: list[str], scope: str | None,
                           top_k: int) -> RetrievalResult:
    result = RetrievalResult(query=query, categories=categories, airlines=airlines, scope=scope, status="ok",
                             context="")
    try:
        hits = await hybrid_search(query, categories, airlines, scope, limit=POLICY_CANDIDATES)
        if not hits and scope:                       # lọc phạm vi quá chặt → thử lại không lọc
            result.scope = None
            hits = await hybrid_search(query, categories, airlines, None, limit=POLICY_CANDIDATES)
        if not hits:
            result.status, result.context, result.trace = "not_found", POLICY_NOT_FOUND, {"retrieved": []}
            return result
        unique = _unique_by_text(hits)
        # rerank chấm điểm MỌI ứng viên (cùng 1 lần gọi model); chọn chunk chỉ xét top_k như trước
        ranked_all = await arerank(query, [hit.payload["text"] for hit in unique], len(unique))
        ranked = ranked_all[:top_k]
        chosen = _choose_policy_chunks(unique, ranked)
    except Exception:  # noqa: BLE001
        logger.exception("Policy retrieval lỗi")
        result.status, result.context = "error", POLICY_ERROR
        return result

    all_scores = dict(ranked_all)
    trace_scores = dict(ranked)                      # trace chỉ ghi điểm của top_k (như trước khi tách)
    chosen_ids = {id(hit) for hit in chosen}
    top = max((float(hit.score) for hit in unique), default=1.0) or 1.0
    result.candidates = [_candidate(hit, top, all_scores.get(i), id(hit) in chosen_ids) for i, hit in enumerate(unique)]
    result.trace = {"retrieved": [  # đọc bởi trace_collector — tab Trace ("dense" = điểm hybrid RRF, chuẩn hoá 0–1)
        {"chunk_id": str(hit.id), "airline": (hit.payload or {}).get("airline"),
         "section": (hit.payload or {}).get("section"), "url": (hit.payload or {}).get("source_url"),
         "category": (hit.payload or {}).get("category"), "dense": round(float(hit.score) / top, 4),
         "rerank": round(trace_scores[i], 4) if i in trace_scores else None, "used": id(hit) in chosen_ids}
        for i, hit in enumerate(unique)]}
    result.context = _policy_context(query, scope, airlines, chosen)
    return result


def _unique_by_text(hits: list) -> list:
    """Bỏ trùng theo nội dung trước khi rerank (cùng đoạn văn xuất hiện ở nhiều trang)."""
    seen, unique = set(), []
    for hit in hits:
        content = ((hit.payload or {}).get("text") or "").strip()
        if content and content not in seen:
            seen.add(content)
            unique.append(hit)
    return unique


def _choose_policy_chunks(unique: list, ranked: list[tuple[int, float]]) -> list:
    chosen = [unique[i] for i, score in ranked if score >= MIN_RERANK_SCORE]
    return chosen or [unique[i] for i, _ in ranked[:POLICY_FALLBACK_CHUNKS]]


def _context_text(payload: dict) -> str:
    return payload.get("parent_text") or payload.get("text") or ""


def _policy_context(query: str, scope: str | None, airlines: list[str], chosen: list) -> str:
    """Đoạn văn đưa LLM: gom chunk theo hãng, mỗi đoạn cha chỉ 1 lần, kèm nguồn.
    `scope` là phạm vi node phát hiện từ câu hỏi (ghi chú cho LLM), không phải phạm vi lọc cuối cùng."""
    grouped, used_contexts = defaultdict(list), set()
    for hit in chosen:
        payload = hit.payload
        context = _context_text(payload)
        if context in used_contexts:                 # 2 chunk cùng đoạn cha → chỉ đưa 1 lần
            continue
        used_contexts.add(context)
        grouped[payload.get("airline", "?")].append(payload)

    lines = [ContextTag.POLICY_INFO, f"CÂU HỎI: {query}"]
    if scope:
        lines.append(f"(Câu hỏi về chặng {'quốc tế' if scope == 'international' else 'nội địa'}.)")
    if airlines:
        missing = set(airlines) - set(grouped)
        if missing:
            lines.append(f"(Không tìm thấy dữ liệu cho hãng: {', '.join(sorted(missing))} — nói rõ với khách.)")
    for airline, items in grouped.items():
        lines.append(f"\n▶ HÃNG {airline}:")
        for i, payload in enumerate(items, 1):
            where = " > ".join(x for x in [payload.get("title"), payload.get("section")] if x)
            note = CATEGORY_NOTE.get(payload.get("category"), "")
            lines.append(f"  [{airline}-{i}] {where}{f' ({note})' if note else ''}\n  {_context_text(payload)}"
                         f"\n  Nguồn: {payload.get('source_url', '')}")
    return "\n".join(lines)


# ── khuyến mãi ────────────────────────────────────────────────────────────────────────────────────────────────

def load_promotions(url_ids: list[int]) -> dict[int, FlightPromotion]:
    """Trả cả dòng ẩn (hidden) — để bỏ luôn chunk của khuyến mãi bị ẩn, phòng khi Qdrant chưa kịp cập nhật."""
    with Session(engine) as session:
        rows = session.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(url_ids))).all()
        return {row.url_id: row for row in rows}


async def _retrieve_promotions(query: str, airlines: list[str], top_k: int) -> RetrievalResult:
    result = RetrievalResult(query=query, categories=list(PROMO_CATEGORIES), airlines=airlines, scope=None,
                             status="ok", context="")
    try:
        hits = await hybrid_search(query, PROMO_CATEGORIES, airlines, limit=PROMO_CANDIDATES)
        order, chunks = _group_by_program(hits)
        promos = await run_in_threadpool(load_promotions, order) if order else {}
        order = _drop_hidden(order, promos)[:top_k]
    except Exception:  # noqa: BLE001
        logger.exception("Promo retrieval lỗi")
        result.status, result.context = "error", PROMO_ERROR
        return result

    used_url_ids = set(order)
    top = max((float(hit.score) for hit in hits), default=1.0) or 1.0
    result.candidates = [_candidate(hit, top, None, (hit.payload or {}).get("url_id") in used_url_ids)
                         for hit in hits if (hit.payload or {}).get("url_id") is not None]
    if not order:
        scope_text = f" của hãng {', '.join(airlines)}" if airlines else ""
        result.status = "not_found"
        result.context = f"{ContextTag.SYS_NOT_FOUND}: Hiện chưa có chương trình khuyến mãi còn hạn{scope_text}."
        result.trace = {"retrieved": []}
        return result
    result.context = _promo_context(query, order, chunks, promos)
    result.programs = [(chunks[uid][0].get("airline") or "", promos[uid]) for uid in order if uid in promos]
    result.trace = {"retrieved": [
        {"chunk_id": payload.get("chunk_id"), "airline": payload.get("airline"), "section": payload.get("section"),
         "url": payload.get("source_url"), "category": "promotion", "dense": None, "rerank": None, "used": True}
        for uid in order for payload in chunks[uid][:1]]}
    return result


def _group_by_program(hits: list) -> tuple[list[int], dict[int, list[dict]]]:
    """1 trang = 1 chương trình: url_id theo thứ tự xuất hiện + payload các chunk của từng url_id."""
    order: list[int] = []
    chunks: dict[int, list[dict]] = {}
    for hit in hits:
        payload = hit.payload or {}
        uid = payload.get("url_id")
        if uid is None:
            continue
        if uid not in chunks:
            order.append(uid)
            chunks[uid] = []
        chunks[uid].append(payload)
    return order, chunks


def _drop_hidden(order: list[int], promos: dict[int, FlightPromotion]) -> list[int]:
    return [uid for uid in order if not (promos.get(uid) and promos[uid].hidden)]


def _format_day(day) -> str:
    return day.strftime("%d/%m/%Y") if day else "không ghi"


def _promo_context(query: str, order: list[int], chunks: dict[int, list[dict]],
                   promos: dict[int, FlightPromotion]) -> str:
    today = now().date()
    lines = [ContextTag.PROMO_INFO, f"- CÂU HỎI: {query}", f"- NGÀY HỆ THỐNG: {now_str()}"]
    for i, uid in enumerate(order, 1):
        payloads = chunks[uid]
        first = payloads[0]
        promo = promos.get(uid)
        if promo:
            lines += _promo_lines(i, first, promo, today)
        else:
            lines.append(f"\n▶ {i}. [{first.get('airline')}] {first.get('title')}")
        extra = [payload.get("text") for payload in payloads if payload.get("section") != PROMO_CARD_SECTION]
        extra = extra[:PROMO_EXTRA_CHUNKS]
        if extra:
            lines.append("   - Chi tiết: " + " ".join(extra)[:PROMO_EXTRA_MAX_CHARS])
        lines.append(f"   - Link chi tiết: {first.get('source_url')}")
    return "\n".join(lines)


def _promo_lines(i: int, first: dict, promo: FlightPromotion, today) -> list[str]:
    status = ""
    if promo.booking_start_date and promo.booking_start_date > today:
        status = f" (SẮP MỞ BÁN từ {_format_day(promo.booking_start_date)})"
    elif not promo.booking_end_date and not promo.travel_end_date:
        status = " (trang không ghi hạn — nhắc khách kiểm tra lại trên website hãng)"
    routes = ", ".join(f"{r.get('from') or '?'}→{r.get('to') or '?'}" for r in promo.routes or [])
    lines = [f"\n▶ {i}. [{first.get('airline')}] {promo.promo_name}{status}",
             f"   - Ưu đãi: {promo.discount_text or '—'}",
             f"   - Mã code: {promo.promo_code or 'Tự động áp dụng'}",
             f"   - Thời gian đặt vé: {_format_day(promo.booking_start_date)} – {_format_day(promo.booking_end_date)}",
             f"   - Thời gian bay: {_format_day(promo.travel_start_date)} – {_format_day(promo.travel_end_date)}"]
    if routes or promo.markets:
        lines.append(f"   - Áp dụng: {routes or ', '.join(promo.markets)}")
    lines.append(f"   - Điều kiện: {promo.conditions or '—'}")
    return lines


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _candidate(hit, top: float, rerank: float | None, used: bool) -> Candidate:
    payload = hit.payload or {}
    return Candidate(chunk_id=str(hit.id), airline=payload.get("airline"), category=payload.get("category"),
                     url=payload.get("source_url"), title=payload.get("title"), section=payload.get("section"),
                     text=payload.get("text") or "", parent_text=payload.get("parent_text"),
                     url_id=payload.get("url_id"), hybrid=round(float(hit.score) / top, 4),
                     rerank=round(rerank, 4) if rerank is not None else None, used=used)
