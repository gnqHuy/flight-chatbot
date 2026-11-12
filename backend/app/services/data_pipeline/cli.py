"""
MỘT cửa vào cho pipeline kho tri thức:  python -m app.services.data_pipeline <nhóm> <lệnh> [cờ…]

    run <bước>              import | fetch | extract | format | chunk | index | all | promo   (cờ như cũ)
    report                  thống kê trạng thái, trang cần xem tay
    discover crawl|categorize|compare
    promo list|status|check-vn
    inspect page|extract|search|trace
    admin reset [--qdrant] --yes
    worker [--once]         chạy nền các lần chạy admin xếp hàng (pipeline_runs QUEUED)

Cờ chung (đặt TRƯỚC tên nhóm): -q chỉ in cảnh báo, -v in cả DEBUG.
`<lệnh> --help` in trợ giúp của lệnh đó.

Chỉ file này dùng argparse / print: mỗi lệnh đọc tham số → gọi pipeline.py / report.py / inspect/* /
discovery/* / admin.py → in bằng render.py.

Import: đầu file chỉ có module NHẸ (thư viện chuẩn, options, render). Module nặng hoặc cần .env (DB, Qdrant,
model embed, Playwright, LLM) import ở NHỮNG DÒNG ĐẦU của hàm lệnh dùng nó — nếu import hết lên đầu, `--help`
mất ~4,7 s thay vì 0,2 s và chạy lỗi khi không có .env.
"""
import argparse
import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone

from app.services.data_pipeline import render
from app.services.data_pipeline.options import DEFAULT_AIRLINES, PipelineOptions

PKG = "app.services.data_pipeline"
PROG = f"python -m {PKG}"

COMPARE_AIRLINES = ["VN", "QH", "VJ"]          # thứ tự in của discover compare (giữ như tool cũ)

Command = Callable[[list[str]], int]           # nhận argv của lệnh, trả mã thoát


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    args, command_argv = _build_parser().parse_known_args(argv)
    _setup_logging(args.quiet, args.verbose)
    _description, command = COMMANDS[args.group][getattr(args, "cmd", None) or ""]
    return command(command_argv)


def _build_parser() -> argparse.ArgumentParser:
    """Parser chỉ chọn nhóm / lệnh; tham số còn lại (kể cả --help) chuyển nguyên cho hàm lệnh."""
    parser = argparse.ArgumentParser(prog=PROG, description="Pipeline xây kho tri thức hãng bay",
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-q", "--quiet", action="store_true", help="chỉ in cảnh báo (WARNING)")
    parser.add_argument("-v", "--verbose", action="store_true", help="in cả DEBUG")
    groups = parser.add_subparsers(dest="group", metavar="<nhóm>", required=True)
    for group, commands in COMMANDS.items():
        if "" in commands:                     # nhóm không có lệnh con (run, report)
            groups.add_parser(group, help=commands[""][0], add_help=False)
            continue
        group_parser = groups.add_parser(group, help=", ".join(commands))
        subcommands = group_parser.add_subparsers(dest="cmd", metavar="<lệnh>", required=True)
        for name, (description, _command) in commands.items():
            subcommands.add_parser(name, help=description, add_help=False)
    return parser


def _setup_logging(quiet: bool, verbose: bool) -> None:
    if quiet:
        level = logging.WARNING
    elif verbose:
        level = logging.DEBUG
    else:
        level = logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)


# ── tiện ích chung ────────────────────────────────────────────────────────────────────────────────────────────

def _open_session():
    from sqlmodel import Session

    from app.database.database import engine
    from app.database.schema_patches import ensure_pipeline_schema
    # model đã có cột mới (admin) mà DB chưa có (chưa bật server bản mới lần nào) → mọi SELECT lỗi; chỉ ADD COLUMN
    ensure_pipeline_schema(engine)
    return Session(engine)


def _print_if_any(text: str) -> None:
    """Kết quả rỗng (vd không có hãng nào) → không in dòng trống."""
    if text:
        print(text)


