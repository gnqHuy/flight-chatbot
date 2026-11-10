"""
TẠM (REFACTOR_PLAN.md G3 → xoá ở G5): giữ lệnh cũ chạy được, chuyển sang CLI mới.

    python -m app.services.data_pipeline.run all …    = python -m app.services.data_pipeline run all …
    python -m app.services.data_pipeline.run report   = python -m app.services.data_pipeline report

Logic nằm ở pipeline.py (run_stages, run_promo, pick_sample) và report.py.
"""
import sys

from app.services.data_pipeline.cli import main as _cli


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    return _cli(["report", *argv[1:]] if argv[:1] == ["report"] else ["run", *argv])


if __name__ == "__main__":
    sys.exit(main())
