"""
scripts/knowledge_base/05_dry_run_extract.py — chạy thử bước extract trên MỌI trang đang dùng (final_urls_*.jsonl), không ghi DB.

    KB_DIR=data/kb python -m scripts.knowledge_base.05_dry_run_extract baseline     # chụp kết quả extract hiện tại → _baseline.jsonl
    KB_DIR=data/kb python -m scripts.knowledge_base.05_dry_run_extract run          # extract mới → d1g_dryrun/pages/*.md + summary.md
    KB_DIR=data/kb python -m scripts.knowledge_base.05_dry_run_extract report       # chỉ dựng lại báo cáo từ _results.pkl (lần run trước)

Dùng đúng hàm của steps/extractor (html_to_lines, clean_and_measure, choose_title…) và steps/shared_faq như bước
extract thật; trùng nội dung xét như Extractor (hash, giữ trang ưu tiên cao).
Đọc: data/kb/crawl/final_urls_{VN,VJ}.jsonl, {KB_DIR}/raw, d1_dryrun/_baseline.jsonl (extract cũ) + d1_dryrun/pages
+ d1f_dryrun/pages (để so thay đổi), crawler_urls / crawler_staging (CHỈ ĐỌC: id, final_url — chọn bản giữ khi
trùng như Extractor). Ghi: data/kb_stats/2026-11-26/d1g_dryrun/. Không ghi DB, không LLM.
"""
import argparse
import json
import os
import pickle
import sys
from dataclasses import asdict, dataclass

from scripts.knowledge_base import paths
from scripts.paths import DATA

D1 = DATA / "kb_stats" / "2026-11-26" / "d1_dryrun"
D1F = DATA / "kb_stats" / "2026-11-26" / "d1f_dryrun"
OUT = DATA / "kb_stats" / "2026-11-26" / "d1g_dryrun"
BASELINE = D1 / "_baseline.jsonl"
RESULTS = OUT / "_results.pkl"          # kết quả extract + FAQ_REPORT của lần run gần nhất (bước report đọc lại)
LINK_LINE_SHARE = 0.5


@dataclass
class PageResult:
    code: str
    url: str
    tier: int
    category: str
    orphan: bool
    old_title: str                   # title trong final_urls (= crawler_urls.title)
    title: str
    title_source: str                # h1 | breadcrumb | known | title_tag | heading | first_line
    title_review: str                # lý do cần xem tiêu đề ("" = ổn)
    text: str
    text_len: int
    reason: str | None
    link_lines: list[str]            # dòng ≥ 50% chữ là link (khối lặp: dấu hiệu giao diện)
    n_images: int = 0                # ảnh nội dung trong vùng chính


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb (HTML lượt crawl mới)")
        return 1
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.05_dry_run_extract", description="Chạy thử extract")
    parser.add_argument("step", choices=["baseline", "run", "report"])
    step = parser.parse_args(argv).step
    OUT.mkdir(parents=True, exist_ok=True)
    if step == "report":
        results, faq_report = pickle.loads(RESULTS.read_bytes())
        FAQ_REPORT.update(faq_report)
    else:
        results = extract_all()
    if step == "baseline":
        D1.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text("".join(json.dumps(asdict(result), ensure_ascii=False) + "\n" for result in results),
                            encoding="utf-8")
        print(f"{len(results)} trang → {BASELINE}")
        return 0
    if step == "run":
        RESULTS.write_bytes(pickle.dumps((results, FAQ_REPORT)))
    # import trong hàm: báo cáo chỉ bước run / report dùng
    from scripts.knowledge_base.extract_dry_run_reports import report_locked_dry_run
    report_locked_dry_run.write_all(results, D1F / "pages", OUT, FAQ_REPORT)
    return 0


FAQ_REPORT: dict[str, dict] = {}        # nhóm → {"placements", "lost", "before", "after"} (báo cáo bước 5)


@dataclass
class _Parsed:
    row: dict
    html: str
    lines: list
    n_images: int
    choice: object = None            # extractor.TitleChoice


