"""
Lõi truy xuất kho tri thức, dùng chung cho node chatbot và trang thử truy vấn (playground) của admin:

    result = await retrieve(query, categories, airlines, scope, top_k)
    result.candidates   → MỌI ứng viên (điểm hybrid, điểm rerank, có được dùng không)
    result.context      → đúng đoạn văn node đưa cho LLM (node_results)
    result.trace        → khoá "_trace" của node (trace_collector ghi vào chat_turn_logs.retrieved)

2 luồng (câu hỏi embed 1 lần cho mọi nhóm hãng / lần thử lại — chỉ rerank tách riêng):
  - chính sách (mọi category trừ promotion): nhiều hãng → làm riêng từng hãng rồi gộp (mỗi hãng top_k, ngân sách
    token và số ứng viên `candidates` chia đều); hybrid `candidates` ứng viên → bỏ trùng (khớp tuyệt đối + gần giống)
    → rerank (chuỗi "<tiêu đề> > <mục>\n<nội dung>" khi rerank_with_title — rerank_document) → chọn theo điểm
    rerank: ≥ min_rerank và ≥ rel_threshold × điểm top-1 của hãng, tối đa `max_per_url` chunk / trang, tối đa `top_k` chunk
    → cắt theo ngân sách token context → gom theo hãng, đưa parent_text. Không chunk nào qua ngưỡng: 1 hãng → 2 chunk
    đầu; nhiều hãng → hãng đó không có chunk nào (context ghi "Không tìm thấy dữ liệu cho hãng"), chỉ khi KHÔNG hãng
    nào qua ngưỡng mới lấy 2 chunk rerank cao nhất xét chung mọi hãng.
  - khuyến mãi (categories == ["promotion"]): hybrid `candidates` ứng viên → gom theo chương trình (url_id) → bỏ
    chương trình admin ẩn → 5 chương trình đầu, thông tin có cấu trúc lấy từ flight_promotions. Không hãng / nhiều
    hãng → tìm riêng từng hãng, mỗi hãng tối đa ceil(5 / số hãng) chương trình, hãng thiếu nhường suất cho hãng kia,
    gộp xen kẽ theo điểm (tìm chung thì hãng nhiều bài khớp chiếm hết 5 suất).

Tham số (RetrievalSettings) mặc định đọc từ .env (core/config.py: RAG_*). Ghi đè: retrieve(..., settings=…) cho 1 lần
gọi, hoặc `with use_settings(…)` cho cả node chạy bên trong (script đánh giá so sánh nhiều cấu hình).
Cấu hình cũ (candidates 30, top_k 6, max_per_url 99, near_dup_ratio 1.0, ngân sách lớn) chọn ĐÚNG như trước.
Đọc: Qdrant (hybrid_search), model rerank, flight_promotions.
"""
import asyncio
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from difflib import SequenceMatcher
from urllib.parse import urlsplit, urlunsplit

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app.ai_orchestrator.rag.embeddings import aembed_query, arerank
from app.ai_orchestrator.rag.kb_search import PROMO_CATEGORIES, hybrid_search
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME
from app.core import config
from app.core.constants import SUPPORTED_AIRLINES, ContextTag, now, now_str
from app.database.database import engine
from app.database.models.flight_promotion import FlightPromotion
from app.services.data_pipeline.config import CHARS_PER_TOKEN

logger = logging.getLogger(__name__)

# ── chính sách ──
V2_COLLECTION_PREFIX = "airline_kb_vi_v2"   # kho mới (E4): payload có content_hash, context_line
POLICY_FALLBACK_CHUNKS = 2   # không chunk nào qua ngưỡng (nhiều hãng: không hãng nào) → vẫn đưa 2 chunk rerank cao nhất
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
# các dòng của context chính sách (_policy_context) — graph/policy_by_airline tách context theo hãng dựa vào đúng chuỗi này
POLICY_QUESTION_PREFIX = "CÂU HỎI: "
AIRLINE_SECTION_PREFIX = "▶ HÃNG "
MISSING_AIRLINES_PREFIX = "(Không tìm thấy dữ liệu cho hãng: "
# văn bản luật (NĐ 208, TT 48 — payload doc_type "legal") áp dụng mọi hãng → 1 mục chung, mã đoạn QD-n (2 chữ như mã hãng:
# rag/sources.REF_CODE / CITATION đọc được)
LEGAL_DOC_TYPE = "legal"
LEGAL_CODE_PREFIX = "QD"
GENERAL_SECTION_NAME = "QUY ĐỊNH CHUNG"
GENERAL_SECTION_LINE = f"▶ {GENERAL_SECTION_NAME} (áp dụng mọi hãng):"
# hãng không có đoạn riêng nhưng có quy định chung — thay cho MISSING_AIRLINES_PREFIX (không phải "không có dữ liệu")
GENERAL_ONLY_AIRLINES_PREFIX = "(Không có quy định riêng của hãng: "
POLICY_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu chính sách đang gặp sự cố."
PROMO_ERROR = f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố."
# đầu câu "không có khuyến mãi" (phần sau tuỳ hãng) — graph/response_templates.py nhận ra → để LLM trả lời
PROMO_NOT_FOUND_PREFIX = f"{ContextTag.SYS_NOT_FOUND}: Hiện chưa có chương trình khuyến mãi còn hạn"


