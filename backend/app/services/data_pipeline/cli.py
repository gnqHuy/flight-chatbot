"""
MỘT cửa vào cho pipeline kho tri thức:  python -m app.services.data_pipeline <nhóm> <lệnh> [cờ…]

    run <bước>              import | fetch | extract | format | chunk | index | all | promo   (cờ như cũ)
    report                  thống kê trạng thái, trang cần xem tay
    discover categorize
    promo list
    inspect page|extract
    admin reset [--qdrant] --yes
    worker [--once]         chạy nền các lần chạy admin xếp hàng (pipeline_runs QUEUED)

Cờ chung (đặt TRƯỚC tên nhóm): -q chỉ in cảnh báo, -v in cả DEBUG.
`<lệnh> --help` in trợ giúp của lệnh đó.

Chỉ file này dùng argparse / print: mỗi lệnh đọc tham số → gọi pipeline.py / report.py / inspect.py /
steps/importer.py / promo/* / tools/* → dựng chữ in bằng các hàm *_text ở cuối file.

Import: đầu file chỉ có module NHẸ (thư viện chuẩn, options). Module nặng hoặc cần .env (DB, Qdrant,
model embed, Playwright, LLM) import ở NHỮNG DÒNG ĐẦU của hàm lệnh dùng nó — nếu import hết lên đầu, `--help`
mất ~4,7 s thay vì 0,2 s và chạy lỗi khi không có .env.
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING

from app.services.data_pipeline.options import DEFAULT_AIRLINES, PipelineOptions

if TYPE_CHECKING:                     # chỉ để gợi ý kiểu cho hàm *_text — module nặng / cần .env
    from app.services.data_pipeline.inspect import DebugInfo, ExtractTrial, PageReview
    from app.services.data_pipeline.report import ReportData

PKG = "app.services.data_pipeline"
PROG = f"python -m {PKG}"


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
    print(report_text(build_report(session)))


def _use_utf8_console() -> None:
    """Console Windows (cp1252) không in được tiếng Việt."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):     # pytest thay stdout bằng object không có reconfigure
            stream.reconfigure(encoding="utf-8", errors="replace")


# ── run / report ──────────────────────────────────────────────────────────────────────────────────────────────

