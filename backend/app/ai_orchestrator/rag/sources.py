"""
Nguồn của câu trả lời chính sách — CHỈ các trang LLM thực sự dùng để trả lời.

final-v2 (mặc định): link_citations đổi mã đoạn "[VN-6]" LLM ghi cuối mỗi ý thành link Markdown ngay trong nội dung,
chữ hiển thị = tiêu đề trang rút gọn (link_text). Phần dưới (thẻ SHOW_SOURCES theo dòng NGUỒN) chỉ còn cho final-v1 /
eval / playground.

final-v1 — final_response_node gọi:
  - split_sources_line(câu trả lời) → tách dòng cuối "NGUỒN: [VN-1], [VJ-2]" (final_prompt quy tắc 13) khỏi câu trả lời
    (khách không thấy, không lưu vào lịch sử);
  - sources_for_reply(policy_sources, mã) → mã đoạn → trang theo context của lượt (retrieval.PolicyRef, state
    policy_sources). Không có dòng NGUỒN (LLM quên) → fallback: mỗi hãng 1 trang rerank cao nhất (đoạn đầu của hãng
    trong context). "NGUỒN: không" → không thẻ. Bỏ trùng URL, tối đa MAX_SOURCES.
Trước đây thẻ = mọi trang có chunk đưa cho LLM (sources_from_candidates, giờ chỉ playground / script dùng) → thẻ hay
lệch câu trả lời (trang của hãng / mục LLM không nhắc tới).

Chuẩn hoá URL trước khi bỏ trùng:
  - bỏ phần "#…": các URL dạng support/faq#<nhóm>, monthly-offers#<slug> là định danh TỰ ĐẶT của pipeline (FAQ
    chép tay, popup khuyến mãi) — trình duyệt mở đúng trang gốc, mảnh "#slug" không có trên website hãng.
  - Vietjet: link mở bằng host newweb.vietjetair.com (người dùng chọn 11/2026; pipeline cũng lưu URL VJ theo host
    này — data_pipeline/airlines/vj.py). Đổi host tại VJ_LINK_HOST nếu cần.
"""
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from app.core.constants import AIRLINE_NAMES

from app.ai_orchestrator.rag.retrieval import Candidate
from app.schemas.ui_actions import MAX_SOURCES, SourceItem

VJ_HOSTS = {"www.vietjetair.com", "vietjetair.com", "newweb.vietjetair.com"}
VJ_LINK_HOST = "newweb.vietjetair.com"
# dòng NGUỒN: "NGUỒN: [VN-1], [VJ-2]" / "NGUỒN: không". Nhận cả biến thể LLM hay tự viết: in đậm ("**Nguồn:**"),
# gạch đầu dòng, không ngoặc ("VN-1"), không dấu ("Nguon")
SOURCES_LINE = re.compile(r"^[\s*_>#-]*ngu(?:ồ|ô|o)n[\s*_]*:(.*)$", re.IGNORECASE)
REF_CODE = re.compile(r"\b([A-Z0-9]{2})\s*-\s*(\d+)\b")
# final-v2: mã đoạn LLM ghi cuối mỗi ý — "[VN-6]", "[VN-6, VJ-2]", "[vn - 6]"; "QD-n" = đoạn QUY ĐỊNH CHUNG (văn bản
# luật, retrieval.LEGAL_CODE_PREFIX — 28/11/2026)
CITATION = re.compile(r"[ \t]*\[\s*((?:VN|VJ|QD)\s*-\s*\d+(?:\s*[,;]\s*(?:VN|VJ|QD)\s*-\s*\d+)*)\s*\]", re.IGNORECASE)
# 2 mã liền nhau "[VN-1] [VN-6]" / "[VN-1], [VN-6]" → gộp "[VN-1, VN-6]" TRƯỚC khi đổi thành link, để giới hạn số link
# tính trên cả cụm (lookahead: dấu "[" sau phải mở đầu 1 mã)
ADJACENT_CODES = re.compile(r"((?:VN|VJ|QD)\s*-\s*\d+)\s*\][ \t]*,?[ \t]*\[\s*(?=(?:VN|VJ|QD)\s*-\s*\d+)",
                            re.IGNORECASE)
