"""
Soát lỗi pipeline — CHỈ ĐỌC (trừ khi ghi rõ, vd save_trials), trả dataclass, không print.
CLI (cli.py) gọi rồi in bằng các hàm *_text của cli; API admin / test dùng lại trực tiếp.

    phần 1  trace_url      1 URL đi qua các bước thế nào (staging, chunk, sự kiện)  → API admin /admin/kb
    phần 2  review_pages   vì sao trang bị NEEDS_REVIEW (so extract với format)      → cli inspect page (+ trace_url)
    phần 3  fetch_and_extract  thử fetch + extract URL bất kỳ, không lưu (--save mới ghi) → cli inspect extract

Phần 1 — "Trace" 1 URL qua mọi bước pipeline cho trang admin (CHỈ ĐỌC): HTML gốc → text extract → JSON format →
các chunk → dòng flight_promotions → log pipeline_events nhắc tới URL.

Phân tích "vì sao NEEDS_REVIEW" dùng lại review() ở phần 2 (cùng logic với `inspect page`).
Đọc: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_events + file HTML gốc (.gz).

Phần 2 — Vì sao 1 trang bị NEEDS_REVIEW: so văn bản extract với kết quả format (CHỈ ĐỌC DB: crawler_staging, crawler_urls).

Trả: độ dài extract / format, tỉ lệ, kết quả kiểm tra (lưu trong DB và tính lại bằng hàm hiện tại), các section
(path + độ dài) và các dòng gốc có vẻ không xuất hiện trong kết quả (để biết LLM bỏ phần nào).

Phần 3 — Thử bước fetch + extract trên URL tuỳ ý. Không đọc/ghi DB — trừ save_trials (cli: --save): ghi kết quả vào
crawler_staging (giống bước fetch + extract của pipeline) cho các URL ĐÃ CÓ trong crawler_urls, không thêm URL mới.

Dùng đúng các hàm của pipeline: Fetcher.download (HTML tĩnh / Playwright + mở accordion, tab),
html_to_lines + adapter của hãng (chọn vùng nội dung, tách dòng có cấu trúc), clean_and_measure (lọc, chỉ số, lý do
bỏ). Mỗi trang xử lý độc lập → kết quả giống hệt khi pipeline chạy cả kho. Hãng nhận theo host (registry).
"""
from __future__ import annotations   # dataclass phía trên dùng kiểu khai báo phía dưới file

import asyncio
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from bs4 import BeautifulSoup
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
from app.services.data_pipeline.steps.extractor import (
    GENERIC_MAIN, clean_and_measure, drop_link_blocks, drop_page_chrome, html_to_lines, keep_doc_links, line_key,
    pick_main, replace_images)
from app.services.data_pipeline.steps.fetcher import Fetcher
from app.services.data_pipeline.steps.formatter import validate
from app.services.data_pipeline.steps.importer import rel_path
from app.services.data_pipeline.storage import raw_path, read_raw, write_raw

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

# ════ Thử fetch + extract URL (không lưu, trừ save_trials) ════════════════════════════════════════════════════════════

EXTRA_CANDIDATES = ["#root", "#__next", "#app", "body > div"]   # vùng hay gặp ở SPA, in thêm khi debug
TREE_TAGS = ["div", "section", "article", "aside", "main", "form", "header", "footer"]
TREE_MIN_CHARS = 80                  # cây khối debug: chỉ in phần tử có ≥ 80 ký tự …
TREE_MAX_DEPTH = 6                   # … sâu tối đa 6 tầng …
TREE_MAX_LINES = 120                 # … tối đa 120 dòng
SNIPPET_CHARS = 60
BODY_HEAD_CHARS = 400
TOP_BODY_CHILDREN = 5
ERROR_MESSAGE_MAX_CHARS = 2000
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


# ── debug: cấu trúc HTML ──────────────────────────────────────────────────────────────────────────────────────

@dataclass
class DebugInfo:
    html_bytes: int
    body_chars: int
    title: str
    n_tab_boxes: int                 # vùng tab đã gom (data-kb-tabs)
    candidates: list[tuple[str, int, int, str]]   # (selector, số phần tử, chữ của phần tử lớn nhất, <ident>)
    body_children: list[tuple[str, int]]          # 5 thẻ con lớn nhất của body: (ident, số ký tự)
    body_head: str                   # 400 ký tự đầu của body
    main_ident: str
    main_chars: int
    shared_dropped: list[tuple[str, int, str]]    # khối dùng chung bị bỏ: (mô tả, số ký tự, đoạn đầu)
    link_blocks: list[tuple[str, int, str]]       # khối toàn link bị bỏ
    tree: list[tuple[int, str, int, str]]         # cây khối trong vùng chính: (độ sâu, ident, số ký tự, đoạn đầu)


