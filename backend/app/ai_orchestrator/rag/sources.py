"""
Thẻ "Nguồn" (SHOW_SOURCES) dưới câu trả lời chính sách — CHỈ các trang LLM thực sự dùng để trả lời.

final_response_node gọi:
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
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from app.ai_orchestrator.rag.retrieval import Candidate
from app.schemas.ui_actions import MAX_SOURCES, SourceItem

VJ_HOSTS = {"www.vietjetair.com", "vietjetair.com", "newweb.vietjetair.com"}
VJ_LINK_HOST = "newweb.vietjetair.com"
# dòng NGUỒN: "NGUỒN: [VN-1], [VJ-2]" / "NGUỒN: không". Nhận cả biến thể LLM hay tự viết: in đậm ("**Nguồn:**"),
# gạch đầu dòng, không ngoặc ("VN-1"), không dấu ("Nguon")
SOURCES_LINE = re.compile(r"^[\s*_>#-]*ngu(?:ồ|ô|o)n[\s*_]*:(.*)$", re.IGNORECASE)
REF_CODE = re.compile(r"\b([A-Z0-9]{2})\s*-\s*(\d+)\b")
# chỉ tìm dòng NGUỒN trong vài dòng cuối: LLM đôi khi thêm 1 câu chào sau nó; dòng "Nguồn: …" giữa bài là nội dung
SOURCES_LINE_LOOKBACK = 3


@dataclass
class SourcesLine:
    reply: str                      # câu trả lời đã bỏ dòng NGUỒN
    codes: list[str] | None         # None = không có dòng NGUỒN; [] = "NGUỒN: không" (hoặc không có mã nào)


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
