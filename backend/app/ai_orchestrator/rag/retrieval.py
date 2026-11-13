"""
Lõi truy xuất kho tri thức, dùng chung cho node chatbot và trang thử truy vấn (playground) của admin:

    result = await retrieve(query, categories, airlines, scope, top_k)
    result.candidates   → MỌI ứng viên (điểm hybrid, điểm rerank, có được dùng không)
    result.context      → đúng đoạn văn node đưa cho LLM (node_results)
    result.trace        → khoá "_trace" của node (trace_collector ghi vào chat_turn_logs.retrieved)

2 luồng:
  - chính sách (mọi category trừ promotion): hybrid `candidates` ứng viên → bỏ trùng (khớp tuyệt đối + gần giống)
    → rerank → chọn theo điểm rerank: ≥ min_rerank, tối đa `max_per_url` chunk / trang, tối đa `top_k` chunk
    (không chunk nào qua ngưỡng → 2 chunk đầu) → cắt theo ngân sách token context → gom theo hãng, đưa parent_text.
  - khuyến mãi (categories == ["promotion"]): hybrid `candidates` ứng viên → gom theo chương trình (url_id) → bỏ
    chương trình admin ẩn → 5 chương trình đầu, thông tin có cấu trúc lấy từ flight_promotions.

Tham số (RetrievalSettings) mặc định đọc từ .env (core/config.py: RAG_*). Ghi đè: retrieve(..., settings=…) cho 1 lần
gọi, hoặc `with use_settings(…)` cho cả node chạy bên trong (script đánh giá so sánh nhiều cấu hình).
Cấu hình cũ (candidates 30, top_k 6, max_per_url 99, near_dup_ratio 1.0, ngân sách lớn) chọn ĐÚNG như trước.
Đọc: Qdrant (hybrid_search), model rerank, flight_promotions.
"""
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from difflib import SequenceMatcher

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app.ai_orchestrator.rag.embeddings import arerank
from app.ai_orchestrator.rag.kb_search import PROMO_CATEGORIES, hybrid_search
from app.core import config
from app.core.constants import ContextTag, now, now_str
from app.database.database import engine
from app.database.models.flight_promotion import FlightPromotion
from app.services.data_pipeline.config import CHARS_PER_TOKEN

logger = logging.getLogger(__name__)

# ── chính sách ──
POLICY_FALLBACK_CHUNKS = 2   # không chunk nào qua ngưỡng → vẫn đưa 2 chunk rerank cao nhất
# mỗi nhánh dense / sparse của hybrid_search lấy ít nhất chừng này điểm trước khi gộp RRF (= mặc định cũ của kb_search)
MIN_PREFETCH = 40
NON_WORD = re.compile(r"[\W_]+")             # chuẩn hoá trước khi so trùng: bỏ khoảng trắng, dấu câu
NUMBER = re.compile(r"\d+")
CATEGORY_NOTE = {"notice": "thông báo", "travel_tip": "cẩm nang", "service": "dịch vụ/FAQ", "loyalty": "hội viên",
                 "airport_guide": "sân bay"}
# ── khuyến mãi ── (số ứng viên dùng chung RetrievalSettings.candidates)
PROMO_TOP_K = 5              # số chương trình đưa vào context / thẻ — KHÔNG theo RAG_TOP_K (10 thẻ khuyến mãi là quá nhiều)
PROMO_CARD_SECTION = "Thông tin chương trình"     # chunk thẻ tóm tắt do chunker dựng — không lặp lại ở "Chi tiết"
PROMO_EXTRA_CHUNKS = 2
PROMO_EXTRA_MAX_CHARS = 800

POLICY_NOT_FOUND = f"{ContextTag.SYS_NOT_FOUND}: Chưa có dữ liệu chính sách cho câu hỏi này."
POLICY_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu chính sách đang gặp sự cố."
PROMO_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố."


@dataclass(frozen=True)
class RetrievalSettings:
    candidates: int
    top_k: int
    min_rerank: float
    max_per_url: int
    context_max_tokens: int
    near_dup_ratio: float         # ≥ 1.0: chỉ bỏ trùng khớp tuyệt đối

    def as_dict(self) -> dict:
        return asdict(self)