@dataclass(frozen=True)
class RetrievalSettings:
    """Tham số truy xuất (số ứng viên, top-k, ngưỡng rerank, giới hạn token…)."""
    candidates: int
    top_k: int
    min_rerank: float
    max_per_url: int
    context_max_tokens: int
    near_dup_ratio: float         # ≥ 1.0: chỉ bỏ trùng khớp tuyệt đối
    # mặc định TẮT (cấu hình cũ / test đối chiếu node cũ); settings_from_config bật theo .env
    min_chunk_words: int = 0      # chunk ít hơn chừng này từ → bỏ (RAG_MIN_CHUNK_WORDS)
    merge_contained: bool = False  # cùng URL + nội dung chứa nhau → giữ bản dài hơn (RAG_MERGE_CONTAINED)
    rerank_with_title: bool = False   # rerank chấm "<tiêu đề> > <mục>\n<nội dung>" (RAG_RERANK_WITH_TITLE) — xem rerank_document
    rel_threshold: float = 0.0    # giữ chunk có điểm rerank ≥ rel × điểm top-1 của nhóm hãng (RAG_REL_THRESHOLD); 0 = tắt
    dedup_content_hash: bool = False  # sau rerank, cùng content_hash chỉ giữ bản điểm cao nhất (RAG_DEDUP_CONTENT_HASH)
    prefetch: int = 0             # điểm mỗi nhánh dense / sparse trước RRF (RAG_PREFETCH); 0 = max(MIN_PREFETCH, candidates)
    rrf_keep: int = 0             # ứng viên giữ sau RRF, đưa vào bỏ trùng + rerank (RAG_RRF_KEEP); 0 = candidates
    max_per_family: int = 0       # tối đa chunk / họ trang (đường dẫn cha của URL — url_family) (RAG_MAX_PER_FAMILY); 0 = tắt
    family_cap_prefixes: tuple[str, ...] = ()   # chỉ cap họ có URL chứa 1 đoạn này (RAG_FAMILY_CAP_PREFIXES); () = mọi họ
    backfill_per_url: bool = False   # còn chỗ trong top_k → lấy bù chunk bị chặn bởi max_per_url (RAG_BACKFILL_PER_URL)

    def as_dict(self) -> dict:
        """Tham số dạng dict để ghi trace."""
        return asdict(self)

    def search_sizes(self) -> tuple[int, int]:
        """(giữ sau RRF, prefetch mỗi nhánh) — 0 → theo candidates như trước khi có 2 tham số này."""
        keep = self.rrf_keep or self.candidates
        return keep, max(MIN_PREFETCH, self.prefetch or self.candidates)


_override: ContextVar[RetrievalSettings | None] = ContextVar("retrieval_settings", default=None)


def settings_from_config() -> RetrievalSettings:
    """Tham số truy xuất đọc từ .env."""
    return RetrievalSettings(candidates=config.RAG_CANDIDATES, top_k=config.RAG_TOP_K,
                             min_rerank=config.RAG_MIN_RERANK, max_per_url=config.RAG_MAX_PER_URL,
                             context_max_tokens=config.RAG_CONTEXT_MAX_TOKENS,
                             near_dup_ratio=config.RAG_NEAR_DUP_RATIO, min_chunk_words=config.RAG_MIN_CHUNK_WORDS,
                             merge_contained=config.RAG_MERGE_CONTAINED, rerank_with_title=config.RAG_RERANK_WITH_TITLE,
                             rel_threshold=config.RAG_REL_THRESHOLD,
                             dedup_content_hash=content_hash_dedup_enabled(config.RAG_DEDUP_CONTENT_HASH,
                                                                           COLLECTION_NAME),
                             prefetch=config.RAG_PREFETCH, rrf_keep=config.RAG_RRF_KEEP,
                             max_per_family=config.RAG_MAX_PER_FAMILY,
                             family_cap_prefixes=config.RAG_FAMILY_CAP_PREFIXES,
                             backfill_per_url=config.RAG_BACKFILL_PER_URL)


def content_hash_dedup_enabled(flag: str, collection: str) -> bool:
    """auto → bật cho kho v2 (payload có content_hash); "1" / "0" → bật / tắt."""
    if flag == "auto":
        return collection.startswith(V2_COLLECTION_PREFIX)
    return flag == "1"


def current_settings() -> RetrievalSettings:
    """Tham số đang áp dụng: bản ghi đè nếu có, không thì theo .env."""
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
    """Một chunk ứng viên kèm điểm hybrid, điểm rerank và đã được dùng chưa."""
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
    """Kết quả truy xuất: context cho LLM và danh sách ứng viên cho trace."""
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
    # luồng chính sách: mã đoạn trong context ([VN-1], [VJ-2]…) → trang — final_response map dòng "NGUỒN:" của LLM
    # sang thẻ SHOW_SOURCES. Theo thứ tự trong context (mỗi hãng: rerank cao trước)
    refs: list["PolicyRef"] = field(default_factory=list)


