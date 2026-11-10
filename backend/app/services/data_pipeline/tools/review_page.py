"""
TẠM (REFACTOR_PLAN.md G4 → xoá ở G5): lệnh cũ chuyển sang CLI mới.

    python -m app.services.data_pipeline.tools.review_page …  =  python -m app.services.data_pipeline inspect page …
"""
import sys

from app.services.data_pipeline.cli import main

if __name__ == "__main__":
    sys.exit(main(["inspect", "page", *sys.argv[1:]]))