def debug_blocks(trial: ExtractTrial) -> DebugInfo:
    """Cấu trúc HTML trang nhận được — để tìm vì sao trang bị trích rỗng / sai vùng."""
    html = trial.html.decode("utf-8", "ignore")
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    body = soup.body or soup
    # vùng chính extractor chọn + các khối bị bỏ trong đó (bỏ thật trên bản sao này, giống extractor.prepare_main)
    adapter = get_adapter(trial.code)
    main_soup = BeautifulSoup(html, "lxml")
    adapter.clean(main_soup)
    drop_page_chrome(main_soup)
    replace_images(main_soup)
    keep_doc_links(main_soup, trial.final_url)
    main = pick_main(main_soup, adapter.main_selectors)
    main_ident, main_chars = main.name + ("#" + main["id"] if main.get("id") else ""), _size(main)
    shared = adapter.drop_shared_blocks(main)
    dropped = drop_link_blocks(main, apply=False)
    tree: list = []
    _tree(main, tree)
    return DebugInfo(
        html_bytes=len(trial.html), body_chars=_size(body), title=soup.title.string if soup.title else "",
        n_tab_boxes=len(soup.select("[data-kb-tabs]")), candidates=_candidates(soup, trial.code),
        body_children=_largest_children(body), body_head=body.get_text(" ", strip=True)[:BODY_HEAD_CHARS],
        main_ident=main_ident, main_chars=main_chars, shared_dropped=shared, link_blocks=dropped, tree=tree)


def _candidates(soup: BeautifulSoup, code: str | None) -> list[tuple[str, int, int, str]]:
    """Mỗi selector vùng chính (của hãng, chung, SPA): số phần tử khớp + phần tử nhiều chữ nhất."""
    found = []
    for selector in dict.fromkeys(get_adapter(code).main_selectors + GENERIC_MAIN + EXTRA_CANDIDATES):
        elements = soup.select(selector)
        if elements:
            largest = max(elements, key=_size)
            found.append((selector, len(elements), _size(largest), _ident(largest, 2)))
    return found


def _largest_children(body) -> list[tuple[str, int]]:
    children = [child for child in body.find_all(recursive=False) if getattr(child, "name", None)]
    largest = sorted(children, key=_size, reverse=True)[:TOP_BODY_CHILDREN]
    described = []
    for child in largest:
        ident = child.name
        if child.get("id"):
            ident += "#" + child["id"]
        if child.get("class"):
            ident += "." + child.get("class")[0]
        described.append((ident, _size(child)))
    return described


def _tree(el, out: list, depth: int = 0, max_depth: int = TREE_MAX_DEPTH, budget: list | None = None) -> None:
    """Cây khối (div/section/...): chỉ phần tử ≥ TREE_MIN_CHARS ký tự; tối đa TREE_MAX_LINES dòng."""
    budget = budget if budget is not None else [TREE_MAX_LINES]
    for child in el.find_all(TREE_TAGS, recursive=False):
        size = _size(child)
        if size < TREE_MIN_CHARS or budget[0] <= 0:
            continue
        budget[0] -= 1
        snippet = child.get_text(" ", strip=True)[:SNIPPET_CHARS].replace("\n", " ")
        out.append((depth, _ident(child, 4), size, snippet))
        if depth + 1 < max_depth:
            _tree(child, out, depth + 1, max_depth, budget)


def _size(el) -> int:
    return len(el.get_text(" ", strip=True))


def _ident(el, n_classes: int) -> str:
    classes = ".".join((el.get("class") or [])[:n_classes])
    return el.name + (f"#{el['id']}" if el.get("id") else "") + (f".{classes}" if classes else "")


# ── ghi DB (chỉ khi --save) ───────────────────────────────────────────────────────────────────────────────────

def save_trials(session: Session, trials: list[ExtractTrial]) -> dict[int, int | None]:
    """GHI DB: kết quả fetch + extract vào crawler_staging cho URL đã có trong crawler_urls (khớp URL, hoặc cùng
    đường dẫn khác host www / newweb). URL có text tay (staging.locked) → không ghi đè. Trả {index: url_id | None}."""
    saved: dict[int, int | None] = {}
    fetcher = Fetcher(session, PipelineOptions())             # dùng lại Fetcher.save_staging (upsert crawler_staging)
    for trial in trials:
        saved[trial.index] = None
        url_row = _find_url_row(session, trial) if trial.code else None
        if url_row is None or (url_row.staging is not None and url_row.staging.locked):
            continue
        now = datetime.now(timezone.utc)
        if trial.error:
            fetcher.save_staging(url_row, status="ERROR", error_stage="fetch",
                                 error_message=trial.error[:ERROR_MESSAGE_MAX_CHARS],
                                 http_status=trial.status if isinstance(trial.status, int) else None)
        else:
            text, info = trial.text or "", trial.info
            path = raw_path(trial.code, url_row.url, "html")
            write_raw(path, trial.html)                       # HTML gốc: bước extract/format của pipeline đọc file này
            fetcher.save_staging(
                url_row, http_status=trial.status, final_url=trial.final_url, fetch_method=trial.method,
                html_path=path, fetched_at=now, extracted_text=trial.text,
                content_hash=hashlib.sha256(line_key(text).encode()).hexdigest(),
                text_len=info["text_len"], link_density=info["link_density"], n_sentences=info["n_sentences"],
                n_images=info["n_images"], extracted_at=now, duplicate_of_url_id=None,
                status="SKIPPED" if info["reason"] else "EXTRACTED", skip_reason=info["reason"],
                error_stage=None, error_message=None)
        saved[trial.index] = url_row.id
    session.commit()
    return saved


def _find_url_row(session: Session, trial: ExtractTrial) -> CrawlerUrl | None:
    """URL trong crawler_urls: khớp nguyên văn, hoặc cùng rel_path (khác host www / newweb) của cùng hãng."""
    url_row = session.exec(select(CrawlerUrl).where(CrawlerUrl.url == trial.url)).first()
    if url_row is not None:
        return url_row
    airline = session.exec(select(Airline).where(Airline.code == trial.code)).one()
    key = rel_path(trial.url)
    return next((row for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)).all()
                 if rel_path(row.url) == key), None)
