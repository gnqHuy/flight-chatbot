"""
scripts/knowledge_base/03_crawl_pages.py — chạy ĐÚNG 2 bước import + fetch của pipeline theo lượt (giai đoạn C), không qua worker / hàng đợi.

    KB_DIR=data/kb KB_COLLECTION=airline_kb_vi_v2 python -m scripts.knowledge_base.03_crawl_pages --rounds 2,3,4
    … python -m scripts.knowledge_base.03_crawl_pages --refetch 1619494868035,currency-exchange     # tải lại trang có chuỗi này trong URL

Lượt (ROUNDS): 1 = VJ tầng 1–2, 2 = VN tầng 1–2, 3 = tầng 3 cả hai hãng, 4 = tầng 4 cả hai hãng.
Sau mỗi lượt kiểm chất lượng từ HTML đã lưu (round_problems); dừng khi hãng chặn / mất mạng, hoặc quá
MAX_PROBLEM_RATIO số trang của lượt lỗi / rỗng / chụp sớm.
Vì sao không xếp run trên /admin/pipeline: worker dùng chung .env với chatbot và nhận cả 6 bước; ở đây chỉ import + fetch,
biến môi trường chỉ đặt cho lệnh này → chatbot vẫn đọc collection cũ. Hai bước này không đụng Qdrant / LLM.
Không tạo dòng pipeline_runs. Từ chối chạy khi: thiếu 2 biến môi trường trên, KB_DIR là kho HTML cũ, hoặc đang có run khác.
Đọc: data/kb/crawl/final_urls_*.jsonl. Ghi: crawler_urls, crawler_staging, {KB_DIR}/raw.
"""
import argparse
import asyncio
import json
import logging
import os
import sys
import time
from dataclasses import dataclass

OLD_KB_DIR, OLD_COLLECTION = "kb_data", "airline_kb_vi"
ROUNDS = {1: (["VJ"], {1, 2}), 2: (["VN"], {1, 2}), 3: (["VN", "VJ"], {3}), 4: (["VN", "VJ"], {4})}
MAX_PROBLEM_RATIO = 0.05
# chụp sớm: ít hơn nửa số chữ discover đã thấy; trang vốn ngắn thì chênh vài chục chữ không nói lên gì
EARLY_RATIO, EARLY_MIN_EXPECTED = 0.5, 300
EXIT_PROBLEM = 2


@dataclass
class Problem:
    url: str
    kind: str                        # error | empty | early
    detail: str


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    problem = environment_problem(os.environ)
    if problem:
        print(f"Không chạy: {problem}")
        return 1
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if args.refetch:
        return run_refetch([text.strip() for text in args.refetch.split(",")])
    return run_rounds([int(number) for number in args.rounds.split(",")])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.03_crawl_pages", description="import + fetch theo lượt")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--rounds", help="các lượt chạy lần lượt, vd 2,3,4")
    what.add_argument("--refetch", help="tải lại trang có chuỗi này trong URL, cách nhau dấu phẩy")
    return parser


def environment_problem(env) -> str | None:
    """Chặn ghi đè kho cũ: KB_DIR phải là thư mục mới, KB_COLLECTION phải đặt rõ và khác collection chatbot đang dùng."""
    kb_dir = (env.get("KB_DIR") or "").replace("\\", "/").rstrip("/")
    if not kb_dir or kb_dir == OLD_KB_DIR:
        return "đặt KB_DIR=data/kb cho lệnh này (kb_data là kho HTML cũ)"
    if not env.get("KB_COLLECTION") or env["KB_COLLECTION"] == OLD_COLLECTION:
        return "đặt KB_COLLECTION=airline_kb_vi_v2 cho lệnh này"
    return None


# ── chạy ──────────────────────────────────────────────────────────────────────────────────────────────────────
# import trong hàm: nạp DB / .env — chỉ sau khi đã kiểm biến môi trường (config đọc KB_DIR lúc import)

def run_rounds(numbers: list[int]) -> int:
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_url import CrawlerUrl

    with Session(engine) as session:
        if not _prepare(session, engine):
            return 1
        for number in numbers:
            airlines, tiers = ROUNDS[number]
            query = select(CrawlerUrl).where(CrawlerUrl.is_active == True, CrawlerUrl.tier.in_(tiers))  # noqa: E712
            rows = [row for row in session.exec(query).all() if row.airline.code in airlines]
            print(f"━━ lượt {number}: {airlines} tầng {sorted(tiers)}, {len(rows)} trang")
            if not _fetch_round(session, number, airlines, rows):
                return EXIT_PROBLEM
    return 0


