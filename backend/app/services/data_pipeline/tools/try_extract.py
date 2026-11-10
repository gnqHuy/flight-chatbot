"""
Thử bước fetch + extract trên URL tuỳ ý. Mặc định KHÔNG đọc/ghi DB, chỉ in kết quả ra console.
Thêm --save: ghi kết quả vào crawler_staging (giống bước fetch + extract của pipeline) cho các URL ĐÃ CÓ trong
crawler_urls — không thêm URL mới; URL chưa có trong DB chỉ in ra console.

    python -m app.services.data_pipeline.tools.try_extract https://www.vietnamairlines.com/vn/vi/... https://...
    python -m app.services.data_pipeline.tools.try_extract --file test_urls.txt
    python -m app.services.data_pipeline.tools.try_extract --file test_urls.txt --brief      # chỉ bảng tóm tắt
    python -m app.services.data_pipeline.tools.try_extract --file test_urls.txt --save       # + ghi vào crawler_staging
    python -m app.services.data_pipeline.tools.try_extract URL --vision      # trang chỉ có ảnh → GPT-4o chép chữ trong ảnh

Dùng đúng các hàm của pipeline: Fetcher.download (HTML tĩnh / Playwright + mở accordion, tab),
html_to_lines (chọn vùng nội dung, tách dòng có cấu trúc), clean_and_measure (lọc, chỉ số, lý do bỏ).
Mỗi trang xử lý độc lập → kết quả giống hệt khi pipeline chạy cả kho.
"""
import argparse
import asyncio
import sys
from types import SimpleNamespace

from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.parsing import html_to_lines
from app.services.data_pipeline.steps.extractor import clean_and_measure
from app.services.data_pipeline.steps.fetcher import Fetcher

HOST_AIRLINE = {"vietnamairlines.com": "VN", "vietjetair.com": "VJ", "bambooairways.com": "QH"}


def airline_of(url: str) -> str | None:
    host = url.split("/")[2].lower() if url.count("/") >= 2 else ""
    return next((c for h, c in HOST_AIRLINE.items() if host.endswith(h)), None)


async def fetch_all(urls: list[str]) -> list[SimpleNamespace]:
    fetcher = Fetcher(None, PipelineOptions())
    pages = []
    try:
        for url in urls:
            p = SimpleNamespace(url=url, code=airline_of(url), status=None, final_url=url, method=None,
                                lines=[], n_images=0, title="", error=None, html=b"")
            try:
                if not p.code:
                    raise ValueError("không thuộc VN / VJ / QH")
                p.status, p.final_url, data, p.method = await fetcher.download(url, p.code)
                p.html = data
                p.lines, p.n_images, p.title = html_to_lines(data.decode("utf-8", "ignore"), p.code, p.final_url)
            except Exception as e:  # noqa: BLE001
                p.error = str(e) or e.__class__.__name__
                p.status = getattr(e, "status", p.status)
            print(f"  tải {'✗' if p.error else '✓'} {p.method or '-':7} {url}", file=sys.stderr)
            pages.append(p)
    finally:
        await fetcher.close()
    return pages


def read_images(p, text: str, info: dict) -> tuple[str, dict]:
    from app.services.data_pipeline.steps.vision import content_image_urls, transcribe

    urls = content_image_urls(p.html.decode("utf-8", "ignore"), p.code, p.final_url)
    print(f"  đọc ảnh: {len(urls)} ảnh ứng viên — {p.url}", file=sys.stderr)
    for u in urls:
        print(f"      {u}", file=sys.stderr)
    vtext, tokens, n_img = asyncio.run(transcribe(urls, p.title, p.final_url))
    print(f"  đọc ảnh: dùng {n_img} ảnh, {tokens:,} token → {len(vtext)} ký tự", file=sys.stderr)
    if not vtext:
        return text, info
    return vtext, {**info, "reason": None, "text_len": len(vtext),
                   "n_sentences": len([x for x in vtext.splitlines() if x.strip()]), "vision_tokens": tokens}