def _run(argv: list[str]) -> int:
    from app.services.data_pipeline import runs
    from app.services.data_pipeline.pipeline import run_promo, run_stages
    args = _run_parser().parse_args(argv)
    opts = _pipeline_options(args)
    with _open_session() as session:
        try:
            if args.stage == "promo":
                result = run_promo(session, opts)
            else:
                result = run_stages(session, args.stage, opts)
        except runs.RunBusyError as busy:
            print(run_busy_text(busy.active_id, busy.active_status))
            return 1
        _print_report(session)
    if args.stage == "promo" and result.stats.get("promo"):
        print(promo_report_text(result.stats["promo"]))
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
  run promo                                  đọc trang danh sách khuyến mãi → thêm/tắt URL → tải lại, chỉ
                                             format … index bài mới / đổi nội dung → tắt bài hết hạn
  run promo --airline VN --page URL          chạy thử 1 trang danh sách (không tắt bài nào)""")
    parser.add_argument("stage", choices=STAGES + ["all", "promo"])
    parser.add_argument("--airline", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--force", action="store_true", help="làm lại cả những URL đã qua bước đó")
    parser.add_argument("--retry-errors", action="store_true", help="(fetch) thử lại URL lỗi")
    parser.add_argument("--refresh", action="store_true",
                        help="(fetch) tải lại cả trang đã có nhưng giữ trạng thái đã xử lý → extract --force so nội "
                             "dung: không đổi thì khỏi format lại")
    parser.add_argument("--include-review", action="store_true",
                        help="(chunk) nạp cả trang NEEDS_REVIEW sau khi đã soát")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sample", type=int, metavar="N", help="chỉ tải N URL rải đều các loại (chạy thử)")
    parser.add_argument("--verified-only", action="store_true",
                        help="(import) chỉ nạp trang crawler đã mở được, bỏ link chưa mở (vd từ Wayback)")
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
        refresh=args.refresh,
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
    from app.services.data_pipeline.runs import Worker
    parser = argparse.ArgumentParser(
        prog=f"{PROG} worker",
        description="Chạy nền các lần chạy pipeline do admin xếp hàng (bảng pipeline_runs). Ctrl+C để dừng.")
    parser.add_argument("--once", action="store_true", help="lấy tối đa 1 run trong hàng đợi rồi thoát")
    parser.add_argument("--poll", type=float, default=5, metavar="GIÂY", help="hàng đợi trống: hỏi lại sau N giây")
    args = parser.parse_args(argv)
    _use_utf8_console()
    return Worker(poll_seconds=args.poll).run_forever(once=args.once)


# ── discover ──────────────────────────────────────────────────────────────────────────────────────────────────

def _discover_categorize(argv: list[str]) -> int:
    from app.services.data_pipeline.steps import importer as categorize   # phần phân loại category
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


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _promo_list(argv: list[str]) -> int:
    from app.services.data_pipeline.promo.run import dry_run
    parser = argparse.ArgumentParser(prog=f"{PROG} promo list",
                                     description="Chạy thử luồng khuyến mãi: tìm trên trang danh sách + đối chiếu DB "
                                                 "(chỉ đọc, không ghi DB / file kho)")
    parser.add_argument("airline", nargs="*", default=list(DEFAULT_AIRLINES))
    parser.add_argument("--page", nargs="+", metavar="URL", help="chỉ đọc các trang danh sách này")
    parser.add_argument("--html", action="store_true", help="lưu HTML trang danh sách ra promo_list_{HÃNG}_{i}.html")
    args = parser.parse_args(argv)
    _use_utf8_console()
    codes = [code.upper() for code in args.airline]
    with _open_session() as session:
        discoveries, plans, reports = dry_run(session, codes, pages=args.page,
                                              html_prefix="promo_list" if args.html else None)
        text = promo_list_text(discoveries, plans, {code: asdict(report) for code, report in reports.items()})
    print(text)
    return 0


# ── inspect ───────────────────────────────────────────────────────────────────────────────────────────────────

def _inspect_page(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect import review_pages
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
        print(page_review_text(review, args.show))
    return 0


def _inspect_extract(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect import debug_blocks, fetch_and_extract, save_trials
    parser = argparse.ArgumentParser(prog=f"{PROG} inspect extract",
                                     description="Thử fetch + extract trên URL (không dùng DB, trừ --save)")
    parser.add_argument("urls", nargs="*")
    parser.add_argument("--file", help="file chứa URL, 1 dòng 1 URL (dòng bắt đầu bằng # bị bỏ qua)")
    parser.add_argument("--brief", action="store_true", help="chỉ in bảng tóm tắt, không in toàn văn")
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

    trials = fetch_and_extract(urls, log=lambda message: print(message, file=sys.stderr))
    if not args.brief:
        for trial in trials:
            print(extract_trial_text(trial))
    if args.debug:
        for trial in trials:
            if not trial.error:
                print(extract_debug_text(trial, debug_blocks(trial)))
    saved = {}
    if args.save:
        with _open_session() as session:
            saved = save_trials(session, trials)
    print(extract_table_text(trials, saved, args.save))
    return 0


def _read_urls(path: str) -> list[str]:
    """Mỗi dòng 1 URL; dòng không bắt đầu bằng http (vd # ghi chú) bị bỏ."""
    with open(path, encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip().startswith("http")]


# ── admin ─────────────────────────────────────────────────────────────────────────────────────────────────────

RED, RESET_COLOR = "\033[91m", "\033[0m"


def _admin_reset(argv: list[str]) -> int:
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME
    from app.services.data_pipeline.tools import reset_tables as admin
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
        "categorize": ("phân loại URL đã crawl → crawler_urls", _discover_categorize),
    },
    "promo": {
        "list": ("chạy thử luồng khuyến mãi: tìm + đối chiếu DB (không ghi)", _promo_list),
    },
    "inspect": {
        "page": ("xem vì sao trang bị NEEDS_REVIEW (--needs-review: mọi trang)", _inspect_page),
        "extract": ("thử fetch + extract URL bất kỳ (không ghi DB trừ --save)", _inspect_extract),
    },
    "admin": {"reset": ("XOÁ & tạo lại bảng pipeline (bắt buộc --yes)", _admin_reset)},
    "worker": {"": ("chạy nền các lần chạy admin xếp hàng (pipeline_runs)", _worker)},
}

