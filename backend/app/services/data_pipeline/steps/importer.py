"""
Bước 1 — Lưu danh sách URL đã crawl + phân loại (category) vào bảng crawler_urls.

Đọc thẳng kết quả của discovery/discover.py (crawler_logs/{HÃNG}_all.jsonl), phân loại bằng discovery/categorize.py trong bộ nhớ
rồi upsert theo URL (UNIQUE) — KHÔNG cần CSV. Chạy lại an toàn: đổi luật phân loại rồi import lại là DB cập nhật.
discovery/discover.py tự gọi bước này khi crawl xong; CSV chỉ dùng khi muốn nạp danh sách đã sửa tay (csv_paths).
"""
import csv
from collections import Counter
import logging
import re
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.config import CRAWLER_LOG_DIR
from app.services.data_pipeline.options import PipelineOptions

logger = logging.getLogger(__name__)
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)


def _rows(code: str, csv_path: str | None) -> list[dict]:
    if csv_path:                                   # danh sách đã soát/sửa tay
        with open(csv_path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    from app.services.data_pipeline.discovery import categorize
    categorize.LOG_DIR = CRAWLER_LOG_DIR
    return categorize.category_rows(code)


def import_categories(session: Session, opts: PipelineOptions) -> dict:
    """opts.from_csv: nạp {DIR}/{HÃNG}_categories.csv đã sửa tay thay vì tự phân loại từ crawler_logs.
    opts.verified_only: chỉ nạp trang discovery/discover.py ĐÃ MỞ được (+ tài liệu), bỏ link mới chỉ thấy mà chưa mở."""
    codes, verified_only = opts.airlines, opts.verified_only
    csv_paths = {c: f"{opts.from_csv}/{c}_categories.csv" for c in codes} if opts.from_csv else None
    stats = {}
    now = datetime.now(timezone.utc)
    for code in codes:
        airline = session.exec(select(Airline).where(Airline.code == code)).first()
        if not airline:
            raise RuntimeError(f"Chưa có hãng {code} trong bảng airlines — chạy: python -m app.services.data_pipeline admin reset --yes (tự seed)")
        csv_path = (csv_paths or {}).get(code)
        rows = _rows(code, csv_path)
        if not csv_path:     # khuyến mãi đi luồng riêng (run promo, lấy từ trang danh sách) → bỏ khỏi luồng chính
            n_promo = sum(1 for r in rows if (r.get("category") or "") == "promotion")
            rows = [r for r in rows if (r.get("category") or "") != "promotion"]
            if n_promo:
                logger.info("[import] %s: bỏ %d URL khuyến mãi (khuyến mãi lấy riêng bằng `run promo`)", code, n_promo)
        origin = Counter(r.get("origin") or "csv" for r in rows)
        active_origin = Counter(r.get("origin") or "csv" for r in rows
                                if (r.get("category") or "review") not in ("exclude", "review"))
        logger.info("[import] %s: nguồn — %s | trong đó sẽ xử lý (không exclude/review): %s", code,
                    dict(origin), dict(active_origin))
        if verified_only:
            rows = [r for r in rows if r.get("origin") != "unopened"]
        existing = {u.url: u for u in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
        added = updated = 0
        for r in rows:
            url = (r.get("url") or "").strip()
            if not url:
                continue
            category = (r.get("category") or "review").strip()
            fields = {
                "category": category,
                "title": (r.get("title") or "").strip() or None,
                "kind": "document" if DOC_EXT.search(url.split("?")[0]) else "page",
                "is_active": category not in ("exclude", "review"),
            }
            obj = existing.get(url)
            if obj is None:
                session.add(CrawlerUrl(airline_id=airline.id, url=url, **fields))
                added += 1
            elif any(getattr(obj, k) != v for k, v in fields.items()):
                for k, v in fields.items():
                    setattr(obj, k, v)
                obj.updated_at = now
                session.add(obj)
                updated += 1
        # URL có trong DB nhưng không còn trong danh sách (bản trùng bị thay bằng bản tốt hơn, link chưa mở khi
        # --verified-only, hoặc đã bị bỏ khỏi file) → TẮT, không xoá (giữ lịch sử, staging, để admin xem lại)
        keep = {(r.get("url") or "").strip() for r in rows}
        deactivated = 0
        for url, obj in existing.items():
            if url not in keep and obj.is_active and obj.category != "promotion":   # khuyến mãi do run promo quản
                obj.is_active, obj.updated_at = False, now
                session.add(obj)
                deactivated += 1
        if deactivated:
            logger.info("[import] %s: tắt %d URL không còn trong danh sách (trùng hoặc đã lọc)", code, deactivated)
        session.commit()
        stats[code] = {"rows": len(rows), "added": added, "updated": updated, "deactivated": deactivated, "origin": dict(origin),
                       "active_origin": dict(active_origin)}
        logger.info("[import] %s: %d URL → thêm %d, cập nhật %d, tắt %d (bảng crawler_urls)", code, len(rows), added,
                    updated, deactivated)
    return stats