def debug_html(i: int, p) -> None:
    """Cấu trúc HTML trang nhận được: tổng chữ của body, các vùng ứng viên (selector → số phần tử, chữ của phần tử
    dài nhất), các thẻ con lớn nhất của body, và 400 ký tự đầu của body."""
    from bs4 import BeautifulSoup

    from app.services.data_pipeline.parsing import GENERIC_MAIN, MAIN_SELECTORS

    soup = BeautifulSoup(p.html.decode("utf-8", "ignore"), "lxml")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    size = lambda el: len(el.get_text(" ", strip=True))  # noqa: E731
    body = soup.body or soup
    print("\n" + "▓" * 100)
    print(f"[{i}] DEBUG {p.code} {p.url}")
    print(f"    HTML {len(p.html):,} byte · chữ trong body {size(body):,} ký tự · title: {soup.title.string if soup.title else ''}")
    print(f"    vùng tab đã gom (data-kb-tabs): {len(soup.select('[data-kb-tabs]'))}")
    for sel in dict.fromkeys(MAIN_SELECTORS.get(p.code, []) + GENERIC_MAIN + ["#root", "#__next", "#app", "body > div"]):
        els = soup.select(sel)
        if els:
            big = max(els, key=size)
            ident = big.name + ("#" + big["id"] if big.get("id") else "") + \
                ("." + ".".join(big.get("class", [])[:2]) if big.get("class") else "")
            print(f"    {sel:22s} {len(els):3d} phần tử · lớn nhất {size(big):7,} ký tự  <{ident}>")
    kids = sorted((c for c in body.find_all(recursive=False) if getattr(c, "name", None)), key=size, reverse=True)[:5]
    print("    thẻ con lớn nhất của body: " + ", ".join(
        f"<{c.name}{'#' + c['id'] if c.get('id') else ''}{'.' + c.get('class')[0] if c.get('class') else ''}> "
        f"{size(c):,}" for c in kids))
    print("    400 ký tự đầu của body: " + body.get_text(" ", strip=True)[:400])
    # vùng chính extractor chọn + các khối toàn link bị bỏ trong đó
    from app.services.data_pipeline.parsing import (drop_link_blocks, drop_shared_blocks, keep_doc_links, pick_main,
                                                    prepare_soup)
    s2 = BeautifulSoup(p.html.decode("utf-8", "ignore"), "lxml")
    prepare_soup(s2)
    keep_doc_links(s2, p.final_url)
    main = pick_main(s2, p.code)
    ident = main.name + ("#" + main["id"] if main.get("id") else "")
    print(f"    vùng chính được chọn: <{ident}> {size(main):,} ký tự")
    shared = drop_shared_blocks(main, p.code)            # bỏ thật trên bản sao này, giống bước extract
    print(f"    khối dùng chung bị bỏ (header/footer/form...): {len(shared)}" + ("" if shared else " (không bỏ gì)"))
    for d, n, head in shared:
        print(f"      - <{d}> {n:,} ký tự: {head}")
    dropped = drop_link_blocks(main, apply=False)
    print(f"    khối toàn link bị bỏ trong vùng chính: {len(dropped)}" + ("" if dropped else " (không bỏ gì)"))
    for d, n, head in dropped:
        print(f"      - <{d}> {n:,} ký tự: {head}")
    print("    cây phần tử trong vùng chính (≥ 80 ký tự, sâu tối đa 6 tầng) — để tìm selector của phần nội dung:")
    _print_tree(main, size)


def _print_tree(el, size, depth: int = 0, max_depth: int = 6, budget: list | None = None) -> None:
    """In cây khối (div/section/...): tag#id.class, số ký tự, 60 ký tự đầu. Chỉ phần tử ≥ 80 ký tự; tối đa 120 dòng."""
    budget = budget if budget is not None else [120]
    for ch in el.find_all(["div", "section", "article", "aside", "main", "form", "header", "footer"], recursive=False):
        n = size(ch)
        if n < 80 or budget[0] <= 0:
            continue
        budget[0] -= 1
        cls = ".".join((ch.get("class") or [])[:4])
        ident = ch.name + (f"#{ch['id']}" if ch.get("id") else "") + (f".{cls}" if cls else "")
        head = ch.get_text(" ", strip=True)[:60].replace("\n", " ")
        print(f"      {'  ' * depth}<{ident}> {n:,}  │ {head}")
        if depth + 1 < max_depth:
            _print_tree(ch, size, depth + 1, max_depth, budget)


