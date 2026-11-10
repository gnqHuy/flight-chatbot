"""
TẠM (REFACTOR_PLAN.md G4 → xoá ở G5): lệnh cũ chuyển sang CLI mới.

    python -m app.services.data_pipeline.tools.check_vn_offers …  =  python -m app.services.data_pipeline promo check-vn …
"""
import sys

from app.services.data_pipeline.cli import main

if __name__ == "__main__":
    sys.exit(main(["promo", "check-vn", *sys.argv[1:]]))