# tối đa chừng này link trong 1 cặp ngoặc — 6 link liền nhau làm câu khó đọc (eval 23/11/2026, real-14); link dư bị bỏ
# (URL đó chưa tính là đã gắn → lần dẫn sau vẫn được gắn)
MAX_LINKS_PER_GROUP = 3
# 2 nhóm link liền nhau, cách nhau bởi khoảng trắng hoặc dấu phẩy ("… ([A](u1)) ([B](u2))", "…)), ([B]…" — LLM ghi
# "[VN-1] [VN-6]" / "[VN-1], [VN-6]") → gộp 1 cặp ngoặc
ADJACENT_LINK_GROUPS = re.compile(r"\)\)[ \t]*,?[ \t]*\(\[")
# ghi chú LLM tự đặt trong ngoặc vuông, có mã hãng nhưng KHÔNG phải mã đoạn ("[VJ không có dữ liệu]", "[Không tìm thấy
# dữ liệu cho hãng: VJ]" — eval 23/11/2026, health-clearance) → xoá. Chạy SAU khi đổi mã thật thành link: "[tiêu đề](url)"
# có "(" ngay sau "]" nên không bị bắt
STRAY_AIRLINE_NOTE = re.compile(r"[ \t]*\[[^\]\n]*\b(?:VN|VJ|QH)\b[^\]\n]*\](?!\()")
# dọn dấu câu sau khi xoá mã bịa / mã trùng URL: "ý , tiếp" → "ý, tiếp"; "ý ,." / "ý, ." → "ý."; phẩy thừa cuối dòng.
# Chỉ khoảng trắng trong dòng ([ \t]) — không nối các dòng / gạch đầu dòng với nhau
SPACE_BEFORE_PUNCTUATION = re.compile(r"[ \t]+([,.;:!?])")
COMMA_BEFORE_END = re.compile(r",[ \t]*([.;:!?])")
TRAILING_COMMA = re.compile(r",[ \t]*$", re.MULTILINE)
# chữ hiển thị của link = tiêu đề trang rút gọn. Tiêu đề lưu kiểu "Vietnam Airlines | Hành khách cần xác nhận sức khỏe",
# "Hành Lý Xách Tay | Vietnam Airlines > Hành lý xách tay quá cước", "Vietjet Air | Bay là thích ngay! | Website chính
# thức > 10. Trẻ em và vé máy bay" → lấy đoạn sau ">" cuối, bỏ các đoạn "|" chỉ là tên / khẩu hiệu website
LINK_TEXT_MAX_CHARS = 40            # link dài hơn làm vỡ câu trong bong bóng chat
BRAND_SEGMENTS = {"vietnam airlines", "vietjet air", "vietjet", "bay là thích ngay!", "website chính thức"}
LEADING_NUMBERING = re.compile(r"^\d+(?:\.\d+)*\.?\s+")           # "1.2. Trẻ em dưới 14 tuổi"
BRACKETED = re.compile(r"\[[^\]]*\]\s*")                          # "[Giải đáp] …" — "[" "]" làm vỡ cú pháp link Markdown
# chỉ tìm dòng NGUỒN trong vài dòng cuối: LLM đôi khi thêm 1 câu chào sau nó; dòng "Nguồn: …" giữa bài là nội dung
SOURCES_LINE_LOOKBACK = 3


@dataclass
class SourcesLine:
    """Câu trả lời đã tách dòng NGUỒN và các mã nguồn trong đó."""
    reply: str                      # câu trả lời đã bỏ dòng NGUỒN
    codes: list[str] | None         # None = không có dòng NGUỒN; [] = "NGUỒN: không" (hoặc không có mã nào)