# ════ Dựng chữ để in: không đọc DB, không gọi mạng ════════════════════════════════════════════════

W = 110                          # độ rộng đường kẻ ═ (report, promo, inspect page)
EXTRACT_W = 100                  # độ rộng đường kẻ của inspect extract (giữ như tool cũ)
REPORT_MAX_REVIEW = 50           # report: in tối đa N trang NEEDS_REVIEW …
REPORT_MAX_ERRORS = 30           # … và N trang lỗi
ERROR_MESSAGE_CHARS = 120
PROMO_LIST_TITLE_CHARS = 90
SECTION_PATH_WIDTH = 70          # inspect page: cột path của section
LOST_LINES_SHOWN = 25
LOST_LINE_CHARS = 150


# ── report ────────────────────────────────────────────────────────────────────────────────────────────────────

def run_busy_text(active_id: str, active_status: str) -> str:
    return (f"Không chạy: đang có lần chạy {active_id} ({active_status}). Mỗi lúc chỉ 1 lần chạy — "
            f"đợi xong, hoặc huỷ trên trang admin.")


def report_text(report: ReportData) -> str:
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, count in report.rows:
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {count}")
    lines.append(f"\nChunk: {report.n_chunks} (đã nạp Qdrant {report.n_indexed}) | "
                 f"Token LLM đã dùng: {report.tokens:,}")
    if report.needs_review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
        for url, validation in report.needs_review[:REPORT_MAX_REVIEW]:
            validation = validation or {}
            issues = validation.get("issues") or []
            extra = [f"tỉ lệ dài {validation['length_ratio']}"] if "length_ratio" in issues else []
            lines.append(f"  {url}  {validation.get('issues')}  {' | '.join(extra)}")
    if report.errors:
        lines.append(f"\nLỖI ({len(report.errors)}):")
        lines += [f"  [{stage}] {url}  {(message or '')[:ERROR_MESSAGE_CHARS]}"
                  for url, stage, message in report.errors[:REPORT_MAX_ERRORS]]
    return "\n".join(lines)


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def promo_report_text(reports: dict[str, dict], dry_run: bool = False) -> str:
    """Báo cáo luồng khuyến mãi theo hãng (dict = asdict(promo.run.AirlinePromoReport)).
    dry_run (`promo list`): chưa tải / format gì → không có đổi / không đổi / token / hết hạn sau chunk."""
    out = [f"\n{'═' * W}\nKHUYẾN MÃI{' — CHẠY THỬ, KHÔNG GHI DB' if dry_run else ''}"]
    for code, report in reports.items():
        excluded = ", ".join(f"{reason} {count}" for reason, count in report["excluded"].items()) or "0"
        out.append(f"\n{code}: tìm thấy {report['found']} · loại {sum(report['excluded'].values())} ({excluded}) · "
                   f"trùng URL {report['duplicates']} · đang chạy {report['live']}")
        verb = "sẽ " if dry_run else ""
        out.append(f"  mới {report['new']} · bật lại {report['reactivated']} · {verb}tắt (đã gỡ) "
                   f"{report['deactivated_gone']} · hết hạn giữ tắt {report['expired_off']} · "
                   f"giữ (sửa tay) {report['protected']}")
        if not dry_run:
            out.append(f"  nội dung đổi {report['changed']} · không đổi {report['unchanged']} · extract bỏ "
                       f"{report['skipped']} · tắt (hết hạn) {report['deactivated_expired']} · "
                       f"token format {report['tokens']:,}")
        out += [f"  ⚠ trang danh sách lỗi (không tắt bài nào): {error}" for error in report["errors"]]
    return "\n".join(out)


