"""
scripts/knowledge_base/10_ocr_legal_decree.py — OCR Nghị định 208/2026/NĐ-CP (bản scan) các điều dùng cho chatbot, đối chiếu 2 bản.

    python -m scripts.knowledge_base.10_ocr_legal_decree render        # 1. PDF → PNG 300 dpi (208_pages/)
    python -m scripts.knowledge_base.10_ocr_legal_decree locate        # 2. OCR Tesseract mọi trang, dò trang của Điều 30–40, 52–53
    python -m scripts.knowledge_base.10_ocr_legal_decree gpt           # 3. VISION_MODEL chép nguyên văn ĐÚNG các trang đó (GỌI OPENAI THẬT)
    python -m scripts.knowledge_base.10_ocr_legal_decree diff          # 4. so 2 bản theo Điều / Khoản → diff_theo_dieu.md
    python -m scripts.knowledge_base.10_ocr_legal_decree assemble      # 5. ghép bản GPT (đã duyệt tay) → 208_final.md + ghi manifest

Tesseract: engine có sẵn trong PyMuPDF (không cần cài tesseract.exe), dữ liệu data/kb/tessdata/vie.traineddata (tessdata_best).
Không sửa chữ trong cả 2 bản: file diff chỉ ĐÁNH DẤU chỗ khác để người đọc so với ảnh.
Đọc: data/kb/raw/chung/208-ndcp.signed.pdf (không ghi đè). Ghi: data/kb/raw/chung/208_pages/, 208_ocr/, 208_final.md,
data/kb/crawl/manual_manifest.jsonl (dòng của NĐ 208). Không DB / Qdrant.
"""
import argparse
import base64
import difflib
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from scripts.knowledge_base import paths as kb_paths
from scripts.paths import BACKEND, DATA

CHUNG = DATA / "kb" / "raw" / "chung"
PDF = CHUNG / "208-ndcp.signed.pdf"
PAGES_DIR = CHUNG / "208_pages"
OCR_DIR = CHUNG / "208_ocr"
FINAL = CHUNG / "208_final.md"
DOCUMENT_NUMBER, EFFECTIVE_DATE = "208/2026/NĐ-CP", "2026-07-01"
TITLE = f"# Nghị định {DOCUMENT_NUMBER} về vận tải hàng không — Điều 30–40, 52–53"
# tiêu đề cấu trúc (Chương / Mục) đứng giữa 2 điều: hết điều trước, không thuộc điều sau
STRUCTURE = re.compile(r"^(Chương\s+[IVXLC]+|Mục\s+\d+)\s*$")
PAGE_NUMBER = re.compile(r"^\d{1,3}$")
TESSERACT = "tesseract"
# thư mục bản chép GPT (208_ocr/<tên>/): bản đã duyệt tay 26/11/2026 nằm ở đây — tên thư mục là dữ liệu, KHÔNG phải
# model đang dùng; đổi tên = phải dời thư mục dữ liệu (diff / assemble đọc từ đây)
GPT = "gpt-4.1-mini"
TESSDATA = DATA / "kb" / "tessdata"
DPI = 300
WANTED_RANGES = ((30, 40), (52, 53))
MAX_OUTPUT_TOKENS = 4000
# OCR hay nhầm dấu ở chữ "Điều"; số điều có thể dính dấu phẩy thay dấu chấm
ARTICLE = re.compile(r"^\W{0,3}[ĐD][iï][êềếệể]u\s+(\d{1,3})\s*[.,:]", re.I)
CLAUSE = re.compile(r"^(\d{1,2})\s*[.,]\s")
PROMPT = """Chép lại NGUYÊN VĂN toàn bộ chữ trong ảnh trang văn bản pháp luật tiếng Việt này.
- Giữ đúng từng dòng như trong ảnh (xuống dòng ở đâu thì xuống dòng ở đó).
- KHÔNG sửa chính tả, KHÔNG thêm, KHÔNG bớt, KHÔNG tóm tắt, KHÔNG diễn giải, KHÔNG dùng markdown.
- Giữ nguyên mọi con số, dấu câu, chữ hoa/thường. Chỗ không đọc được ghi [không đọc được].
Chỉ trả về nội dung chép lại."""


