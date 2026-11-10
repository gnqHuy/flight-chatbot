"""
Bước 1 — Lưu danh sách URL đã crawl + phân loại (category) vào bảng crawler_urls.

Đọc thẳng kết quả của discovery/discover.py (crawler_logs/{HÃNG}_all.jsonl), phân loại bằng discovery/categorize.py
trong bộ nhớ rồi upsert theo URL (UNIQUE) — KHÔNG cần CSV. Chạy lại an toàn: đổi luật phân loại rồi import lại là DB
cập nhật. discovery/discover.py tự gọi bước này khi crawl xong; CSV chỉ dùng khi muốn nạp danh sách đã sửa tay
(--from-csv). Ghi: crawler_urls (thêm / cập nhật / tắt URL không còn trong danh sách — trừ khuyến mãi).
"""
import csv
import logging
import re
from collections import Counter
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import CRAWLER_LOG_DIR
from app.services.data_pipeline.discovery import categorize
from app.services.data_pipeline.options import PipelineOptions

logger = logging.getLogger(__name__)
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)
INACTIVE_CATEGORIES = ("exclude", "review")    # có trong DB để xem lại nhưng không xử lý


def import_categories(session: Session, opts: PipelineOptions) -> dict:
    """opts.from_csv: nạp {DIR}/{HÃNG}_categories.csv đã sửa tay thay vì tự phân loại từ crawler_logs.
    opts.verified_only: chỉ nạp trang discovery/discover.py ĐÃ MỞ được (+ tài liệu), bỏ link mới chỉ thấy mà chưa mở."""
    stats = {}
    now = datetime.now(timezone.utc)
    for code in opts.airlines:
        csv_path = f"{opts.from_csv}/{code}_categories.csv" if opts.from_csv else None
        stats[code] = _import_airline(session, code, csv_path, opts.verified_only, now)
    return stats


def _import_airline(session: Session, code: str, csv_path: str | None, verified_only: bool, now: datetime) -> dict:
    airline = session.exec(select(Airline).where(Airline.code == code)).first()
    if not airline:
        raise RuntimeError(f"Chưa có hãng {code} trong bảng airlines — chạy: "
                           f"python -m app.services.data_pipeline admin reset --yes (tự seed)")
    rows = _rows(code, csv_path)
    if not csv_path:     # khuyến mãi đi luồng riêng (run promo, lấy từ trang danh sách) → bỏ khỏi luồng chính
        rows = _without_promotions(code, rows)
    origin = Counter(row.get("origin") or "csv" for row in rows)
    active_origin = Counter(row.get("origin") or "csv" for row in rows
                            if (row.get("category") or "review") not in INACTIVE_CATEGORIES)
    logger.info("[import] %s: nguồn — %s | trong đó sẽ xử lý (không exclude/review): %s", code,
                dict(origin), dict(active_origin))
    if verified_only:
        rows = [row for row in rows if row.get("origin") != "unopened"]

    existing = {url_row.url: url_row
                for url_row in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
    added, updated = _upsert(session, airline.id, rows, existing, now)
    deactivated = _deactivate_missing(session, rows, existing, now)
    if deactivated:
        logger.info("[import] %s: tắt %d URL không còn trong danh sách (trùng hoặc đã lọc)", code, deactivated)
    session.commit()
    logger.info("[import] %s: %d URL → thêm %d, cập nhật %d, tắt %d (bảng crawler_urls)", code, len(rows), added,
                updated, deactivated)
    return {"rows": len(rows), "added": added, "updated": updated, "deactivated": deactivated,
            "origin": dict(origin), "active_origin": dict(active_origin)}


def _rows(code: str, csv_path: str | None) -> list[dict]:
    if csv_path:                                   # danh sách đã soát/sửa tay
        with open(csv_path, encoding="utf-8-sig") as file:
            return list(csv.DictReader(file))
    categorize.LOG_DIR = CRAWLER_LOG_DIR
    return categorize.category_rows(code)


def _without_promotions(code: str, rows: list[dict]) -> list[dict]:
    kept = [row for row in rows if (row.get("category") or "") != "promotion"]
    n_promo = len(rows) - len(kept)
    if n_promo:
        logger.info("[import] %s: bỏ %d URL khuyến mãi (khuyến mãi lấy riêng bằng `run promo`)", code, n_promo)
    return kept


def _upsert(session: Session, airline_id: int, rows: list[dict], existing: dict[str, CrawlerUrl],
            now: datetime) -> tuple[int, int]:
    """Thêm URL mới; URL đã có mà khác category / title / kind / is_active → cập nhật. Trả (số thêm, số cập nhật)."""
    added = updated = 0
    for row in rows:
        url = (row.get("url") or "").strip()
        if not url:
            continue
        fields = _url_fields(url, row)
        url_row = existing.get(url)
        if url_row is None:
            session.add(CrawlerUrl(airline_id=airline_id, url=url, **fields))
            added += 1
        elif any(getattr(url_row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(url_row, name, value)
            url_row.updated_at = now
            session.add(url_row)
            updated += 1
    return added, updated


def _url_fields(url: str, row: dict) -> dict:
    category = (row.get("category") or "review").strip()
    return {
        "category": category,
        "title": (row.get("title") or "").strip() or None,
        "kind": "document" if DOC_EXT.search(url.split("?")[0]) else "page",
        "is_active": category not in INACTIVE_CATEGORIES,
    }


def _deactivate_missing(session: Session, rows: list[dict], existing: dict[str, CrawlerUrl], now: datetime) -> int:
    """URL có trong DB nhưng không còn trong danh sách (bản trùng bị thay bằng bản tốt hơn, link chưa mở khi
    --verified-only, hoặc đã bị bỏ khỏi file) → TẮT, không xoá (giữ lịch sử, staging, để admin xem lại)."""
    keep = {(row.get("url") or "").strip() for row in rows}
    deactivated = 0
    for url, url_row in existing.items():
        if url not in keep and url_row.is_active and url_row.category != "promotion":   # khuyến mãi do run promo quản
            url_row.is_active, url_row.updated_at = False, now
            session.add(url_row)
            deactivated += 1
    return deactivated