def promo_list_text(discoveries: dict, plans: dict, reports: dict[str, dict]) -> str:
    """`promo list`: báo cáo chạy thử + từng khuyến mãi (đang chạy / bị loại / gộp / sẽ tắt)."""
    out = [promo_report_text(reports, dry_run=True)]
    for code, discovery in discoveries.items():
        plan = plans[code]
        status = {item.url: "mới" for item in plan.new}
        status.update({item.url: "bật lại" for item, _row in plan.reactivate})
        status.update({item.url: "hết hạn, giữ tắt" for item, _row in plan.expired_off})
        out.append(f"\n{'─' * W}\n{code} — đang chạy ({len(discovery.live)}):")
        out += [f"  [{item.kind:6}] {status.get(item.url, 'có sẵn'):16} {item.title[:PROMO_LIST_TITLE_CHARS]}"
                f"\n           {item.url}" for item in discovery.live]
        if discovery.excluded:
            out.append(f"{code} — loại ({len(discovery.excluded)}):")
            out += [f"  {reason:28} {item.url}" for item, reason in discovery.excluded]
        if discovery.duplicates:
            out.append(f"{code} — trùng URL, bỏ ({len(discovery.duplicates)}):")
            out += [f"  {item.url}" for item in discovery.duplicates]
        if plan.gone:
            out.append(f"{code} — sẽ tắt vì không còn trên trang ({len(plan.gone)}):")
            out += [f"  {url_row.url}" for url_row in plan.gone]
        if plan.protected:
            out.append(f"{code} — giữ vì admin đã đụng tới ({len(plan.protected)}):")
            out += [f"  {reason:14} {url_row.url}" for url_row, reason in plan.protected]
    return "\n".join(out)


# ── inspect page ──────────────────────────────────────────────────────────────────────────────────────────────

def page_review_text(review: PageReview, show: bool = False) -> str:
    out = [f"\n{'═' * W}\n{review.url}\n  trạng thái {review.status} · lưu: {review.saved_issues} · "
           f"tính lại: {review.issues} · prompt {review.prompt}",
           f"  extract {review.src_len:,} ký tự → format {review.out_len:,} ký tự (tỉ lệ {review.length_ratio}) · "
           f"{len(review.sections)} section · is_substantive={review.is_substantive}"]
    width = SECTION_PATH_WIDTH
    out += [f"    - {' > '.join(path) or '(không tên)':{width}.{width}s} {len(text):6,}"
            for path, text in review.sections]
    if review.lost_lines:
        out.append(f"  {len(review.lost_lines)} dòng gốc có vẻ KHÔNG có trong kết quả (dưới 50% số từ xuất hiện):")
        out += [f"    · {line[:LOST_LINE_CHARS]}" for line in review.lost_lines[:LOST_LINES_SHOWN]]
    if show:
        out += [f"\n  ## {' > '.join(path)}\n    " + text.replace("\n", "\n    ") for path, text in review.sections]
    return "\n".join(out)


# ── inspect extract ───────────────────────────────────────────────────────────────────────────────────────────

