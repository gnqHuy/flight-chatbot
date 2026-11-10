"""
Vì sao 1 trang bị NEEDS_REVIEW: so văn bản extract với kết quả format (CHỈ ĐỌC DB: crawler_staging, crawler_urls).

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

WORD = re.compile(r"[0-9a-zà-ỹđ]{3,}")
LOST_LINE_MIN_WORDS = 6        # dòng gốc ngắn hơn (tiêu đề, nhãn) → không xét
LOST_LINE_MAX_SHARED = 0.5     # < 50% số từ của dòng gốc có trong kết quả → coi như LLM bỏ dòng đó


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


def review_pages(session: Session, url_part: str | None = None, needs_review: bool = False) -> list[PageReview]:
    """needs_review=True: mọi trang NEEDS_REVIEW; ngược lại: trang có URL chứa url_part."""
    query = select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
    if needs_review:
        query = query.where(CrawlerStaging.status == "NEEDS_REVIEW")
    else:
        query = query.where(CrawlerUrl.url.contains(url_part))
    return [review(staging, url_row) for staging, url_row in session.exec(query).all()]


def review(staging: CrawlerStaging, url_row: CrawlerUrl) -> PageReview:
    source, doc = staging.extracted_text or "", staging.formatted or {}
    sections = doc.get("sections", [])
    output = "\n".join(section["text"] for section in sections)
    validation = validate(source, doc)
    saved = staging.validation or {}
    return PageReview(url=url_row.url, status=staging.status, saved_issues=saved.get("issues"),
                      issues=validation["issues"], prompt=saved.get("prompt"), src_len=len(source),
                      out_len=len(output), length_ratio=validation["length_ratio"],
                      is_substantive=doc.get("is_substantive"),
                      sections=[(section.get("path") or [], section["text"]) for section in sections],
                      lost_lines=_lost_lines(source, output))


def _lost_lines(source: str, output: str) -> list[str]:
    output_words = _words(output)
    lost = []
    for line in source.split("\n"):
        words = _words(line)
        if len(words) >= LOST_LINE_MIN_WORDS and len(words & output_words) / len(words) < LOST_LINE_MAX_SHARED:
            lost.append(line.strip())
    return lost


def _words(text: str) -> set[str]:
    return set(WORD.findall(text.lower()))
