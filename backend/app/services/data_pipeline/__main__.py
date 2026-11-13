"""
CLI pipeline kho tri thức — `python -m app.services.data_pipeline <lệnh>` (`--help` xem tham số). 5 lệnh, mỗi lệnh:
argparse → tham số → gọi ĐÚNG hàm trang admin dùng, không logic riêng:
  worker (runs.Worker) · run = form Chạy pipeline (RunParams → options_from_params → pipeline.run_stage_list, đúng
  đường worker chạy run admin) · promo = nút Đồng bộ khuyến mãi (--dry-run: promo.run.dry_run, không ghi) ·
  report (report.build_report) · inspect = trang URL ở /admin/kb (--extract-only: tải + trích, không ghi DB).
Xoá & tạo lại bảng: `python -m app.services.data_pipeline.tools.reset_tables` (có bước xác nhận riêng).
Import module nặng / cần .env (DB, Playwright, LLM) ở đầu hàm lệnh: `--help` không phải nạp chúng.
"""
import argparse
import logging
import sys
from dataclasses import asdict

from app.services.data_pipeline.options import DEFAULT_AIRLINES


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):          # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):           # pytest thay stdout bằng object không có reconfigure
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return args.handler(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.services.data_pipeline",
                                     description="Pipeline kho tri thức — cùng hàm với trang admin")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<lệnh>")
    commands.add_parser("worker", help="chạy nền các lần chạy admin xếp hàng").set_defaults(handler=_worker)
    run = commands.add_parser("run", help="chạy các bước (= form Chạy pipeline ở /admin/pipeline)")
    run.add_argument("stages", nargs="+", metavar="BƯỚC", help="import fetch extract format chunk index")
    run.add_argument("--airline", nargs="+", default=list(DEFAULT_AIRLINES))
    run.add_argument("--category", nargs="+", metavar="CAT", help="chỉ các category này (mặc định: theo từng bước)")
    run.add_argument("--url-id", nargs="+", type=int, metavar="ID", help="chỉ các crawler_urls.id này")
    run.add_argument("--force", action="store_true", help="làm lại cả trang đã qua bước đó")
    run.add_argument("--include-review", action="store_true", help="(chunk) nạp cả trang NEEDS_REVIEW")
    run.set_defaults(handler=_run)
    promo = commands.add_parser("promo", help="đồng bộ khuyến mãi (= nút Đồng bộ khuyến mãi ở /admin/pipeline)")
    promo.add_argument("--airline", nargs="+", default=list(DEFAULT_AIRLINES))
    promo.add_argument("--dry-run", action="store_true", help="chỉ tìm + đối chiếu DB, không ghi gì")
    promo.set_defaults(handler=_promo)
    commands.add_parser("report", help="thống kê URL, chunk, NEEDS_REVIEW, lỗi").set_defaults(handler=_report)
    inspect = commands.add_parser("inspect", help="1 URL qua các bước (= trang URL ở /admin/kb)")
    inspect.add_argument("url", help="crawler_urls.id hoặc URL")
    inspect.add_argument("--extract-only", action="store_true", help="tải + trích ngay, KHÔNG ghi DB")
    inspect.set_defaults(handler=_inspect)
    return parser


def _worker(args: argparse.Namespace) -> int:
    from app.services.data_pipeline.runs import Worker
    return Worker().run_forever()


def _run(args: argparse.Namespace) -> int:
    from app.services.data_pipeline.runs import RunParams
    return _execute(RunParams(kind="stages", stages=args.stages, airlines=args.airline, categories=args.category,
                              url_ids=args.url_id, force=args.force, include_review=args.include_review))


def _promo(args: argparse.Namespace) -> int:
    from app.services.data_pipeline import pipeline, report, runs
    from app.services.data_pipeline.promo import run as promo_run
    if not args.dry_run:
        return _execute(runs.RunParams(kind="promo", stages=list(pipeline.PROMO_STAGES), airlines=args.airline))
    with _session() as session:
        discoveries, plans, reports = promo_run.dry_run(session, [code.upper() for code in args.airline])
        print(report.promo_list_text(discoveries, plans, {code: asdict(item) for code, item in reports.items()}))
    return 0


def _report(args: argparse.Namespace) -> int:
    from app.services.data_pipeline import report
    with _session() as session:
        print(report.report_text(report.build_report(session)))
    return 0


def _inspect(args: argparse.Namespace) -> int:
    from app.services.data_pipeline import inspect, report
    if args.extract_only:
        trial = inspect.fetch_and_extract([args.url])[0]
        print(report.extract_text(trial))
        return 1 if trial.error else 0
    with _session() as session:
        url_row = inspect.find_url_row(session, args.url)
        if url_row is None:
            print(f"Không có URL này trong crawler_urls: {args.url} (thử --extract-only)")
            return 1
        print(report.trace_text(inspect.trace_url(session, url_row.id)))
    return 0


def _execute(params) -> int:
    """Chạy ngay trong terminal theo đúng đường worker chạy run admin: params → PipelineOptions → pipeline."""
    from app.services.data_pipeline import pipeline, report, runs
    opts = runs.options_from_params(asdict(params))
    with _session() as session:
        try:
            if params.kind == "promo":
                result = pipeline.run_promo(session, opts)
            else:
                result = pipeline.run_stage_list(session, params.stages, opts)
        except runs.RunBusyError as busy:
            print(f"Không chạy: {busy} (hoặc huỷ trên trang admin).")
            return 1
        except ValueError as error:                  # bước không hợp lệ — cùng kiểm tra với API admin
            print(f"Lỗi tham số: {error}")
            return 2
        print(report.report_text(report.build_report(session)))
    if result.stats.get("promo"):
        print(report.promo_report_text(result.stats["promo"]))
    return 0 if result.status == "completed" else 1


def _session():
    from sqlmodel import Session

    from app.database.database import engine
    from app.database.schema_patches import ensure_pipeline_schema
    # model đã có cột mới (admin) mà DB chưa có (chưa bật server bản mới lần nào) → mọi SELECT lỗi; chỉ ADD COLUMN
    ensure_pipeline_schema(engine)
    return Session(engine)


if __name__ == "__main__":
    sys.exit(main())