def run_refetch(texts: list[str]) -> int:
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_url import CrawlerUrl

    with Session(engine) as session:
        if not _prepare(session, engine):
            return 1
        rows = [row for row in session.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)).all()  # noqa: E712
                if any(text in row.url for text in texts)]
        airlines = sorted({row.airline.code for row in rows})
        print(f"tải lại {len(rows)} trang")
        return 0 if _fetch_round(session, 0, airlines, rows, force=True) else EXIT_PROBLEM


def _prepare(session, engine) -> bool:
    from app.database.schema_patches import ensure_pipeline_schema
    from app.services.data_pipeline import runs
    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps.importer import import_categories

    ensure_pipeline_schema(engine)                   # ADD COLUMN IF NOT EXISTS tier / orphan / source
    active = runs.active_run(session)
    if active is not None:
        print(f"Không chạy: đang có run {active.id} ({active.status})")
        return False
    print("import:", import_categories(session, PipelineOptions()))     # luôn nạp cả VN + VJ (không tải)
    return True


def _fetch_round(session, number: int, airlines: list[str], rows: list, force: bool = False) -> bool:
    """Tải các trang, in số liệu + trang có vấn đề. False = phải dừng các lượt sau."""
    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps.fetcher import Fetcher

    started = time.monotonic()
    options = PipelineOptions(airlines=airlines, url_ids={row.id for row in rows}, force=force)
    stats = asyncio.run(Fetcher(session, options).run())
    for row in rows:
        session.expire(row)                          # staging do bước fetch vừa tạo
    problems = round_problems(rows, expected_lengths())
    ratio = len(problems) / max(len(rows), 1)
    print(f"lượt {number} xong: {stats}; {(time.monotonic() - started) / 60:.1f} phút; có vấn đề {len(problems)}/{len(rows)} "
          f"({ratio:.1%})")
    for problem in problems:
        print(f"  {problem.kind}: {problem.detail} | {problem.url}")
    if "stopped" in stats:
        print("DỪNG: hãng chặn / mất mạng")
        return False
    if ratio > MAX_PROBLEM_RATIO and not force:
        print(f"DỪNG: quá {MAX_PROBLEM_RATIO:.0%} trang có vấn đề")
        return False
    return True


# ── kiểm chất lượng 1 lượt ────────────────────────────────────────────────────────────────────────────────────

def expected_lengths() -> dict[str, int]:
    """URL → số chữ vùng chính lúc discover (so để biết trang chụp sớm)."""
    from scripts.knowledge_base import paths
    lengths = {}
    for code in ("VN", "VJ"):
        for line in (paths.CRAWL_DIR / f"final_urls_{code}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            lengths[row["url"]] = row.get("text_len") or 0
    return lengths


def round_problems(rows: list, expected: dict[str, int]) -> list[Problem]:
    """Trang lỗi tải / rỗng (extract sẽ đánh EMPTY; trang toàn ảnh không tính) / chụp sớm."""
    problems = []
    for row in rows:
        staging = row.staging
        if staging is None or staging.status == "ERROR":
            detail = f"{staging.error_stage}: {staging.error_message}" if staging else "chưa tải"
            problems.append(Problem(row.url, "error", (detail or "")[:120]))
            continue
        text_len, reason = measure(row.airline.code, staging.html_path)
        wanted = expected.get(row.url, 0)
        if reason == "EMPTY":
            problems.append(Problem(row.url, "empty", f"{text_len} ký tự (discover {wanted})"))
        elif wanted >= EARLY_MIN_EXPECTED and text_len < EARLY_RATIO * wanted:
            problems.append(Problem(row.url, "early", f"{text_len} ký tự (discover {wanted})"))
    return problems


def measure(code: str, html_path: str) -> tuple[int, str | None]:
    """(số chữ vùng chính, lý do extract sẽ bỏ trang nếu có) — tính thử, không ghi DB."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps.extractor import clean_and_measure, html_to_lines
    from app.services.data_pipeline.storage import read_raw
    lines, n_images, _ = html_to_lines(read_raw(html_path).decode("utf-8", "ignore"), get_adapter(code))
    info = clean_and_measure(lines, n_images)[1]
    return info["text_len"], info["reason"]


if __name__ == "__main__":
    sys.exit(main())
