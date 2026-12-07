"""
scripts/knowledge_base/11_prepare_external_sources.py — giai đoạn E0 (28/11/2026, người dùng duyệt): nguồn ngoài crawl.

    KB_DIR=data/kb python -m scripts.knowledge_base.11_prepare_external_sources tt48
    FORMAT_MODEL=gpt-5.6-luna LANGSMITH_TRACING=false KB_DIR=data/kb python -m scripts.knowledge_base.11_prepare_external_sources skyjoy

tt48   — Thông tư 48/2026/TT-BXD: lớp chữ PDF Chương II–III (Điều 4–10), cắt đúng ranh giới điều; bảng mức bồi
         thường Điều 5 dựng lại từ toạ độ ô (PyMuPDF find_tables + chữ trong từng ô) thành bảng Markdown; kiểm mọi số
         của bảng có trong lớp chữ gốc. Ghi data/kb/raw/chung/48_final.md, 48_pages/page_004.png (đối chiếu bảng),
         cập nhật dòng 48 của data/kb/crawl/manual_manifest.jsonl (bản cũ → manual_manifest.jsonl.bak).
skyjoy — PDF SkyJoy song ngữ (đoạn Việt xen đoạn Anh): giữ dòng tiếng Việt → format v6.2 như trang web (cùng
         Formatter._format_page: chia phần, gọi lại khi thiếu số) → kiểm số hai chiều (formatter.validate).
         Bản tổng hợp (Consolidated 24/09/2026) chỉ lấy phần KHÔNG trùng 2 PDF kia: chính sách bảo mật v5.0 + phụ lục
         chia sẻ dữ liệu với Vietjet (tr. 22–49), ví Galaxy Pay (tr. 92–107).
         Ghi data/kb/raw/VJ/pdf_docs/<khoá>.extract.md + <khoá>.format.json; báo cáo
         data/kb_stats/2026-11-28/e0_skyjoy.md. KHÔNG ghi DB.
"""
import asyncio
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from types import SimpleNamespace

from scripts.paths import BACKEND, DATA

CHUNG = DATA / "kb" / "raw" / "chung"
MANIFEST = DATA / "kb" / "crawl" / "manual_manifest.jsonl"
PDF_DOCS = DATA / "kb" / "raw" / "VJ" / "pdf_docs"
REPORT_DIR = DATA / "kb_stats" / "2026-11-28"

TT48_PDF = CHUNG / "48-bxd.signed.pdf"
TT48_PAGES = range(2, 8)                 # chỉ số trang 0-based: tr. 3–8 chứa Chương II → hết Điều 10
TT48_TABLE_PAGE = 3                      # tr. 4: 2 bảng mức bồi thường Điều 5
TT48_TITLE = "# Thông tư 48/2026/TT-BXD quy định về vận tải hàng không — Chương II–III, Điều 4–10"
RENDER_ZOOM = 2                          # PNG đối chiếu: 144 dpi đủ đọc số

# dòng mở đầu đoạn mới khi ghép dòng PDF bị ngắt: Chương / Điều / khoản "1." / điểm "a)" / dòng bảng
PARAGRAPH_START = re.compile(r"^(Chương [IVXLC]+\b|Điều \d+\.|\d{1,2}\.\s|[a-zđ]\)\s|\|)")
CHAPTER = re.compile(r"^Chương [IVXLC]+$")
PAGE_NUMBER = re.compile(r"^\d{1,3}$")


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    command = argv[0] if argv else ""
    if command == "tt48":
        return build_tt48()
    if command == "skyjoy":
        return asyncio.run(format_skyjoy())
    print(__doc__)
    return 1


# ── TT 48 ──────────────────────────────────────────────────────────────────────────────────────────────────────