@dataclass
class LinkedReply:
    """Câu trả lời đã đổi mã đoạn thành link, kèm mã đã dẫn."""
    text: str                                   # mã đoạn đã đổi thành link / đã xoá
    codes: list[str] = field(default_factory=list)   # mã hợp lệ LLM đã dẫn (theo thứ tự xuất hiện) → trace


def link_citations(text: str, policy_sources: list[dict]) -> LinkedReply:
    """final-v2: "[VN-6]" → " ([<tiêu đề trang rút gọn>](<url>))" ngay trong nội dung (thay thẻ nguồn dưới câu trả lời).
    Cùng URL chỉ gắn link ở lần đầu (lần sau xoá mã); mã không có trong context của lượt (LLM bịa) → xoá, rồi dọn dấu
    câu thừa. URL chuẩn hoá như thẻ nguồn cũ (normalize_source_url: bỏ #slug, VJ → newweb)."""
    by_code: dict[str, dict] = {}
    for ref in policy_sources or []:
        by_code.setdefault(ref["code"], ref)        # 2 câu hỏi chính sách cùng lượt trùng mã → giữ đoạn đầu
    linked_urls: set[str] = set()
    codes: list[str] = []

    def replace(match: re.Match) -> str:
        """Đổi một nhóm mã đoạn thành nhóm link trong ngoặc."""
        candidates: list[tuple[str, str]] = []           # (url, chữ link) chưa gắn ở đâu, theo thứ tự LLM dẫn
        for airline, number in REF_CODE.findall(match.group(1).upper()):
            code = f"{airline}-{int(number)}"
            ref = by_code.get(code)
            if ref is None:
                continue
            if code not in codes:
                codes.append(code)
            url = normalize_source_url(ref["url"]) if ref.get("url") else ""
            if url and url not in linked_urls and url not in dict(candidates):
                candidates.append((url, link_text(ref)))
        chosen = _pick_links(candidates)
        linked_urls.update(url for url, _ in chosen)
        links = [f"[{label}]({url})" for url, label in chosen]
        return f" ({', '.join(links)})" if links else ""

    merged = ADJACENT_CODES.sub(r"\1, ", text or "")
    linked = _tidy_punctuation(STRAY_AIRLINE_NOTE.sub("", CITATION.sub(replace, merged)))
    return LinkedReply(ADJACENT_LINK_GROUPS.sub("), [", linked), codes)


def link_text(ref: dict) -> str:
    """Tiêu đề trang rút gọn (≤ LINK_TEXT_MAX_CHARS); không còn gì sau khi bỏ tên website → tên hãng."""
    title = BRACKETED.sub("", (ref.get("title") or "").split(">")[-1])
    segments = [segment.strip() for segment in title.split("|")]
    kept = [segment for segment in segments if segment and segment.lower() not in BRAND_SEGMENTS]
    short = LEADING_NUMBERING.sub("", kept[0]).strip() if kept else ""
    if not short:
        return AIRLINE_NAMES.get(ref.get("airline"), ref.get("airline") or "Nguồn")
    return _truncate_words(short, LINK_TEXT_MAX_CHARS)


def _truncate_words(text: str, limit: int) -> str:
    """Cắt chữ ở ranh giới từ, thêm "…"."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:-")     # cắt ở ranh giới từ, chừa chỗ cho "…"
    return cut + "…"


def _pick_links(candidates: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Tối đa MAX_LINKS_PER_GROUP link / cụm: ưu tiên trang có chữ link khác nhau (2 trang cùng tiêu đề "Hành lý" thì
    lấy 1 trước), giữ thứ tự LLM dẫn."""
    distinct, repeated, seen_labels = [], [], set()
    for url, label in candidates:
        (repeated if label in seen_labels else distinct).append((url, label))
        seen_labels.add(label)
    keep = {url for url, _ in (distinct + repeated)[:MAX_LINKS_PER_GROUP]}
    return [(url, label) for url, label in candidates if url in keep]


