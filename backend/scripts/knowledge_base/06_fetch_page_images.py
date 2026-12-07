"""
scripts/knowledge_base/06_fetch_page_images.py — tải đủ ảnh nội dung cho hàng đợi đọc ảnh (trang IMAGE_ONLY), trước D2.

    KB_DIR=data/kb python -m scripts.knowledge_base.06_fetch_page_images            # tải ảnh còn thiếu + in bảng (trang, ảnh tải được / ảnh nội dung)
    KB_DIR=data/kb python -m scripts.knowledge_base.06_fetch_page_images --check    # chỉ in bảng, không tải

Vì sao cần: bước fetch chỉ tải ảnh cho trang ít chữ (page_images.wants_images: < 600 ký tự hoặc lượt trước IMAGE_ONLY)
→ trang bị ÉP IMAGE_ONLY nhiều chữ hơn (VN DOT/taxes-fee-charges-surcharges) chưa có ảnh. Ảnh lazy-load: địa chỉ thật ở
data-src / srcset (extractor._image_src); HTML đã chụp sau khi cuộn trang (fetcher) nên không cần mở lại trình duyệt.
"Ảnh nội dung" = page_images.candidates (bỏ ảnh trang trí theo tên / class / alt — vd thẻ "Dịch vụ khác" alt="icon" của VJ)
nên có thể ít hơn số extractor đếm.
Đọc: crawler_urls / crawler_staging (CHỈ ĐỌC), HTML gốc. Ghi: {KB_DIR}/raw/images/, {KB_DIR}/raw/{HÃNG}/<mã>.images.json.
"""
import argparse
import json
import os
import sys

IMAGE_ONLY = "IMAGE_ONLY"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb (HTML lượt crawl mới)")
        return 1
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.06_fetch_page_images", description="Tải ảnh hàng đợi đọc ảnh")
    parser.add_argument("--check", action="store_true", help="chỉ in bảng, không tải")
    check_only = parser.parse_args(argv).check
    print("| Hãng | URL | Ảnh tải được | Ảnh nội dung | Ảnh extractor đếm | Thiếu vì |")
    print("|---|---|---|---|---|---|")
    for code, url, final_url, html_path in image_only_pages():
        print(fill_page(code, url, final_url or url, html_path, check_only))
    return 0


def image_only_pages() -> list[tuple[str, str, str | None, str]]:
    # import trong hàm: nạp DB / .env chỉ khi chạy lệnh
    from sqlalchemy import text
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_url import CrawlerUrl

    with Session(engine) as session:
        session.exec(text("SET TRANSACTION READ ONLY"))
        rows = session.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)).all()  # noqa: E712
        return [(row.airline.code, row.url, row.staging.final_url, row.staging.html_path) for row in rows
                if row.staging is not None and row.staging.skip_reason == IMAGE_ONLY]


def fill_page(code: str, url: str, final_url: str, html_path: str, check_only: bool) -> str:
    """Tải ảnh ứng viên chưa có trong images.json; trả 1 hàng bảng."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor, page_images
    from app.services.data_pipeline.storage import images_path, read_raw, write_image_list

    html = read_raw(html_path).decode("utf-8", "ignore")
    counted = extractor.content_images(html, get_adapter(code), final_url)
    wanted = page_images.candidates(counted)
    saved = _saved(images_path(code, url))
    missing = [image for image in wanted if image.src not in saved]
    failed = []
    if not check_only and missing:
        new = []
        for image in missing:
            result = page_images.download_image(image)
            (new if result else failed).append(result or image)
        # storage.write_image_list THAY danh sách (chỉ giữ mục PDF) → truyền cả ảnh đã có + ảnh mới
        write_image_list(code, url, _entries(images_path(code, url)) + page_images.as_dicts(new))
        saved = _saved(images_path(code, url))
    got = sum(1 for image in wanted if image.src in saved)
    reason = "" if got == len(wanted) else ("tải lỗi / ảnh < 200 px: " + ", ".join(image.src[-40:] for image in failed)
                                            if failed else "chưa tải (--check)")
    return f"| {code} | {url.split('/vi/')[-1]} | {got} | {len(wanted)} | {len(counted)} | {reason} |"


def _entries(path: str) -> list[dict]:
    """Ảnh đã có trong images.json (trừ mục PDF — write_image_list tự giữ)."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as file:
        return [entry for entry in json.load(file) if entry.get("type") != "pdf"]


def _saved(path: str) -> set[str]:
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as file:
        return {image["src"] for image in json.load(file)}


if __name__ == "__main__":
    sys.exit(main())
