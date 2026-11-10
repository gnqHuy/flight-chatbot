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

from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.parsing import (
    GENERIC_MAIN, MAIN_SELECTORS, drop_link_blocks, drop_shared_blocks, html_to_lines, keep_doc_links, line_key,
    pick_main, prepare_soup)
from app.services.data_pipeline.steps.extractor import clean_and_measure
from app.services.data_pipeline.steps.fetcher import Fetcher

HOST_AIRLINE = {"vietnamairlines.com": "VN", "vietjetair.com": "VJ", "bambooairways.com": "QH"}
Log = Callable[[str], None]


def _no_log(_msg: str) -> None:
    pass


def airline_of(url: str) -> str | None:
    host = url.split("/")[2].lower() if url.count("/") >= 2 else ""
    return next((c for h, c in HOST_AIRLINE.items() if host.endswith(h)), None)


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


async def _fetch_all(urls: list[str], log: Log) -> list[ExtractTrial]:
    fetcher = Fetcher(None, PipelineOptions())
    trials = []
    try:
        for i, url in enumerate(urls, 1):
            p = ExtractTrial(index=i, url=url, code=airline_of(url), final_url=url)
            try:
                if not p.code:
                    raise ValueError("không thuộc VN / VJ / QH")
                p.status, p.final_url, data, p.method = await fetcher.download(url, p.code)
                p.html = data
                p.lines, p.n_images, p.title = html_to_lines(data.decode("utf-8", "ignore"), p.code, p.final_url)
            except Exception as e:  # noqa: BLE001
                p.error = str(e) or e.__class__.__name__
                p.status = getattr(e, "status", p.status)
            log(f"  tải {'✗' if p.error else '✓'} {p.method or '-':7} {url}")
            trials.append(p)
    finally:
        await fetcher.close()
    return trials


def _read_images(p: ExtractTrial, log: Log) -> None:
    from app.services.data_pipeline.steps.vision import content_image_urls, transcribe

    urls = content_image_urls(p.html.decode("utf-8", "ignore"), p.code, p.final_url)
    log(f"  đọc ảnh: {len(urls)} ảnh ứng viên — {p.url}")
    for u in urls:
        log(f"      {u}")
    vtext, tokens, n_img = asyncio.run(transcribe(urls, p.title, p.final_url))
    log(f"  đọc ảnh: dùng {n_img} ảnh, {tokens:,} token → {len(vtext)} ký tự")
    if vtext:
        p.text = vtext
        p.info = {**p.info, "reason": None, "text_len": len(vtext),
                  "n_sentences": len([x for x in vtext.splitlines() if x.strip()]), "vision_tokens": tokens}


def fetch_and_extract(urls: list[str], vision: bool = False, log: Log = _no_log) -> list[ExtractTrial]:
    """vision=True: trang bị đánh IMAGE_ONLY → đọc chữ trong ảnh bằng LLM thị giác (tốn token, xem vision.py).
    log: nhận từng dòng tiến độ (tải ✓/✗, đọc ảnh)."""
    trials = asyncio.run(_fetch_all(urls, log))
    for p in trials:
        if p.error:
            continue
        p.text, p.info = clean_and_measure(p.lines, p.n_images)
        if vision and p.info["reason"] == "IMAGE_ONLY":
            _read_images(p, log)
    return trials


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


def _size(el) -> int:
    return len(el.get_text(" ", strip=True))


def _ident(el, n_cls: int) -> str:
    cls = ".".join((el.get("class") or [])[:n_cls])
    return el.name + (f"#{el['id']}" if el.get("id") else "") + (f".{cls}" if cls else "")


def _tree(el, out: list, depth: int = 0, max_depth: int = 6, budget: list | None = None) -> None:
    """Cây khối (div/section/...): chỉ phần tử ≥ 80 ký tự; tối đa 120 dòng, sâu tối đa 6 tầng."""
    budget = budget if budget is not None else [120]
    for ch in el.find_all(["div", "section", "article", "aside", "main", "form", "header", "footer"], recursive=False):
        n = _size(ch)
        if n < 80 or budget[0] <= 0:
            continue
        budget[0] -= 1
        out.append((depth, _ident(ch, 4), n, ch.get_text(" ", strip=True)[:60].replace("\n", " ")))
        if depth + 1 < max_depth:
            _tree(ch, out, depth + 1, max_depth, budget)