_override: ContextVar[RetrievalSettings | None] = ContextVar("retrieval_settings", default=None)


def settings_from_config() -> RetrievalSettings:
    return RetrievalSettings(candidates=config.RAG_CANDIDATES, top_k=config.RAG_TOP_K,
                             min_rerank=config.RAG_MIN_RERANK, max_per_url=config.RAG_MAX_PER_URL,
                             context_max_tokens=config.RAG_CONTEXT_MAX_TOKENS,
                             near_dup_ratio=config.RAG_NEAR_DUP_RATIO)


def current_settings() -> RetrievalSettings:
    return _override.get() or settings_from_config()


@contextmanager
def use_settings(settings: RetrievalSettings) -> Iterator[None]:
    """Mọi retrieve() chạy bên trong khối (kể cả qua node) dùng `settings` — ContextVar: an toàn với async."""
    token = _override.set(settings)
    try:
        yield
    finally:
        _override.reset(token)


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
    doc_type: str | None        # payload chunk (page / faq…)
    hybrid: float               # điểm RRF chuẩn hoá 0–1 theo ứng viên cao nhất (trace gọi là "dense")
    rerank: float | None        # luồng khuyến mãi không rerank → None
    used: bool                  # có nằm trong context đưa cho LLM không
    hybrid_score: float = 0.0   # điểm RRF gốc Qdrant trả (chưa chuẩn hoá) — script in top-k cần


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
                   top_k: int | None = None, settings: RetrievalSettings | None = None) -> RetrievalResult:
    """categories == ["promotion"] → luồng khuyến mãi; còn lại → luồng chính sách (scope chỉ dùng ở đây).
    top_k (playground) ghi đè settings.top_k; luồng khuyến mãi chỉ đổi số chương trình khi truyền top_k."""
    settings = settings or current_settings()
    if list(categories) == PROMO_CATEGORIES:
        return await _retrieve_promotions(query, airlines, top_k or PROMO_TOP_K, settings)
    if top_k:
        settings = replace(settings, top_k=top_k)
    return await _retrieve_policy(query, list(categories), airlines, scope, settings)


# ── chính sách ────────────────────────────────────────────────────────────────────────────────────────────────

async def _retrieve_policy(query: str, categories: list[str], airlines: list[str], scope: str | None,
                           settings: RetrievalSettings) -> RetrievalResult:
    result = RetrievalResult(query=query, categories=categories, airlines=airlines, scope=scope, status="ok",
                             context="")
    search = {"limit": settings.candidates, "candidates": max(MIN_PREFETCH, settings.candidates)}
    try:
        hits = await hybrid_search(query, categories, airlines, scope, **search)
        if not hits and scope:                       # lọc phạm vi quá chặt → thử lại không lọc
            result.scope = None
            hits = await hybrid_search(query, categories, airlines, None, **search)
        if not hits:
            result.status, result.context, result.trace = "not_found", POLICY_NOT_FOUND, {"retrieved": []}
            return result
        unique = deduplicate(hits, settings.near_dup_ratio)
        # rerank chấm điểm MỌI ứng viên (cùng 1 lần gọi model) → chọn đi dần theo thứ tự rerank
        ranked_all = await arerank(query, [hit.payload["text"] for hit in unique], len(unique))
        ranked = ranked_all[:settings.top_k]
        chosen = fit_token_budget(choose_chunks(unique, ranked_all, settings), settings.context_max_tokens)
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


