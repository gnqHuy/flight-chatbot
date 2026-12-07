"""
scripts/knowledge_base/04_fetch_external_documents.py — tài liệu ngoài luồng crawl (giai đoạn C): PDF thể lệ nhúng trong trang SkyJoy và văn bản pháp
luật người dùng gửi. Chỉ tải / chép file, CHƯA xử lý nội dung (giai đoạn D).

    python -m scripts.knowledge_base.04_fetch_external_documents skyjoy                          # tải PDF bản mới nhất của 6 trang thể lệ
    python -m scripts.knowledge_base.04_fetch_external_documents legal --from "D:/Download"      # chép 2 văn bản vào raw/chung

SkyJoy: trang thể lệ hiện PDF bằng khung xem (pdf.js: …viewer.php?file=<url>; Google Docs: …viewer?url=<url>) — đó là bản
đang áp dụng; link "Phiên bản trước" trong trang là bản cũ → KHÔNG lấy.
Ghi: {NEW_RAW}/VJ/<sha1 url>.pdf + mục type "pdf" trong <mã trang>.images.json; {NEW_RAW}/chung/*.pdf;
data/kb/crawl/manual_manifest.jsonl (1 dòng / file). Không DB, không Qdrant.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import requests
from bs4 import BeautifulSoup

from app.services.data_pipeline.config import HEADERS
from app.services.data_pipeline.page_checks import BLOCK_STATUS
from scripts.knowledge_base import paths
from scripts.paths import BACKEND, DATA, short

NEW_RAW = DATA / "kb" / "raw"
MANIFEST = paths.CRAWL_DIR / "manual_manifest.jsonl"
DELAY_S = 2.0
TIMEOUT_S = 60
PDF_MAGIC = b"%PDF"
# văn bản pháp luật dùng chung 2 hãng; phạm vi = các điều dùng cho chatbot (người dùng chọn 25/11/2026)
LEGAL = [
    # url: trang văn bản trên cổng Chính phủ (link nguồn trong câu trả lời) — trước 28/11/2026 cả 2 trỏ trang chủ vanban.chinhphu.vn
    {"file": "208-ndcp.signed.pdf", "so_hieu": "208/2026/NĐ-CP", "pham_vi": "Điều 30–40, 52–53", "ghi_chu": "bản scan — cần OCR",
     "url": "https://chinhphu.vn/?pageid=27160&docid=218453"},
    {"file": "48-bxd.signed.pdf", "so_hieu": "48/2026/TT-BXD", "pham_vi": "Điều 4–10", "ghi_chu": "không lấy phụ lục 48-bxd-kem.pdf",
     "url": "https://vanban.chinhphu.vn/?pageid=27160&docid=218818&classid=1&typegroupid=6"},
]
LEGAL_EFFECTIVE = "2026-07-01"


@dataclass
class ManualFile:
    airline: str
    tier: int
    url: str                         # nguồn
    file: str                        # đường dẫn tính từ backend/
    sha1: str
    bytes: int
    fetched_at: str
    page_url: str = ""               # trang nhúng tài liệu
    so_hieu: str = ""
    ngay_hieu_luc: str = ""
    pham_vi: str = ""
    note: str = ""


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.04_fetch_external_documents", description="Tài liệu ngoài luồng crawl")
    parser.add_argument("what", choices=["skyjoy", "legal"])
    parser.add_argument("--from", dest="source", type=Path, help="(legal) thư mục chứa file PDF")
    args = parser.parse_args(argv)
    if args.what == "legal" and not args.source:
        parser.error("legal cần --from <thư mục>")
    files = fetch_skyjoy() if args.what == "skyjoy" else copy_legal(args.source)
    _update_manifest(files)
    for item in files:
        print(f"{item.bytes:>10,} byte  {item.file}  ← {item.url}")
    return 0


# ── SkyJoy ────────────────────────────────────────────────────────────────────────────────────────────────────

def fetch_skyjoy() -> list[ManualFile]:
    rows = [json.loads(line) for line in (paths.CRAWL_DIR / "final_urls_VJ.jsonl").read_text(encoding="utf-8").splitlines()]
    pages = [row for row in rows if row["group"] == "skyjoy" and "PDF" in row["note"]]
    saved = []
    for row in pages:
        html = _get(row["url"]).content.decode("utf-8", "ignore")
        pdf_urls = newest_per_document(embedded_pdfs(html))
        if not pdf_urls:
            print(f"⚠ {row['url']}: không thấy PDF nhúng")
        saved += [_save_pdf(row["url"], pdf_url) for pdf_url in pdf_urls]
    return saved


def embedded_pdfs(html: str) -> list[str]:
    """PDF đang hiển thị trên trang (khung xem), theo thứ tự; KHÔNG lấy link "Phiên bản trước"."""
    found: dict[str, None] = {}
    for frame in BeautifulSoup(html, "lxml").find_all("iframe", src=True):
        params = parse_qs(urlsplit(frame["src"]).query)
        for value in params.get("file", []) + params.get("url", []):
            url = unquote(value)
            if re.search(r"\.pdf($|[?#])", url, re.I):
                found[url] = None
    return list(found)


def newest_per_document(pdf_urls: list[str]) -> list[str]:
    """Trang có khi nhúng cả bản cũ lẫn bản mới của CÙNG văn bản (tên chỉ khác số phiên bản / ngày) → giữ bản tải lên
    mới nhất (…/uploads/…/<năm>/<tháng>/…)."""
    newest: dict[str, str] = {}
    for url in pdf_urls:
        name = re.sub(r"_?ver[\d.]*.*$", "", unquote(url).rsplit("/", 1)[-1], flags=re.I).lower()
        name = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", name)
        if name not in newest or _uploaded(url) > _uploaded(newest[name]):
            newest[name] = url
    return list(newest.values())


def _uploaded(url: str) -> tuple[int, int]:
    match = re.search(r"/(20\d\d)/(\d\d)/", url)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _save_pdf(page_url: str, pdf_url: str) -> ManualFile:
    data = _get(pdf_url).content
    if not data.startswith(PDF_MAGIC):
        raise RuntimeError(f"{pdf_url}: không phải PDF")
    path = NEW_RAW / "VJ" / f"{hashlib.sha1(pdf_url.encode()).hexdigest()[:20]}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    _attach_to_page(page_url, pdf_url, path)
    return _manual_file("VJ", 3, pdf_url, path, page_url=page_url)


def _attach_to_page(page_url: str, pdf_url: str, path: Path) -> None:
    """Thêm mục type "pdf" vào danh sách ảnh của trang (fetch giữ lại mục này khi ghi ảnh)."""
    page_id = hashlib.sha1(page_url.encode("utf-8")).hexdigest()[:20]          # = storage.raw_path
    listing = NEW_RAW / "VJ" / f"{page_id}.images.json"
    entries = json.loads(listing.read_text(encoding="utf-8")) if listing.exists() else []
    entries = [entry for entry in entries if entry.get("src") != pdf_url]
    entries.append({"type": "pdf", "src": pdf_url, "file": short(path), "alt": "", "width": None, "height": None})
    listing.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


def _get(url: str) -> requests.Response:
    time.sleep(DELAY_S)
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT_S)
    if response.status_code in BLOCK_STATUS:
        raise SystemExit(f"DỪNG: HTTP {response.status_code} tại {url} — không thử né")
    response.raise_for_status()
    return response


# ── văn bản pháp luật ─────────────────────────────────────────────────────────────────────────────────────────

def copy_legal(source: Path) -> list[ManualFile]:
    target_dir = NEW_RAW / "chung"
    target_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for item in LEGAL:
        target = target_dir / item["file"]
        shutil.copyfile(source / item["file"], target)
        saved.append(_manual_file("chung", 1, item["url"], target, so_hieu=item["so_hieu"], ngay_hieu_luc=LEGAL_EFFECTIVE,
                                  pham_vi=item["pham_vi"], note=item["ghi_chu"]))
    return saved


# ── manifest ──────────────────────────────────────────────────────────────────────────────────────────────────

def _manual_file(airline: str, tier: int, url: str, path: Path, **extra) -> ManualFile:
    data = path.read_bytes()
    return ManualFile(airline, tier, url, path.relative_to(BACKEND).as_posix(), hashlib.sha1(data).hexdigest(), len(data),
                      datetime.now(timezone.utc).isoformat(timespec="seconds"), **extra)


def _update_manifest(files: list[ManualFile]) -> None:
    """1 dòng / (file, trang nhúng); chạy lại thì thay dòng cũ."""
    rows = [json.loads(line) for line in MANIFEST.read_text(encoding="utf-8").splitlines()] if MANIFEST.exists() else []
    new_keys = {(item.file, item.page_url) for item in files}
    rows = [row for row in rows if (row["file"], row["page_url"]) not in new_keys] + [asdict(item) for item in files]
    MANIFEST.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
