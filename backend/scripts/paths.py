"""
scripts/paths.py — gốc đường dẫn chung cho mọi script trong backend/scripts/ (một chỗ duy nhất).

BACKEND = thư mục backend/; DATA = backend/data/ (dữ liệu eval / finetune / archive — không phải code).
Đường dẫn riêng từng nhóm: scripts/evaluation/paths.py, scripts/extract_model/paths.py (cùng dựa trên DATA ở đây).
Dữ liệu pipeline kho tri thức KHÔNG nằm ở đây: kb_data/, crawler_logs/ giữ nguyên ở backend/ — crawler_staging.html_path
trong DB lưu đường dẫn tương đối "kb_data/raw/…" (data_pipeline/storage.raw_path), dời thư mục là hỏng tham chiếu.
Chỉ khai báo, không tạo thư mục lúc import.
"""
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
DATA = BACKEND / "data"
ARCHIVE = DATA / "archive"          # tài liệu nháp, prompt / script train cũ — không script nào đọc


def short(path: Path) -> str:
    """Đường dẫn tính từ backend/ — để in trong --help / thông báo cho gọn."""
    try:
        return path.resolve().relative_to(BACKEND).as_posix()
    except ValueError:              # file ngoài backend/ (vd --out tuyệt đối) → in nguyên
        return str(path)
