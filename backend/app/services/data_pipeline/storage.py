"""
File HTML gốc đã tải: {KB_DIR}/raw/{HÃNG}/{sha1(url)[:20]}.{ext}.gz

Dùng chung cho fetch (ghi), extract / vision (đọc), luồng khuyến mãi (ghi HTML popup), inspect extract --save.
Tách khỏi fetcher để extractor đọc file mà không phải import fetcher (trước đây fetcher ↔ extractor import vòng).
"""
import gzip
import hashlib
import os

from app.services.data_pipeline.config import KB_DIR


def raw_path(code: str, url: str, ext: str) -> str:
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
    return os.path.join(KB_DIR, "raw", code, f"{h}.{ext}.gz")


def read_raw(path: str) -> bytes:
    with gzip.open(path, "rb") as f:
        return f.read()


def write_raw(path: str, data: bytes) -> None:
    """Ghi qua file .tmp rồi đổi tên → không để lại file hỏng nếu bị ngắt giữa chừng."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wb", compresslevel=6) as f:
        f.write(data)
    os.replace(tmp, path)
