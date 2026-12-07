"""scripts/knowledge_base/paths.py — đường dẫn dữ liệu của các script kho tri thức (data/kb/, không lên git). Chỉ khai báo."""
from pathlib import Path

from scripts.paths import DATA

CRAWL_DIR = DATA / "kb" / "crawl"


def discovered(code: str) -> Path:
    """1 dòng / URL đã mở — discover ghi."""
    return CRAWL_DIR / f"discovered_{code}.jsonl"


def discovered_links(code: str) -> Path:
    """Link của từng trang đã mở — chỉ để --resume dựng lại hàng đợi mà không tải lại trang."""
    return CRAWL_DIR / f"discovered_{code}.links.jsonl"
