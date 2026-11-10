"""
Vì sao 1 trang bị NEEDS_REVIEW: so văn bản extract với kết quả format (chỉ đọc DB).

Trả: độ dài extract / format, tỉ lệ, kết quả kiểm tra (lưu trong DB và tính lại bằng hàm hiện tại), các section
(path + độ dài) và các dòng gốc có vẻ không xuất hiện trong kết quả (để biết LLM bỏ phần nào).
"""
import re
from dataclasses import dataclass

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.steps.formatter import validate


@dataclass
class PageReview:
    url: str
    status: str
    saved_issues: list | None        # validation.issues lưu trong DB
    issues: list                     # tính lại bằng validate() hiện tại
    prompt: str | None               # PROMPT_VERSION lúc format
    src_len: int
    out_len: int
    length_ratio: float | None
    is_substantive: bool | None
    sections: list[tuple[list[str], str]]   # (path, text)
    lost_lines: list[str]            # dòng gốc có < 50% số từ xuất hiện trong kết quả


def _words(s: str) -> set[str]:
    return set(re.findall(r"[0-9a-zà-ỹđ]{3,}", s.lower()))


def review(st: CrawlerStaging, u: CrawlerUrl) -> PageReview:
    src, doc = st.extracted_text or "", st.formatted or {}
    sections = doc.get("sections", [])
    out = "\n".join(s["text"] for s in sections)
    v = validate(src, doc)
    out_words = _words(out)
    lost = [ln.strip() for ln in src.split("\n")
            if len(_words(ln)) >= 6 and len(_words(ln) & out_words) / len(_words(ln)) < 0.5]
    saved = st.validation or {}
    return PageReview(url=u.url, status=st.status, saved_issues=saved.get("issues"), issues=v["issues"],
                      prompt=saved.get("prompt"), src_len=len(src), out_len=len(out), length_ratio=v["length_ratio"],
                      is_substantive=doc.get("is_substantive"),
                      sections=[(s.get("path") or [], s["text"]) for s in sections], lost_lines=lost)


def review_pages(s: Session, url_part: str | None = None, needs_review: bool = False) -> list[PageReview]:
    """needs_review=True: mọi trang NEEDS_REVIEW; ngược lại: trang có URL chứa url_part."""
    q = select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
    q = q.where(CrawlerStaging.status == "NEEDS_REVIEW") if needs_review else q.where(CrawlerUrl.url.contains(url_part))
    return [review(st, u) for st, u in s.exec(q).all()]