@dataclass
class PolicyRef:
    """1 đoạn trong context chính sách: mã LLM dẫn trong dòng NGUỒN → trang hiện ở thẻ nguồn."""
    code: str                   # "VN-1" (không ngoặc)
    airline: str
    title: str
    url: str


async def retrieve(query: str, categories: list[str], airlines: list[str], scope: str | None = None,
                   top_k: int | None = None, settings: RetrievalSettings | None = None,
                   question: str | None = None) -> RetrievalResult:
    """categories == ["promotion"] → luồng khuyến mãi; còn lại → luồng chính sách (scope chỉ dùng ở đây).
    top_k (playground) ghi đè settings.top_k; luồng khuyến mãi chỉ đổi số chương trình khi truyền top_k.
    question: câu ghi ở dòng "CÂU HỎI:" (chính sách) / "- CÂU HỎI:" (khuyến mãi) của context cho final response khi khác câu
    dùng để TÌM `query` (node tìm bằng query_context model extract viết lại có dấu, final response vẫn thấy câu gốc của khách)."""
    settings = settings or current_settings()
    if list(categories) == PROMO_CATEGORIES:
        return await _retrieve_promotions(query, airlines, top_k or PROMO_TOP_K, settings, question or query)
    if top_k:
        settings = replace(settings, top_k=top_k)
    return await _retrieve_policy(query, list(categories), airlines, scope, settings, question or query)


# ── chính sách ────────────────────────────────────────────────────────────────────────────────────────────────

async def _retrieve_policy(query: str, categories: list[str], airlines: list[str], scope: str | None,
                           settings: RetrievalSettings, question: str) -> RetrievalResult:
    """Nhiều hãng (vd ["VN", "VJ"]) → tìm + rerank RIÊNG từng hãng (mỗi hãng top_k, ngân sách token chia đều) rồi
    gộp: tìm chung thì hãng có nhiều trang khớp hơn chiếm hết top_k, hãng kia không còn chunk nào.
    Hãng không có chunk qua min_rerank → không đưa chunk nào của hãng đó (đưa chunk điểm thấp thì LLM trả lời bằng
    nội dung không liên quan); không hãng nào qua ngưỡng → _fallback_across_airlines.
    0 / 1 hãng → 1 lần tìm như trước."""
    result = RetrievalResult(query=query, categories=categories, airlines=airlines, scope=scope, status="ok",
                             context="")
    groups = [[airline] for airline in airlines] if len(airlines) > 1 else [airlines]
    multi_airline = len(groups) > 1
    group_settings = _per_group_settings(settings, len(groups))
    try:
        query_vector = await aembed_query(query)
        picks = await asyncio.gather(*(
            _pick_policy_chunks(query, query_vector, categories, group, scope, group_settings,
                                fallback=not multi_airline)
            for group in groups))
    except Exception:  # noqa: BLE001
        logger.exception("Policy retrieval lỗi")
        result.status, result.context = "error", POLICY_ERROR
        return result

    found = [pick for pick in picks if pick is not None]
    if not found:
        result.status, result.context, result.trace = "not_found", POLICY_NOT_FOUND, {"retrieved": []}
        if scope and len(groups) == 1:
            result.scope = None                     # đã thử lại không lọc phạm vi (như trước)
        return result
    if any(pick.scope != scope for pick in found):
        result.scope = None                         # ít nhất 1 hãng phải bỏ lọc phạm vi mới ra kết quả
    if multi_airline and not any(pick.chosen for pick in found):
        _fallback_across_airlines(found, settings)
    result.candidates, retrieved = [], []
    for pick in found:
        candidates, trace_rows = _pick_report(pick, group_settings)
        result.candidates += candidates
        retrieved += trace_rows
    result.trace = {"retrieved": retrieved}
    chosen = [hit for pick in found for hit in pick.chosen]
    result.context, result.refs = _policy_context(question, scope, airlines, chosen)
    return result


@dataclass
class _PolicyPick:
    """Kết quả tìm + rerank + chọn chunk của 1 nhóm hãng."""
    scope: str | None           # phạm vi thực sự dùng (None nếu đã bỏ lọc phạm vi)
    unique: list                # ứng viên sau bỏ trùng, theo điểm hybrid
    ranked_all: list[tuple[int, float]]
    chosen: list


