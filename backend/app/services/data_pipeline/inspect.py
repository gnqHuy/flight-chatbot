"""
Soát 1 URL — CHỈ ĐỌC, trả dataclass, không print (CLI `inspect` in bằng report.trace_text / extract_text).

    trace_url          1 URL qua mọi bước: HTML gốc → text extract → JSON format → chunk → dòng flight_promotions →
                       log pipeline_events nhắc tới URL (API admin /admin/kb dùng chung) + vì sao NEEDS_REVIEW
    find_url_row       tìm URL theo crawler_urls.id / URL (khớp nguyên văn, hoặc cùng đường dẫn khác host)
    fetch_and_extract  tải + trích URL bất kỳ bằng đúng hàm của pipeline (Fetcher.download, html_to_lines + adapter,
                       clean_and_measure), KHÔNG ghi DB

"Vì sao NEEDS_REVIEW" (review): so văn bản extract với kết quả format — độ dài, tỉ lệ, kết quả kiểm tra (lưu trong
DB và tính lại bằng hàm hiện tại), các section và các dòng gốc có vẻ không có trong kết quả (LLM bỏ phần nào).
Đọc: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_events + file HTML gốc (.gz).
"""
from __future__ import annotations   # dataclass phía trên dùng kiểu khai báo phía dưới file

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.database.models.pipeline_run import PipelineEvent
from app.services.data_pipeline.airlines.registry import SUPPORTED, adapter_for_url, get_adapter
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.steps.extractor import clean_and_measure, html_to_lines
from app.services.data_pipeline.steps.fetcher import Fetcher
from app.services.data_pipeline.steps.formatter import validate
from app.services.data_pipeline.steps.importer import rel_path
from app.services.data_pipeline.storage import read_raw

RAW_HTML_MAX_BYTES = 200_000       # HTML trang hãng có thể vài MB → trả tối đa ~200 KB cho trình duyệt
EVENTS_LIMIT = 50                  # số log gần nhất nhắc tới URL


@dataclass
class RawHtml:
    path: str | None
    html: str | None               # đã giải nén, cắt RAW_HTML_MAX_BYTES
    size: int                      # số byte thật của file (sau giải nén)
    truncated: bool
    error: str | None = None       # không đọc được file (đã xoá / đổi máy…)


@dataclass
class UrlTrace:
    url_row: CrawlerUrl
    staging: CrawlerStaging | None
    raw: RawHtml
    review: PageReview | None                  # chỉ khi đã có kết quả format
    chunks: list[KbChunk]
    promotion: FlightPromotion | None
    events: list[PipelineEvent] = field(default_factory=list)


def trace_url(session: Session, url_id: int) -> UrlTrace | None:
    url_row = session.get(CrawlerUrl, url_id)
    if url_row is None:
        return None
    staging = url_row.staging
    chunks = session.exec(select(KbChunk).where(KbChunk.url_id == url_id).order_by(KbChunk.chunk_index)).all()
    promotion = session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_id)).first()
    return UrlTrace(url_row=url_row, staging=staging,
                    raw=read_raw_html(staging.html_path if staging else None),
                    review=review(staging, url_row) if staging and staging.formatted else None,
                    chunks=list(chunks), promotion=promotion, events=_events_about(session, url_row.url))


def read_raw_html(path: str | None) -> RawHtml:
    if not path:
        return RawHtml(path=None, html=None, size=0, truncated=False)
    try:
        data = read_raw(path)
    except OSError as e:
        return RawHtml(path=path, html=None, size=0, truncated=False, error=f"{e.__class__.__name__}: {e}")
    cut = data[:RAW_HTML_MAX_BYTES]
    return RawHtml(path=path, html=cut.decode("utf-8", errors="replace"), size=len(data),
                   truncated=len(data) > RAW_HTML_MAX_BYTES)


def _events_about(session: Session, url: str) -> list[PipelineEvent]:
    """Log nhắc tới URL (lỗi fetch / format, kết quả ngắn…) — mới nhất trước."""
    query = (select(PipelineEvent).where(PipelineEvent.message.contains(url))
             .order_by(PipelineEvent.id.desc()).limit(EVENTS_LIMIT))
    return list(session.exec(query).all())

# ════ Vì sao trang bị NEEDS_REVIEW ════════════════════════════════════════════════════════════════════════════════════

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

# ════ Thử fetch + extract URL (không ghi DB) ════════════════════════════════════════════════════════════

Log = Callable[[str], None]


def _no_log(_message: str) -> None:
    pass


@dataclass
class ExtractTrial:
    index: int                       # số thứ tự (1-based) theo danh sách URL
    url: str
    code: str | None
    status: int | None = None
    final_url: str = ""
    method: str | None = None
    html: bytes = b""
    title: str = ""
    lines: list = field(default_factory=list)
    n_images: int = 0
    error: str | None = None
    text: str | None = None          # văn bản sạch (clean_and_measure)
    info: dict = field(default_factory=dict)   # text_len, link_density, n_sentences, n_images, reason


def fetch_and_extract(urls: list[str], log: Log = _no_log) -> list[ExtractTrial]:
    """log: nhận từng dòng tiến độ (tải ✓/✗)."""
    trials = asyncio.run(_fetch_all(urls, log))
    for trial in trials:
        if not trial.error:
            trial.text, trial.info = clean_and_measure(trial.lines, trial.n_images)
    return trials


def airline_of(url: str) -> str | None:
    adapter = adapter_for_url(url)
    return adapter.code if adapter else None


async def _fetch_all(urls: list[str], log: Log) -> list[ExtractTrial]:
    fetcher = Fetcher(None, PipelineOptions())
    trials = []
    try:
        for i, url in enumerate(urls, 1):
            trial = ExtractTrial(index=i, url=url, code=airline_of(url), final_url=url)
            await _fetch_one(fetcher, trial)
            log(f"  tải {'✗' if trial.error else '✓'} {trial.method or '-':7} {url}")
            trials.append(trial)
    finally:
        await fetcher.close()
    return trials


async def _fetch_one(fetcher: Fetcher, trial: ExtractTrial) -> None:
    """Tải + tách dòng; lỗi ghi vào trial.error (kèm mã HTTP nếu có)."""
    try:
        if not trial.code:
            raise ValueError(f"không thuộc website hãng nào có adapter ({', '.join(SUPPORTED)})")
        trial.status, trial.final_url, data, trial.method = await fetcher.download(trial.url, trial.code)
        trial.html = data
        trial.lines, trial.n_images, trial.title = html_to_lines(data.decode("utf-8", "ignore"),
                                                                 get_adapter(trial.code), trial.final_url)
    except Exception as e:  # noqa: BLE001
        trial.error = str(e) or e.__class__.__name__
        trial.status = getattr(e, "status", trial.status)


def find_url_row(session: Session, ref: str) -> CrawlerUrl | None:
    """ref = crawler_urls.id, hoặc URL: khớp nguyên văn, hoặc cùng rel_path (khác host www / newweb) của cùng hãng."""
    if ref.isdigit():
        return session.get(CrawlerUrl, int(ref))
    url_row = session.exec(select(CrawlerUrl).where(CrawlerUrl.url == ref)).first()
    code = airline_of(ref)
    if url_row is not None or code is None:
        return url_row
    airline = session.exec(select(Airline).where(Airline.code == code)).one()
    key = rel_path(ref)
    return next((row for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)).all()
                 if rel_path(row.url) == key), None)
