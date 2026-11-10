"""
Thử bước fetch + extract trên URL tuỳ ý. Không đọc/ghi DB — trừ save_trials (cli: --save): ghi kết quả vào
crawler_staging (giống bước fetch + extract của pipeline) cho các URL ĐÃ CÓ trong crawler_urls, không thêm URL mới.

Dùng đúng các hàm của pipeline: Fetcher.download (HTML tĩnh / Playwright + mở accordion, tab),
html_to_lines (chọn vùng nội dung, tách dòng có cấu trúc), clean_and_measure (lọc, chỉ số, lý do bỏ).
Mỗi trang xử lý độc lập → kết quả giống hệt khi pipeline chạy cả kho.
"""
import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from bs4 import BeautifulSoup
from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.discovery.categorize import rel_path
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.parsing import (
    GENERIC_MAIN, MAIN_SELECTORS, drop_link_blocks, drop_shared_blocks, html_to_lines, keep_doc_links, line_key,
    pick_main, prepare_soup)
from app.services.data_pipeline.steps import vision as vision_step   # gọi qua module: test thay transcribe
from app.services.data_pipeline.steps.extractor import clean_and_measure
from app.services.data_pipeline.steps.fetcher import Fetcher
from app.services.data_pipeline.storage import raw_path, write_raw

HOST_AIRLINE = {"vietnamairlines.com": "VN", "vietjetair.com": "VJ", "bambooairways.com": "QH"}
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
    text: str | None = None          # văn bản sạch (clean_and_measure / vision)
    info: dict = field(default_factory=dict)   # text_len, link_density, n_sentences, n_images, reason (+ vision_tokens)


def fetch_and_extract(urls: list[str], vision: bool = False, log: Log = _no_log) -> list[ExtractTrial]:
    """vision=True: trang bị đánh IMAGE_ONLY → đọc chữ trong ảnh bằng LLM thị giác (tốn token, xem vision.py).
    log: nhận từng dòng tiến độ (tải ✓/✗, đọc ảnh)."""
    trials = asyncio.run(_fetch_all(urls, log))
    for trial in trials:
        if trial.error:
            continue
        trial.text, trial.info = clean_and_measure(trial.lines, trial.n_images)
        if vision and trial.info["reason"] == "IMAGE_ONLY":
            _read_images(trial, log)
    return trials


def airline_of(url: str) -> str | None:
    host = url.split("/")[2].lower() if url.count("/") >= 2 else ""
    return next((code for domain, code in HOST_AIRLINE.items() if host.endswith(domain)), None)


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
            raise ValueError("không thuộc VN / VJ / QH")
        trial.status, trial.final_url, data, trial.method = await fetcher.download(trial.url, trial.code)
        trial.html = data
        trial.lines, trial.n_images, trial.title = html_to_lines(data.decode("utf-8", "ignore"), trial.code,
                                                                 trial.final_url)
    except Exception as e:  # noqa: BLE001
        trial.error = str(e) or e.__class__.__name__
        trial.status = getattr(e, "status", trial.status)


def _read_images(trial: ExtractTrial, log: Log) -> None:
    image_urls = vision_step.content_image_urls(trial.html.decode("utf-8", "ignore"), trial.code, trial.final_url)
    log(f"  đọc ảnh: {len(image_urls)} ảnh ứng viên — {trial.url}")
    for image_url in image_urls:
        log(f"      {image_url}")
    image_text, tokens, n_images = asyncio.run(vision_step.transcribe(image_urls, trial.title, trial.final_url))
    log(f"  đọc ảnh: dùng {n_images} ảnh, {tokens:,} token → {len(image_text)} ký tự")
    if image_text:
        non_empty_lines = [line for line in image_text.splitlines() if line.strip()]
        trial.text = image_text
        trial.info = {**trial.info, "reason": None, "text_len": len(image_text),
                      "n_sentences": len(non_empty_lines), "vision_tokens": tokens}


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
    # vùng chính extractor chọn + các khối bị bỏ trong đó (bỏ thật trên bản sao này, giống bước extract)
    main_soup = BeautifulSoup(html, "lxml")
    prepare_soup(main_soup)
    keep_doc_links(main_soup, trial.final_url)
    main = pick_main(main_soup, trial.code)
    main_ident, main_chars = main.name + ("#" + main["id"] if main.get("id") else ""), _size(main)
    shared = drop_shared_blocks(main, trial.code)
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
    for selector in dict.fromkeys(MAIN_SELECTORS.get(code, []) + GENERIC_MAIN + EXTRA_CANDIDATES):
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
    đường dẫn khác host www / newweb). Trả {index: url_id | None}."""
    saved: dict[int, int | None] = {}
    fetcher = Fetcher(session, PipelineOptions())             # dùng lại Fetcher.save_staging (upsert crawler_staging)
    for trial in trials:
        saved[trial.index] = None
        url_row = _find_url_row(session, trial) if trial.code else None
        if url_row is None:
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