def deduplicate(hits: list, near_dup_ratio: float = 1.0) -> list:
    """Bỏ trùng trước khi rerank, giữ hit đứng trước (điểm hybrid cao hơn). Cùng đoạn văn hay xuất hiện ở nhiều
    trang (vd fare-…-eco và fare-…-eco-popup chỉ khác vài chữ). near_dup_ratio ≥ 1: chỉ khớp tuyệt đối (như cũ);
    < 1: thêm khớp sau khi bỏ khoảng trắng / dấu câu, và giống nhau ≥ near_dup_ratio (difflib) VỚI ĐIỀU KIỆN dãy con
    số giống hệt: "hạng Eco 7kg" và "hạng Deluxe 10kg" chỉ khác vài ký tự nhưng là 2 thông tin khác nhau."""
    if near_dup_ratio >= 1.0:
        return _exact_unique(hits)
    unique, kept_keys = [], []
    for hit in hits:
        key = NON_WORD.sub("", ((hit.payload or {}).get("text") or "").lower())
        if key and not any(_near_same(key, kept, near_dup_ratio) for kept in kept_keys):
            kept_keys.append(key)
            unique.append(hit)
    return unique


def _exact_unique(hits: list) -> list:
    seen, unique = set(), []
    for hit in hits:
        content = ((hit.payload or {}).get("text") or "").strip()
        if content and content not in seen:
            seen.add(content)
            unique.append(hit)
    return unique


def _near_same(a: str, b: str, ratio: float) -> bool:
    if a == b:
        return True
    if NUMBER.findall(a) != NUMBER.findall(b):                 # khác số liệu (kg, giá, kích thước…) → giữ cả hai
        return False
    if min(len(a), len(b)) < ratio * max(len(a), len(b)):      # độ dài lệch nhiều → không thể giống ≥ ratio
        return False
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    # quick_ratio là cận trên rẻ của ratio → loại nhanh phần lớn cặp trước khi tính ratio thật (O(n·m))
    return matcher.real_quick_ratio() >= ratio and matcher.quick_ratio() >= ratio and matcher.ratio() >= ratio


def choose_chunks(unique: list, ranked: list[tuple[int, float]], settings: RetrievalSettings) -> list:
    """Theo thứ tự rerank: điểm ≥ min_rerank, mỗi trang tối đa max_per_url chunk, tối đa top_k chunk.
    (max_per_url lớn → đúng như cũ: các chunk ≥ ngưỡng trong top_k vị trí đầu.)"""
    chosen: list = []
    per_url: Counter = Counter()
    for index, score in ranked:
        if len(chosen) >= settings.top_k or score < settings.min_rerank:   # ranked giảm dần → dừng được
            break
        url = (unique[index].payload or {}).get("source_url")
        if per_url[url] >= settings.max_per_url:
            continue
        per_url[url] += 1
        chosen.append(unique[index])
    return chosen or [unique[i] for i, _ in ranked[:POLICY_FALLBACK_CHUNKS]]


def fit_token_budget(chosen: list, max_tokens: int) -> list:
    """Cắt theo thứ tự rerank khi context vượt ngân sách (luôn giữ chunk đầu). Chunk cùng đoạn cha với chunk đã giữ
    không tốn thêm (context chỉ đưa đoạn cha 1 lần)."""
    kept, seen_contexts, total = [], set(), 0
    for hit in chosen:
        context = _context_text(hit.payload)
        if context in seen_contexts:
            kept.append(hit)
            continue
        cost = estimate_tokens(context)
        if kept and total + cost > max_tokens:
            break
        seen_contexts.add(context)
        total += cost
        kept.append(hit)
    return kept


def estimate_tokens(text: str) -> int:
    """Cùng cách ước lượng với pipeline (chunker.ntok): CHARS_PER_TOKEN ký tự tiếng Việt / token."""
    return int(len(text or "") / CHARS_PER_TOKEN) + 1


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


async def _retrieve_promotions(query: str, airlines: list[str], top_k: int,
                               settings: RetrievalSettings) -> RetrievalResult:
    result = RetrievalResult(query=query, categories=list(PROMO_CATEGORIES), airlines=airlines, scope=None,
                             status="ok", context="")
    try:
        hits = await hybrid_search(query, PROMO_CATEGORIES, airlines, limit=settings.candidates,
                                   candidates=max(MIN_PREFETCH, settings.candidates))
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
                     url_id=payload.get("url_id"), doc_type=payload.get("doc_type"),
                     hybrid=round(float(hit.score) / top, 4), hybrid_score=float(hit.score),
                     rerank=round(rerank, 4) if rerank is not None else None, used=used)