def _tidy_punctuation(text: str) -> str:
    """Dọn khoảng trắng và dấu phẩy thừa sau khi xoá mã."""
    text = SPACE_BEFORE_PUNCTUATION.sub(r"\1", text)
    text = COMMA_BEFORE_END.sub(r"\1", text)
    return TRAILING_COMMA.sub("", text)


def split_sources_line(reply: str) -> SourcesLine:
    """Tách dòng NGUỒN (trong SOURCES_LINE_LOOKBACK dòng cuối) khỏi câu trả lời. Mã chuẩn hoá: '[vn - 1]' → 'VN-1'."""
    lines = (reply or "").rstrip().split("\n")
    first_checked = max(0, len(lines) - SOURCES_LINE_LOOKBACK)
    for index in range(len(lines) - 1, first_checked - 1, -1):
        match = SOURCES_LINE.match(lines[index])
        if match:
            codes = [f"{airline}-{int(number)}" for airline, number in REF_CODE.findall(match.group(1).upper())]
            kept = lines[:index] + lines[index + 1:]
            return SourcesLine("\n".join(kept).rstrip(), codes)
    return SourcesLine(reply, None)


def sources_for_reply(policy_sources: list[dict], codes: list[str] | None,
                      limit: int = MAX_SOURCES) -> list[SourceItem]:
    """Thẻ nguồn của câu trả lời: các trang LLM dẫn (codes); codes None (quên dòng NGUỒN) → fallback mỗi hãng 1 trang
    rerank cao nhất. Mã không có trong context (LLM bịa) bị bỏ. Bỏ trùng URL, tối đa `limit`."""
    if codes is None:
        chosen = _best_per_airline(policy_sources)
    else:
        by_code: dict[str, dict] = {}
        for ref in policy_sources:
            by_code.setdefault(ref["code"], ref)     # 2 câu hỏi chính sách cùng lượt trùng mã → giữ đoạn đầu
        chosen = [by_code[code] for code in codes if code in by_code]
    return _unique_items(chosen, limit)


def _best_per_airline(policy_sources: list[dict]) -> list[dict]:
    """Đoạn đầu tiên của mỗi hãng = rerank cao nhất (context xếp mỗi hãng theo rerank giảm dần)."""
    best: dict[str, dict] = {}
    for ref in policy_sources:
        best.setdefault(ref["airline"], ref)
    return list(best.values())


def _unique_items(refs: list[dict], limit: int) -> list[SourceItem]:
    """Danh sách nguồn không trùng URL, tối đa limit mục."""
    items: list[SourceItem] = []
    seen: set[str] = set()
    for ref in refs:
        if not ref.get("url"):
            continue
        url = normalize_source_url(ref["url"])
        if url in seen:
            continue
        seen.add(url)
        items.append(SourceItem(title=ref.get("title") or url, airline=ref.get("airline"), url=url))
        if len(items) >= limit:
            break
    return items


def normalize_source_url(url: str) -> str:
    """Chuẩn hoá URL nguồn: host VJ về newweb, bỏ phần #."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host in VJ_HOSTS:
        host = VJ_LINK_HOST
    return urlunsplit((parts.scheme or "https", host, parts.path, parts.query, ""))


def sources_from_candidates(candidates: list[Candidate], limit: int = MAX_SOURCES) -> list[SourceItem]:
    """Chunk được dùng, xếp theo điểm rerank (cao trước) → tối đa `limit` trang, mỗi URL (đã chuẩn hoá) 1 lần."""
    used = [candidate for candidate in candidates if candidate.used and candidate.url]
    used.sort(key=lambda candidate: candidate.rerank if candidate.rerank is not None else float("-inf"), reverse=True)
    sources: list[SourceItem] = []
    seen: set[str] = set()
    for candidate in used:
        url = normalize_source_url(candidate.url)
        if url in seen:
            continue
        seen.add(url)
        sources.append(SourceItem(title=candidate.title or candidate.section or url, airline=candidate.airline, url=url))
        if len(sources) >= limit:
            break
    return sources
