"""
Nạp nội dung FAQ chép tay (markdown) vào pipeline — cho trang không extract tự động được
(vd https://www.vietnamairlines.com/vn/vi/support/faq: nhiều nhóm, chia trang, câu trả lời ẩn).

Mỗi mục "### N. Tên nhóm" trong file markdown → 1 tài liệu riêng:
  - crawler_urls: URL = <trang FAQ>#<slug nhóm>, kind="inline", category theo tên nhóm (policy/service/loyalty)
  - nội dung ghi thẳng vào crawler_staging.extracted_text, status = EXTRACTED (bỏ bước tải + extract)
  - HTML dựng từ markdown vẫn ghi vào kho raw → lỡ chạy lại extract (force) thì extract lại ra đúng nội dung này
→ các bước format → chunk → index chạy như mọi trang khác.

Chạy trong thư mục backend:
    python scripts/knowledge_base/import_manual_faq_text.py vn_faq.md --airline VN --page https://www.vietnamairlines.com/vn/vi/support/faq
    python scripts/knowledge_base/import_manual_faq_text.py vn_faq.md --airline VN --page ... --dry-run     # chỉ in, không ghi DB
Sau đó (CLI pipeline chỉ còn `worker` từ 13/11/2026): trên /admin/pipeline xếp run các bước format, chunk, index —
hãng VN, category policy / service / loyalty — rồi chạy worker: python -m app.services.data_pipeline worker

Chạy lại được: nhóm nào nội dung không đổi thì giữ nguyên; đổi → ghi lại nội dung, đặt lại EXTRACTED để xử lý lại.
LƯU Ý: bước import (/admin/pipeline) tắt URL không có trong jsonl → chạy import xong thì chạy lại script này (để bật
lại), hoặc sửa importer bỏ qua kind="inline".
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path

# Chạy kiểu `python scripts/knowledge_base/import_manual_faq_text.py` thì Python chỉ thấy thư mục scripts/knowledge_base/ → thêm thư mục backend
# (scripts/knowledge_base/ → scripts/ → backend/) vào đường dẫn import để `import app...` chạy được.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# Nhóm FAQ → loại trong pipeline (so trên tên nhóm đã bỏ dấu, chữ thường). Không khớp → service.
CATEGORY_RULES = [
    (r"\b(lotusmiles|bong sen vang|hoi vien|dam)\b", "loyalty"),
    (r"\b(hanh ly|ve|dat cho|hoan|doi|huy|thanh toan|hoa don|thu tuc|check-?in|giay to|thi thuc|visa|"
     r"the len tau|boarding|noi chuyen|lich bay|tre em|hanh khach dac biet|thu cung)\b", "policy"),
]
SECTION = re.compile(r"^###\s+(?:\d+\.\s*)?(.+?)\s*$")
QUESTION = re.compile(r"^\s*[*-]\s+\*\*Câu hỏi:\*\*\s*(.+)$")
ANSWER = re.compile(r"^\s*[*-]\s+\*\*Trả lời:\*\*\s*(.*)$")
LIST_ITEM = re.compile(r"^(\s*)(?:[*-]|\d+\.)\s+(.*)$")
FOOTER = re.compile(r"^\s*-{3,}\s*$")        # phần "Lưu ý" cuối file (ghi chú của người chép) → bỏ


@dataclass
class FaqGroup:
    title: str
    slug: str
    category: str
    n_questions: int
    html: str
    text: str            # ghi thẳng vào crawler_staging.extracted_text (khỏi chờ bước extract)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Nạp FAQ chép tay (markdown) vào pipeline")
    ap.add_argument("markdown")
    ap.add_argument("--airline", required=True, help="mã hãng, vd VN")
    ap.add_argument("--page", required=True, help="URL trang FAQ gốc")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in các nhóm, không ghi DB")
    args = ap.parse_args()

    groups = parse_markdown(open(args.markdown, encoding="utf-8").read(), args.page)
    print(f"{args.markdown}: {len(groups)} nhóm, {sum(g.n_questions for g in groups)} câu hỏi")
    for g in groups:
        print(f"  [{g.category:<7}] {g.n_questions:>3} câu  {g.title}  →  {args.page}#{g.slug}")
    if args.dry_run:
        print("(dry-run: không ghi DB)")
        return 0
    stats = save_groups(groups, args.airline.upper(), args.page)
    print(f"\nĐã ghi: {stats}")
    # CLI pipeline chỉ còn `worker` (13/11/2026): các bước chạy bằng run xếp trên trang admin
    print(f"Tiếp theo: trên /admin/pipeline xếp run các bước format, chunk, index — hãng {args.airline.upper()}, "
          "category policy / service / loyalty — rồi chạy worker: python -m app.services.data_pipeline worker")
    return 0


# ── markdown → nhóm FAQ ───────────────────────────────────────────────────────────────────────────────────────

def parse_markdown(text: str, page_url: str) -> list[FaqGroup]:
    sections: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if FOOTER.match(line):
            break
        match = SECTION.match(line)
        if match:
            sections.append((match.group(1), []))
        elif sections:
            sections[-1][1].append(line)
    return [build_group(title, lines, page_url) for title, lines in sections if any(l.strip() for l in lines)]


def build_group(title: str, lines: list[str], page_url: str) -> FaqGroup:
    body: list[str] = []
    text_lines: list[str] = []
    n_questions = 0
    for line in lines:
        if not line.strip():
            continue
        if match := QUESTION.match(line):
            n_questions += 1
            body.append(f"<h3>{inline_md(match.group(1))}</h3>")
            text_lines += ["", f"### {plain_md(match.group(1))}"]
        elif match := ANSWER.match(line):
            if match.group(1).strip():
                body.append(f"<p>{inline_md(match.group(1))}</p>")
                text_lines.append(plain_md(match.group(1)))
        elif match := LIST_ITEM.match(line):
            body.append(f"<p>{inline_md(match.group(2))}</p>")     # giữ "1." / "a." trong chữ nếu có
            text_lines.append(f"- {plain_md(match.group(2))}")
        else:
            body.append(f"<p>{inline_md(line.strip())}</p>")
            text_lines.append(plain_md(line.strip()))
    page_title = f"Câu hỏi thường gặp - {title}"
    html = (f"<!DOCTYPE html><html lang='vi'><head><meta charset='utf-8'><title>{escape(page_title)}</title>"
            f"</head><body><main><h1>{escape(page_title)}</h1>\n" + "\n".join(body) + "\n</main></body></html>")
    text = f"# {page_title}\n" + "\n".join(text_lines).strip("\n") + "\n"
    return FaqGroup(title=title, slug=slugify(title), category=category_of(title), n_questions=n_questions,
                    html=html, text=text)


def plain_md(text: str) -> str:
    """Bỏ ký hiệu markdown trong 1 dòng (**đậm**, *nghiêng*, `code`)."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"\1", text)
    return text.replace("`", "").strip()


