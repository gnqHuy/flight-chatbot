"""
scripts/knowledge_base/12_chunk_documents.py — giai đoạn E1 (28/11/2026, người dùng duyệt): chunk kho mới, KHÔNG gọi LLM, KHÔNG ghi DB.

    KB_DIR=data/kb python -m scripts.knowledge_base.12_chunk_documents

Nguồn: crawler_staging FORMATTED + URL đang bật (gồm trang duyệt tay; tiêu đề = staging.title; CHỈ ĐỌC DB);
PDF SkyJoy đã format (data/kb/raw/VJ/pdf_docs/*.format.json, scripts/knowledge_base/11_prepare_external_sources skyjoy); văn bản luật
*_final.md trong manual_manifest (chunk bằng code theo Điều / Khoản). Luật cắt / gộp / lọc: steps/chunk_v6.py.
Đếm token bằng tokenizer của AITeamVN/Vietnamese_Reranker (chỉ tokenizer, không nạp model).
Ghi: data/kb/chunks/e1_chunks.jsonl (chunk giữ), e1_dropped.jsonl (chunk bị lọc + luật);
data/kb_stats/2026-11-28/e1_chunks/ (stats.md, samples.md, dropped.md).
"""
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from functools import lru_cache

from scripts.paths import BACKEND, DATA

CHUNK_DIR = DATA / "kb" / "chunks"
REPORT_DIR = DATA / "kb_stats" / "2026-11-28" / "e1_chunks"
PDF_DOCS = DATA / "kb" / "raw" / "VJ" / "pdf_docs"
MANIFEST = DATA / "kb" / "crawl" / "manual_manifest.jsonl"
RERANKER = "AITeamVN/Vietnamese_Reranker"
SAMPLE_SEED = 20261128
SAMPLE_SIZE = 30
SAMPLE_QUOTA = {"faq": 5, "price": 5, "image": 4, "legal": 4, "pdf": 3}   # phần còn lại lấy ngẫu nhiên
MONEY = re.compile(r"\d[\d.,]*\s*(?:VND|VNĐ|đồng|USD|EUR|JPY|KRW|AUD|\$)", re.I)
TOKEN_BUCKETS = (100, 200, 300, 400, 450)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb")
        return 1
    from app.services.data_pipeline.steps import chunk_v6

    count_tokens = token_counter()
    today = date.today()
    previous = previous_run_counts()
    web, sources = web_pages()
    pdfs, pdf_sources = pdf_pages()
    sources.update(pdf_sources)
    pages = web + pdfs + legal_pages(count_tokens) + manual_faq_pages()
    nulled = null_unsourced_expiry(pages, sources)  # effective_to không có câu nguồn trong extract → null
    fare_cases = fix_fare_labels(pages, sources)    # nhãn hạng lệch mã hạng trong URL → bỏ khỏi path
    cleanup = clean_pages(pages)                    # dòng tên file, câu dẫn thừa FAQ VN
    cases = expiry_cases(pages, sources, today)      # trang "nghi" → extra["expiry_review"], chưa loại
    kept, dropped = [], []
    for page in pages:
        page_kept, page_dropped = chunk_v6.chunk_page(page, count_tokens, today)
        kept += page_kept
        dropped += page_dropped
    CHUNK_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    write_expired(cases, kept, dropped, nulled)
    write_fare_labels(fare_cases)
    write_fare_samples(kept)
    write_jsonl(CHUNK_DIR / "e1_chunks.jsonl", [asdict(chunk) for chunk in kept])
    write_jsonl(CHUNK_DIR / "e1_dropped.jsonl", [{**asdict(item.chunk), "rule": item.rule} for item in dropped])
    write_stats(pages, kept, dropped)
    write_samples(kept)
    write_dropped(dropped)
    over = [chunk for chunk in kept if chunk.tokens > chunk_v6.CHUNK_MAX_TOKENS]
    print(f"{len(pages)} tài liệu → {len(kept)} chunk giữ, {len(dropped)} bị lọc "
          f"{dict(Counter(item.rule for item in dropped))}; > {chunk_v6.CHUNK_MAX_TOKENS} token: {len(over)}")
    print(f"lần trước: {previous}")
    print(f"hết hạn: {sum(1 for case in cases if not case.suspect)} trang loại, "
          f"{sum(1 for case in cases if case.suspect)} trang nghi (chưa loại)")
    print(f"effective_to → null (không có câu nguồn): {len(nulled)} trang; nhãn hạng lệch: "
          f"{len(fare_cases)} trang ({sum(case.path_removed for case in fare_cases)} phần tử path bỏ); "
          f"dòng tên file bỏ: {cleanup.file_lines}; câu dẫn FAQ dọn: {cleanup.faq_echoes}")
    print(f"ghi {CHUNK_DIR} và {REPORT_DIR}")
    return 0


