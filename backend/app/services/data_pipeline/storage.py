"""
File HTML gốc đã tải: {KB_DIR}/raw/{HÃNG}/{sha1(url)[:20]}.{ext}.gz

Dùng chung cho fetch (ghi), extract (đọc), luồng khuyến mãi (ghi HTML popup), inspect extract --save.
Tách khỏi fetcher để extractor đọc file mà không phải import fetcher (trước đây fetcher ↔ extractor import vòng).

Phần 2 — Thao tác TAY trên URL của kho tri thức (admin / script), dùng chung để mọi nơi ghi cùng một kiểu:

    add_urls(...)            thêm URL thủ công → API admin POST /admin/kb/urls và route cũ POST /urls/bulk
    write_manual_text(...)   ghi text tay vào crawler_staging (EXTRACTED) → API admin, scripts/import_manual_faq.py
    unlock(...)              bỏ khoá text tay
    rerun_params(...)        tham số chạy lại 1 URL từ 1 bước → hàng đợi pipeline (runs.py)

Không commit trừ add_urls (người gọi tự commit — script FAQ ghi nhiều nhóm trong 1 giao dịch).
Đọc / ghi: crawler_urls, crawler_staging, airlines (đọc).
"""
import gzip
import hashlib
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlmodel import Session, select

from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import KB_DIR

if TYPE_CHECKING:                                   # chỉ để gợi ý kiểu (import thật nằm trong hàm — tránh vòng)
    from app.services.data_pipeline.runs import RunParams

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

# ════ Thao tác TAY trên URL (admin / script) ══════════════════════════════════════════════════════════════════════════

RERUN_FROM_STAGES = ("fetch", "extract", "format", "chunk")      # chạy lại 1 URL: từ bước này → index
EXCLUDED_CATEGORY = "exclude"                                     # URL loại này thêm vào nhưng tắt sẵn


class UnknownAirlineError(ValueError):
    pass


@dataclass
class AddUrlsResult:
    added: int = 0
    skipped: int = 0                                  # URL đã có trong crawler_urls
    ids: list[int] = field(default_factory=list)      # id các URL vừa thêm


def add_urls(session: Session, airline_code: str, urls: list[str], category: str) -> AddUrlsResult:
    """Thêm URL chưa có (bỏ trùng, bỏ khoảng trắng). .pdf → kind=document. Category exclude → tắt sẵn. Commit."""
    airline = session.exec(select(Airline).where(Airline.code == airline_code.upper())).first()
    if airline is None:
        raise UnknownAirlineError(f"Không tìm thấy hãng bay mã '{airline_code}'.")
    unique_urls = list(dict.fromkeys(url.strip() for url in urls if url.strip()))
    existing = set(session.exec(select(CrawlerUrl.url).where(CrawlerUrl.url.in_(unique_urls))).all())
    new_rows = [CrawlerUrl(airline_id=airline.id, url=url, category=category, kind=_kind_of(url),
                           is_active=category != EXCLUDED_CATEGORY)
                for url in unique_urls if url not in existing]
    session.add_all(new_rows)
    session.commit()
    return AddUrlsResult(added=len(new_rows), skipped=len(unique_urls) - len(new_rows),
                         ids=[url_row.id for url_row in new_rows])


def write_manual_text(session: Session, url_row: CrawlerUrl, text: str, now: datetime | None = None,
                      lock: bool = True, user_id: uuid.UUID | None = None) -> CrawlerStaging:
    """extracted_text = text, status = EXTRACTED → bước format / chunk / index xử lý như trang thường.
    lock=True: fetch / extract không ghi đè nữa (tới khi unlock). Không commit."""
    now = now or datetime.now(timezone.utc)
    staging = url_row.staging or session.exec(
        select(CrawlerStaging).where(CrawlerStaging.url_id == url_row.id)).first()
    staging = staging or CrawlerStaging(url_id=url_row.id)
    staging.status, staging.extracted_text, staging.text_len = "EXTRACTED", text, len(text)
    staging.extracted_at = staging.updated_at = now
    staging.error_stage = staging.error_message = staging.skip_reason = None
    if lock:
        staging.locked, staging.locked_by, staging.locked_at = True, user_id, now
    session.add(staging)
    return staging


def unlock(staging: CrawlerStaging) -> None:
    """Bỏ khoá: lần extract --force / fetch --force sau sẽ ghi đè text tay bằng nội dung trang. Không commit."""
    staging.locked, staging.locked_by, staging.locked_at = False, None, None
    staging.updated_at = datetime.now(timezone.utc)


def rerun_params(url_row: CrawlerUrl, from_stage: str) -> "RunParams":
    """Chạy lại 1 URL từ from_stage tới index. force: trang đã qua các bước đó vẫn làm lại.
    categories để trống: bước fetch mặc định chỉ tải PIPELINE_CATEGORIES (không có promotion) → truyền đúng
    category của URL để khuyến mãi cũng tải lại được."""
    if from_stage not in RERUN_FROM_STAGES:
        raise ValueError(f"from_stage phải là một trong {RERUN_FROM_STAGES}")
    # import trong hàm: pipeline → promo/sync → storage (file này) → import ở đầu file sẽ vòng
    from app.services.data_pipeline.pipeline import STAGES
    from app.services.data_pipeline.runs import RunParams
    stages = STAGES[STAGES.index(from_stage):]
    return RunParams(kind="stages", stages=stages, airlines=[url_row.airline.code], categories=[url_row.category],
                     url_ids=[url_row.id], force=True)


def approve_review_params(url_row: CrawlerUrl) -> "RunParams":
    """Chấp nhận trang NEEDS_REVIEW = `chunk --include-review` + index, chỉ cho URL này."""
    from app.services.data_pipeline.runs import RunParams   # import trong hàm: xem rerun_params
    return RunParams(kind="stages", stages=["chunk", "index"], airlines=[url_row.airline.code],
                     categories=[url_row.category], url_ids=[url_row.id], include_review=True)


def _kind_of(url: str) -> str:
    return "document" if url.lower().split("?")[0].endswith(".pdf") else "page"
