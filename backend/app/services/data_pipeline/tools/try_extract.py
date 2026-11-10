"""
TẠM (REFACTOR_PLAN.md G4 → xoá ở G5): lệnh cũ chuyển sang CLI mới.

    python -m app.services.data_pipeline.tools.try_extract …  =  python -m app.services.data_pipeline inspect extract …
"""
import sys

from app.services.data_pipeline.cli import main

if __name__ == "__main__":
    sys.exit(main(["inspect", "extract", *sys.argv[1:]]))