async def _pick_policy_chunks(query: str, query_vector: list[float], categories: list[str], airlines: list[str],
                              scope: str | None, settings: RetrievalSettings, fallback: bool) -> _PolicyPick | None:
    """hybrid → bỏ trùng → rerank → chọn chunk. Không có ứng viên → None. Lỗi → ném (caller trả status=error).
    fallback=False (nhiều hãng): không chunk nào qua ngưỡng → chosen rỗng (caller quyết định)."""
    keep, prefetch = settings.search_sizes()
    search = {"limit": keep, "candidates": prefetch, "query_vector": query_vector}
    used_scope = scope
    hits = await hybrid_search(query, categories, airlines, scope, **search)
    if not hits and scope:                       # lọc phạm vi quá chặt → thử lại không lọc
        used_scope = None
        hits = await hybrid_search(query, categories, airlines, None, **search)
    if not hits:
        return None
    unique = prune_chunks(deduplicate(hits, settings.near_dup_ratio), settings)
    if not unique:
        return None
    # rerank chấm điểm MỌI ứng viên (cùng 1 lần gọi model) → chọn đi dần theo thứ tự rerank
    documents = [rerank_document(hit.payload or {}, settings.rerank_with_title) for hit in unique]
    ranked_all = stable_ranking(await arerank(query, documents, len(unique)), unique)
    chosen = fit_token_budget(choose_chunks(unique, ranked_all, settings, fallback), settings.context_max_tokens)
    return _PolicyPick(used_scope, unique, ranked_all, chosen)


def stable_ranking(ranked: list[tuple[int, float]], hits: list) -> list[tuple[int, float]]:
    """Điểm rerank giảm dần, hoà điểm (fp16 dễ hoà) → theo id chunk: thứ tự không phụ thuộc thứ tự ứng viên đưa vào."""
    return sorted(ranked, key=lambda item: (-item[1], str(hits[item[0]].id)))


def rerank_document(payload: dict, with_title: bool) -> str:
    """Chuỗi đưa vào model rerank cho 1 chunk — NGUỒN DUY NHẤT (scripts/evaluation/evaluate_retrieval_dev_set dùng lại hàm này).
    with_title: "<tiêu đề> > <mục>\\n<nội dung>". Đo trên bộ eval dev 23/11/2026: chunk FAQ có câu hỏi nằm trong tên mục,
    phần text chỉ còn câu trả lời → rerank chỉ nội dung cho ~0.007 (rag-040, rag-049); kèm tiêu đề Hit@1 0.50 → 0.64."""
    text = payload.get("text") or ""
    # kho v2 biến thể b / c (E4): câu ngữ cảnh đứng trước nội dung — chỉ cho embed / BM25 / rerank, LLM không thấy
    context_line = payload.get("rerank_context")
    if context_line:
        text = f"{context_line}\n{text}"
    if not with_title:
        return text
    where = " > ".join(part for part in (payload.get("title"), payload.get("section")) if part)
    return f"{where}\n{text}" if where else text


def _fallback_across_airlines(picks: list[_PolicyPick], settings: RetrievalSettings) -> None:
    """Không hãng nào có chunk qua ngưỡng → POLICY_FALLBACK_CHUNKS chunk rerank cao nhất XÉT CHUNG mọi hãng (cùng 1
    model rerank → điểm so được giữa các hãng), như luật 1 hãng. Ghi thẳng vào pick.chosen của hãng có chunk đó."""
    ranked = [(score, pick, pick.unique[index])
              for pick in picks for index, score in pick.ranked_all[:POLICY_FALLBACK_CHUNKS]]
    ranked.sort(key=lambda item: item[0], reverse=True)
    best = ranked[:POLICY_FALLBACK_CHUNKS]
    kept_ids = {id(hit) for hit in fit_token_budget([hit for _, _, hit in best], settings.context_max_tokens)}
    for _score, pick, hit in best:
        if id(hit) in kept_ids:
            pick.chosen.append(hit)