def build_tt48() -> int:
    import pymupdf

    from app.services.data_pipeline.steps import number_check

    pdf = pymupdf.open(TT48_PDF)
    lines: list[str] = []
    for page_index in TT48_PAGES:
        lines += _page_lines(pdf[page_index])
    raw_text = "\n".join(pdf[page_index].get_text() for page_index in TT48_PAGES)
    body = _cut_chapters(lines)
    paragraphs = _join_paragraphs(body)
    text = TT48_TITLE + "\n\n" + _layout(paragraphs) + "\n"
    (CHUNG / "48_final.md").write_text(text, encoding="utf-8", newline="\n")

    table_lines = "\n".join(line for line in paragraphs if line.startswith("|"))
    raw_numbers = number_check.numbers(raw_text.replace("\n", " "), keep_markers=True)
    unmatched = sorted(number_check.numbers(table_lines, keep_markers=True) - raw_numbers)
    whole_unmatched = sorted(number_check.numbers(text, keep_markers=True) - raw_numbers)

    pages_dir = CHUNG / "48_pages"
    pages_dir.mkdir(exist_ok=True)
    png = pages_dir / "page_004.png"
    pdf[TT48_TABLE_PAGE].get_pixmap(matrix=pymupdf.Matrix(RENDER_ZOOM, RENDER_ZOOM)).save(png)
    _update_manifest()

    articles = [line.split(".")[0] for line in paragraphs if line.startswith("Điều ")]
    print(f"48_final.md: {len(text)} ký tự, {len(articles)} điều ({articles[0]} → {articles[-1]}), "
          f"{table_lines.count(chr(10)) + 1} dòng bảng")
    print(f"số trong bảng không có trong lớp chữ gốc: {unmatched or 'không có'}")
    print(f"số trong cả file không có trong lớp chữ gốc: {whole_unmatched or 'không có'}")
    print(f"PNG đối chiếu: {png}")
    return 0


def _page_lines(page) -> list[str]:
    """Chữ của 1 trang theo thứ tự đọc; vùng bảng thay bằng bảng Markdown (chữ lấy theo từng ô — get_text của cả
    bảng trả chữ vỡ "Ch uyế b")."""
    import pymupdf

    tables = page.find_tables().tables
    pieces: list[tuple[float, list[str]]] = []
    for block in page.get_text("blocks", sort=True):
        rect = pymupdf.Rect(block[:4])
        if any(rect.intersects(pymupdf.Rect(table.bbox)) for table in tables):
            continue
        pieces.append((rect.y0, [line.strip() for line in block[4].splitlines()]))
    for table in tables:
        pieces.append((table.bbox[1], _markdown_table(page, table)))
    lines = []
    for _, block_lines in sorted(pieces, key=lambda piece: piece[0]):
        lines += [line for line in block_lines if line and not PAGE_NUMBER.match(line)]
    return lines


