"""
scripts/knowledge_base/extract_dry_run_reports/report_approved_changes.py — báo cáo chạy thử extract D1d (gọi từ scripts/knowledge_base/05_dry_run_extract run / report).

Ghi vào d1d_dryrun/: pages/<HÃNG>/<tên>.md (định dạng D1), summary.md gồm:
  0. mọi thay đổi so với d1c_dryrun, xếp vào 5 mục đã duyệt — không thuộc mục nào → "NGOÀI 5 MỤC";
  trạng thái theo hãng × tầng (= số phải khớp khi chạy extract thật); 2. các nhóm trùng (bản giữ / bản trùng);
  3. hàng đợi đọc ảnh (IMAGE_ONLY: số ảnh nội dung, số ảnh đã tải); 4. dòng < 30 ký tự lặp ≥ 20 trang (chỉ liệt kê);
  5. tỉ lệ giống của fare-Others-pre / fare-VN-Others-pre; kiểm cắt FAQ.
Đọc: d1c_dryrun/pages, {KB_DIR}/raw/…/*.images.json. Không DB, không LLM.
"""
import difflib
import json
import os
from collections import Counter
from pathlib import Path

from scripts.knowledge_base.extract_dry_run_reports import report_pages_and_repeats, report_title_and_table_changes

SHORT_LINE_MAX_CHARS = 30
SHORT_LINE_MIN_PAGES = 20
FARE = "buy-tickets-other-products/fare-conditions/fare-types/"
FARE_COMPARE = [("fare-Others-pre", "fare-DOM-buz"), ("fare-Others-pre", "fare-DOM-pre"),
                ("fare-VN-Others-pre", "fare-VN-EU-AU-pre")]
REMOVED = {"travel-information/DOT/baggage-allowance": "1. gỡ URL DOT chuyển hướng",
           "travel-information/DOT/excess-baggage": "1. gỡ URL DOT chuyển hướng",
           FARE + "fare-Others-pre": "5. fare-Others-pre bỏ khỏi kho"}
BOILERPLATE = "common detail page"


def write_all(results: list, d1c_pages: Path, out: Path, faq_report: dict) -> None:
    report_pages_and_repeats._write_pages(results, out / "pages")
    before = report_title_and_table_changes.read_d1_pages(d1c_pages)
    changes = classify_changes(results, before)
    sections = [_changes_section(changes), _status_section(results), _duplicates_section(results),
                _image_queue_section(results), _short_lines_section(results), _fare_section(results, before),
                report_title_and_table_changes._faq_section(results, faq_report)]
    (out / "summary.md").write_text("# Chạy thử extract D1d (27/11/2026)\n\n" + "\n\n".join(sections) + "\n",
                                    encoding="utf-8")
    outside = sum(1 for kinds in changes.values() if any(kind.startswith("NGOÀI") for kind in kinds))
    print(f"{len(results)} trang → {out}; trang đổi ngoài 5 mục: {outside}")


# ── 0. phân loại thay đổi ─────────────────────────────────────────────────────────────────────────────────────

def classify_changes(results: list, before: dict[str, dict]) -> dict[str, list[str]]:
    changes: dict[str, list[str]] = {}
    for result in results:
        old = before.get(result.url)
        if old is None:
            changes[result.url] = ["NGOÀI 5 MỤC (trang mới)"]
            continue
        kinds = []
        if old["reason"] != result.reason:
            kinds.append(_reason_kind(old["reason"], result.reason))
        if old["title"] != result.title:
            is_vn_others = result.url.endswith("fare-VN-Others-pre")
            kinds.append("5. tiêu đề fare-VN-Others-pre theo nội dung" if is_vn_others else
                         f"NGOÀI 5 MỤC (tiêu đề «{old['title']}» → «{result.title}»)")
        if old["text"] != result.text:
            kinds.append(_text_kind(old["text"], result.text))
        if kinds:
            changes[result.url] = kinds
    for url in set(before) - {result.url for result in results}:
        path = url.split("/vi/")[-1]
        changes[url] = [REMOVED.get(path, "NGOÀI 5 MỤC (mất trang)")]
    return changes