def extract_all() -> list[PageResult]:
    """Extract mọi trang bằng code hiện tại (= Extractor: dòng → cắt FAQ dùng chung theo nhóm → đo → tiêu đề);
    DUPLICATE theo hash như Extractor._canonical_by_hash."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor
    from app.services.data_pipeline.storage import raw_path, read_raw

    results = []
    for code in ("VN", "VJ"):
        adapter = get_adapter(code)
        parsed = []
        for line in (paths.CRAWL_DIR / f"final_urls_{code}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            html = read_raw(raw_path(code, row["url"], "html")).decode("utf-8", "ignore")
            lines, n_images, _ = extractor.html_to_lines(html, adapter, row["url"])
            parsed.append(_Parsed(row, html, lines, n_images))
        for page in parsed:                   # tiêu đề tính trên dòng TRƯỚC khi cắt FAQ (= Extractor._parse)
            old_title = page.row.get("h1") or page.row.get("title") or ""
            page.choice = extractor.choose_title(page.html, old_title, page.lines, page.row["url"], adapter)
        cut_faq(adapter, parsed)
        for page in parsed:
            row = page.row
            old_title = row.get("h1") or row.get("title") or ""
            text, info = extractor.clean_and_measure(page.lines, page.n_images, adapter.image_only_exempt(row["url"]),
                                                     adapter.image_only_forced(row["url"]))
            link_lines = [line.text for line in page.lines if line.link_chars >= LINK_LINE_SHARE * len(line.text)]
            choice = page.choice
            results.append(PageResult(code, row["url"], row["tier"], row["category"], row["orphan"], old_title,
                                      choice.title, choice.source, choice.review, text, info["text_len"], info["reason"],
                                      link_lines, info["n_images"]))
    stored = stored_rows()
    groups: dict[str, list[PageResult]] = {}
    for result in results:
        if not result.reason:
            groups.setdefault(extractor.content_hash(result.text), []).append(result)

    def rank(page: PageResult) -> tuple:
        row_id, final_url = stored.get(page.url, (0, None))
        preferred = get_adapter(page.code).prefers_in_duplicates(page.url)
        return extractor.canonical_rank(page.url, final_url, page.tier, page.orphan, page.category, row_id, preferred)
    for pages in groups.values():
        keep = min(pages, key=rank)
        for page in pages:
            if page is not keep:
                page.reason = "DUPLICATE"
    return results


def stored_rows() -> dict[str, tuple[int, str | None]]:
    """url → (crawler_urls.id, crawler_staging.final_url) — giao dịch CHỈ ĐỌC."""
    from sqlalchemy import text
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_url import CrawlerUrl

    with Session(engine) as session:
        session.exec(text("SET TRANSACTION READ ONLY"))
        return {row.url: (row.id, row.staging.final_url if row.staging else None)
                for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)).all()}  # noqa: E712


def cut_faq(adapter, parsed: list[_Parsed]) -> None:
    """= Extractor._cut_shared_faq (mọi trang đều có trong lượt chạy thử → không cần trang ngữ cảnh)."""
    from app.services.data_pipeline.steps import extractor, shared_faq

    groups: dict[str, list[_Parsed]] = {}
    for page in parsed:
        key = adapter.faq_group(page.row["url"])
        if key:
            groups.setdefault(key, []).append(page)
    for key, members in groups.items():
        before = {page.row["url"]: page.lines for page in members}
        index = next((page for page in members if adapter.faq_index(page.row["url"])), None)
        index_url = index.row["url"] if index else None
        result = shared_faq.cut_shared_faq(before, adapter.faq_heading, index_url, index.choice.title if index else "")
        dropped_index = index_url if index_url in result.titles else None
        lost = shared_faq.lost_segments(before, result.lines, adapter.faq_heading, dropped_index)
        FAQ_REPORT[key] = {"placements": result.placements, "lost": lost, "before": before, "after": result.lines,
                           "index": index_url, "titles": result.titles}
        if lost:
            continue
        for page in members:
            page.lines = result.lines[page.row["url"]]
            if page.row["url"] in result.titles:
                page.choice = extractor.TitleChoice(result.titles[page.row["url"]], "faq_index")


def load_baseline() -> dict[str, dict]:
    return {row["url"]: row for row in map(json.loads, BASELINE.read_text(encoding="utf-8").splitlines())}


if __name__ == "__main__":
    sys.exit(main())
