"""
File HTML gốc đã tải: {KB_DIR}/raw/{HÃNG}/{sha1(url)[:20]}.{ext}.gz
Ảnh nội dung của trang ít chữ: {KB_DIR}/raw/images/<sha1 nội dung>.<ext> + danh sách {…}/{HÃNG}/<mã>.images.json

Dùng chung cho fetch (ghi), extract (đọc), luồng khuyến mãi (ghi HTML popup).
Tách khỏi fetcher để extractor đọc file mà không phải import fetcher (trước đây fetcher ↔ extractor import vòng).

Phần 2 — Thao tác TAY trên URL của kho tri thức (admin / script), dùng chung để mọi nơi ghi cùng một kiểu:

    add_urls(...)            thêm URL thủ công → API admin POST /admin/kb/urls và route cũ POST /urls/bulk
    write_manual_text(...)   ghi text tay vào crawler_staging (EXTRACTED) → API admin, scripts/knowledge_base/import_manual_faq_text.py
    unlock(...)              bỏ khoá text tay
    rerun_params(...)        tham số chạy lại 1 URL từ 1 bước → hàng đợi pipeline (runs.py)

Không commit trừ add_urls (người gọi tự commit — script FAQ ghi nhiều nhóm trong 1 giao dịch).
Đọc / ghi: crawler_urls, crawler_staging, airlines (đọc).
"""
import gzip
import hashlib
import json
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
    """Đường dẫn file .gz lưu HTML gốc của URL."""
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
    return os.path.join(KB_DIR, "raw", code, f"{h}.{ext}.gz")


def read_raw(path: str) -> bytes:
    """Đọc file gốc đã nén."""
    with gzip.open(path, "rb") as f:
        return f.read()


def write_raw(path: str, data: bytes) -> None:
    """Ghi qua file .tmp rồi đổi tên → không để lại file hỏng nếu bị ngắt giữa chừng."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wb", compresslevel=6) as f:
        f.write(data)
    os.replace(tmp, path)


def images_path(code: str, url: str) -> str:
    """Danh sách ảnh của 1 trang (cạnh file HTML). File riêng, không thêm cột DB."""
    return raw_path(code, url, "html").replace(".html.gz", ".images.json")


def write_image(data: bytes, extension: str) -> str:
    """Ghi ảnh theo sha1 nội dung (ảnh dùng ở nhiều trang chỉ lưu 1 lần) → đường dẫn tương đối."""
    path = os.path.join(KB_DIR, "raw", "images", f"{hashlib.sha1(data).hexdigest()}.{extension}")
    if not os.path.exists(path):
        _write_bytes(path, data)
    return path


def write_image_list(code: str, url: str, images: list[dict]) -> None:
    """Ghi danh sách ảnh của trang; mục tài liệu tải tay (type "pdf" — scripts/knowledge_base/04_fetch_external_documents) giữ nguyên."""
    try:
        with open(images_path(code, url), encoding="utf-8") as file:
            kept = [entry for entry in json.load(file) if entry.get("type") == "pdf"]
    except FileNotFoundError:
        kept = []
    images = kept + images
    _write_bytes(images_path(code, url), json.dumps(images, ensure_ascii=False, indent=1).encode("utf-8"))


def _write_bytes(path: str, data: bytes) -> None:
    """Ghi file an toàn qua file tạm rồi đổi tên."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as file:
        file.write(data)
    os.replace(path + ".tmp", path)

# ════ Thao tác TAY trên URL (admin / script) ══════════════════════════════════════════════════════════════════════════

RERUN_FROM_STAGES = ("fetch", "extract", "format", "chunk")      # chạy lại 1 URL: từ bước này → index
EXCLUDED_CATEGORY = "exclude"                                     # URL loại này thêm vào nhưng tắt sẵn


class UnknownAirlineError(ValueError):
    """Mã hãng không có trong bảng airlines."""
    pass


@dataclass
class AddUrlsResult:
    """Kết quả thêm URL: số thêm, số bỏ qua, id các URL mới."""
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
    # trang text tay không qua extract → tiêu đề kho = dòng "# …" đầu của text, không có thì giữ / tiêu đề URL
    staging.title = _first_heading(text) or staging.title or url_row.title
    staging.extracted_at = staging.updated_at = now
    staging.error_stage = staging.error_message = staging.skip_reason = None
    if lock:
        staging.locked, staging.locked_by, staging.locked_at = True, user_id, now
    session.add(staging)
    return staging


class MissingKbTitle(RuntimeError):
    """Trang tới bước format / chunk mà chưa có crawler_staging.title (tiêu đề kho do extract / text tay ghi)."""


MISSING_TITLE_SHOWN = 10


def require_kb_titles(rows: list, step: str) -> None:
    """rows: [(staging, url_row)]. Thiếu tiêu đề kho → lỗi, dừng cả bước (người dùng duyệt 27/11/2026): KHÔNG lấy
    crawler_urls.title thay (tiêu đề lúc discover, import ghi đè)."""
    missing = [url_row.url for staging, url_row in rows if not (staging.title or "").strip()]
    if missing:
        raise MissingKbTitle(f"[{step}] {len(missing)} trang chưa có crawler_staging.title — chạy lại extract: "
                             + ", ".join(missing[:MISSING_TITLE_SHOWN]))


def _first_heading(text: str) -> str | None:
    """Tiêu đề "# …" đầu tiên trong văn bản nhập tay."""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip() or None
    return None


def unlock(staging: CrawlerStaging) -> None:
    """Bỏ khoá: lần extract / fetch (force) sau sẽ ghi đè text tay bằng nội dung trang. Không commit."""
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
    """Chấp nhận trang NEEDS_REVIEW = chunk (include_review) + index, chỉ cho URL này."""
    from app.services.data_pipeline.runs import RunParams   # import trong hàm: xem rerun_params
    return RunParams(kind="stages", stages=["chunk", "index"], airlines=[url_row.airline.code],
                     categories=[url_row.category], url_ids=[url_row.id], include_review=True)


def _kind_of(url: str) -> str:
    """Loại URL: tài liệu PDF hay trang web."""
    return "document" if url.lower().split("?")[0].endswith(".pdf") else "page"