def debug_blocks(p: ExtractTrial) -> DebugInfo:
    """Cấu trúc HTML trang nhận được — để tìm vì sao trang bị trích rỗng / sai vùng."""
    soup = BeautifulSoup(p.html.decode("utf-8", "ignore"), "lxml")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    body = soup.body or soup
    cands = []
    for sel in dict.fromkeys(MAIN_SELECTORS.get(p.code, []) + GENERIC_MAIN + ["#root", "#__next", "#app", "body > div"]):
        els = soup.select(sel)
        if els:
            big = max(els, key=_size)
            cands.append((sel, len(els), _size(big), _ident(big, 2)))
    kids = sorted((c for c in body.find_all(recursive=False) if getattr(c, "name", None)), key=_size, reverse=True)[:5]
    # vùng chính extractor chọn + các khối bị bỏ trong đó (bỏ thật trên bản sao này, giống bước extract)
    s2 = BeautifulSoup(p.html.decode("utf-8", "ignore"), "lxml")
    prepare_soup(s2)
    keep_doc_links(s2, p.final_url)
    main = pick_main(s2, p.code)
    main_ident, main_chars = main.name + ("#" + main["id"] if main.get("id") else ""), _size(main)
    shared = drop_shared_blocks(main, p.code)
    dropped = drop_link_blocks(main, apply=False)
    tree: list = []
    _tree(main, tree)
    return DebugInfo(
        html_bytes=len(p.html), body_chars=_size(body), title=soup.title.string if soup.title else "",
        n_tab_boxes=len(soup.select("[data-kb-tabs]")), candidates=cands,
        body_children=[(f"{c.name}{'#' + c['id'] if c.get('id') else ''}{'.' + c.get('class')[0] if c.get('class') else ''}",
                        _size(c)) for c in kids],
        body_head=body.get_text(" ", strip=True)[:400], main_ident=main_ident, main_chars=main_chars,
        shared_dropped=shared, link_blocks=dropped, tree=tree)


# ── ghi DB (chỉ khi --save) ───────────────────────────────────────────────────────────────────────────────────

def save_trials(s: Session, trials: list[ExtractTrial]) -> dict[int, int | None]:
    """GHI DB: kết quả fetch + extract vào crawler_staging cho URL đã có trong crawler_urls (khớp URL, hoặc cùng
    đường dẫn khác host www / newweb). Trả {index: url_id | None}."""
    import app.database.models  # noqa: F401
    from app.database.models.airline import Airline
    from app.database.models.crawler_url import CrawlerUrl
    from app.services.data_pipeline.discovery.categorize import rel_path
    from app.services.data_pipeline.storage import raw_path, write_raw

    out: dict[int, int | None] = {}
    fetcher = Fetcher(s, PipelineOptions())                    # dùng lại Fetcher.save_staging (upsert crawler_staging)
    for p in trials:
        out[p.index] = None
        if not p.code:
            continue
        u = s.exec(select(CrawlerUrl).where(CrawlerUrl.url == p.url)).first()
        if u is None:
            airline = s.exec(select(Airline).where(Airline.code == p.code)).one()
            key = rel_path(p.url)
            u = next((x for x in s.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)).all()
                      if rel_path(x.url) == key), None)
        if u is None:
            continue
        now = datetime.now(timezone.utc)
        if p.error:
            fetcher.save_staging(u, status="ERROR", error_stage="fetch", error_message=p.error[:2000],
                          http_status=p.status if isinstance(p.status, int) else None)
        else:
            text, info = p.text or "", p.info
            path = raw_path(p.code, u.url, "html")
            write_raw(path, p.html)                            # HTML gốc: bước extract/format của pipeline đọc file này
            fetcher.save_staging(
                u, http_status=p.status, final_url=p.final_url, fetch_method=p.method, html_path=path,
                fetched_at=now, extracted_text=p.text, content_hash=hashlib.sha256(line_key(text).encode()).hexdigest(),
                text_len=info["text_len"], link_density=info["link_density"], n_sentences=info["n_sentences"],
                n_images=info["n_images"], extracted_at=now, duplicate_of_url_id=None,
                status="SKIPPED" if info["reason"] else "EXTRACTED", skip_reason=info["reason"],
                error_stage=None, error_message=None)
        out[p.index] = u.id
    s.commit()
    return out
