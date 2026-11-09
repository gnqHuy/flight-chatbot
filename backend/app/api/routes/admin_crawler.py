"""Thêm URL thủ công vào crawler_urls (ngoài danh sách tự tìm) — chạy pipeline kb để nạp."""
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.database.database import get_session
from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.schemas.crawler import BulkUrlCreateRequest

router = APIRouter(prefix="/urls", tags=["Crawler Urls"])


@router.post("/bulk")
def add_crawler_urls_bulk(request: BulkUrlCreateRequest, session: Session = Depends(get_session)):
    airline = session.exec(select(Airline).where(Airline.code == request.airline_code.upper())).first()
    if not airline:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy hãng bay mã '{request.airline_code}'.")
    urls = list(dict.fromkeys(u.strip() for u in request.urls if u.strip()))
    existing = set(session.exec(select(CrawlerUrl.url).where(CrawlerUrl.url.in_(urls))).all())
    added = 0
    for url in urls:
        if url in existing:
            continue
        session.add(CrawlerUrl(airline_id=airline.id, url=url, tier=request.tier.value, category=request.category,
                               tier_rule="manual", kind="document" if url.lower().split("?")[0].endswith(".pdf")
                               else "page", is_active=request.tier.value != "exclude"))
        added += 1
    session.commit()
    return {"status": "success",
            "message": f"Đã thêm {added} link. Bỏ qua {len(urls) - added} link trùng.",
            "data": {"added": added, "skipped": len(urls) - added}}