def save_to_db(rows: list) -> dict[int, int | None]:
    """Ghi kết quả fetch + extract vào crawler_staging cho URL đã có trong crawler_urls. Trả {số thứ tự: url_id}."""
    import hashlib
    from datetime import datetime, timezone

    from sqlmodel import Session, select

    import app.database.models  # noqa: F401
    from app.database.database import engine
    from app.database.models.airline import Airline
    from app.database.models.crawler_url import CrawlerUrl
    from app.services.data_pipeline.discovery.categorize import rel_path
    from app.services.data_pipeline.parsing import line_key
    from app.services.data_pipeline.storage import raw_path, write_raw

    out: dict[int, int | None] = {}
    with Session(engine) as s:
        fetcher = Fetcher(s, PipelineOptions())                # dùng lại Fetcher._save (upsert crawler_staging)
        for i, p, text, info in rows:
            out[i] = None
            if not p.code:
                continue
            u = s.exec(select(CrawlerUrl).where(CrawlerUrl.url == p.url)).first()
            if u is None:                                      # cùng đường dẫn, khác host (www / newweb)
                airline = s.exec(select(Airline).where(Airline.code == p.code)).one()
                key = rel_path(p.url)
                u = next((x for x in s.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)).all()
                          if rel_path(x.url) == key), None)
            if u is None:
                continue
            now = datetime.now(timezone.utc)
            if p.error:
                fetcher._save(u, status="ERROR", error_stage="fetch", error_message=p.error[:2000],
                              http_status=p.status if isinstance(p.status, int) else None)
            else:
                path = raw_path(p.code, u.url, "html")
                write_raw(path, p.html)                       # HTML gốc: bước extract/format của pipeline đọc file này
                fetcher._save(
                    u, http_status=p.status, final_url=p.final_url, fetch_method=p.method, html_path=path,
                    fetched_at=now, extracted_text=text, content_hash=hashlib.sha256(line_key(text).encode()).hexdigest(),
                    text_len=info["text_len"], link_density=info["link_density"], n_sentences=info["n_sentences"],
                    n_images=info["n_images"], extracted_at=now, duplicate_of_url_id=None,
                    status="SKIPPED" if info["reason"] else "EXTRACTED", skip_reason=info["reason"],
                    error_stage=None, error_message=None)
            out[i] = u.id
        s.commit()
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Thử fetch + extract trên URL (không dùng DB)")
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--file", help="file chứa URL, 1 dòng 1 URL (dòng bắt đầu bằng # bị bỏ qua)")
    ap.add_argument("--brief", action="store_true", help="chỉ in bảng tóm tắt, không in toàn văn")
    ap.add_argument("--vision", action="store_true",
                    help="trang bị đánh IMAGE_ONLY → đọc chữ trong ảnh bằng LLM thị giác (tốn token, xem vision.py)")
    ap.add_argument("--debug", action="store_true",
                    help="in cấu trúc HTML nhận được (độ dài chữ theo từng vùng) — để tìm vì sao trang bị trích rỗng")
    ap.add_argument("--save", action="store_true",
                    help="ghi kết quả vào crawler_staging cho URL đã có trong crawler_urls (không thêm URL mới)")
    a = ap.parse_args()
    urls = list(a.urls)
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            urls += [line.strip() for line in f if line.strip().startswith("http")]
    if not urls:
        ap.error("cần ít nhất 1 URL (hoặc --file)")

    pages = asyncio.run(fetch_all(urls))

    rows = []
    for i, p in enumerate(pages, 1):
        if p.error:
            rows.append((i, p, None, {}))
            continue
        text, info = clean_and_measure(p.lines, p.n_images)
        if a.vision and info["reason"] == "IMAGE_ONLY":
            text, info = read_images(p, text, info)
        rows.append((i, p, text, info))

    if not a.brief:
        for i, p, text, info in rows:
            print("\n" + "═" * 100)
            print(f"[{i}] {p.code or '?'}  {p.url}")
            if p.final_url != p.url:
                print(f"    → chuyển hướng: {p.final_url}")
            if p.error:
                print(f"    ✗ LỖI TẢI: {p.error}")
                continue
            verdict = f"BỎ ({info['reason']})" if info["reason"] else "GIỮ"
            print(f"    {verdict} · tải bằng {p.method} · HTTP {p.status} · {info['text_len']} ký tự · "
                  f"mật độ link {info['link_density']} · {info['n_sentences']} câu · {info['n_images']} ảnh")
            print(f"    title: {p.title}")
            print("─" * 100)
            print(text or "(rỗng)")

    if a.debug:
        for i, p, text, info in rows:
            if not p.error:
                debug_html(i, p)

    saved = save_to_db(rows) if a.save else {}

    print("\n" + "═" * 100)
    print(f"{'#':>2}  {'HÃNG':4} {'KẾT QUẢ':16} {'CÁCH TẢI':8} {'HTTP':>4} {'KÝ TỰ':>6} {'LINK%':>5} {'CÂU':>4}  URL")
    for i, p, text, info in rows:
        verdict = "LỖI TẢI" if p.error else (f"BỎ {info['reason']}" if info["reason"] else "GIỮ")
        print(f"{i:>2}  {p.code or '?':4} {verdict:16} {p.method or '-':8} {str(p.status or '-'):>4} "
              f"{info.get('text_len', 0):>6} {info.get('link_density', '-')!s:>5} {info.get('n_sentences', 0):>4}  "
              f"{p.url}" + (f"   → url_id {saved[i]}" if saved.get(i) else ("   (không có trong DB)" if a.save else "")))
    if saved:
        ids = ", ".join(str(x) for x in saved.values() if x)
        print(f"\nXem trong DB:  SELECT url_id, status, skip_reason, text_len, extracted_text "
              f"FROM crawler_staging WHERE url_id IN ({ids});")


if __name__ == "__main__":
    main()