def _per_group_settings(settings: RetrievalSettings, group_count: int) -> RetrievalSettings:
    """Mỗi hãng giữ top_k; ngân sách token context chia đều → tổng context không vượt RAG_CONTEXT_MAX_TOKENS;
    ứng viên mỗi hãng = ceil(candidates / số hãng) → tổng số cặp đưa vào rerank như khi tìm 1 lần (rerank là bước
    chậm nhất; 2 hãng × 50 cặp gấp đôi thời gian rerank)."""
    if group_count <= 1:
        return settings
    return replace(settings, context_max_tokens=max(1, settings.context_max_tokens // group_count),
                   candidates=math.ceil(settings.candidates / group_count),
                   prefetch=math.ceil(settings.prefetch / group_count), rrf_keep=math.ceil(settings.rrf_keep / group_count))


def _pick_report(pick: _PolicyPick, settings: RetrievalSettings) -> tuple[list[Candidate], list[dict]]:
    """(ứng viên cho playground, dòng trace cho chat_turn_logs.retrieved) của 1 nhóm hãng."""
    all_scores = dict(pick.ranked_all)
    trace_scores = dict(pick.ranked_all[:settings.top_k])    # trace chỉ ghi điểm của top_k (như trước khi tách)
    chosen_ids = {id(hit) for hit in pick.chosen}
    top = max((float(hit.score) for hit in pick.unique), default=1.0) or 1.0
    candidates = [_candidate(hit, top, all_scores.get(i), id(hit) in chosen_ids) for i, hit in enumerate(pick.unique)]
    trace_rows = [  # đọc bởi trace_collector — tab Trace ("dense" = điểm hybrid RRF, chuẩn hoá 0–1)
        {"chunk_id": str(hit.id), "airline": (hit.payload or {}).get("airline"),
         "title": (hit.payload or {}).get("title"),   # tiêu đề trang — tab Trace hiện kèm tên mục
         "section": (hit.payload or {}).get("section"), "url": (hit.payload or {}).get("source_url"),
         "category": (hit.payload or {}).get("category"), "dense": round(float(hit.score) / top, 4),
         "rerank": round(trace_scores[i], 4) if i in trace_scores else None, "used": id(hit) in chosen_ids}
        for i, hit in enumerate(pick.unique)]
    return candidates, trace_rows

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


def prune_chunks(hits: list, settings: RetrievalSettings) -> list:
    """Trước rerank: bỏ chunk quá ngắn (< min_chunk_words từ nội dung) và gộp chunk CÙNG URL có nội dung trùng / nằm
    trọn trong chunk khác (giữ bản dài hơn, ở vị trí của bản đứng trước). Nội dung = đoạn cha nếu có (đúng phần đưa LLM).
    Vì sao: context từng có "[VN-2] Hành khách cần xác nhận sức khỏe" (6 từ) và 2 đoạn FAQ cùng trang lặp nhau
    (log cfb12297) → chiếm suất top_k, LLM chép lặp hoặc bỏ sót ý ở đoạn sau."""
    kept: list = []
    kept_texts: list[str] = []
    for hit in hits:
        payload = hit.payload or {}
        text = " ".join(_context_text(payload).lower().split())
        if settings.min_chunk_words and len(text.split()) < settings.min_chunk_words:
            continue
        index = _contained_index(payload, text, kept, kept_texts) if settings.merge_contained else None
        if index is None:
            kept.append(hit)
            kept_texts.append(text)
        elif len(text) > len(kept_texts[index]):
            kept[index], kept_texts[index] = hit, text
    return kept


def _contained_index(payload: dict, text: str, kept: list, kept_texts: list[str]) -> int | None:
    """Vị trí chunk đã giữ cùng URL mà nội dung chứa / nằm trong chunk mới."""
    url = payload.get("source_url")
    for index, (other, other_text) in enumerate(zip(kept, kept_texts)):
        if (other.payload or {}).get("source_url") == url and (text in other_text or other_text in text):
            return index
    return None


def _exact_unique(hits: list) -> list:
    """Bỏ các chunk trùng nội dung hoàn toàn."""
    seen, unique = set(), []
    for hit in hits:
        content = ((hit.payload or {}).get("text") or "").strip()
        if content and content not in seen:
            seen.add(content)
            unique.append(hit)
    return unique


def _near_same(a: str, b: str, ratio: float) -> bool:
    """Hai đoạn gần như giống nhau (cùng dãy số liệu và đủ tỉ lệ giống)."""
    if a == b:
        return True
    if NUMBER.findall(a) != NUMBER.findall(b):                 # khác số liệu (kg, giá, kích thước…) → giữ cả hai
        return False
    if min(len(a), len(b)) < ratio * max(len(a), len(b)):      # độ dài lệch nhiều → không thể giống ≥ ratio
        return False
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    # quick_ratio là cận trên rẻ của ratio → loại nhanh phần lớn cặp trước khi tính ratio thật (O(n·m))
    return matcher.real_quick_ratio() >= ratio and matcher.quick_ratio() >= ratio and matcher.ratio() >= ratio


def choose_chunks(unique: list, ranked: list[tuple[int, float]], settings: RetrievalSettings,
                  fallback: bool = True) -> list:
    """Theo thứ tự rerank: điểm ≥ min_rerank và ≥ rel_threshold × điểm top-1, mỗi trang tối đa max_per_url chunk,
    tối đa top_k chunk. (max_per_url lớn, rel 0 → đúng như cũ: các chunk ≥ ngưỡng trong top_k vị trí đầu.)
    backfill_per_url: chọn xong còn chỗ trong top_k → lấy bù (theo thứ tự rerank) các chunk chỉ bị chặn vì trang đã đủ
    max_per_url; kết quả xếp lại theo thứ tự rerank. Chunk bị chặn vì giới hạn họ trang vẫn bị chặn.
    Không chunk nào qua ngưỡng: fallback → POLICY_FALLBACK_CHUNKS chunk đầu (trong số còn lại sau ngưỡng tương đối);
    không fallback → []. `ranked` là của 1 nhóm hãng → ngưỡng tương đối tính riêng từng hãng."""
    if settings.dedup_content_hash:
        ranked = drop_same_content_hash(unique, ranked)
    ranked = above_relative_threshold(ranked, settings.rel_threshold)
    chosen: list = []
    per_url: Counter = Counter()
    per_family: Counter = Counter()
    chosen_ranks: list[int] = []          # vị trí trong ranked của từng chunk đã chọn — để xếp lại sau lượt bù
    url_blocked: list[int] = []           # vị trí trong ranked của chunk chỉ bị chặn vì trang đã đủ max_per_url
    for rank, (index, score) in enumerate(ranked):
        if len(chosen) >= settings.top_k or score < settings.min_rerank:   # ranked giảm dần → dừng được
            break
        url = (unique[index].payload or {}).get("source_url")
        family = url_family(url or "")
        if family_capped(url or "", settings) and per_family[family] >= settings.max_per_family:
            continue
        if per_url[url] >= settings.max_per_url:
            url_blocked.append(rank)
            continue
        per_url[url] += 1
        per_family[family] += 1
        chosen.append(unique[index])
        chosen_ranks.append(rank)
    if settings.backfill_per_url and url_blocked and len(chosen) < settings.top_k:
        chosen = _backfill_blocked(unique, ranked, chosen_ranks, url_blocked, settings.top_k)
    if chosen or not fallback:
        return chosen
    return [unique[i] for i, _ in ranked[:POLICY_FALLBACK_CHUNKS]]


def _backfill_blocked(unique: list, ranked: list[tuple[int, float]], chosen_ranks: list[int],
                      url_blocked: list[int], top_k: int) -> list:
    """Thêm chunk bị chặn vì max_per_url (điểm cao trước) tới khi đủ top_k; trả danh sách theo thứ tự rerank.
    url_blocked chỉ gồm chunk đã qua min_rerank (vòng chọn dừng ở chunk đầu tiên dưới ngưỡng)."""
    extra = url_blocked[:top_k - len(chosen_ranks)]
    return [unique[ranked[rank][0]] for rank in sorted(chosen_ranks + extra)]


def family_capped(url: str, settings: RetrievalSettings) -> bool:
    """Chunk của URL này có bị giới hạn theo họ không: max_per_family > 0 VÀ (không có danh sách họ, hoặc URL — bỏ
    #anchor — chứa 1 đoạn trong family_cap_prefixes)."""
    if not settings.max_per_family:
        return False
    if not settings.family_cap_prefixes:
        return True
    page = url.split("#", 1)[0]
    return any(prefix in page for prefix in settings.family_cap_prefixes)


def url_family(url: str) -> str:
    """Họ trang = scheme + host + đường dẫn cha (bỏ #anchor, query): …/fare-types/fare-US-eco → …/fare-types.
    Đường dẫn cha rỗng (trang chỉ khác nhau ở query — 2 văn bản luật trên chinhphu.vn) → họ = cả URL (bỏ #anchor), để
    mỗi trang như vậy là 1 họ riêng."""
    parts = urlsplit(url.strip())
    parent = parts.path.rstrip("/").rsplit("/", 1)[0] if "/" in parts.path.strip("/") else ""
    if not parent:
        return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, parts.query, ""))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parent, "", ""))