def _reason_kind(old: str | None, new: str | None) -> str:
    if "DUPLICATE" in (old, new):
        return "2. luật chọn bản giữ khi trùng"
    if new == "IMAGE_ONLY":
        return "3. ép IMAGE_ONLY"
    return f"NGOÀI 5 MỤC (lý do bỏ {old} → {new})"


def _text_kind(old: str, new: str) -> str:
    """Chỉ mất dòng "common detail page" (và dòng trống thừa quanh nó) → mục 4."""
    removed = [line for line in old.splitlines() if line.strip() and line not in new.splitlines()]
    added = [line for line in new.splitlines() if line.strip() and line not in old.splitlines()]
    if not added and removed and set(removed) == {BOILERPLATE}:
        return "4. bỏ dòng common detail page"
    return "NGOÀI 5 MỤC (đổi chữ)"


def _changes_section(changes: dict[str, list[str]]) -> str:
    counts = Counter(kind for kinds in changes.values() for kind in kinds)
    lines = [f"- {kind}: {count} trang" for kind, count in sorted(counts.items())]
    outside = [(url, kinds) for url, kinds in sorted(changes.items()) if any(kind.startswith("NGOÀI") for kind in kinds)]
    lines += ["", f"### Trang đổi ngoài 5 mục: {len(outside)}", ""]
    lines += [f"- {url.split('/vi/')[-1]}: {', '.join(kinds)}" for url, kinds in outside] or ["(không có)"]
    lines += ["", "### Các trang đổi (trừ mục 4)", ""]
    lines += [f"- {url.split('/vi/')[-1]}: {', '.join(kinds)}" for url, kinds in sorted(changes.items())
              if kinds != ["4. bỏ dòng common detail page"]]
    return f"## Thay đổi so với d1c_dryrun ({len(changes)} trang)\n\n" + "\n".join(lines)


# ── trạng thái theo hãng × tầng ───────────────────────────────────────────────────────────────────────────────

def status_counts(results: list) -> Counter:
    """(hãng, tầng, trạng thái) — trạng thái như crawler_staging: EXTRACTED / SKIPPED:<lý do>."""
    return Counter((result.code, result.tier, f"SKIPPED:{result.reason}" if result.reason else "EXTRACTED")
                   for result in results)


def _status_section(results: list) -> str:
    counts = status_counts(results)
    statuses = sorted({status for _, _, status in counts})
    keys = sorted({(code, tier) for code, tier, _ in counts})
    rows = ["| Hãng | Tầng | " + " | ".join(statuses) + " | Tổng |", "|---|---|" + "---|" * (len(statuses) + 1)]
    for code, tier in keys:
        cells = [counts[(code, tier, status)] for status in statuses]
        rows.append(f"| {code} | {tier} | " + " | ".join(map(str, cells)) + f" | {sum(cells)} |")
    totals = [sum(counts[(code, tier, status)] for code, tier in keys) for status in statuses]
    rows.append("| **Tổng** | | " + " | ".join(map(str, totals)) + f" | {sum(totals)} |")
    return "## Trạng thái theo hãng × tầng (extract thật phải khớp)\n\n" + "\n".join(rows)


# ── 2. nhóm trùng ─────────────────────────────────────────────────────────────────────────────────────────────

def _duplicates_section(results: list) -> str:
    from app.services.data_pipeline.steps.extractor import content_hash
    groups: dict[str, list] = {}
    for result in results:
        if result.reason in (None, "DUPLICATE"):
            groups.setdefault(content_hash(result.text), []).append(result)
    lines = []
    for pages in groups.values():
        if len(pages) < 2:
            continue
        kept = [page for page in pages if page.reason is None]
        dropped = [page for page in pages if page.reason == "DUPLICATE"]
        lines.append(f"- giữ {', '.join(page.url.split('/vi/')[-1] for page in kept)} (tầng "
                     f"{kept[0].tier if kept else '?'}, mồ côi {kept[0].orphan if kept else '?'}) ← trùng: "
                     + ", ".join(f"{page.url.split('/vi/')[-1]} (tầng {page.tier}, mồ côi {page.orphan})" for page in dropped))
    return (f"## 2 — nhóm trùng nội dung ({len(lines)} nhóm): không chuyển hướng → tầng nhỏ → có link tới → URL ngắn\n\n"
            + "\n".join(lines))


