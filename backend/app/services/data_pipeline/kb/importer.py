"""
Bước 1 — Lưu danh sách URL đã crawl + phân tầng vào bảng crawler_urls.

Đọc thẳng kết quả của url_discovery (crawler_logs/{HÃNG}_all.jsonl), phân tầng bằng tier_pages trong bộ nhớ
rồi upsert theo URL (UNIQUE) — KHÔNG cần CSV. Chạy lại an toàn: đổi luật phân tầng rồi import lại là DB cập nhật.
url_discovery tự gọi bước này khi crawl xong; CSV chỉ dùng khi muốn nạp danh sách đã sửa tay (csv_paths).
"""
import csv
import logging
import re
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.kb.config import CRAWLER_LOG_DIR

logger = logging.getLogger(__name__)
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?)$", re.I)


def _rows(code: str, csv_path: str | None) -> list[dict]:
    if csv_path:                                   # danh sách đã soát/sửa tay
        with open(csv_path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    from app.services.data_pipeline.crawling import tier_pages
    tier_pages.LOG_DIR = CRAWLER_LOG_DIR
    return tier_pages.tier_rows(code)


def import_tiers(session: Session, codes: list[str], csv_paths: dict[str, str] | None = None) -> dict:
    stats = {}
    now = datetime.now(timezone.utc)
    for code in codes:
        airline = session.exec(select(Airline).where(Airline.code == code)).first()
        if not airline:
            raise RuntimeError(f"Chưa có hãng {code} trong bảng airlines — chạy kb.reset_tables (tự seed)")
        rows = _rows(code, (csv_paths or {}).get(code))
        existing = {u.url: u for u in session.exec(select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id))}
        added = updated = 0
        for r in rows:
            url = (r.get("url") or "").strip()
            if not url:
                continue
            tier = (r.get("tier") or "review").strip()
            fields = {
                "tier": tier,
                "tier_rule": (r.get("rule") or "")[:100] or None,
                "category": (r.get("crawl_category") or "")[:50] or None,
                "title": (r.get("title") or "").strip() or None,
                "kind": "document" if DOC_EXT.search(url.split("?")[0]) else "page",
                "is_active": tier not in ("exclude", "review"),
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
        session.commit()
        stats[code] = {"rows": len(rows), "added": added, "updated": updated}
        logger.info("[import] %s: %d URL → thêm %d, cập nhật %d (bảng crawler_urls)", code, len(rows), added, updated)
    return stats
