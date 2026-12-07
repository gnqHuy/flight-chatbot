"""
scripts/knowledge_base/restore_vn_faq.py — khôi phục FAQ chép tay của Vietnam Airlines cho kho v2 (28/11/2026, người dùng duyệt). Không gọi
LLM, chỉ ĐỌC Qdrant airline_kb_vi.

    KB_DIR=data/kb python -m scripts.knowledge_base.restore_vn_faq compare    # so file với v1, dựng nguồn manual nếu đủ
    KB_DIR=data/kb python -m scripts.knowledge_base.restore_vn_faq covered    # 27 câu hỏi help-desk dùng chung bị bỏ ở D1 → chunk bài nhà

compare: data/archive/dum_data/faq_extracted.md (mục "## IV" — FAQ VN, 17 nhóm "### n. <nhóm>", "**Câu hỏi:**" /
  "**Trả lời:**") so với 309 point support/faq#<nhóm> của v1 (FAQ chép tay import_manual_faq_text, payload section = câu hỏi).
  Câu chỉ có ở v1 → lấy câu trả lời từ payload v1 (ghép các chunk theo chunk_index). Đủ (≥ số câu của v1) → ghi
  data/kb/raw/VN/manual_faq/vn_faq.json (mỗi câu: nhóm, anchor, tiêu đề / category / tầng như v1, topic, hỏi, đáp,
  nguồn) + dòng manual_manifest (source = manual_faq; bản cũ → manual_manifest.jsonl.bak). E1 đọc file này (Hỏi / Đáp
  tách bằng code, không qua LLM format). Báo cáo data/kb_stats/2026-11-28/e6_faq_compare.md.
covered: 27 câu hỏi help-desk VN bị shared_faq bỏ hẳn ở D1 (rule "covered": bài nhà đã chứa trọn câu trả lời) — đọc kết
  quả chạy thử extract D1g (khớp lần extract thật 749/749) → câu trả lời → chunk E1 của bài nhà chứa nhiều từ của câu
  trả lời nhất. Ghi data/kb/chunks/covered_questions.json {khoá chunk (13_add_chunk_context.context_key): [câu hỏi]}; E2 nối câu
  hỏi vào context_line (chỉ dùng cho tìm kiếm). Báo cáo data/kb_stats/2026-11-28/e6_covered_questions.md.
"""
import importlib
import difflib
import json
import pickle
import re
import shutil
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime

from scripts.paths import BACKEND, DATA

FAQ_FILE = DATA / "archive" / "dum_data" / "faq_extracted.md"
VN_SECTION = "## IV. Hỏi đáp thường gặp của Vietnam Airlines"
FAQ_PAGE = "https://www.vietnamairlines.com/vn/vi/support/faq"
OUT_DIR = DATA / "kb" / "raw" / "VN" / "manual_faq"
OUT_JSON = OUT_DIR / "vn_faq.json"
MANIFEST = DATA / "kb" / "crawl" / "manual_manifest.jsonl"
REPORT_DIR = DATA / "kb_stats" / "2026-11-28"
CHUNKS = DATA / "kb" / "chunks" / "e1_chunks.jsonl"
COVERED_OUT = DATA / "kb" / "chunks" / "covered_questions.json"
SIMILAR_QUESTION = 0.9            # difflib ratio ≥ 0.9 sau chuẩn hoá → cùng câu hỏi (khác dấu câu / 1–2 chữ)
SIMILAR_CONTENT = 0.6             # Jaccard từ (câu hỏi + trả lời) ≥ 0.6 → cùng câu dù câu hỏi viết khác
QUESTION = re.compile(r"^\s*[*-]\s+\*\*Câu hỏi:\*\*\s*(.+)$")
ANSWER = re.compile(r"^\s*[*-]\s+\*\*Trả lời:\*\*\s*(.*)$")
BULLET = re.compile(r"^\s*[*-]\s+")
# chủ đề (config.SECTION_TOPICS) của từng nhóm FAQ — gán bằng code, không qua LLM
GROUP_TOPICS = {
    "lich-bay": "disruption", "chon-truoc-cho-ngoi": "ancillary", "nang-hang-dich-vu": "ancillary",
    "bao-hiem-tripcare": "ancillary", "hanh-khach-dac-biet-tre-em-thu-cung": "special_service",
    "suat-an-tren-may-bay": "ancillary", "giay-to-tuy-than-thi-thuc-visa": "travel_documents",
    "hanh-ly-xach-tay-ky-gui-dac-biet": "baggage", "thong-tin-ve-dat-cho": "other",
    "the-len-tau-bay-boarding-pass": "check_in", "lam-thu-tuc-check-in-noi-chuyen": "check_in",
    "hoa-don-vat-thanh-toan": "payment", "thay-doi-huy-hoan-ve": "change_refund",
    "chuong-trinh-bong-sen-vang-lotusmiles": "loyalty", "co-so-vat-chat-san-bay": "other",
    "trai-nghiem-tren-chuyen-bay-ghe-ngoi-giai-tri-mua-sam": "other", "chatbot-neo": "other",
}


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    command = argv[0] if argv else ""
    if command == "compare":
        return compare()
    if command == "covered":
        return covered()
    print(__doc__)
    return 1


