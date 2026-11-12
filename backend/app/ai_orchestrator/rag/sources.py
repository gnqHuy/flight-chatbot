"""
Thẻ "Nguồn" (SHOW_SOURCES) dưới câu trả lời chính sách: các trang chứa chunk ĐÃ đưa cho LLM (retrieve → used).

Chuẩn hoá URL trước khi bỏ trùng:
  - bỏ phần "#…": các URL dạng support/faq#<nhóm>, monthly-offers#<slug> là định danh TỰ ĐẶT của pipeline (FAQ
    chép tay, popup khuyến mãi) — trình duyệt mở đúng trang gốc, mảnh "#slug" không có trên website hãng.
  - Vietjet: link mở bằng host newweb.vietjetair.com (người dùng chọn 11/2026). Lưu ý: discovery/sites.py ghi newweb
    là site thử nghiệm khi CRAWL (HTML tĩnh rỗng) — chỉ ảnh hưởng crawler, không ảnh hưởng người dùng mở bằng trình
    duyệt. Đổi host tại VJ_LINK_HOST nếu cần.
"""
from urllib.parse import urlsplit, urlunsplit

from app.ai_orchestrator.rag.retrieval import Candidate
from app.schemas.ui_actions import MAX_SOURCES, SourceItem

VJ_HOSTS = {"www.vietjetair.com", "vietjetair.com", "newweb.vietjetair.com"}
VJ_LINK_HOST = "newweb.vietjetair.com"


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