# ── 3. hàng đợi đọc ảnh ───────────────────────────────────────────────────────────────────────────────────────

def _image_queue_section(results: list) -> str:
    from app.services.data_pipeline.storage import images_path
    rows = ["| Hãng | URL | Ảnh nội dung | Ảnh đã tải (images.json) | Ký tự |", "|---|---|---|---|---|"]
    queue = [result for result in results if result.reason == "IMAGE_ONLY"]
    for result in queue:
        path = images_path(result.code, result.url)
        saved = len(json.loads(Path(path).read_text(encoding="utf-8"))) if os.path.exists(path) else 0
        rows.append(f"| {result.code} | {result.url.split('/vi/')[-1]} | {result.n_images} | {saved} | {result.text_len} |")
    return (f"## 3 — hàng đợi đọc ảnh D2: {len(queue)} trang IMAGE_ONLY\n\n"
            "Trang IMAGE_ONLY: crawler_staging = SKIPPED / skip_reason IMAGE_ONLY, URL vẫn active, HTML gốc + danh sách ảnh "
            "giữ trên đĩa — không bước nào xoá; format / chunk chỉ lấy EXTRACTED nên chưa vào kho tới khi đọc ảnh (D2).\n\n"
            + "\n".join(rows))


# ── 4. dòng ngắn lặp nhiều trang ──────────────────────────────────────────────────────────────────────────────

def _short_lines_section(results: list) -> str:
    pages = Counter()
    for result in results:
        pages.update({line.strip() for line in result.text.splitlines()
                      if line.strip() and len(line.strip()) < SHORT_LINE_MAX_CHARS})
    common = [(line, count) for line, count in pages.most_common() if count >= SHORT_LINE_MIN_PAGES]
    rows = ["| Dòng | Số trang |", "|---|---|"] + [f"| {report_title_and_table_changes._cell(line)} | {count} |" for line, count in common]
    return (f"## 4 — dòng < {SHORT_LINE_MAX_CHARS} ký tự lặp ≥ {SHORT_LINE_MIN_PAGES} trang ({len(common)} dòng, "
            "CHỈ liệt kê — chưa bỏ)\n\n" + "\n".join(rows))


# ── 5. fare-Others-pre / fare-VN-Others-pre ───────────────────────────────────────────────────────────────────

def _fare_section(results: list, before: dict[str, dict]) -> str:
    texts = {url.rsplit("/", 1)[-1]: page["text"] for url, page in before.items() if FARE in url}
    lines = []
    for first, second in FARE_COMPARE:
        a, b = texts[first].splitlines(), texts[second].splitlines()
        by_line = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
        by_char = difflib.SequenceMatcher(None, texts[first], texts[second], autojunk=False).ratio()
        lines.append(f"- {first} ~ {second}: giống {by_line:.1%} (so dòng), {by_char:.1%} (so ký tự)")
    result = next(result for result in results if result.url.endswith("fare-VN-Others-pre"))
    return ("## 5 — fare-Others-pre, fare-VN-Others-pre (ngưỡng trùng 90%, so trên bản d1c)\n\n" + "\n".join(lines) +
            "\n\n- fare-Others-pre: < 90% với cả 2 → bỏ khỏi kho (build_final_urls DROP: «nội dung mâu thuẫn với URL»)"
            f"\n- fare-VN-Others-pre: < 90% → không trùng, tiêu đề theo nội dung (H1): «{result.title}»")