# ── compare ────────────────────────────────────────────────────────────────────────────────────────────────────

def normalize_question(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").lower()
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def read_file_items() -> list[dict]:
    """[{group, question, answer}] của mục FAQ VN trong file; câu trả lời: dòng con thành "- …", bỏ ** Markdown."""
    text = FAQ_FILE.read_text(encoding="utf-8")
    section = text[text.index(VN_SECTION):]
    items, group = [], ""
    for line in section.splitlines():
        if line.startswith("### "):
            group = re.sub(r"^###\s+\d+\.\s*", "", line).strip()
            continue
        question = QUESTION.match(line)
        if question:
            items.append({"group": group, "question": _plain(question.group(1)), "answer_lines": []})
            continue
        if not items or not line.strip():
            continue
        answer = ANSWER.match(line)
        if answer:
            if answer.group(1).strip():
                items[-1]["answer_lines"].append(_plain(answer.group(1)))
        else:
            items[-1]["answer_lines"].append("- " + _plain(BULLET.sub("", line)))
    for item in items:
        item["answer"] = "\n".join(item.pop("answer_lines")).strip()
    return items


def _plain(text: str) -> str:
    return text.replace("**", "").strip()


def read_v1_items() -> list[dict]:
    from qdrant_client import models

    from app.ai_orchestrator.rag.qdrant_store import get_client

    client, points, offset = get_client(), [], None
    flt = models.Filter(must=[models.FieldCondition(key="source_url", match=models.MatchText(text="support/faq#"))])
    while True:
        page, offset = client.scroll("airline_kb_vi", scroll_filter=flt, limit=500, offset=offset, with_payload=True)
        points += [point.payload or {} for point in page]
        if offset is None:
            break
    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for point in points:
        grouped[(point["source_url"], point["section"])].append(point)
    items = []
    for (url, section), parts in grouped.items():
        parts.sort(key=lambda part: int(part.get("chunk_index") or 0))
        first = parts[0]
        question, answer = split_v1_text("\n".join(part["text"] for part in parts).strip(), section)
        items.append({"anchor": url.split("#", 1)[1], "title": first["title"], "category": first["category"],
                      "tier": int(first.get("priority") or 2), "question": question, "section": section,
                      "answer": answer, "points": len(parts)})
    return items


V1_QA = re.compile(r"^Hỏi:\s*(.+?)\s*\nĐáp:\s*(.*)$", re.S)
V1_LEADING_QUESTION = re.compile(r"^[-•*\s]*(.+?\?)\s*(.*)$", re.S)


def split_v1_text(text: str, section: str) -> tuple[str, str]:
    """Payload v1 FAQ: "Hỏi: …\\nĐáp: …" (is_faq) hoặc "- <câu hỏi>? <trả lời>" (section chỉ là tên mục rút gọn, vd
    "Chi phí và hủy suất ăn") → (câu hỏi, câu trả lời). Không tách được → (section, text)."""
    match = V1_QA.match(text) or V1_LEADING_QUESTION.match(text)
    if match and len(match.group(1)) <= 300:
        return match.group(1).strip(), match.group(2).strip()
    return section, text


def group_anchor_by_title(file_items: list[dict], v1_items: list[dict]) -> dict[str, str]:
    """Nhóm của file → anchor v1 theo tên nhóm trong tiêu đề v1 ("Câu hỏi thường gặp - <nhóm>")."""
    by_name = {normalize_question(item["title"].split(" - ", 1)[-1]): item["anchor"] for item in v1_items}
    return {item["group"]: by_name[normalize_question(item["group"])] for item in file_items
            if normalize_question(item["group"]) in by_name}


def match_items(file_items: list[dict], v1_items: list[dict], group_anchor: dict[str, str]) -> dict[int, dict]:
    """Ghép câu của file với câu v1 CÙNG nhóm: câu hỏi giống (difflib ≥ SIMILAR_QUESTION) hoặc trùng từ (câu hỏi +
    trả lời, Jaccard ≥ SIMILAR_CONTENT); mỗi câu v1 ghép tối đa 1 lần, cặp điểm cao trước."""
    pairs = []
    for position, item in enumerate(file_items):
        anchor = group_anchor.get(item["group"])
        file_words = set(normalize_question(item["question"] + " " + item["answer"]).split())
        for v1 in (v1 for v1 in v1_items if v1["anchor"] == anchor):
            question_ratio = difflib.SequenceMatcher(None, normalize_question(item["question"]),
                                                     normalize_question(v1["question"])).ratio()
            v1_words = set(normalize_question(v1["question"] + " " + v1["answer"]).split())
            jaccard = len(file_words & v1_words) / max(1, len(file_words | v1_words))
            if question_ratio >= SIMILAR_QUESTION or jaccard >= SIMILAR_CONTENT:
                pairs.append((max(question_ratio, jaccard), position, id(v1), v1))
    matched, used = {}, set()
    for _score, position, v1_id, v1 in sorted(pairs, key=lambda pair: -pair[0]):
        if position not in matched and v1_id not in used:
            matched[position] = v1
            used.add(v1_id)
    return matched


def compare() -> int:
    file_items, all_v1 = read_file_items(), read_v1_items()
    # point v1 không có câu hỏi = đoạn giới thiệu nhóm / dòng siêu dữ liệu LLM viết ("Trang này cung cấp thông tin…",
    # "Hãng hàng không: … Loại trang: … URL: …") — không phải cặp hỏi–đáp, không tính, không bù
    v1_items = [item for item in all_v1 if item["question"].strip()]
    intros = [item for item in all_v1 if not item["question"].strip()]
    group_anchor = group_anchor_by_title(file_items, v1_items)
    matched = match_items(file_items, v1_items, group_anchor)
    anchors = {item["anchor"]: item for item in v1_items}
    used_v1 = {id(match) for match in matched.values()}
    only_file = [item for position, item in enumerate(file_items) if position not in matched]
    only_v1 = [item for item in v1_items if id(item) not in used_v1]
    records = []
    for position, item in enumerate(file_items):
        anchor = group_anchor.get(item["group"])
        meta = anchors.get(anchor) if anchor else None
        if not meta:
            continue
        records.append(_record(anchor, meta, item["group"], item["question"], item["answer"], "file"))
    file_groups = {anchor: group for group, anchor in group_anchor.items()}
    for item in only_v1:
        records.append(_record(item["anchor"], item, file_groups.get(item["anchor"], item["title"]), item["question"],
                               item["answer"], "v1"))
    enough = len(records) >= len(v1_items)
    write_compare_report(file_items, v1_items, matched, only_file, only_v1, group_anchor, records, enough, intros)
    print(f"file {len(file_items)} câu, v1 {len(v1_items)} câu ({sum(item['points'] for item in v1_items)} point); "
          f"khớp {len(matched)}, chỉ file {len(only_file)}, chỉ v1 {len(only_v1)} → nguồn manual {len(records)} câu "
          f"({'ĐỦ' if enough else 'KHÔNG ĐỦ'})")
    if not enough:
        return 2
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    _update_manifest(len(records))
    return 0


def _record(anchor: str, meta: dict, group: str, question: str, answer: str, origin: str) -> dict:
    return {"anchor": anchor, "url": f"{FAQ_PAGE}#{anchor}", "group": group, "title": meta["title"],
            "category": meta["category"], "tier": meta["tier"], "topic": GROUP_TOPICS.get(anchor, "other"),
            "question": question, "answer": answer, "origin": origin}


def _update_manifest(count: int) -> None:
    shutil.copyfile(MANIFEST, MANIFEST.with_suffix(".jsonl.bak"))
    rows = [json.loads(line) for line in MANIFEST.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [row for row in rows if row.get("source") != "manual_faq"]
    rows.append({"airline": "VN", "tier": None, "url": FAQ_PAGE, "file": str(OUT_JSON.relative_to(BACKEND)).replace(
        "\\", "/"), "source": "manual_faq", "so_hieu": "", "ngay_hieu_luc": "", "pham_vi": "17 nhóm FAQ",
        "note": f"{count} câu: faq_extracted.md (mục IV) + câu chỉ có ở v1 lấy từ payload airline_kb_vi; tầng / "
                f"category theo v1 từng nhóm; Hỏi / Đáp tách bằng code (28/11/2026)"})
    MANIFEST.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8",
                        newline="\n")


def write_compare_report(file_items, v1_items, matched, only_file, only_v1, group_anchor, records, enough,
                         intros) -> None:
    modified = datetime.fromtimestamp(FAQ_FILE.stat().st_mtime).strftime("%d/%m/%Y %H:%M")
    lines = ["# FAQ chép tay VN: faq_extracted.md so với v1 (airline_kb_vi, support/faq#…)\n",
             f"- File: {FAQ_FILE.relative_to(BACKEND)} — sửa lần cuối {modified}; mục \"{VN_SECTION[3:]}\": "
             f"{len(file_items)} câu / {len(group_anchor)} nhóm khớp anchor v1.",
             f"- v1: {len(v1_items)} câu hỏi ({sum(item['points'] for item in v1_items)} point; câu dài cắt nhiều "
             f"chunk); không tính {len(intros)} point không có câu hỏi (đoạn giới thiệu nhóm / siêu dữ liệu LLM viết "
             f"lúc format v1 — không phải hỏi–đáp, không bù).",
             f"- Khớp (cùng nhóm; câu hỏi difflib ≥ {SIMILAR_QUESTION} hoặc từ hỏi + đáp Jaccard ≥ {SIMILAR_CONTENT}): "
             f"{len(matched)}; chỉ trong file: "
             f"{len(only_file)}; chỉ trong v1: {len(only_v1)}.",
             f"- Nguồn manual = câu của file (đã gán nhóm) + câu chỉ có ở v1: {len(records)} câu → "
             f"**{'đủ' if enough else 'KHÔNG đủ'}** (cần ≥ {len(v1_items)}).\n",
             "## Nhóm (file → anchor v1)\n", "| Nhóm trong file | Anchor v1 | Câu (file) | Câu (v1) |", "|---|---|---|---|"]
    file_counts = Counter(item["group"] for item in file_items)
    v1_counts = Counter(item["anchor"] for item in v1_items)
    for group, anchor in group_anchor.items():
        lines.append(f"| {group} | {anchor} | {file_counts[group]} | {v1_counts[anchor]} |")
    lines.append(f"\n## Câu chỉ có trong file ({len(only_file)})\n")
    lines += [f"- [{item['group']}] {item['question']}" for item in only_file] or ["- (không có)"]
    lines.append(f"\n## Câu chỉ có trong v1 ({len(only_v1)}) — lấy câu trả lời từ payload v1\n")
    lines += [f"- [{item['anchor']}] {item['question']}" for item in only_v1] or ["- (không có)"]
    (REPORT_DIR / "e6_faq_compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── covered ────────────────────────────────────────────────────────────────────────────────────────────────────

class _DryRunLoader(pickle.Unpickler):
    """_results.pkl của 05_dry_run_extract được ghi khi chạy dạng __main__ → lớp nằm trong scripts.knowledge_base.05_dry_run_extract."""

    def find_class(self, module, name):
        return super().find_class("scripts.knowledge_base.05_dry_run_extract" if module == "__main__" else module, name)


def covered() -> int:
    from app.services.data_pipeline.airlines import registry
    from app.services.data_pipeline.steps import shared_faq
    add_chunk_context = importlib.import_module("scripts.knowledge_base.13_add_chunk_context")
    dry_run_extract = importlib.import_module("scripts.knowledge_base.05_dry_run_extract")

    _results, faq_report = _DryRunLoader(open(dry_run_extract.RESULTS, "rb")).load()
    heading = registry.get_adapter("VN").faq_heading
    chunks = [json.loads(line) for line in open(CHUNKS, encoding="utf-8")]
    by_url: dict[str, list[dict]] = defaultdict(list)
    for chunk in chunks:
        by_url[chunk["url"]].append(chunk)
    mapping: dict[str, list[str]] = defaultdict(list)
    rows = []
    for report in faq_report.values():
        for placement in report["placements"]:
            if placement.rule != "covered":
                continue
            answer = _answer_text(report["before"], placement, heading, shared_faq)
            target = _best_chunk(by_url.get(placement.covered_by, []), answer)
            if target:
                mapping[add_chunk_context.context_key(target)].append(placement.question)
            rows.append((placement.question, placement.covered_by, target["header"] if target else "(không thấy chunk)"))
    COVERED_OUT.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# {len(rows)} câu hỏi help-desk dùng chung bị bỏ ở D1 → nối vào context_line chunk bài nhà\n",
             "| Câu hỏi | Bài nhà | Chunk nhận câu hỏi |", "|---|---|---|"]
    lines += [f"| {question} | {url} | {header} |" for question, url, header in rows]
    (REPORT_DIR / "e6_covered_questions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(rows)} câu, gắn được {sum(len(value) for value in mapping.values())} → {len(mapping)} chunk")
    return 0


def _answer_text(before: dict, placement, heading: str, shared_faq) -> str:
    for url in placement.pages:
        page = shared_faq.split_page(before[url], heading)
        for item in page.items:
            if item.question == placement.question:
                return " ".join(line.text for line in item.lines[1:])
    return ""


def _best_chunk(chunks: list[dict], answer: str) -> dict | None:
    answer_words = set(normalize_question(answer).split())
    if not chunks or not answer_words:
        return chunks[0] if chunks else None
    return max(chunks, key=lambda chunk: len(answer_words & set(normalize_question(chunk["content"]).split())))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