def token_counter():
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(RERANKER)

    @lru_cache(maxsize=200_000)
    def count(text: str) -> int:
        return len(tokenizer(text, add_special_tokens=True)["input_ids"])
    return count


# ── nguồn ──────────────────────────────────────────────────────────────────────────────────────────────────────

def web_pages():
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl
    from app.services.data_pipeline.steps import formatter

    query = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status == "FORMATTED").where(CrawlerUrl.is_active == True)  # noqa: E712
             .order_by(CrawlerUrl.id))
    with Session(engine) as session:
        rows = session.exec(query).all()
        missing_title = [url_row.url for staging, url_row in rows if not (staging.title or "").strip()]
        if missing_title:
            raise SystemExit(f"Thiếu staging.title: {missing_title[:5]}")
        pages = [_web_page(staging, url_row, formatter.PROMPT_VERSION) for staging, url_row in rows]
        sources = {url_row.url: staging.extracted_text or "" for staging, url_row in rows}
        return pages, sources


def _web_page(staging, url_row, prompt_version: str):
    from app.services.data_pipeline.steps.chunk_v6 import PageInput, SectionInput

    doc = staging.formatted
    sections = [SectionInput(list(section.get("path") or []), section.get("text") or "",
                             section.get("topic") or "other", section.get("source") or "text")
                for section in doc.get("sections") or []]
    return PageInput(doc_key=url_row.url, url=url_row.url, title=staging.title.strip(), summary=doc.get("summary") or "",
                     airline=url_row.airline.code, tier=url_row.tier, page_type=url_row.category,
                     prompt_version=prompt_version, sections=sections, effective_from=doc.get("effective_date"),
                     effective_to=doc.get("valid_until"), url_id=url_row.id, scope=doc.get("scope") or "unknown")