def _print_report(session) -> None:
    from app.services.data_pipeline.report import build_report
    print(render.report_text(build_report(session)))


def _use_utf8_console() -> None:
    """Console Windows (cp1252) không in được tiếng Việt."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):     # pytest thay stdout bằng object không có reconfigure
            stream.reconfigure(encoding="utf-8", errors="replace")


# ── run / report ──────────────────────────────────────────────────────────────────────────────────────────────

def _run(argv: list[str]) -> int:
    from app.services.data_pipeline import run_queue
    from app.services.data_pipeline.pipeline import run_promo, run_stages
    args = _run_parser().parse_args(argv)
    opts = _pipeline_options(args)
    with _open_session() as session:
        try:
            if args.stage == "promo":
                result = run_promo(session, opts)
            else:
                result = run_stages(session, args.stage, opts)
        except run_queue.RunBusyError as busy:
            print(render.run_busy_text(busy.active_id, busy.active_status))
            return 1
        _print_report(session)
    return 0 if result.status == "completed" else 1


def _run_parser() -> argparse.ArgumentParser:
    from app.services.data_pipeline.pipeline import STAGES
    parser = argparse.ArgumentParser(
        prog=f"{PROG} run", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Chạy pipeline xây kho tri thức (1 bước, cả luồng, hoặc luồng khuyến mãi)",
        epilog="""ví dụ:
  run all                                    import → fetch → extract → format → chunk → index
  run fetch --airline VJ                     1 bước, 1 hãng
  run extract --force                        trích lại từ HTML đã lưu (không tải lại)
  run format --limit 20                      thử LLM trên 20 trang
  run all --sample 9 --until extract         3 URL/hãng, chỉ tải + trích (không LLM)
  run all --sample 30 --category policy      10 URL policy/hãng, đủ luồng
  run promo                                  đọc trang danh sách khuyến mãi → thêm/tắt URL → fetch … index
  run promo --airline VN --page URL          chạy thử 1 trang danh sách (không tắt bài nào)""")
    parser.add_argument("stage", choices=STAGES + ["all", "promo"])
    parser.add_argument("--airline", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--force", action="store_true", help="làm lại cả những URL đã qua bước đó")
    parser.add_argument("--retry-errors", action="store_true", help="(fetch) thử lại URL lỗi")
    parser.add_argument("--include-review", action="store_true",
                        help="(chunk) nạp cả trang NEEDS_REVIEW sau khi đã soát")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sample", type=int, metavar="N", help="chỉ tải N URL rải đều các loại (chạy thử)")
    parser.add_argument("--verified-only", action="store_true",
                        help="(import) chỉ nạp trang discovery/discover.py đã mở được, bỏ link chưa mở (vd từ Wayback)")
    parser.add_argument("--until", choices=STAGES, help="(all) dừng sau bước này, vd --until extract: không gọi LLM")
    parser.add_argument("--seed", type=int, default=42, help="(--sample) đổi seed để lấy mẫu khác")
    parser.add_argument("--category", nargs="+", metavar="CAT",
                        help="chỉ xử lý URL thuộc các category này ở mọi bước, vd --category policy service")
    parser.add_argument("--page", nargs="+", metavar="URL",
                        help="(promo) chỉ đọc các trang danh sách khuyến mãi này; không tắt khuyến mãi ở trang khác")
    parser.add_argument("--from-csv", metavar="DIR",
                        help="(import) nạp {DIR}/{HÃNG}_categories.csv đã sửa tay thay vì tự phân loại từ crawler_logs")
    parser.add_argument("--url-id", nargs="+", type=int, metavar="ID",
                        help="chỉ xử lý các crawler_urls.id này ở mọi bước, vd chunk --force --url-id 123")
    return parser


def _pipeline_options(args: argparse.Namespace) -> PipelineOptions:
    return PipelineOptions(
        airlines=args.airline,
        categories=set(args.category) if args.category else None,
        force=args.force,
        retry_errors=args.retry_errors,
        include_review=args.include_review,
        limit=args.limit,
        sample=args.sample,
        seed=args.seed,
        until=args.until,
        from_csv=args.from_csv,
        verified_only=args.verified_only,
        pages=args.page,
        url_ids=set(args.url_id) if args.url_id else None,
    )


def _report(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"{PROG} report",
                                     description="Thống kê trạng thái URL, chunk, trang NEEDS_REVIEW, lỗi")
    parser.parse_args(argv)
    with _open_session() as session:
        _print_report(session)
    return 0


def _worker(argv: list[str]) -> int:
    from app.services.data_pipeline.worker import Worker
    parser = argparse.ArgumentParser(
        prog=f"{PROG} worker",
        description="Chạy nền các lần chạy pipeline do admin xếp hàng (bảng pipeline_runs). Ctrl+C để dừng.")
    parser.add_argument("--once", action="store_true", help="lấy tối đa 1 run trong hàng đợi rồi thoát")
    parser.add_argument("--poll", type=float, default=5, metavar="GIÂY", help="hàng đợi trống: hỏi lại sau N giây")
    args = parser.parse_args(argv)
    _use_utf8_console()
    return Worker(poll_seconds=args.poll).run_forever(once=args.once)


# ── discover ──────────────────────────────────────────────────────────────────────────────────────────────────

def _discover_crawl(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery import discover, sites
    from app.services.data_pipeline.discovery.categorize import save_to_db
    parser = argparse.ArgumentParser(prog=f"{PROG} discover crawl", description="Tìm URL website hãng bay")
    parser.add_argument("codes", nargs="+", choices=list(sites.SITES), help="VN QH VJ")
    parser.add_argument("--max-pages", type=int, help="số trang tối đa được mở (mặc định theo config)")
    parser.add_argument("--max-depth", type=int, help="độ sâu tối đa (mặc định theo config)")
    parser.add_argument("--no-sitemap", action="store_true", help="không đọc sitemap, chỉ crawl từ seeds")
    parser.add_argument("--no-db", action="store_true", help="chỉ ghi file, không lưu bảng crawler_urls")
    parser.add_argument("--seed-file", help="thêm URL từ file (vd crawler_logs/old/VN_all.jsonl) làm điểm xuất phát; "
                                            "có thể dùng {code} trong đường dẫn khi chạy nhiều hãng")
    parser.add_argument("--out-dir", help="ghi kết quả vào thư mục khác (vd crawler_logs/new) để so với lần trước; "
                                          "kèm --out-dir thì không lưu DB")
    args = parser.parse_args(argv)
    if args.out_dir:
        sites.LOG_DIR = args.out_dir
        args.no_db = True                      # bản chạy thử để so sánh → không ghi đè danh sách URL trong DB
    for code in args.codes:
        seed_file = args.seed_file.format(code=code) if args.seed_file else None
        discover.discover_urls(code, max_pages=args.max_pages, max_depth=args.max_depth,
                               use_sitemap=not args.no_sitemap, seed_file=seed_file)
        if args.no_db:
            continue
        try:
            save_to_db([code])
        except Exception as e:  # noqa: BLE001 — DB chưa sẵn sàng: file vẫn còn, import sau
            discover.logger.warning(f"[discovery] {code}: chưa lưu được DB ({e}) — chạy sau: "
                                    f"{PROG} run import --airline {code}")
    return 0


def _discover_categorize(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery import categorize
    parser = argparse.ArgumentParser(prog=f"{PROG} discover categorize",
                                     description="phân loại URL đã crawl → lưu DB (crawler_urls)")
    parser.add_argument("codes", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--csv", action="store_true", help="xuất thêm crawler_logs/{HÃNG}_categories.csv để soát")
    parser.add_argument("--no-db", action="store_true", help="không lưu DB")
    args = parser.parse_args(argv)
    codes = [code.upper() for code in args.codes]
    counts = categorize.run(codes, csv_out=args.csv)
    print(categorize.summary_table(counts))
    if args.csv:
        print(f"→ CSV: {categorize.LOG_DIR}/{{HÃNG}}_categories.csv")
    if not args.no_db:
        print("→ DB crawler_urls:", categorize.save_to_db(codes))
    return 0


def _discover_compare(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery.compare import compare, write_lost_file
    parser = argparse.ArgumentParser(prog=f"{PROG} discover compare",
                                     description="So 2 lần tìm URL theo loại; ghi {thư mục mới}/compare_{HÃNG}.txt")
    parser.add_argument("old_dir", help="vd crawler_logs/old")
    parser.add_argument("new_dir", help="vd crawler_logs/new")
    parser.add_argument("codes", nargs="*", metavar="HÃNG", help="mặc định VN QH VJ")
    args = parser.parse_args(argv)
    for code in args.codes or COMPARE_AIRLINES:
        diff = compare(args.old_dir, args.new_dir, code)
        lost_file = None if diff.missing else write_lost_file(diff, args.new_dir)
        print(render.discovery_diff_text(diff, lost_file))
    return 0


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _promo_list(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery import promo_lists
    parser = argparse.ArgumentParser(prog=f"{PROG} promo list",
                                     description="In link bài khuyến mãi tìm được từ trang danh sách (không ghi DB)")
    parser.add_argument("airline", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--html", action="store_true", help="lưu HTML trang danh sách ra promo_list_{HÃNG}_{i}.html")
    args = parser.parse_args(argv)
    codes = [code.upper() for code in args.airline]
    found = asyncio.run(promo_lists.acollect(codes, args.html))
    _print_if_any(render.promo_list_text(found))
    return 0


def _promo_status(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.promos import promo_status
    parser = argparse.ArgumentParser(prog=f"{PROG} promo status",
                                     description="Xem kết quả luồng khuyến mãi (chỉ đọc DB)")
    parser.add_argument("airline", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--full", action="store_true", help="in đủ mô tả + điều kiện")
    parser.add_argument("--off", action="store_true", help="in cả khuyến mãi đã tắt")
    parser.add_argument("--url", metavar="X", help="chỉ khuyến mãi có URL chứa X")
    parser.add_argument("--dump", metavar="FILE", help="ghi thêm toàn bộ kết quả ra FILE (JSON)")
    args = parser.parse_args(argv)
    with _open_session() as session:
        groups = promo_status(session, args.airline, url_part=args.url, include_off=args.off)
    _print_if_any(render.promo_status_text(groups, args.full))
    if args.dump:
        _dump_json(groups, args.dump)
    return 0


def _dump_json(items: list, path: str) -> None:
    with open(path, "w", encoding="utf-8") as file:
        json.dump([asdict(item) for item in items], file, ensure_ascii=False, indent=2, default=str)
    print(f"→ đã ghi {path}", file=sys.stderr)


def _promo_check_vn(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.promos import db_status, vn_offer_coverage
    parser = argparse.ArgumentParser(prog=f"{PROG} promo check-vn",
                                     description="Code lấy được những khuyến mãi nào từ trang monthly-offers của VN "
                                                 "(không ghi DB)")
    parser.add_argument("--html", help="đọc từ file HTML đã lưu thay vì mở trang thật")
    parser.add_argument("--show", action="store_true", help="in nội dung từng popup (đúng chữ bước extract nhận)")
    parser.add_argument("--db", action="store_true", help="đối chiếu với crawler_urls / staging / flight_promotions")
    args = parser.parse_args(argv)
    coverage = vn_offer_coverage(_vn_offers_raw(args.html), datetime.now(timezone.utc))
    db_lines = {}
    if args.db:
        with _open_session() as session:
            db_lines = db_status(session, sorted(coverage.pages | set(coverage.inline)))
    print(render.vn_offers_text(coverage, db_lines, with_db=args.db, show=args.show))
    return 0


def _vn_offers_raw(html_file: str | None) -> dict:
    """Trang monthly-offers: từ file HTML đã lưu, hoặc mở trang thật bằng trình duyệt."""
    from app.services.data_pipeline.discovery.promo_lists import raw_from_html
    from app.services.data_pipeline.inspect.promos import VN_OFFERS_PAGE, fetch_vn_offers_raw
    if not html_file:
        return asyncio.run(fetch_vn_offers_raw())
    with open(html_file, encoding="utf-8") as file:
        return raw_from_html("VN", VN_OFFERS_PAGE, file.read())


# ── inspect ───────────────────────────────────────────────────────────────────────────────────────────────────

def _inspect_page(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.pages import review_pages
    parser = argparse.ArgumentParser(prog=f"{PROG} inspect page",
                                     description="Xem vì sao trang bị NEEDS_REVIEW (chỉ đọc DB)")
    parser.add_argument("url", nargs="?", help="URL hoặc 1 phần URL")
    parser.add_argument("--needs-review", "--all", dest="needs_review", action="store_true",
                        help="mọi trang NEEDS_REVIEW")
    parser.add_argument("--show", action="store_true", help="in cả kết quả format")
    args = parser.parse_args(argv)
    if not args.url and not args.needs_review:
        parser.error("cần URL hoặc --needs-review")
    with _open_session() as session:
        reviews = review_pages(session, url_part=args.url, needs_review=args.needs_review)
    if not reviews:
        print("Không tìm thấy trang nào.")
    for review in reviews:
        print(render.page_review_text(review, args.show))
    return 0


def _inspect_extract(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.extract import debug_blocks, fetch_and_extract, save_trials
    parser = argparse.ArgumentParser(prog=f"{PROG} inspect extract",
                                     description="Thử fetch + extract trên URL (không dùng DB, trừ --save)")
    parser.add_argument("urls", nargs="*")
    parser.add_argument("--file", help="file chứa URL, 1 dòng 1 URL (dòng bắt đầu bằng # bị bỏ qua)")
    parser.add_argument("--brief", action="store_true", help="chỉ in bảng tóm tắt, không in toàn văn")
    parser.add_argument("--vision", action="store_true",
                        help="trang bị đánh IMAGE_ONLY → đọc chữ trong ảnh bằng LLM thị giác "
                             "(tốn token, xem vision.py)")
    parser.add_argument("--debug", action="store_true",
                        help="in cấu trúc HTML nhận được (độ dài chữ theo từng vùng) — "
                             "để tìm vì sao trang bị trích rỗng")
    parser.add_argument("--save", action="store_true",
                        help="ghi kết quả vào crawler_staging cho URL đã có trong crawler_urls (không thêm URL mới)")
    args = parser.parse_args(argv)
    _use_utf8_console()
    urls = list(args.urls)
    if args.file:
        urls += _read_urls(args.file)
    if not urls:
        parser.error("cần ít nhất 1 URL (hoặc --file)")

    trials = fetch_and_extract(urls, vision=args.vision, log=lambda message: print(message, file=sys.stderr))
    if not args.brief:
        for trial in trials:
            print(render.extract_trial_text(trial))
    if args.debug:
        for trial in trials:
            if not trial.error:
                print(render.extract_debug_text(trial, debug_blocks(trial)))
    saved = {}
    if args.save:
        with _open_session() as session:
            saved = save_trials(session, trials)
    print(render.extract_table_text(trials, saved, args.save))
    return 0


def _read_urls(path: str) -> list[str]:
    """Mỗi dòng 1 URL; dòng không bắt đầu bằng http (vd # ghi chú) bị bỏ."""
    with open(path, encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip().startswith("http")]


def _inspect_search(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.search import POLICY_CATEGORIES, search
    parser = argparse.ArgumentParser(prog=f"{PROG} inspect search",
                                     description="Thử tìm kiếm trên kho tri thức (hybrid → rerank, không ghi gì)")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--file", help="file câu hỏi, mỗi dòng 1 câu")
    parser.add_argument("--airline", nargs="*", help="lọc hãng, vd VN VJ")
    parser.add_argument("--category", nargs="*", default=POLICY_CATEGORIES,
                        help="mặc định: các loại của node chính sách")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--full", action="store_true", help="in đủ nội dung chunk")
    args = parser.parse_args(argv)
    questions = [args.query] if args.query else []
    if args.file:
        questions += _read_questions(args.file)
    if not questions:
        parser.error("cần câu hỏi hoặc --file")
    airlines = [code.upper() for code in args.airline] if args.airline else None

    async def search_all():
        for question in questions:
            result = await search(question, airlines, args.category, args.top)
            print(render.search_text(result, args.full))

    asyncio.run(search_all())
    return 0


def _read_questions(path: str) -> list[str]:
    """Mỗi dòng 1 câu hỏi; bỏ dòng trống và dòng # ghi chú."""
    with open(path, encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip() and not line.startswith("#")]


def _inspect_trace(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.search import SAMPLE_QUESTIONS, load_models, trace
    parser = argparse.ArgumentParser(prog=f"{PROG} inspect trace",
                                     description="Chạy thử truy vấn node chính sách, in từng bước (không ghi gì). "
                                                 "Không có câu hỏi / --file → bộ câu hỏi mẫu.")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--airline", help="VN / VJ / QH (bỏ trống = mọi hãng)")
    parser.add_argument("--file", help="file câu hỏi; mỗi dòng 'VN | câu hỏi' hoặc chỉ 'câu hỏi'")
    parser.add_argument("--top", type=int, default=6, help="số dòng in ở mỗi bước (mặc định 6)")
    parser.add_argument("--full", action="store_true", help="in đủ ngữ cảnh + nội dung chunk được dùng")
    parser.add_argument("--out", help="ghi thêm toàn bộ log ra file này")
    args = parser.parse_args(argv)
    if args.query:
        questions = [(args.airline.upper() if args.airline else None, args.query)]
    elif args.file:
        questions = _read_airline_questions(args.file)
    else:
        questions = SAMPLE_QUESTIONS

    # in TRƯỚC khi mở --out: thời gian nạp model không nằm trong file log
    print(f"Load model embed + rerank: {load_models():.1f} s (1 lần, không tính vào từng câu)")

    async def trace_all():
        results = []
        for code, question in questions:
            result = await trace(question, code, args.top)
            print(render.trace_text(result, args.full))
            results.append(result)
        print(render.trace_summary_text(results))

    with contextlib.ExitStack() as stack:
        if args.out:
            log_file = stack.enter_context(open(args.out, "w", encoding="utf-8"))
            stack.enter_context(contextlib.redirect_stdout(render.Tee(sys.stdout, log_file)))
        asyncio.run(trace_all())
    return 0


def _read_airline_questions(path: str) -> list[tuple[str | None, str]]:
    """Mỗi dòng 'VN | câu hỏi' hoặc chỉ 'câu hỏi' (mọi hãng); bỏ dòng trống và dòng # ghi chú."""
    questions = []
    with open(path, encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "|" in line:
                code, _, question = line.partition("|")
            else:
                code, question = "", line
            if question:
                questions.append((code.strip().upper() or None, question.strip()))
            else:                              # "VN |" không có câu → coi cả dòng là câu hỏi
                questions.append((None, code.strip()))
    return questions


# ── admin ─────────────────────────────────────────────────────────────────────────────────────────────────────

RED, RESET_COLOR = "\033[91m", "\033[0m"


def _admin_reset(argv: list[str]) -> int:
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME
    from app.services.data_pipeline import admin
    parser = argparse.ArgumentParser(prog=f"{PROG} admin reset",
                                     description="XOÁ & tạo lại các bảng pipeline (mất toàn bộ dữ liệu kho tri thức). "
                                                 "DB thật (tên không chứa 'test') phải gõ lại tên DB để xác nhận.")
    parser.add_argument("--qdrant", action="store_true", help="xoá luôn collection Qdrant")
    parser.add_argument("--yes", action="store_true", help="xác nhận xoá; thiếu cờ này chỉ in những gì sẽ bị xoá")
    args = parser.parse_args(argv)
    name = admin.database_name()
    is_test_db = admin.is_test_database(name)
    _print_reset_plan(name, admin.table_row_counts(), COLLECTION_NAME if args.qdrant else None)
    if not args.yes:
        print("Chạy lại kèm --yes để thực hiện.")
        return 1
    if not is_test_db and not _confirm_real_database(name):
        return 1
    admin.reset_tables(qdrant=args.qdrant, allow_non_test_db=not is_test_db)
    return 0


def _print_reset_plan(name: str, row_counts: dict[str, int | None], qdrant_collection: str | None) -> None:
    lines = [f"Sẽ XOÁ (rồi tạo lại rỗng) trên DB '{name}':"]
    for table, count in row_counts.items():
        lines.append(f"  - bảng {table}: {'chưa có bảng' if count is None else f'{count:,} dòng'}")
    if qdrant_collection:
        lines.append(f"  - collection Qdrant {qdrant_collection}")
    print("\n".join(lines))


def _confirm_real_database(name: str) -> bool:
    """DB thật: cảnh báo đỏ + bắt gõ lại đúng tên DB. Không tương tác (stdin không phải TTY) hoặc gõ sai → huỷ."""
    print(f"{RED}⚠ CẢNH BÁO: '{name}' KHÔNG phải DB test — đây là DỮ LIỆU THẬT (crawl / format tốn nhiều giờ và token)."
          f"{RESET_COLOR}")
    if not sys.stdin.isatty():
        print("Không chạy ở terminal tương tác → huỷ, không xoá gì.")
        return False
    try:
        typed = input("Gõ lại đúng tên DB để xác nhận XOÁ: ")
    except EOFError:
        typed = ""
    if typed.strip() != name:
        print("Tên DB không khớp → huỷ, không xoá gì.")
        return False
    return True


# ── bảng lệnh ─────────────────────────────────────────────────────────────────────────────────────────────────
# nhóm → {lệnh → (mô tả trong --help, hàm)};  lệnh "" = nhóm không có lệnh con (run, report).
# Đặt cuối file vì cần các hàm ở trên; main() chỉ đọc lúc chạy.
COMMANDS: dict[str, dict[str, tuple[str, Command]]] = {
    "run": {"": ("chạy pipeline: import|fetch|extract|format|chunk|index|all|promo (xem run --help)", _run)},
    "report": {"": ("thống kê trạng thái URL, chunk, trang NEEDS_REVIEW, lỗi", _report)},
    "discover": {
        "crawl": ("tìm URL website hãng bay (crawl + sitemap)", _discover_crawl),
        "categorize": ("phân loại URL đã crawl → crawler_urls", _discover_categorize),
        "compare": ("so 2 lần tìm URL theo loại: compare <thư mục cũ> <thư mục mới> [HÃNG…]", _discover_compare),
    },
    "promo": {
        "list": ("in link khuyến mãi tìm được từ trang danh sách (không ghi DB)", _promo_list),
        "status": ("xem kết quả luồng khuyến mãi trong DB", _promo_status),
        "check-vn": ("đối chiếu từng thẻ trang monthly-offers của VN", _promo_check_vn),
    },
    "inspect": {
        "page": ("xem vì sao trang bị NEEDS_REVIEW (--needs-review: mọi trang)", _inspect_page),
        "extract": ("thử fetch + extract URL bất kỳ (không ghi DB trừ --save)", _inspect_extract),
        "search": ("thử tìm kiếm trên kho tri thức", _inspect_search),
        "trace": ("chạy thử truy vấn node chính sách, in từng bước", _inspect_trace),
    },
    "admin": {"reset": ("XOÁ & tạo lại bảng pipeline (bắt buộc --yes)", _admin_reset)},
    "worker": {"": ("chạy nền các lần chạy admin xếp hàng (pipeline_runs)", _worker)},
}