def _markdown_table(page, table) -> list[str]:
    import pymupdf

    rows = []
    for row in table.rows:
        cells = [" ".join(page.get_text("text", clip=pymupdf.Rect(cell)).split()) if cell else "" for cell in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    header_rule = "|" + "|".join(" --- " for _ in table.rows[0].cells) + "|"
    return [rows[0], header_rule] + rows[1:]


def _cut_chapters(lines: list[str]) -> list[str]:
    """Từ dòng "Chương II" tới trước "Chương IV" — ranh giới điều đúng theo văn bản (Điều 4 → hết Điều 10)."""
    start = lines.index("Chương II")
    end = lines.index("Chương IV")
    return lines[start:end]


def _join_paragraphs(lines: list[str]) -> list[str]:
    """Ghép dòng PDF bị ngắt thành đoạn; "Chương II" + tên chương in hoa (có thể 2 dòng) → 1 dòng."""
    paragraphs: list[str] = []
    in_chapter_title = False
    for line in lines:
        if CHAPTER.match(line):
            paragraphs.append(line + ".")
            in_chapter_title = True
            continue
        if in_chapter_title and line.isupper():       # tên chương in hoa, có thể ngắt 2 dòng
            paragraphs[-1] += " " + line
            continue
        in_chapter_title = False
        if PARAGRAPH_START.match(line) or not paragraphs:
            paragraphs.append(line)
        else:
            paragraphs[-1] += " " + line
    return [paragraph.strip() for paragraph in paragraphs]


def _layout(paragraphs: list[str]) -> str:
    """Đoạn cách nhau 1 dòng trống (như 208_final.md); các dòng của cùng 1 bảng Markdown liền nhau."""
    out = ""
    for index, paragraph in enumerate(paragraphs):
        if index:
            both_table = paragraph.startswith("|") and paragraphs[index - 1].startswith("|")
            out += "\n" if both_table else "\n\n"
        out += paragraph
    return out


def _update_manifest() -> None:
    shutil.copyfile(MANIFEST, MANIFEST.with_suffix(".jsonl.bak"))
    rows = [json.loads(line) for line in MANIFEST.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        if row.get("so_hieu") == "48/2026/TT-BXD":
            row.update({"airline": "chung", "tier": 1, "ngay_hieu_luc": "2026-07-01", "source": "pdf_text",
                        "pham_vi": "Chương II–III, Điều 4–10", "pages": [page + 1 for page in TT48_PAGES],
                        "text_file": "data/kb/raw/chung/48_final.md",
                        "note": "lớp chữ PDF; bảng Điều 5 dựng lại theo toạ độ ô (PyMuPDF), số kiểm với lớp chữ "
                                "28/11/2026; không lấy phụ lục 48-bxd-kem.pdf"})
    MANIFEST.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8",
                        newline="\n")


# ── SkyJoy ─────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class PdfDoc:
    key: str
    file: str
    url: str
    title: str
    pages: range                      # chỉ số trang 0-based
    effective_from: str | None        # YYYY-MM-DD ghi trên văn bản
    note: str = ""
    stats: dict = field(default_factory=dict)


# Danh sách PDF lấy từ manual_manifest (dòng VJ, file .pdf) — KHÔNG ghi cứng / quét thư mục: lượt E0 đầu (28/11/2026)
# ghi cứng thêm Bản tổng hợp (2026-09-24_Consolidated.pdf, có trong raw/VJ do trang skyjoy terms-conditions link tới)
# dù người dùng đã gỡ nó khỏi manifest 26/11. Manifest không có tiêu đề / ngày hiệu lực → bảng dưới, theo tên file.
SKYJOY_DOC_INFO = {
    "data/kb/raw/VJ/c917b97ca8a8e6741459.pdf": (
        "skyjoy_tnc_v2_1", "Điều khoản và điều kiện Chương trình khách hàng thân thiết SkyJoy (phiên bản 2.1)",
        "2026-09-30"),
    "data/kb/raw/VJ/01660748c2ae85155e61.pdf": (
        "skyjoy_app_tnc_v1_5", "Điều khoản và điều kiện giao dịch chung ứng dụng SkyJoy (phiên bản 1.5)",
        "2024-08-06"),
}


def skyjoy_docs() -> list[PdfDoc]:
    """PDF SkyJoy trong manifest (mỗi file 1 lần — app v1.5 có 2 dòng, khác page_url); mọi trang của file."""
    import pymupdf

    docs, seen = [], set()
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        row = json.loads(line) if line.strip() else {}
        file = row.get("file", "")
        if row.get("airline") != "VJ" or not file.endswith(".pdf") or file in seen:
            continue
        seen.add(file)
        if file not in SKYJOY_DOC_INFO:
            raise SystemExit(f"PDF trong manifest chưa có tiêu đề / ngày hiệu lực ở SKYJOY_DOC_INFO: {file}")
        key, title, effective_from = SKYJOY_DOC_INFO[file]
        page_count = pymupdf.open(BACKEND / file).page_count
        docs.append(PdfDoc(key, file, row["url"], title, range(page_count), effective_from))
    return docs

VIETNAMESE_CHAR = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", re.I)
LETTER = re.compile(r"[A-Za-zÀ-ỹ]")
TOC_LINE = re.compile(r"\.{5,}\s*\d+\s*$")         # dòng mục lục "Phí và lệ phí ........ 31"
SHORT_LINE_WORDS = 3                               # dòng không dấu ≤ 3 từ: theo ngôn ngữ dòng trước (tên riêng)


DATA_TABLE_MIN_COLUMNS = 3               # bảng số liệu (tỉ lệ tích điểm); bảng 2 cột = mục lục, đọc như chữ
NUMBER_CELL = re.compile(r"^\d+(?:[.,]\d+)?$")
TABLE_LINE_PREFIX = "|"


def pdf_vietnamese_text(pdf, pages: range) -> str:
    """Chữ tiếng Việt của các trang: bảng số liệu → bảng Markdown dựng theo ô (lớp chữ cả trang làm rơi ô chỉ có
    số); số trang (dòng chỉ có số ở đầu / cuối trang) bỏ; còn lại lọc theo ngôn ngữ (vietnamese_lines)."""
    lines: list[str] = []
    for page_index in pages:
        lines += _pdf_page_lines(pdf[page_index])
    return "\n".join(vietnamese_lines(lines))


def _pdf_page_lines(page) -> list[str]:
    import pymupdf

    tables = [table for table in page.find_tables().tables if _is_data_table(page, table)]
    pieces: list[tuple[float, list[str]]] = []
    for block in page.get_text("blocks", sort=True):
        rect = pymupdf.Rect(block[:4])
        if any(rect.intersects(pymupdf.Rect(table.bbox)) for table in tables):
            continue
        pieces.append((rect.y0, [line.strip() for line in block[4].splitlines()]))
    for table in tables:
        pieces.append((table.bbox[1], _merged_markdown_table(page, table)))
    lines = [line for _, block_lines in sorted(pieces, key=lambda piece: piece[0]) for line in block_lines if line]
    while lines and PAGE_NUMBER.match(lines[0]):
        lines.pop(0)
    while lines and PAGE_NUMBER.match(lines[-1]):
        lines.pop()
    return lines


def _cell_grid(page, table) -> list[list[str]]:
    import pymupdf

    return [[" ".join(page.get_text("text", clip=pymupdf.Rect(cell)).split()) if cell else "" for cell in row.cells]
            for row in table.rows]


def _is_data_table(page, table) -> bool:
    grid = _cell_grid(page, table)
    has_number = any(NUMBER_CELL.match(cell) for row in grid for cell in row)
    return table.col_count >= DATA_TABLE_MIN_COLUMNS and has_number


def _merged_markdown_table(page, table) -> list[str]:
    """Ô gộp của Word → PyMuPDF trả cột / hàng rỗng: bỏ cột rỗng, gộp 2 cột kề nhau không hàng nào cùng có chữ,
    hàng nối tiếp (cột đầu rỗng, sau hàng tiêu đề) nối vào hàng trên."""
    grid = _cell_grid(page, table)
    columns = [index for index in range(len(grid[0])) if any(row[index] for row in grid)]
    grid = [[row[index] for index in columns] for row in grid]
    merged_rows = [grid[0]]
    for row in grid[1:]:
        if not row[0] and len(merged_rows) == 1:
            merged_rows[-1] = [f"{top} {cell}".strip() for top, cell in zip(merged_rows[-1], row)]
        else:
            merged_rows.append(row)
    index = 0
    while index + 1 < len(merged_rows[0]):
        if not any(row[index] and row[index + 1] for row in merged_rows):
            merged_rows = [row[:index] + [(row[index] + " " + row[index + 1]).strip()] + row[index + 2:]
                           for row in merged_rows]
        else:
            index += 1
    out = ["| " + " | ".join(merged_rows[0]) + " |", "|" + "|".join(" --- " for _ in merged_rows[0]) + "|"]
    return out + ["| " + " | ".join(row) + " |" for row in merged_rows[1:]]


def vietnamese_lines(lines: list[str]) -> list[str]:
    """Giữ dòng tiếng Việt của PDF song ngữ. Dòng có chữ có dấu → Việt; dòng chữ không dấu ≥ 4 từ → Anh; dòng
    ngắn không dấu (tên riêng "SkyJoy." cuối đoạn) → theo dòng TRƯỚC; dòng không có chữ (số mục "2.16.", "-")
    → theo dòng có chữ đứng SAU (số mục đứng trước đoạn của nó — theo dòng trước thì mất số mục sau đoạn Anh).
    Dòng bảng Markdown luôn giữ (tiêu đề cột song ngữ "Hạng Red Red Member" — không tách được theo dòng)."""
    lines = [line for line in lines if not TOC_LINE.search(line)]
    languages: list[str | None] = []
    previous = "vi"
    for line in lines:
        if line.startswith(TABLE_LINE_PREFIX):
            languages.append("table")
            continue
        if VIETNAMESE_CHAR.search(line):
            previous = "vi"
        elif LETTER.search(line) and len(line.split()) > SHORT_LINE_WORDS:
            previous = "en"
        elif not LETTER.search(line):
            languages.append(None)          # chưa biết — điền theo dòng sau
            continue
        languages.append(previous)
    following = "vi"
    for index in range(len(lines) - 1, -1, -1):
        if languages[index] is None:
            languages[index] = following
        elif languages[index] != "table":
            following = languages[index]
    return [line for line, language in zip(lines, languages) if language in ("vi", "table")]


async def format_skyjoy() -> int:
    """Format các PDF SkyJoy trong manifest; văn bản đã có <khoá>.format.json thì dùng lại (không gọi LLM lần 2).
    File của văn bản không còn trong manifest → chuyển vào pdf_docs/_excluded/ (E1 chỉ đọc pdf_docs/*.format.json)."""
    import pymupdf

    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps import formatter

    PDF_DOCS.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    docs = skyjoy_docs()
    _exclude_stale_outputs({doc_spec.key for doc_spec in docs})
    step = formatter.Formatter(None, PipelineOptions())
    for doc_spec in docs:
        pdf = pymupdf.open(BACKEND / doc_spec.file)
        raw = "\n".join(pdf[page_index].get_text() for page_index in doc_spec.pages)
        output = PDF_DOCS / f"{doc_spec.key}.format.json"
        if output.exists():
            record = json.loads(output.read_text(encoding="utf-8"))
            print(f"  {doc_spec.key}: dùng lại bản format đã có", flush=True)
        else:
            record = await _format_pdf(step, doc_spec, pdf)
            output.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        doc_spec.stats = _stats(record, len(raw))
        print(f"  {doc_spec.key}: {doc_spec.stats['sections']} section, issues {doc_spec.stats['issues']}, "
              f"${(doc_spec.stats['usage'] or {}).get('cost_usd', 0):.4f}", flush=True)
    _write_skyjoy_report(docs)
    return 0


async def _format_pdf(step, doc_spec: PdfDoc, pdf) -> dict:
    from app.services.data_pipeline.steps import formatter

    source = f"# {doc_spec.title}\n" + pdf_vietnamese_text(pdf, doc_spec.pages)
    (PDF_DOCS / f"{doc_spec.key}.extract.md").write_text(source, encoding="utf-8", newline="\n")
    url_row = SimpleNamespace(url=doc_spec.url, category="loyalty", airline=SimpleNamespace(code="VJ"))
    staging = SimpleNamespace(title=doc_spec.title, extracted_text=source)
    formatter.PAGE_USAGE.set([])
    doc, _ = await step._format_page(staging, url_row)          # noqa: SLF001 — đúng luồng format trang web
    doc["page_type"] = "loyalty"
    validation = {**formatter.validate(source, doc, doc_spec.title),
                  "usage": formatter.usage_summary(formatter.PAGE_USAGE.get() or [])}
    return {"key": doc_spec.key, "url": doc_spec.url, "file": doc_spec.file, "title": doc_spec.title,
            "pages": [doc_spec.pages.start + 1, doc_spec.pages.stop], "effective_from": doc_spec.effective_from,
            "note": doc_spec.note, "airline": "VJ", "tier": 3, "source": "pdf",
            "prompt_version": formatter.PROMPT_VERSION, "validation": validation, "formatted": doc}


def _exclude_stale_outputs(keys: set[str]) -> None:
    excluded = PDF_DOCS / "_excluded"
    for path in sorted(PDF_DOCS.glob("*.*")):
        key = path.name.split(".")[0]
        if path.is_file() and key not in keys:
            excluded.mkdir(exist_ok=True)
            path.replace(excluded / path.name)
            print(f"  chuyển ra _excluded/ (không còn trong manifest): {path.name}")


def _stats(record: dict, raw_chars: int) -> dict:
    validation = record["validation"]
    source_path = PDF_DOCS / f"{record['key']}.extract.md"
    return {"raw_chars": raw_chars, "vi_chars": len(source_path.read_text(encoding="utf-8")),
            "sections": len(record["formatted"].get("sections") or []), "issues": validation["issues"],
            "length_ratio": validation.get("length_ratio"), "extra": validation.get("numbers_extra"),
            "missing": validation.get("numbers_missing"), "usage": validation.get("usage")}


def _write_skyjoy_report(docs: list[PdfDoc]) -> None:
    lines = ["# E0 — PDF SkyJoy: trích chữ tiếng Việt → format v6.2 (28/11/2026)\n",
             "Chỉ PDF có trong manual_manifest (Bản tổng hợp đã gỡ 26/11 — không dùng).\n",
             "| Văn bản | Trang | Ký tự PDF (2 thứ tiếng) | Ký tự tiếng Việt | Section | Tỉ lệ dài | Lỗi | Chi phí |",
             "|---|---|---|---|---|---|---|---|"]
    total = 0.0
    for doc_spec in docs:
        stats = doc_spec.stats
        cost = (stats["usage"] or {}).get("cost_usd", 0) or 0
        total += cost
        lines.append(f"| {doc_spec.title} | {doc_spec.pages.start + 1}–{doc_spec.pages.stop} | {stats['raw_chars']} | "
                     f"{stats['vi_chars']} | {stats['sections']} | {stats['length_ratio']} | "
                     f"{', '.join(stats['issues']) or '—'} | ${cost:.4f} |")
    lines.append(f"\nTổng chi phí: ${total:.4f}\n\n## Số lệch (thừa: số trong bản format không có ở nguồn; thiếu: "
                 "số nội dung của nguồn không còn)\n")
    for doc_spec in docs:
        lines.append(f"### {doc_spec.key}\n- thừa: {doc_spec.stats['extra'] or '—'}\n- thiếu: "
                     f"{doc_spec.stats['missing'] or '—'}\n")
    (REPORT_DIR / "e0_skyjoy.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