@dataclass
class Difference:
    page: int
    line: str                        # dòng của bản GPT, chỗ khác đặt trong ⟦…⟧
    tesseract: list[str] = field(default_factory=list)   # chữ tương ứng của bản Tesseract
    has_number: bool = False
    accent_only: bool = False        # bỏ dấu thì 2 bản giống nhau (Tesseract hay mất dấu: "chuyển" → "chuyên")

    @property
    def mark(self) -> str:
        if self.has_number:
            return "⚠ SỐ "
        return "" if self.accent_only else "✗ CHỮ "


@dataclass
class Section:
    article: int | None
    clause: int | None
    lines: int = 0
    differences: list[Difference] = field(default_factory=list)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m scripts.knowledge_base.10_ocr_legal_decree", description="OCR NĐ 208 và đối chiếu 2 bản")
    parser.add_argument("step", choices=["render", "locate", "gpt", "diff", "assemble"])
    step = parser.parse_args(argv).step
    {"render": render, "locate": locate, "gpt": gpt, "diff": diff, "assemble": assemble}[step]()
    return 0


# ── 1. render ─────────────────────────────────────────────────────────────────────────────────────────────────

def render() -> None:
    import pymupdf                                  # import trong hàm: --help / test không cần
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open(PDF)
    for number, page in enumerate(document, start=1):
        path = _png(number)
        if not path.exists():
            page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY).save(path)
    print(f"{len(document)} trang → {PAGES_DIR}")


def _png(number: int) -> Path:
    return PAGES_DIR / f"page_{number:03d}.png"


def _txt(engine: str, number: int) -> Path:
    return OCR_DIR / engine / f"page_{number:03d}.txt"


# ── 2. Tesseract + dò điều ────────────────────────────────────────────────────────────────────────────────────

def locate() -> None:
    texts = {}
    for path in sorted(PAGES_DIR.glob("page_*.png")):
        number = int(path.stem.split("_")[1])
        target = _txt(TESSERACT, number)
        if not target.exists():
            _write(target, tesseract_page(path))
        texts[number] = target.read_text(encoding="utf-8")
    starts = article_starts(texts)
    pages = wanted_pages(starts, len(texts))
    _write(OCR_DIR / "pages.json", json.dumps({"articles": starts, "pages": pages}, ensure_ascii=False, indent=1))
    missing = [article for first, last in WANTED_RANGES for article in range(first, last + 2) if article not in starts]
    print("Điều → trang:", {article: starts[article] for article in sorted(starts) if 29 <= article <= 55})
    print("Không thấy tiêu đề:", missing or "không")
    print(f"Trang cần OCR ({len(pages)}): {pages}")


def tesseract_page(path: Path) -> str:
    import pymupdf
    image = pymupdf.Pixmap(str(path))
    if image.colorspace.n == 1:                      # engine trả trang rỗng với ảnh xám → đổi sang RGB
        image = pymupdf.Pixmap(pymupdf.csRGB, image)
    # đường dẫn tương đối: engine C không mở được thư mục có dấu ("Khóa luận…") → chạy từ backend/
    ocr_pdf = image.pdfocr_tobytes(language="vie", tessdata=os.path.relpath(TESSDATA))
    return page_text(pymupdf.open("pdf", ocr_pdf)[0].get_text("rawdict"))


def page_text(rawdict: dict) -> str:
    """Ghép các span của 1 dòng bằng dấu cách: lớp chữ PDF do OCR sinh hay mất dấu cách sau chữ có dấu ("đểhành")."""
    lines = []
    for block in rawdict["blocks"]:
        for line in block.get("lines", []):
            words = ["".join(char["c"] for char in span["chars"]) for span in line["spans"]]
            text = " ".join(" ".join(words).split())
            if text:
                lines.append(text)
    return "\n".join(lines) + "\n"


def article_starts(texts: dict[int, str]) -> dict[int, int]:
    """Số điều → trang có tiêu đề "Điều N." ở đầu dòng. Chỉ nhận số tăng dần: "Điều 5 của Nghị định này" đầu dòng
    (câu bị ngắt xuống dòng) không phải tiêu đề."""
    starts: dict[int, int] = {}
    latest = 0
    for page in sorted(texts):
        for line in texts[page].splitlines():
            match = ARTICLE.match(line)
            if match and latest < int(match.group(1)) <= latest + 3:      # OCR có thể mất 1–2 tiêu đề
                latest = int(match.group(1))
                starts[latest] = page
    return starts