def inline_md(text: str) -> str:
    return escape(plain_md(text))


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")[:80] or "faq"


def category_of(title: str) -> str:
    folded = fold(title)
    for pattern, category in CATEGORY_RULES:
        if re.search(pattern, folded):
            return category
    return "service"


# ── ghi DB + kho raw ──────────────────────────────────────────────────────────────────────────────────────────

def save_groups(groups: list[FaqGroup], airline_code: str, page_url: str) -> dict:
    # import muộn: chỉ cần khi ghi DB (dry-run không cần DB)
    from sqlmodel import Session, select

    import app.database.models  # noqa: F401
    from app.database.database import engine
    from app.database.models.airline import Airline
    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl
    from app.services.data_pipeline.storage import write_manual_text
    raw_path, read_raw, write_raw = storage_functions()

    stats = {"thêm": 0, "cập nhật": 0, "giữ nguyên": 0}
    now = datetime.now(timezone.utc)
    page = page_url.split("#")[0].rstrip("/")
    with Session(engine) as session:
        airline = session.exec(select(Airline).where(Airline.code == airline_code)).first()
        if airline is None:
            raise SystemExit(f"Không có hãng {airline_code} trong bảng airlines")
        for group in groups:
            url = f"{page}#{group.slug}"
            row = session.exec(select(CrawlerUrl).where(CrawlerUrl.url == url)).first()
            if row is None:
                row = CrawlerUrl(airline_id=airline.id, url=url, kind="inline", category=group.category,
                                 title=f"Câu hỏi thường gặp - {group.title}", is_active=True)
                session.add(row)
                session.flush()
                stats["thêm"] += 1
            else:
                row.kind, row.category, row.is_active, row.updated_at = "inline", group.category, True, now
                session.add(row)

            data, path = group.html.encode("utf-8"), raw_path(airline_code, url, "html")
            staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == row.id)).first()
            try:
                unchanged = (staging is not None and staging.html_path == path and read_raw(path) == data
                             and staging.extracted_text == group.text)
            except OSError:
                unchanged = False
            if unchanged:
                stats["giữ nguyên"] += 1
                continue
            if staging is not None:
                stats["cập nhật"] += 1
            write_raw(path, data)
            # Ghi thẳng nội dung vào extracted_text (EXTRACTED) → bỏ qua bước extract, đi thẳng format → chunk →
            # index. Hàm chung với "sửa text tay" của admin; lock=False: giữ hành vi cũ của script (không khoá).
            # HTML vẫn lưu: lỡ chạy `extract --force` thì extract lại từ chính nội dung này, không mất.
            staging = write_manual_text(session, row, group.text, now=now, lock=False)
            staging.fetch_method, staging.html_path, staging.final_url = "inline", path, url
            staging.http_status, staging.fetched_at = 200, now
            row.last_crawled_at = now
            session.add(staging)
            session.add(row)
        session.commit()
    return stats


def storage_functions():
    """raw_path / read_raw / write_raw của kho HTML gốc (storage.py)."""
    from app.services.data_pipeline.storage import raw_path, read_raw, write_raw
    return raw_path, read_raw, write_raw


if __name__ == "__main__":
    sys.exit(main())