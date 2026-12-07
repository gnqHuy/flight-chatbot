"""
scripts/knowledge_base/extract_dry_run_reports/report_title_and_table_changes.py — báo cáo chạy thử extract D1b (gọi từ scripts/knowledge_base/05_dry_run_extract run).

Ghi vào d1b_dryrun/: pages/<HÃNG>/<tên>.md (extract mới từng trang, cùng định dạng D1), summary.md gồm: số trang thay
đổi so với d1_dryrun, bảng tiêu đề đã đổi (đủ, không cắt chữ), "tiêu đề cần xem", bước 5 (cắt FAQ help-desk theo bài),
C (bảng: câu / ô / số liệu + 5 hàng đầu trước / sau), D (link nội dung của trang HUB có trong danh sách URL không).
Đọc thêm: HTML gốc (mục D), final_urls / dropped_urls. Không DB, không LLM.
"""
import difflib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from scripts.knowledge_base.extract_dry_run_reports import report_pages_and_repeats
from scripts.knowledge_base import url_discovery_rules as rules
from scripts.knowledge_base import paths

SIMILAR_PAGES = 0.70
HELP_DESK = "/help-desk/common-topics/"
TABLE_PAGES = ["tong-hop-uu-dai-hoi-vien", "Dieu-kien-su-dung-ma-uu-dai", "fare-rules-from-other-international"]
TABLE_ROWS_SHOWN = 5
NUMBER = re.compile(r"\d[\d.,]*\d|\d")
DOC_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|svg|webp|mp3|mp4)(?=$|[?#])", re.I)
SPECIAL_FARES = "cac-loai-gia-ve-dac-biet"


def write_all(results: list, baseline: dict[str, dict], d1_pages: Path, out: Path, faq_report: dict) -> None:
    """faq_report: nhóm → {"placements", "lost", "before", "after"} (05_dry_run_extract.cut_faq)."""
    report_pages_and_repeats._write_pages(results, out / "pages")
    d1 = read_d1_pages(d1_pages)
    sections = [_changed_vs_d1(results, d1), _title_table(results), _title_review(results), _faq_section(results, faq_report),
                _tables_section(results, baseline), _hub_links_section(results)]
    (out / "summary.md").write_text("# Chạy thử extract D1b (26/11/2026)\n\n" + "\n\n".join(sections) + "\n",
                                    encoding="utf-8")
    print(f"{len(results)} trang → {out}")


# ── so với D1 ─────────────────────────────────────────────────────────────────────────────────────────────────

def read_d1_pages(folder: Path) -> dict[str, dict]:
    """url → {title, reason, text} từ pages/*.md của D1 (dòng đầu là chú thích, dòng 2 "# tiêu đề", rồi 1 dòng trống)."""
    pages = {}
    for path in folder.glob("*/*.md"):
        head, title_line, _, text = path.read_text(encoding="utf-8").split("\n", 3)
        url = re.search(r"url: (\S+)", head).group(1)
        reason = re.search(r"lý do bỏ: (\S+)", head).group(1)
        pages[url] = {"title": title_line[2:], "reason": None if reason == "-" else reason, "text": text.rstrip("\n")}
    return pages


def _changed_vs_d1(results: list, d1: dict[str, dict]) -> str:
    counts = Counter()
    for result in results:
        old = d1.get(result.url)
        if old is None:
            counts["không có ở D1"] += 1
            continue
        changed = [name for name, differs in (("chữ", old["text"] != result.text), ("tiêu đề", old["title"] != result.title),
                                              ("lý do bỏ", old["reason"] != result.reason)) if differs]
        counts["thay đổi" if changed else "không đổi"] += 1
        for name in changed:
            counts[f"  đổi {name}"] += 1
    removed = sorted(set(d1) - {result.url for result in results})
    reasons_before = Counter(page["reason"] or "giữ" for url, page in d1.items() if url not in removed)
    reasons_after = Counter(result.reason or "giữ" for result in results)
    lines = [f"- {name}: {count}" for name, count in sorted(counts.items(), key=lambda item: item[0].startswith(" "))]
    lines += [f"- bỏ khỏi danh sách URL (không chạy): {len(removed)} — " + ", ".join(url.split('/vi/')[-1] for url in removed)]
    lines += ["", "| Lý do | D1 | D1b |", "|---|---|---|"]
    lines += [f"| {reason} | {reasons_before[reason]} | {reasons_after[reason]} |"
              for reason in sorted(set(reasons_before) | set(reasons_after))]
    return f"## Số trang thay đổi so với d1_dryrun ({len(results)} trang)\n\n" + "\n".join(lines)


# ── tiêu đề ───────────────────────────────────────────────────────────────────────────────────────────────────

def _title_table(results: list) -> str:
    # import trong hàm: chỉ cần clean_title (nạp extractor nặng hơn khi chỉ đọc báo cáo)
    from app.services.data_pipeline.steps.extractor import clean_title
    renamed, trimmed = [], []
    for result in results:
        if result.title == result.old_title:
            continue
        row = (f"| {result.code} | {_cell(result.url.split('/vi/')[-1])} | {_cell(result.old_title)} | "
               f"{_cell(result.title)} | {result.title_source} |")
        (trimmed if clean_title(result.old_title) == result.title else renamed).append(row)
    head = "| Hãng | URL | Cũ | Mới | Nguồn |\n|---|---|---|---|---|\n"
    return (f"## Tiêu đề đã đổi ({len(renamed) + len(trimmed)} / {len(results)} trang)\n\n"
            "Cũ = title trong final_urls (H1 lúc discover, không có thì <title>). Nguồn: h1 | breadcrumb | known (tiêu đề "
            "cũ) | title_tag | heading (tiêu đề mục đầu) | first_line (dòng đầu nội dung).\n\n"
            f"### Đổi chữ ({len(renamed)})\n\n" + head + "\n".join(renamed) +
            f"\n\n### Chỉ bỏ câu chung của website (\"Vietnam Airlines |\", \"| Bông Sen Vàng\"…) ({len(trimmed)})\n\n"
            + head + "\n".join(trimmed))


def _title_review(results: list) -> str:
    rows = [f"| {result.code} | {_cell(result.url.split('/vi/')[-1])} | {_cell(result.title)} | {_cell(result.title_review)} |"
            for result in results if result.title_review]
    return (f"## Tiêu đề cần xem ({len(rows)})\n\n| Hãng | URL | Tiêu đề dùng | Lý do |\n|---|---|---|---|\n"
            + "\n".join(rows))


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


# ── bước 5: FAQ help-desk ─────────────────────────────────────────────────────────────────────────────────────

def _faq_section(results: list, report: dict) -> str:
    rules = Counter(placement.rule for group in report.values() for placement in group["placements"])
    lines = [f"Nhóm: {len(report)}; câu hỏi dùng chung (≥ 2 trang): {sum(rules.values())} — "
             f"bỏ hẳn vì bài nhà đã chứa trọn {rules['covered']}, giữ ở trang có bài chứa ≥ 1/2 câu trả lời "
             f"{rules['containment']}, giữ ở trang có tiêu đề gần nhất {rules['title']}, không có trang riêng "
             f"{rules['no_own_page']}. Câu hỏi chỉ ở 1 trang (FAQ riêng của trang) giữ nguyên.", ""]
    lines += ["| Nhóm | Trang | Câu hỏi dùng chung | Đoạn câu mất (phải 0) | Câu hỏi ở > 1 URL sau cắt (phải 0) |",
              "|---|---|---|---|---|"]
    orphans, moved = [], []
    for key, group in sorted(report.items()):
        lines.append(f"| {key} | {len(group['before'])} | {len(group['placements'])} | {len(group['lost'])} | "
                     f"{len(_multi_url_questions(group['after']))} |")
        for placement in group["placements"]:
            if placement.rule == "no_own_page":
                orphans.append(f"- [{key}] «{placement.question}» — có ở {len(placement.pages)} trang, giữ ở "
                               f"{_tail(placement.home)}")
            elif placement.home and placement.home not in placement.pages:
                moved.append(f"- [{key}] «{placement.question}» → {_tail(placement.home)} (trang nhà không có câu hỏi "
                             "này trong accordion; bài chứa một phần câu trả lời)")
    lines += ["", f"### Bài không có trang riêng — giữ ở 1 trang ({len(orphans)})", ""] + (orphans or ["(không có)"])
    lines += ["", f"### Câu hỏi chuyển sang trang nhà ({len(moved)})", ""] + (moved or ["(không có)"])
    lines += ["", "### Nơi giữ từng câu hỏi dùng chung", ""]
    for key, group in sorted(report.items()):
        for placement in group["placements"]:
            where = f"bỏ (bài {_tail(placement.covered_by)} đã chứa trọn)" if not placement.home else _tail(placement.home)
            lines.append(f"- [{key}] «{placement.question}» ({len(placement.pages)} trang) → {where}")
    lines += ["", _similar_pairs(results)]
    return "## Bước 5 — help-desk/common-topics cắt theo bài\n\n" + "\n".join(lines)


def _multi_url_questions(after: dict[str, list]) -> list[str]:
    counts = Counter(line.text for lines in after.values() for line in lines if line.text.startswith("### "))
    return [question for question, count in counts.items() if count > 1]


def _similar_pairs(results: list) -> str:
    pages = [result for result in results if HELP_DESK in result.url.lower()]
    texts = {result.url: result.text.splitlines() for result in pages}
    pairs = []
    for index, first in enumerate(pages):
        for second in pages[index + 1:]:
            ratio = difflib.SequenceMatcher(None, texts[first.url], texts[second.url], autojunk=False).ratio()
            if ratio > SIMILAR_PAGES:
                pairs.append((ratio, first.url, second.url))
    pairs.sort(reverse=True)
    rows = [f"- {ratio:.2f} | {_tail(first)} ↔ {_tail(second)}" for ratio, first, second in pairs]
    return (f"### Cặp trang còn giống > 70% sau khi cắt: {len(pairs)} (D1: 55)\n\n" + ("\n".join(rows) or "(không còn)"))


def _tail(url: str) -> str:
    return url.split("common-topics/")[-1] if HELP_DESK in url.lower() else url.split("/vi/")[-1]


# ── C: bảng ───────────────────────────────────────────────────────────────────────────────────────────────────

def _tables_section(results: list, baseline: dict[str, dict]) -> str:
    parts = []
    for key in TABLE_PAGES:
        result = next(result for result in results if key in result.url)
        parts.append(_table_proof(result, baseline[result.url]["text"]))
    return "## C — bảng: so bản cũ (trước D1) với bản mới\n\n" + "\n\n".join(parts)


def _table_proof(result, old: str) -> str:
    """Câu ngoài bảng còn nguyên; mọi ô bảng cũ còn trong bản mới; số liệu (đếm cả lần lặp) giữ nguyên."""
    new_plain = report_pages_and_repeats._plain(result.text)
    old_prose = "\n".join(line for line in old.splitlines() if not line.startswith("|"))
    prose_sentences = set(report_pages_and_repeats.sentences(old_prose))
    missing_sentences = sorted(sentence for sentence in prose_sentences if sentence not in new_plain)
    old_cells = {cell for cell in _cells(old) if cell}
    missing_cells = sorted(cell for cell in old_cells if report_pages_and_repeats._plain(cell).strip() not in new_plain)
    old_numbers, new_numbers = Counter(NUMBER.findall(old)), Counter(NUMBER.findall(result.text))
    lost_numbers = old_numbers - new_numbers
    added_numbers = new_numbers - old_numbers
    old_rows = [line for line in old.splitlines() if line.startswith("|")]
    new_rows = [line for line in result.text.splitlines() if line.startswith("|")]
    return (f"### {result.url.split('/vi/')[-1]}\n\n"
            f"- Trước: {len(old)} ký tự, {len(old_rows)} dòng bảng; sau: {len(result.text)} ký tự, {len(new_rows)} dòng bảng.\n"
            f"- Câu ngoài bảng (≥ 3 từ) của bản cũ: {len(prose_sentences)}; mất: {len(missing_sentences)}"
            + (" — " + " / ".join(missing_sentences[:10]) if missing_sentences else "") + "\n"
            f"- Ô bảng khác nhau của bản cũ: {len(old_cells)}; không còn trong bản mới: {len(missing_cells)}"
            + (" — " + " / ".join(missing_cells[:10]) if missing_cells else "") + "\n"
            f"- Số liệu khác nhau trước: {len(old_numbers)}, sau: {len(new_numbers)}; mất hẳn: "
            f"{sorted(set(old_numbers) - set(new_numbers)) or 'không'}\n"
            f"- Số lần xuất hiện số liệu trước: {sum(old_numbers.values())}, sau: {sum(new_numbers.values())}; "
            f"giảm: {dict(lost_numbers) or 'không'}; tăng: {dict(added_numbers) or 'không'}"
            + (" (bản cũ in lại chữ bảng con ở mỗi tầng bảng lồng)" if lost_numbers else "") + "\n\n"
            f"Trước — {TABLE_ROWS_SHOWN} hàng đầu:\n```\n" + "\n".join(old_rows[:TABLE_ROWS_SHOWN]) + "\n```\n"
            + _new_head(result.text, new_rows))


def _new_head(text: str, new_rows: list[str]) -> str:
    """5 hàng bảng đầu của bản mới; bảng dàn trang (email template) không còn hàng bảng → in 5 dòng nội dung đầu."""
    if len(new_rows) >= TABLE_ROWS_SHOWN:
        return f"Sau — {TABLE_ROWS_SHOWN} hàng đầu:\n```\n" + "\n".join(new_rows[:TABLE_ROWS_SHOWN]) + "\n```"
    lines = [line for line in text.splitlines() if line.strip()][:TABLE_ROWS_SHOWN * 2]
    return (f"Sau — chỉ còn {len(new_rows)} hàng bảng: bảng ở đây là khung dàn trang (email template, bảng lồng), "
            f"đọc thành khối chữ. {len(lines)} dòng đầu:\n```\n" + "\n".join(lines) + "\n```")


def _cells(text: str) -> list[str]:
    return [cell.strip() for line in text.splitlines() if line.startswith("|") for cell in line.strip("|").split("|")]


# ── D: link của trang HUB ─────────────────────────────────────────────────────────────────────────────────────

def _hub_links_section(results: list) -> str:
    """Link nội dung (vùng chính TRƯỚC khi bỏ khối toàn link — HUB chính là khối link) của mỗi trang HUB: có trong
    danh sách URL đang dùng không; không có → đã bỏ có lý do (dropped_urls) hay chưa từng tìm thấy."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor
    from app.services.data_pipeline.storage import raw_path, read_raw

    active = {_key(result.url) for result in results}
    dropped = {_key(row["url"]): row.get("note", "") for row in _jsonl(paths.CRAWL_DIR / "dropped_urls.jsonl")}
    discovered = {_key(row["url"]): row for code in ("VN", "VJ")
                  for row in _jsonl(paths.CRAWL_DIR / f"discovered_{code}.jsonl")}
    # link chuyển hướng (gia-ve-cho-nguoi-cao-tuoi → special-offers-for-senior): có nếu trang đích có
    redirect = {key: _key(row.get("canonical_url") or row["url"]) for key, row in discovered.items()}

    def listed(url: str) -> bool:
        return _key(url) in active or redirect.get(_key(url)) in active
    hubs = [result for result in results if result.reason == "HUB"]
    lines, missing_total = [], 0
    for result in sorted(hubs, key=lambda result: result.url):
        adapter = get_adapter(result.code)
        html = read_raw(raw_path(result.code, result.url, "html")).decode("utf-8", "ignore")
        links = _content_links(html, adapter, result.url, extractor)
        missing = [(text, url) for text, url in links if not listed(url)]
        missing_total += len([1 for _, url in missing if _key(url) not in dropped])
        lines.append(f"### {result.url.split('/vi/')[-1]} — {len(links)} link, thiếu {len(missing)}")
        for text, url in missing:
            lines.append(f"- «{text}» {url} — {_missing_reason(result.code, url, dropped, discovered)}")
    special = next((result for result in hubs if SPECIAL_FARES in result.url), None)
    note = ""
    if special is not None:
        html = read_raw(raw_path("VN", special.url, "html")).decode("utf-8", "ignore")
        links = _content_links(html, get_adapter("VN"), special.url, extractor)
        note = ("\n\n" + SPECIAL_FARES + ": " + "; ".join(
            f"«{text}» → {_listed_note(url, listed(url), redirect)}" for text, url in links))
    return (f"## D — link nội dung của {len(hubs)} trang HUB (link không có trong danh sách và không do build_final_urls bỏ: {missing_total})\n\n"
            + "\n".join(lines) + note)


def _listed_note(url: str, is_listed: bool, redirect: dict) -> str:
    if not is_listed:
        return "THIẾU"
    target = redirect.get(_key(url))
    return f"có (chuyển hướng → {target.split('/vi/')[-1]})" if target and target != _key(url) else "có"


def _missing_reason(code: str, url: str, dropped: dict, discovered: dict) -> str:
    """Vì sao link không có trong danh sách: bỏ ở 02_build_url_list / discover thấy nhưng không lấy / luật chặn."""
    if _key(url) in dropped:
        return f"đã bỏ (build_final_urls): {dropped[_key(url)]}"
    row = discovered.get(_key(url))
    if row is not None:
        return f"discover: {row.get('status')} {row.get('reason') or ''}".rstrip()
    denied = rules.denied_reason(code, url)
    return f"CHƯA CÓ — luật discover: {denied}" if denied else "CHƯA CÓ — discover không gặp link này"


def _content_links(html: str, adapter, base_url: str, extractor) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    adapter.clean(soup)
    extractor.drop_page_chrome(soup)
    main = adapter.main_content(soup)
    links, seen = [], set()
    for anchor in main.find_all("a", href=True):
        url = urljoin(base_url, anchor["href"])
        if not url.startswith("http") or DOC_EXT.search(url):
            continue
        url = adapter.normalize_url(url)
        if adapter.canonical_host(url.split("/")[2]) != adapter.host or not adapter.is_vietnamese_url(url):
            continue
        if _key(url) in seen or _key(url) == _key(base_url):
            continue
        seen.add(_key(url))
        links.append((anchor.get_text(" ", strip=True)[:60], url))
    return links


def _key(url: str) -> str:
    """So URL: bỏ giao thức, "/" cuối; VN không phân biệt hoa thường (AEM)."""
    url = url.split("://", 1)[-1].rstrip("/")
    return url.lower() if "vietnamairlines" in url else url


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