def wanted_pages(starts: dict[int, int], n_pages: int) -> list[int]:
    """Từ trang bắt đầu điều đầu tiên tới trang bắt đầu điều KẾ TIẾP điều cuối (điều cuối có thể tràn sang trang đó)."""
    pages: set[int] = set()
    for first, last in WANTED_RANGES:
        begin = next((starts[article] for article in range(first, last + 1) if article in starts), None)
        if begin is None:
            continue
        end = next((starts[article] for article in sorted(starts) if article > last), n_pages)
        pages.update(range(begin, end + 1))
    return sorted(pages)


def is_wanted(article: int | None) -> bool:
    return article is not None and any(first <= article <= last for first, last in WANTED_RANGES)


# ── 3. VISION_MODEL ───────────────────────────────────────────────────────────────────────────────────────────

def gpt() -> None:
    from openai import OpenAI

    from app.core import config                      # nạp .env (OPENAI_API_KEY)
    from app.services.data_pipeline.steps.image_reader import VISION_MODEL
    client = OpenAI(api_key=config.OPENAI_API_KEY, timeout=120, max_retries=2)
    usage_path = OCR_DIR / "usage.json"
    usage = json.loads(usage_path.read_text(encoding="utf-8")) if usage_path.exists() else {}
    for number in _pages():
        target = _txt(GPT, number)
        if target.exists():                          # chạy lại: không trả tiền 2 lần
            continue
        text, page_usage = transcribe(client, _png(number), VISION_MODEL)
        _write(target, text.strip() + "\n")
        usage[str(number)] = page_usage
        _write(usage_path, json.dumps(usage, indent=1))
        print(f"trang {number}: {page_usage}")
    print(f"{len(usage)} trang, chi phí ước tính {cost(usage, VISION_MODEL):.4f} USD")