def drop_same_content_hash(unique: list, ranked: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """Kho v2: 1 nội dung có thể nằm ở nhiều chunk (cùng đoạn ở trang khác tiêu đề — E3 không gộp, hoặc chunk luật
    nạp cho từng hãng). `ranked` giảm dần → giữ lần gặp đầu (điểm rerank cao nhất) của mỗi content_hash. Chunk không
    có content_hash (kho v1) luôn giữ."""
    seen: set[str] = set()
    kept = []
    for index, score in ranked:
        content_hash = (unique[index].payload or {}).get("content_hash")
        if content_hash and content_hash in seen:
            continue
        if content_hash:
            seen.add(content_hash)
        kept.append((index, score))
    return kept


def above_relative_threshold(ranked: list[tuple[int, float]], rel_threshold: float) -> list[tuple[int, float]]:
    """Bỏ điểm < rel_threshold × điểm cao nhất (`ranked` giảm dần → top-1 luôn giữ); rel ≤ 0 → giữ nguyên.
    Đo dev 23/11/2026 (rerank kèm tiêu đề, min_rerank 0.02): rel 0.2 → độ chính xác context 0.27 → 0.33, Recall
    không đổi; rel 0.3 bắt đầu làm Recall VJ giảm."""
    if not ranked or rel_threshold <= 0:
        return ranked
    cutoff = rel_threshold * ranked[0][1]
    return [(index, score) for index, score in ranked if score >= cutoff]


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
    """Nội dung đưa vào context: đoạn cha nếu có, không thì chính chunk."""
    return payload.get("parent_text") or payload.get("text") or ""


def _policy_context(query: str, scope: str | None, airlines: list[str], chosen: list) -> tuple[str, list[PolicyRef]]:
    """(đoạn văn đưa LLM, mã đoạn → trang). Chunk văn bản luật (doc_type "legal") → 1 mục QUY ĐỊNH CHUNG (mã QD-n);
    chunk còn lại gom theo hãng, mỗi đoạn cha chỉ 1 lần / hãng, kèm nguồn.
    `scope` là phạm vi node phát hiện từ câu hỏi (ghi chú cho LLM), không phải phạm vi lọc cuối cùng.
    Vì sao tách luật: kho v2 nạp mỗi chunk luật thành 1 point / hãng (cùng content_hash) → trước 28/11/2026 bản của hãng
    xếp sau bị coi là trùng đoạn của hãng đầu và rơi mất, hãng đó thành "Không tìm thấy dữ liệu" (e8 câu 5, NĐ 208)."""
    legal = _unique_legal([hit.payload for hit in chosen if _is_legal(hit.payload)])
    grouped = _group_by_airline([hit.payload for hit in chosen if not _is_legal(hit.payload)])

    lines = [ContextTag.POLICY_INFO, f"{POLICY_QUESTION_PREFIX}{query}"]
    if scope:
        lines.append(f"(Câu hỏi về chặng {'quốc tế' if scope == 'international' else 'nội địa'}.)")
    without_own = sorted(set(airlines or []) - set(grouped))
    if without_own and legal:
        lines.append(f"{GENERAL_ONLY_AIRLINES_PREFIX}{', '.join(without_own)} — trả lời theo {GENERAL_SECTION_NAME}.)")
    elif without_own:
        lines.append(f"{MISSING_AIRLINES_PREFIX}{', '.join(without_own)} — nói rõ với khách.)")
    refs: list[PolicyRef] = []
    if legal:
        lines.append(f"\n{GENERAL_SECTION_LINE}")
        refs += _context_entries(lines, LEGAL_CODE_PREFIX, legal)
    for airline, items in grouped.items():
        lines.append(f"\n{AIRLINE_SECTION_PREFIX}{airline}:")
        refs += _context_entries(lines, airline, items)
    return "\n".join(lines), refs


def _is_legal(payload: dict) -> bool:
    """Chunk có thuộc văn bản pháp luật chung không."""
    return payload.get("doc_type") == LEGAL_DOC_TYPE


def _unique_legal(payloads: list[dict]) -> list[dict]:
    """Bản đầu của mỗi content_hash (mỗi chunk luật có 1 bản / hãng); thiếu content_hash → so nội dung."""
    seen, unique = set(), []
    for payload in payloads:
        key = payload.get("content_hash") or _context_text(payload)
        if key not in seen:
            seen.add(key)
            unique.append(payload)
    return unique


def _group_by_airline(payloads: list[dict]) -> dict[str, list[dict]]:
    """{hãng: đoạn}; 2 chunk cùng đoạn cha của 1 hãng → chỉ đưa 1 lần (đoạn của hãng khác không tính)."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    used_contexts: dict[str, set[str]] = defaultdict(set)
    for payload in payloads:
        airline = payload.get("airline", "?")
        context = _context_text(payload)
        if context in used_contexts[airline]:
            continue
        used_contexts[airline].add(context)
        grouped[airline].append(payload)
    return grouped


def _context_entries(lines: list[str], code_prefix: str, payloads: list[dict]) -> list[PolicyRef]:
    """Ghi các đoạn "[<mã>-i] <tiêu đề> > <mục>" vào `lines`, trả mã đoạn → trang."""
    refs = []
    for i, payload in enumerate(payloads, 1):
        where = " > ".join(x for x in [payload.get("title"), payload.get("section")] if x)
        note = CATEGORY_NOTE.get(payload.get("category"), "")
        lines.append(f"  [{code_prefix}-{i}] {where}{f' ({note})' if note else ''}\n  {_context_text(payload)}"
                     f"\n  Nguồn: {payload.get('source_url', '')}")
        refs.append(PolicyRef(code=f"{code_prefix}-{i}", airline=code_prefix,
                              title=payload.get("title") or payload.get("section") or "",
                              url=payload.get("source_url") or ""))
    return refs


# ── khuyến mãi ────────────────────────────────────────────────────────────────────────────────────────────────

def load_promotions(url_ids: list[int]) -> dict[int, FlightPromotion]:
    """Trả cả dòng ẩn (hidden) — để bỏ luôn chunk của khuyến mãi bị ẩn, phòng khi Qdrant chưa kịp cập nhật."""
    with Session(engine) as session:
        rows = session.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(url_ids))).all()
        return {row.url_id: row for row in rows}


async def _retrieve_promotions(query: str, airlines: list[str], top_k: int, settings: RetrievalSettings,
                               question: str) -> RetrievalResult:
    """1 hãng → 1 lần tìm như trước. Không hãng / nhiều hãng → tìm riêng từng hãng rồi chia suất (_merge_programs)."""
    result = RetrievalResult(query=query, categories=list(PROMO_CATEGORIES), airlines=airlines, scope=None,
                             status="ok", context="")
    groups = [airlines] if len(airlines) == 1 else [[airline] for airline in (airlines or SUPPORTED_AIRLINES)]
    search = {"limit": settings.candidates, "candidates": max(MIN_PREFETCH, settings.candidates)}
    try:
        query_vector = await aembed_query(query)
        hit_lists = await asyncio.gather(*(
            hybrid_search(query, PROMO_CATEGORIES, group, query_vector=query_vector, **search) for group in groups))
        grouped = [_group_by_program(hits) for hits in hit_lists]
        all_ids = [uid for group_order, _ in grouped for uid in group_order]
        promos = await run_in_threadpool(load_promotions, all_ids) if all_ids else {}
        orders = [_drop_hidden(group_order, promos) for group_order, _ in grouped]
    except Exception:  # noqa: BLE001
        logger.exception("Promo retrieval lỗi")
        result.status, result.context = "error", PROMO_ERROR
        return result

    hits = [hit for group_hits in hit_lists for hit in group_hits]
    chunks = {uid: payloads for _, group_chunks in grouped for uid, payloads in group_chunks.items()}
    if len(orders) == 1:
        order = orders[0][:top_k]
    else:
        order = _merge_programs(orders, _program_scores(hits), top_k)

    used_url_ids = set(order)
    top = max((float(hit.score) for hit in hits), default=1.0) or 1.0
    result.candidates = [_candidate(hit, top, None, (hit.payload or {}).get("url_id") in used_url_ids)
                         for hit in hits if (hit.payload or {}).get("url_id") is not None]
    if not order:
        scope_text = f" của hãng {', '.join(airlines)}" if airlines else ""
        result.status = "not_found"
        result.context = f"{PROMO_NOT_FOUND_PREFIX}{scope_text}."
        result.trace = {"retrieved": []}
        return result
    result.context = _promo_context(question, order, chunks, promos)
    result.programs = [(chunks[uid][0].get("airline") or "", promos[uid]) for uid in order if uid in promos]
    result.trace = {"retrieved": [
        {"chunk_id": payload.get("chunk_id"), "airline": payload.get("airline"), "title": payload.get("title"),
         "section": payload.get("section"),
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
    """Bỏ các khuyến mãi bị ẩn."""
    return [uid for uid in order if not (promos.get(uid) and promos[uid].hidden)]


def _program_scores(hits: list) -> dict[int, float]:
    """url_id → điểm hybrid cao nhất trong các chunk của chương trình."""
    scores: dict[int, float] = {}
    for hit in hits:
        uid = (hit.payload or {}).get("url_id")
        if uid is not None:
            scores[uid] = max(scores.get(uid, float("-inf")), float(hit.score))
    return scores


def _merge_programs(orders: list[list[int]], scores: dict[int, float], top_k: int) -> list[int]:
    """Chia top_k suất cho các hãng: mỗi hãng tối đa ceil(top_k / số hãng); hãng không đủ chương trình → suất thừa
    nhường cho hãng có chương trình kế tiếp điểm cao nhất. Gộp xen kẽ: vòng 1 = chương trình tốt nhất của mỗi hãng
    (xếp theo điểm), vòng 2 = chương trình thứ 2…; cắt ở top_k (vòng cuối thiếu suất → bỏ chương trình điểm thấp)."""
    quota = math.ceil(top_k / len(orders))
    taken = [min(len(order), quota) for order in orders]
    while sum(taken) < top_k:
        open_groups = [i for i, order in enumerate(orders) if taken[i] < len(order)]
        if not open_groups:
            break
        best = max(open_groups, key=lambda i: scores.get(orders[i][taken[i]], 0.0))
        taken[best] += 1
    merged: list[int] = []
    for round_index in range(max(taken, default=0)):
        row = [order[round_index] for order, count in zip(orders, taken) if round_index < count]
        merged += sorted(row, key=lambda uid: scores.get(uid, 0.0), reverse=True)
    return merged[:top_k]


def _format_day(day) -> str:
    """Ngày dạng dd/mm/yyyy, không có thì "không ghi"."""
    return day.strftime("%d/%m/%Y") if day else "không ghi"


def _promo_context(question: str, order: list[int], chunks: dict[int, list[dict]],
                   promos: dict[int, FlightPromotion]) -> str:
    """Context khuyến mãi cho LLM: câu hỏi, ngày hệ thống và từng chương trình."""
    today = now().date()
    lines = [ContextTag.PROMO_INFO, f"- CÂU HỎI: {question}", f"- NGÀY HỆ THỐNG: {now_str()}"]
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
    """Các dòng mô tả một chương trình khuyến mãi."""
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
    """Đổi kết quả tìm kiếm thành Candidate kèm điểm."""
    payload = hit.payload or {}
    return Candidate(chunk_id=str(hit.id), airline=payload.get("airline"), category=payload.get("category"),
                     url=payload.get("source_url"), title=payload.get("title"), section=payload.get("section"),
                     text=payload.get("text") or "", parent_text=payload.get("parent_text"),
                     url_id=payload.get("url_id"), doc_type=payload.get("doc_type"),
                     hybrid=round(float(hit.score) / top, 4), hybrid_score=float(hit.score),
                     rerank=round(rerank, 4) if rerank is not None else None, used=used)
