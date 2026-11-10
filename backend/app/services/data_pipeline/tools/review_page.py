"""
Xem vì sao 1 trang bị NEEDS_REVIEW: so văn bản extract với kết quả format (chỉ đọc DB, không ghi gì).

    python -m app.services.data_pipeline.tools.review_page 1793068718482          # 1 phần URL là đủ
    python -m app.services.data_pipeline.tools.review_page --all                  # mọi trang NEEDS_REVIEW
    python -m app.services.data_pipeline.tools.review_page baby-bassinet --show   # + in kết quả format

In: độ dài extract / format, tỉ lệ, các section (path + độ dài) và các dòng gốc có vẻ không xuất hiện trong
kết quả (để biết LLM bỏ phần nào).
"""
import argparse
import re

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.database import engine
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.steps.formatter import validate


def _words(s: str) -> set[str]:
    return set(re.findall(r"[0-9a-zà-ỹđ]{3,}", s.lower()))


def review(st: CrawlerStaging, u: CrawlerUrl, show: bool) -> None:
    src, doc = st.extracted_text or "", st.formatted or {}
    out = "\n".join(s["text"] for s in doc.get("sections", []))
    v = validate(src, doc)                                  # tính lại bằng hàm kiểm tra hiện tại
    print(f"\n{'═' * 110}\n{u.url}\n  trạng thái {st.status} · lưu: {(st.validation or {}).get('issues')} · "
          f"tính lại: {v['issues']} · prompt {(st.validation or {}).get('prompt')}")
    print(f"  extract {len(src):,} ký tự → format {len(out):,} ký tự (tỉ lệ {v['length_ratio']}) · "
          f"{len(doc.get('sections', []))} section · is_substantive={doc.get('is_substantive')}")
    for s in doc.get("sections", []):
        print(f"    - {' > '.join(s.get('path') or []) or '(không tên)':70.70s} {len(s['text']):6,}")
    out_words = _words(out)
    lost = [ln.strip() for ln in src.split("\n")
            if len(_words(ln)) >= 6 and len(_words(ln) & out_words) / len(_words(ln)) < 0.5]
    if lost:
        print(f"  {len(lost)} dòng gốc có vẻ KHÔNG có trong kết quả (dưới 50% số từ xuất hiện):")
        for ln in lost[:25]:
            print(f"    · {ln[:150]}")
    if show:
        for s in doc.get("sections", []):
            print(f"\n  ## {' > '.join(s.get('path') or [])}\n    " + s["text"].replace("\n", "\n    "))


def main() -> None:
    ap = argparse.ArgumentParser(description="Xem vì sao trang bị NEEDS_REVIEW")
    ap.add_argument("url", nargs="?", help="URL hoặc 1 phần URL")
    ap.add_argument("--all", action="store_true", help="mọi trang NEEDS_REVIEW")
    ap.add_argument("--show", action="store_true", help="in cả kết quả format")
    a = ap.parse_args()
    if not a.url and not a.all:
        ap.error("cần URL hoặc --all")
    with Session(engine) as s:
        q = select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
        q = q.where(CrawlerStaging.status == "NEEDS_REVIEW") if a.all else q.where(CrawlerUrl.url.contains(a.url))
        rows = s.exec(q).all()
        if not rows:
            print("Không tìm thấy trang nào.")
        for st, u in rows:
            review(st, u, a.show)


if __name__ == "__main__":
    main()