def pdf_pages():
    from app.services.data_pipeline.steps.chunk_v6 import PageInput, SectionInput

    pages, sources = [], {}
    for path in sorted(PDF_DOCS.glob("*.format.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        doc = record["formatted"]
        extract_path = PDF_DOCS / f"{record['key']}.extract.md"
        sources[record["key"]] = extract_path.read_text(encoding="utf-8") if extract_path.exists() else ""
        sections = [SectionInput(list(section.get("path") or []), section.get("text") or "",
                                 section.get("topic") or "other", "pdf") for section in doc.get("sections") or []]
        pages.append(PageInput(doc_key=record["key"], url=record["url"], title=record["title"],
                               summary=doc.get("summary") or "", airline=record["airline"], tier=record["tier"],
                               page_type=doc.get("page_type") or "loyalty", prompt_version=record["prompt_version"],
                               sections=sections, effective_from=record.get("effective_from"),
                               effective_to=doc.get("valid_until"), scope=doc.get("scope") or "unknown",
                               extra={"pdf_file": record["file"], "pdf_pages": record["pages"]}))
    return pages, sources


MANUAL_FAQ_PROMPT = "manual-faq"     # prompt_version của FAQ chép tay: Hỏi / Đáp tách bằng code, không qua LLM format


def manual_faq_pages():
    """FAQ chép tay VN (manifest source = manual_faq, file vn_faq.json do scripts/knowledge_base/restore_vn_faq compare dựng): mỗi nhóm
    1 tài liệu (URL support/faq#<anchor>, tiêu đề / category / tầng như v1), mỗi cặp Hỏi–Đáp 1 section (chunk_v6
    không gộp cặp Hỏi–Đáp → mỗi cặp 1 chunk, câu trả lời dài cắt theo dòng, mọi phần mang đủ header)."""
    from app.services.data_pipeline.steps.chunk_v6 import PageInput, SectionInput

    pages = []
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        row = json.loads(line) if line.strip() else {}
        if row.get("source") != "manual_faq":
            continue
        records = json.loads((BACKEND / row["file"]).read_text(encoding="utf-8"))
        by_anchor: dict[str, list[dict]] = {}
        for record in records:
            by_anchor.setdefault(record["anchor"], []).append(record)
        for anchor, items in by_anchor.items():
            first = items[0]
            sections = [SectionInput([item["question"]], f"Hỏi: {item['question']}\nĐáp: {item['answer']}",
                                     item["topic"], "manual_faq") for item in items]
            pages.append(PageInput(doc_key=first["url"], url=first["url"], title=first["title"],
                                   summary=f"Câu hỏi thường gặp của Vietnam Airlines về {first['group']}.",
                                   airline=row["airline"], tier=first["tier"], page_type=first["category"],
                                   prompt_version=MANUAL_FAQ_PROMPT, sections=sections))
    return pages


# ── dọn nội dung trước khi chunk ───────────────────────────────────────────────────────────────────────────────

# 45 trang fare-types VN: dòng nhãn hạng dưới H1 (tab "PHỔ THÔNG ĐẶC BIỆT" / "THƯƠNG GIA"…) nhiều khi lệch hạng của
# trang (mã eco / pre / buz trong URL) — LLM đưa nhãn vào path → header chunk ghi sai hạng (duyệt E3 28/11/2026)
CLASS_LABELS = {"phổ thông", "phổ thông đặc biệt", "thương gia"}
LABEL_PREFIX = re.compile(r"^(#+\s*)?(hạng\s+)?", re.I)
LABEL_SCAN_LINES = 6                 # dòng nhãn nằm ngay dưới H1


@dataclass
class FareLabelCase:
    url: str
    cabin: str                       # hạng theo URL
    label_lines: list[str]           # dòng nhãn lệch trong extract (ngay dưới H1)
    path_removed: int                # số phần tử path đã bỏ


def _class_label(text: str) -> str | None:
    label = LABEL_PREFIX.sub("", text.strip()).strip().lower()
    return label if label in CLASS_LABELS else None


def fix_fare_labels(pages, sources: dict[str, str]) -> list[FareLabelCase]:
    from app.services.data_pipeline.airlines import vn

    cases = []
    for page in pages:
        match = vn.FARE_TYPE.search(page.url)
        if not match:
            continue
        cabin = vn.FARE_CABINS[match.group("cabin").lower()].lower()
        head = sources.get(page.doc_key, "").splitlines()[1:LABEL_SCAN_LINES + 1]
        label_lines = [line.strip() for line in head if _class_label(line) not in (None, cabin)]
        removed = 0
        for section in page.sections:
            kept = [name for name in section.path if _class_label(name) in (None, cabin)]
            removed += len(section.path) - len(kept)
            section.path = kept
        if label_lines or removed:
            cases.append(FareLabelCase(page.url, cabin, label_lines, removed))
    return cases


def clean_pages(pages):
    """Dòng chỉ là tên file + câu dẫn thừa FAQ (chunk_v6.clean_section_text) — trang web và PDF, không đụng luật."""
    from app.services.data_pipeline.steps import chunk_v6

    stats = chunk_v6.CleanupStats()
    for page in pages:
        if page.airline == "chung":
            continue
        for section in page.sections:
            section.text = chunk_v6.clean_section_text(section.text, stats)
    return stats


def write_fare_labels(cases: list[FareLabelCase]) -> None:
    lines = [f"# Trang fare-types có nhãn hạng lệch mã hạng trong URL ({len(cases)} trang)\n",
             "Nhãn lệch bỏ khỏi path / header chunk; nội dung khác không sửa.\n",
             "| URL | Hạng theo URL | Dòng nhãn lệch dưới H1 | Phần tử path đã bỏ |", "|---|---|---|---|"]
    for case in cases:
        lines.append(f"| {case.url} | {case.cabin} | {'; '.join(case.label_lines) or '—'} | {case.path_removed} |")
    (REPORT_DIR / "fare_labels.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── hết hạn ────────────────────────────────────────────────────────────────────────────────────────────────────

# câu nguồn chứa ngày hết hạn nói về 1 mục nhỏ (khuyến mãi, thực đơn theo mùa…) chứ không phải cả trang → "nghi"
SMALL_ITEM = re.compile(r"khuyến mãi|ưu đãi|chương trình|thực đơn|menu|theo mùa|giảm giá|voucher|mã giảm|quà tặng",
                        re.I)
WHOLE_PAGE_TYPES = {"notice"}       # thông báo: cả trang có thời hạn → ngày hết hạn là của cả trang
# người dùng duyệt E3 (28/11/2026): loại vì hết hạn — giai đoạn hỗ trợ hành lý 05/05–05/06/2025; thực đơn mùa sen
EXPIRED_APPROVED = {"help-desk/common-topics/new-hand-baggage/support-measures",
                    "savor-the-lotus-elevating-Vietnamese-culinary-delights-above-the-clouds"}
# giữ, effective_to = null, đánh dấu expiry_review để người dùng đọc lại
EXPIRY_REVIEW = {"thong-bao-tinh-hinh-hanh-ly-tai-ga-quoc-te-san-bay-quoc-te-noi-bai-1697786515197"}


@dataclass
class ExpiryCase:
    doc_key: str
    url: str
    page_type: str
    effective_from: str | None
    effective_to: str
    source_lines: list[str]
    suspect: bool
    reason: str


def expiry_cases(pages, sources: dict[str, str], today: date) -> list[ExpiryCase]:
    """Trang có effective_to < hôm nay: tìm câu extract chứa ngày đó (LLM lấy ngày từ đâu); "nghi" khi trang không
    phải thông báo, câu nguồn nói về mục nhỏ, hoặc không tìm thấy câu nguồn → đánh dấu expiry_review (CHƯA loại)."""
    cases = []
    for page in pages:
        if not page.effective_to or page.effective_to >= today.isoformat():
            continue
        lines = date_lines(sources.get(page.doc_key, ""), page.effective_to)
        if _url_in(page.url, EXPIRED_APPROVED):
            suspect, reason = False, "người dùng duyệt loại (E3, 28/11/2026)"
        elif not lines:
            suspect, reason = True, "không thấy ngày trong extract"
        elif any(SMALL_ITEM.search(line) for line in lines):
            suspect, reason = True, "câu nguồn nói về mục nhỏ (khuyến mãi / thực đơn / chương trình…)"
        elif page.page_type not in WHOLE_PAGE_TYPES:
            suspect, reason = True, f"loại trang {page.page_type} — không phải thông báo có thời hạn"
        else:
            suspect, reason = False, "thông báo có thời hạn — ngày của cả trang"
        if suspect:
            page.extra["expiry_review"] = True
        cases.append(ExpiryCase(page.doc_key, page.url, page.page_type, page.effective_from, page.effective_to,
                                lines, suspect, reason))
    return cases


def _url_in(url: str, suffixes: set[str]) -> bool:
    return any(url.endswith(suffix) for suffix in suffixes)


def null_unsourced_expiry(pages, sources: dict[str, str]) -> list[tuple[str, str]]:
    """Luật chung (duyệt E3 28/11/2026): effective_to mà extract không có câu nào chứa ngày đó → null (LLM tự tính,
    vd Nội Bài 29/05 = ngày thông báo + 30 ngày). Trang EXPIRY_REVIEW → extra["expiry_review"] để người đọc lại."""
    nulled = []
    for page in pages:
        if page.effective_to and not date_lines(sources.get(page.doc_key, ""), page.effective_to):
            nulled.append((page.url, page.effective_to))
            page.effective_to = None
        if _url_in(page.url, EXPIRY_REVIEW):
            page.extra["expiry_review"] = True
    return nulled


def date_lines(text: str, iso_date: str) -> list[str]:
    year, month, day = (int(part) for part in iso_date.split("-"))
    patterns = [rf"\b0?{day}[/.-]0?{month}[/.-]{year}\b", rf"\b{year}-{month:02d}-{day:02d}\b",
                rf"ngày\s+0?{day}\s+tháng\s+0?{month}\s+năm\s+{year}", rf"\b0?{day}/0?{month}\b(?!/\d)"]
    found = []
    for line in text.splitlines():
        if any(re.search(pattern, line, re.I) for pattern in patterns):
            found.append(line.strip()[:300])
    return found[:5]


def write_expired(cases: list[ExpiryCase], kept, dropped, nulled: list[tuple[str, str]]) -> None:
    chunk_counts = Counter(chunk.doc_key for chunk in kept) + Counter(item.chunk.doc_key for item in dropped)
    lines = ["# Trang hết hạn ở E1 (effective_to < hôm nay)\n",
             "\"nghi\": ngày hết hạn có thể là của 1 mục nhỏ, không phải cả trang → CHƯA loại (payload "
             "extra.expiry_review = true), chờ người duyệt. \"loại\": chunk của trang vào e1_dropped (expired).\n",
             "| Trạng thái | URL | Loại trang | effective_from | effective_to | Số chunk | Lý do |",
             "|---|---|---|---|---|---|---|"]
    for case in cases:
        status = "nghi — CHƯA loại" if case.suspect else "loại"
        lines.append(f"| {status} | {case.url} | {case.page_type} | {case.effective_from or '—'} | "
                     f"{case.effective_to} | {chunk_counts[case.doc_key]} | {case.reason} |")
    lines.append("\n## Câu nguồn trong extract (LLM lấy ngày hết hạn từ đây)\n")
    for case in cases:
        lines.append(f"### {case.url}\n")
        lines += [f"- {line}" for line in case.source_lines] or ["- (không thấy ngày trong extract)"]
        lines.append("")
    lines.append(f"\n## effective_to → null vì extract không có câu chứa ngày đó ({len(nulled)} trang)\n")
    lines += [f"- {url} (LLM ghi {old})" for url, old in nulled]
    review = sorted({chunk.url for chunk in kept if chunk.extra.get("expiry_review")})
    lines.append(f"\n## Giữ, chờ người dùng đọc (expiry_review) — {len(review)} trang\n")
    lines += [f"- {url}" for url in review]
    (REPORT_DIR / "expired.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def previous_run_counts() -> dict:
    """Số chunk giữ / bị lọc theo luật của lần chạy E1 trước (đọc file cũ trước khi ghi đè)."""
    kept_path, dropped_path = CHUNK_DIR / "e1_chunks.jsonl", CHUNK_DIR / "e1_dropped.jsonl"
    if not kept_path.exists():
        return {}
    kept = sum(1 for _ in open(kept_path, encoding="utf-8"))
    rules = Counter(json.loads(line)["rule"] for line in open(dropped_path, encoding="utf-8"))
    return {"kept": kept, **rules}


def write_fare_samples(kept) -> None:
    """10 chunk mẫu trang điều kiện giá vé sau khi gộp (ưu tiên chunk gộp nhiều topic)."""
    fare = [chunk for chunk in kept if chunk.title.startswith("Điều kiện giá vé") and chunk.merged_paths]
    mixed = [chunk for chunk in fare if len(chunk.topics) > 1]
    rng = random.Random(SAMPLE_SEED)
    chosen = rng.sample(mixed, min(7, len(mixed)))
    rest = [chunk for chunk in fare if chunk not in chosen]
    chosen += rng.sample(rest, min(10 - len(chosen), len(rest)))
    lines = [f"# 10 chunk mẫu trang điều kiện giá vé sau khi gộp (seed {SAMPLE_SEED})\n",
             f"Trang điều kiện giá vé: {len(fare)} chunk gộp, {len(mixed)} chunk gộp nhiều topic.\n"]
    for number, chunk in enumerate(chosen, start=1):
        lines.append(f"## {number}. topic {chunk.topic} · topics {chunk.topics} · {chunk.tokens} token · "
                     f"{chunk.words} từ · gộp {len(chunk.merged_paths)} section")
        lines.append(f"{chunk.url}\n\n```\n{chunk.header}\n{chunk.content}\n```\n")
    (REPORT_DIR / "fare_samples.md").write_text("\n".join(lines), encoding="utf-8")


def legal_pages(count_tokens):
    from app.services.data_pipeline.steps import chunk_v6

    pages = []
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        row = json.loads(line) if line.strip() else {}
        if row.get("airline") != "chung" or not row.get("text_file"):
            continue
        markdown = (BACKEND / row["text_file"]).read_text(encoding="utf-8")
        doc_key = "legal:" + row["so_hieu"]
        pages.append(chunk_v6.legal_page(markdown, doc_key, row["url"], row["so_hieu"], row["ngay_hieu_luc"],
                                         count_tokens))
    return pages


# ── báo cáo ────────────────────────────────────────────────────────────────────────────────────────────────────

def write_jsonl(path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def kind_of(chunk) -> str:
    if chunk.source == "legal":
        return "legal"
    if chunk.source == "pdf":
        return "pdf"
    if chunk.content.startswith("Hỏi:"):
        return "faq"
    if chunk.source == "image":
        return "image"
    if "\n|" in "\n" + chunk.content or MONEY.search(chunk.content):
        return "price"
    return "text"


def write_stats(pages, kept, dropped) -> None:
    lines = [f"# E1 — chunk kho mới ({date.today().isoformat()})\n",
             f"- Tài liệu: {len(pages)} (web {sum(1 for page in pages if page.url_id is not None)}, "
             f"PDF SkyJoy {sum(1 for page in pages if 'pdf_file' in page.extra)}, luật "
             f"{sum(1 for page in pages if page.airline == 'chung')})",
             f"- Chunk giữ: {len(kept)} — gộp ≥ 2 section: {sum(1 for chunk in kept if chunk.merged_paths)}, phần của "
             f"section bị cắt: {sum(1 for chunk in kept if chunk.part)}",
             f"- Chunk bị lọc: {len(dropped)} — {dict(Counter(item.rule for item in dropped))}\n",
             "## Số chunk theo hãng × tầng × topic\n"]
    by_airline_tier = defaultdict(Counter)
    for chunk in kept:
        by_airline_tier[(chunk.airline, chunk.tier)][chunk.topic] += 1
    topics = sorted({chunk.topic for chunk in kept})
    lines.append("| Hãng | Tầng | Tổng | " + " | ".join(topics) + " |")
    lines.append("|---|---|---|" + "---|" * len(topics))
    for (airline, tier), counter in sorted(by_airline_tier.items(), key=lambda item: (item[0][0], item[0][1] or 9)):
        lines.append(f"| {airline} | {tier} | {sum(counter.values())} | "
                     + " | ".join(str(counter.get(topic, "")) for topic in topics) + " |")
    lines.append("\n## Loại chunk\n")
    lines.append(", ".join(f"{kind}: {count}" for kind, count in Counter(kind_of(chunk) for chunk in kept).most_common()))
    tokens = sorted(chunk.tokens for chunk in kept)
    lines.append("\n## Phân bố token (header + nội dung, tokenizer reranker)\n")
    lines.append(f"min {tokens[0]} · p10 {_pct(tokens, 10)} · p50 {_pct(tokens, 50)} · p90 {_pct(tokens, 90)} · "
                 f"max {tokens[-1]} · trung bình {sum(tokens) // len(tokens)}\n")
    lines.append("| Khoảng token | Số chunk |\n|---|---|")
    low = 0
    for high in TOKEN_BUCKETS:
        lines.append(f"| {low}–{high} | {sum(1 for value in tokens if low < value <= high)} |")
        low = high
    lines.append(f"| > {TOKEN_BUCKETS[-1]} | {sum(1 for value in tokens if value > TOKEN_BUCKETS[-1])} |")
    (REPORT_DIR / "stats.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _pct(values: list[int], percent: int) -> int:
    return values[min(len(values) - 1, len(values) * percent // 100)]


def write_samples(kept) -> None:
    rng = random.Random(SAMPLE_SEED)
    by_kind = defaultdict(list)
    for chunk in kept:
        by_kind[kind_of(chunk)].append(chunk)
    chosen = []
    for kind, quota in SAMPLE_QUOTA.items():
        pool = by_kind.get(kind, [])
        chosen += rng.sample(pool, min(quota, len(pool)))
    rest = [chunk for chunk in kept if chunk not in chosen]
    chosen += rng.sample(rest, SAMPLE_SIZE - len(chosen))
    lines = [f"# 30 chunk mẫu (seed {SAMPLE_SEED}; đủ loại: FAQ, bảng / giá, ảnh, PDF, văn bản luật)\n"]
    for number, chunk in enumerate(chosen, start=1):
        lines.append(f"## {number}. [{kind_of(chunk)}] {chunk.airline} tầng {chunk.tier} · {chunk.topic} · "
                     f"{chunk.tokens} token · {chunk.words} từ"
                     + (f" · gộp {len(chunk.merged_paths)} section" if chunk.merged_paths else "")
                     + (f" · phần {chunk.part[0]}/{chunk.part[1]}" if chunk.part else ""))
        lines.append(f"{chunk.url}\n\n```\n{chunk.header}\n{chunk.content}\n```\n")
    (REPORT_DIR / "samples.md").write_text("\n".join(lines), encoding="utf-8")


def write_dropped(dropped) -> None:
    lines = ["# Chunk bị lọc ở E1\n", "| Luật | Số chunk |", "|---|---|"]
    for rule, count in Counter(item.rule for item in dropped).most_common():
        lines.append(f"| {rule} | {count} |")
    for rule in ("expired", "advert", "too_short"):
        items = [item for item in dropped if item.rule == rule]
        if not items:
            continue
        lines.append(f"\n## {rule} ({len(items)})\n")
        lines.append("| Hãng | Tầng | URL | Header | Nội dung | Từ |")
        lines.append("|---|---|---|---|---|---|")
        for item in items:
            chunk = item.chunk
            content = chunk.content.replace("\n", " / ").replace("|", "\\|")[:160]
            lines.append(f"| {chunk.airline} | {chunk.tier} | {chunk.url} | {chunk.header.replace('|', '/')} | "
                         f"{content} | {chunk.words} |")
    (REPORT_DIR / "dropped.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
