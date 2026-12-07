"""
scripts/knowledge_base/mark_pages_reviewed.py — đánh dấu trang NEEDS_REVIEW đã được người duyệt tay (28/11/2026, người dùng duyệt).

    KB_DIR=data/kb python -m scripts.knowledge_base.mark_pages_reviewed <url> [<url> ...]

Chỉ áp cho trang đang NEEDS_REVIEW: status → FORMATTED, validation["manual_review"] = "duyệt tay <ngày>" (giữ nguyên
`issues` để biết trang từng bị cảnh báo gì). URL không có / không ở NEEDS_REVIEW → báo và bỏ qua.
Ghi: crawler_staging (status, validation, updated_at). Không chunk / index (trang FORMATTED vào bước chunk lần sau).
"""
import sys
from datetime import datetime, timezone


def main(urls: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if not urls or urls[0] in ("-h", "--help"):
        print("Cách dùng: python -m scripts.knowledge_base.mark_pages_reviewed <url> [<url> ...]")
        return 1
    # import trong hàm: --help / thiếu URL không cần nạp DB (.env)
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl

    today = datetime.now().strftime("%d/%m/%Y")
    marked = 0
    with Session(engine) as session:
        for url in urls:
            query = (select(CrawlerStaging).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
                     .where(CrawlerUrl.url == url))
            staging = session.exec(query).first()
            if staging is None:
                print(f"  không có trong kho: {url}")
                continue
            if staging.status != "NEEDS_REVIEW":
                print(f"  bỏ qua ({staging.status}, không phải NEEDS_REVIEW): {url}")
                continue
            staging.validation = {**(staging.validation or {}), "manual_review": f"duyệt tay {today}"}
            staging.status = "FORMATTED"
            staging.updated_at = datetime.now(timezone.utc)
            session.add(staging)
            marked += 1
            print(f"  FORMATTED (duyệt tay {today}): {url}")
        session.commit()
    print(f"Đã đánh dấu {marked}/{len(urls)} trang.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