def extract_trial_text(trial: ExtractTrial) -> str:
    out = ["\n" + "═" * EXTRACT_W, f"[{trial.index}] {trial.code or '?'}  {trial.url}"]
    if trial.final_url != trial.url:
        out.append(f"    → chuyển hướng: {trial.final_url}")
    if trial.error:
        out.append(f"    ✗ LỖI TẢI: {trial.error}")
        return "\n".join(out)
    info = trial.info
    verdict = f"BỎ ({info['reason']})" if info["reason"] else "GIỮ"
    out.append(f"    {verdict} · tải bằng {trial.method} · HTTP {trial.status} · {info['text_len']} ký tự · "
               f"mật độ link {info['link_density']} · {info['n_sentences']} câu · {info['n_images']} ảnh")
    out += [f"    title: {trial.title}", "─" * EXTRACT_W, trial.text or "(rỗng)"]
    return "\n".join(out)


def extract_debug_text(trial: ExtractTrial, debug: DebugInfo) -> str:
    out = ["\n" + "▓" * EXTRACT_W, f"[{trial.index}] DEBUG {trial.code} {trial.url}",
           f"    HTML {debug.html_bytes:,} byte · chữ trong body {debug.body_chars:,} ký tự · title: {debug.title}",
           f"    vùng tab đã gom (data-kb-tabs): {debug.n_tab_boxes}"]
    out += [f"    {selector:22s} {count:3d} phần tử · lớn nhất {size:7,} ký tự  <{ident}>"
            for selector, count, size, ident in debug.candidates]
    out.append("    thẻ con lớn nhất của body: "
               + ", ".join(f"<{ident}> {size:,}" for ident, size in debug.body_children))
    out.append("    400 ký tự đầu của body: " + debug.body_head)
    out.append(f"    vùng chính được chọn: <{debug.main_ident}> {debug.main_chars:,} ký tự")
    out.append(f"    khối dùng chung bị bỏ (header/footer/form...): {len(debug.shared_dropped)}"
               + ("" if debug.shared_dropped else " (không bỏ gì)"))
    out += [f"      - <{block}> {size:,} ký tự: {head}" for block, size, head in debug.shared_dropped]
    out.append(f"    khối toàn link bị bỏ trong vùng chính: {len(debug.link_blocks)}"
               + ("" if debug.link_blocks else " (không bỏ gì)"))
    out += [f"      - <{block}> {size:,} ký tự: {head}" for block, size, head in debug.link_blocks]
    out.append("    cây phần tử trong vùng chính (≥ 80 ký tự, sâu tối đa 6 tầng) — để tìm selector của phần nội dung:")
    out += [f"      {'  ' * depth}<{ident}> {size:,}  │ {head}" for depth, ident, size, head in debug.tree]
    return "\n".join(out)


def extract_table_text(trials: list[ExtractTrial], saved: dict[int, int | None], save: bool) -> str:
    out = ["\n" + "═" * EXTRACT_W,
           f"{'#':>2}  {'HÃNG':4} {'KẾT QUẢ':16} {'CÁCH TẢI':8} {'HTTP':>4} {'KÝ TỰ':>6} {'LINK%':>5} {'CÂU':>4}  URL"]
    for trial in trials:
        info = trial.info
        if trial.error:
            verdict = "LỖI TẢI"
        else:
            verdict = f"BỎ {info['reason']}" if info["reason"] else "GIỮ"
        if saved.get(trial.index):
            db_note = f"   → url_id {saved[trial.index]}"
        else:
            db_note = "   (không có trong DB)" if save else ""
        out.append(f"{trial.index:>2}  {trial.code or '?':4} {verdict:16} {trial.method or '-':8} "
                   f"{str(trial.status or '-'):>4} {info.get('text_len', 0):>6} {info.get('link_density', '-')!s:>5} "
                   f"{info.get('n_sentences', 0):>4}  {trial.url}" + db_note)
    if saved:
        ids = ", ".join(str(url_id) for url_id in saved.values() if url_id)
        out.append(f"\nXem trong DB:  SELECT url_id, status, skip_reason, text_len, extracted_text "
                   f"FROM crawler_staging WHERE url_id IN ({ids});")
    return "\n".join(out)