def transcribe(client, path: Path, model: str) -> tuple[str, dict]:
    # import trong hàm: chỉ bước gpt cần (image_filter nạp PyMuPDF / PIL)
    from app.services.data_pipeline.steps.image_filter import request_options
    image = base64.b64encode(path.read_bytes()).decode()
    # request_options: model suy luận → reasoning_effort + max_completion_tokens (không gửi temperature 0 — API trả 400)
    response = client.chat.completions.create(
        **request_options(model, MAX_OUTPUT_TOKENS),
        messages=[{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}", "detail": "high"}}]}])
    choice = response.choices[0]
    if choice.finish_reason != "stop":
        raise RuntimeError(f"{path.name}: bản chép bị cắt ({choice.finish_reason})")
    return choice.message.content, {"in": response.usage.prompt_tokens, "out": response.usage.completion_tokens}


def cost(usage: dict, model: str) -> float:
    from app.core import llm_models              # import trong hàm: các bước khác không cần nạp app
    tokens_in = sum(page["in"] for page in usage.values())
    tokens_out = sum(page["out"] for page in usage.values())
    return llm_models.cost_usd(model, tokens_in, tokens_out)


def _pages() -> list[int]:
    return json.loads((OCR_DIR / "pages.json").read_text(encoding="utf-8"))["pages"]


# ── 4. đối chiếu ──────────────────────────────────────────────────────────────────────────────────────────────

def diff() -> None:
    pages = [(number, _txt(GPT, number).read_text(encoding="utf-8"), _txt(TESSERACT, number).read_text(encoding="utf-8"))
             for number in _pages()]
    sections = [section for section in compare_pages(pages) if is_wanted(section.article)]
    _write(OCR_DIR / "diff_theo_dieu.md", report(sections))
    for article in sorted({section.article for section in sections}):
        own = [section for section in sections if section.article == article]
        found = [item for section in own for item in section.differences]
        print(f"Điều {article}: {sum(section.lines for section in own)} dòng, {len(found)} dòng khác: "
              f"số {sum(item.has_number for item in found)}, "
              f"chữ {sum(not item.has_number and not item.accent_only for item in found)}, "
              f"chỉ dấu {sum(not item.has_number and item.accent_only for item in found)}")


def compare_pages(pages: list[tuple[int, str, str]]) -> list[Section]:
    """So từng trang theo CHUỖI TỪ (2 bản có thể xuống dòng khác nhau), gán chỗ khác vào dòng + Điều / Khoản của bản GPT.
    Điều mở ở trang trước kéo dài sang trang sau; trang không liền nhau → bắt đầu lại."""
    sections: list[Section] = []
    current = Section(None, None)
    previous_page = None
    for number, gpt_text, tesseract_text in pages:
        if previous_page is not None and number != previous_page + 1:
            current = Section(None, None)
        previous_page = number
        gpt_lines, other_lines = _content_lines(gpt_text), _content_lines(tesseract_text)
        differences = line_differences(number, gpt_lines, other_lines)
        for index, line in enumerate(gpt_lines):
            current = _section_of(line, current, sections)
            current.lines += 1
            if index in differences:
                current.differences.append(differences[index])
    return sections


def _section_of(line: str, current: Section, sections: list[Section]) -> Section:
    article, clause = ARTICLE.match(line), CLAUSE.match(line)
    if article and int(article.group(1)) > (current.article or 0):
        current = Section(int(article.group(1)), None)
    elif clause and current.article is not None and int(clause.group(1)) == (current.clause or 0) + 1:
        current = Section(current.article, int(clause.group(1)))
    if not any(section is current for section in sections):
        sections.append(current)
    return current


def _content_lines(text: str) -> list[str]:
    """Bỏ dòng trống và dòng chỉ có số trang / ký hiệu lẻ."""
    lines = [unicodedata.normalize("NFC", line).strip() for line in text.splitlines()]
    return [line for line in lines if sum(char.isalpha() for char in line) >= 2]


def line_differences(page: int, gpt_lines: list[str], other_lines: list[str]) -> dict[int, Difference]:
    """Chỉ số dòng GPT → chỗ khác. So từ đã chuẩn hoá (_comparable); chữ bản Tesseract thừa gán vào dòng ngay trước."""
    gpt_words = [(word, index) for index, line in enumerate(gpt_lines) for word in line.split()]
    other_words = [word for line in other_lines for word in line.split()]
    matcher = difflib.SequenceMatcher(None, [_comparable(word) for word, _ in gpt_words],
                                      [_comparable(word) for word in other_words], autojunk=False)
    changed: dict[int, set[int]] = {}                # dòng → vị trí từ khác
    other: dict[int, list[str]] = {}
    for kind, start, end, other_start, other_end in matcher.get_opcodes():
        if kind == "equal" or not gpt_words:
            continue
        first_line = gpt_words[min(start, len(gpt_words) - 1)][1] if start < end else gpt_words[max(start - 1, 0)][1]
        other.setdefault(first_line, []).append(" ".join(other_words[other_start:other_end]) or "(thiếu)")
        changed.setdefault(first_line, set())
        for position in range(start, end):
            changed.setdefault(gpt_words[position][1], set()).add(position)
    result = {}
    for index, positions in changed.items():
        marked = " ".join(f"⟦{word}⟧" if position in positions else word
                          for position, (word, line) in enumerate(gpt_words) if line == index)
        texts = other.get(index, [])
        changed_words = [gpt_words[position][0] for position in sorted(positions)]
        result[index] = Difference(page, marked.replace("⟧ ⟦", " "), texts,
                                   any(char.isdigit() for char in "".join(changed_words + texts)),
                                   _fold(changed_words) == _fold(texts))
    return result


def _comparable(word: str) -> str:
    """Bỏ khác biệt không phải chữ: kiểu nháy, gạch nối, dấu thanh đặt khác chỗ (hoà / hòa)."""
    word = unicodedata.normalize("NFC", word)
    for old, new in (("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'"), ("–", "-"), ("—", "-")):
        word = word.replace(old, new)
    # hoà / hòa: cùng chữ cái và cùng dấu, khác chỗ đặt dấu → sắp lại ký tự đã tách dấu thì giống nhau
    return "".join(sorted(unicodedata.normalize("NFD", word))) if word.isalpha() else word


def _fold(words: list[str]) -> str:
    """Bỏ dấu + dấu cách + dấu câu, chữ thường — để biết 2 bản chỉ khác dấu."""
    text = unicodedata.normalize("NFD", "".join(words).lower().replace("đ", "d").replace("(thiếu)", ""))
    return "".join(char for char in text if char.isalnum())


def report(sections: list[Section]) -> str:
    out = ["# NĐ 208/2026/NĐ-CP — chỗ 2 bản OCR khác nhau", "",
           "Dòng = bản GPT, chỗ khác trong ⟦…⟧; dòng dưới = chữ bản Tesseract. ⚠ SỐ = khác ở con số, ✗ CHỮ = khác chữ cái, không ký hiệu = chỉ khác "
           "dấu / dấu câu. Mở ảnh "
           "`208_pages/page_NNN.png` để quyết định bản đúng.", ""]
    for article in sorted({section.article for section in sections}):
        own = [section for section in sections if section.article == article]
        out.append(f"## Điều {article} — {sum(len(section.differences) for section in own)} / "
                   f"{sum(section.lines for section in own)} dòng khác")
        for section in own:
            if not section.differences:
                continue
            out.append(f"\n### Điều {article}" + (f" khoản {section.clause}" if section.clause else " (đầu điều)"))
            for item in section.differences:
                out.append(f"- {item.mark}[trang {item.page}] {item.line}")
                out.append(f"  - Tesseract: {' | '.join(item.tesseract) if item.tesseract else '(xem dòng trên)'}")
        out.append("")
    return "\n".join(out) + "\n"


# ── 5. ghép bản chính ─────────────────────────────────────────────────────────────────────────────────────────

def assemble() -> None:
    """Bản GPT (người dùng đã đối chiếu tay 26/11/2026, 0 lỗi) → 208_final.md; chữ giữ nguyên, chỉ bỏ số trang và phần
    ngoài các điều cần lấy."""
    pages = _pages()
    articles = wanted_articles([_txt(GPT, number).read_text(encoding="utf-8") for number in pages])
    _write(FINAL, TITLE + "\n\n" + "\n\n".join(articles.values()) + "\n")
    _update_manifest(pages)
    for number, text in articles.items():
        print(f"Điều {number}: {count_clauses(text)} khoản, {len(text)} ký tự")
    print(f"{len(articles)} điều → {FINAL} ({len(FINAL.read_text(encoding='utf-8'))} ký tự)")


def wanted_articles(page_texts: list[str]) -> dict[int, str]:
    """Số điều → nguyên văn điều đó (gồm dòng tiêu đề). Điều kết thúc ở tiêu đề điều kế tiếp hoặc tiêu đề Chương / Mục."""
    lines = [line.rstrip() for text in page_texts for line in text.splitlines() if not PAGE_NUMBER.match(line.strip())]
    articles: dict[int, list[str]] = {}
    current = None
    for line in lines:
        match = ARTICLE.match(line)
        if match:
            current = int(match.group(1))
        elif STRUCTURE.match(line.strip()):
            current = None
        if is_wanted(current):
            articles.setdefault(current, []).append(line)
    return {number: "\n".join(body).strip() for number, body in articles.items()}


def count_clauses(article: str) -> int:
    """Khoản = dòng "N. …" đánh số tăng dần từ 1 (dòng bị ngắt bắt đầu bằng số không tính)."""
    count = 0
    for line in article.splitlines():
        match = CLAUSE.match(line)
        if match and int(match.group(1)) == count + 1:
            count += 1
    return count


def _update_manifest(pages: list[int]) -> None:
    """Thay dòng NĐ 208 trong manual_manifest.jsonl (giữ các dòng khác)."""
    manifest = kb_paths.CRAWL_DIR / "manual_manifest.jsonl"
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    source = PDF.relative_to(BACKEND).as_posix()
    for row in rows:
        if row["file"] == source:
            row.update(airline="chung", tier=1, source="pdf_ocr", so_hieu=DOCUMENT_NUMBER, ngay_hieu_luc=EFFECTIVE_DATE,
                       pham_vi="Điều 30–40, 52–53", pages=pages, text_file=FINAL.relative_to(BACKEND).as_posix(),
                       ocr="GPT (đối chiếu Tesseract, duyệt tay 26/11/2026)", note="bản scan — đã OCR")
    manifest.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    os.environ.setdefault("OMP_THREAD_LIMIT", "2")   # crawl / server có thể đang chạy: OCR không chiếm hết CPU
    sys.exit(main())
