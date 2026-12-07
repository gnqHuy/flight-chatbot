"""
scripts/knowledge_base/extract_dry_run_reports/report_pages_and_repeats.py — báo cáo chạy thử extract giai đoạn D1 (gọi từ scripts/knowledge_base/05_dry_run_extract run).

Ghi vào d1_dryrun/: pages/<HÃNG>/<tên>.md (extract mới từng trang), repeat_blocks.json (khối lặp + trang đã bỏ),
summary.md. Khối lặp (mục 6) CHỈ báo cáo — extract chưa bỏ khối nào; mục "help-desk" mô phỏng trang sau khi bỏ.
Không DB, không LLM.
"""
import difflib
import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

MIN_BLOCK_CHARS = 30
MIN_BLOCK_PAGES = 5
LENGTH_CHANGE = 0.30
SIMILAR_PAGES = 0.70
TOP_BLOCKS = 60
NUMBER = re.compile(r"\d")
# mẫu chữ của khung trang: menu, chân trang, mạng xã hội, email marketing (E-news), nút
INTERFACE = re.compile(r"https?://|www\.|©|bản quyền|tải app|hủy đăng ký|bạn gặp vấn đề khi xem|xem thêm|xem chi tiết|"
                       r"đăng nhập|đăng ký|nhập từ khóa|live chat|tạo yêu cầu|kiểm tra yêu cầu|related-news|"
                       r"common detail page|ứng dụng di động|tag background|mục lục|thông tin liên quan|khám phá thêm|"
                       r"tin liên quan|tin nổi bật|danh mục", re.I)
URL_ONLY = re.compile(r"^[-*\s]*https?://\S+\s*$")
SENTENCE = re.compile(r"(?<=[.!?;])\s+")
RULE_WORDS = re.compile(r"\b(được|phải|không|quy định|áp dụng|trường hợp|hành khách|người vận chuyển|phí|hoàn|đổi)\b", re.I)
HELP_DESK = "/help-desk/common-topics/"
PREMIUM_ECONOMY = "sites/hang-pho-thong-dac-biet-noi-dia-vietnam-airlines"
NOT_VI_PAGES = ("eligible-flight-and-miles-scheme", "DOT/ADM-tong-hop")


@dataclass
class Block:
    code: str
    key: str
    text: str
    pages: list = field(default_factory=list)
    kind: str = ""                   # giao diện | nội dung
    primary: str = ""                # nội dung: trang giữ lại


def write_all(results: list, baseline: dict[str, dict], out: Path) -> None:
    _write_pages(results, out / "pages")
    blocks = repeat_blocks(results)
    (out / "repeat_blocks.json").write_text(json.dumps(
        [{"code": block.code, "kind": block.kind, "pages": len(block.pages), "primary": block.primary,
          "dropped_from": [page for page in block.pages if page != block.primary], "text": block.text}
         for block in blocks], ensure_ascii=False, indent=1), encoding="utf-8")
    sections = [_reasons(results, baseline), _length_changes(results, baseline), _title_changes(results, baseline),
                _blocks_section(blocks), _help_desk_section(results, blocks), _table_section(results, baseline),
                _not_vietnamese_section(results, baseline), _hub_section(results)]
    (out / "summary.md").write_text("# Chạy thử extract D1 (26/11/2026)\n\n" + "\n\n".join(sections) + "\n",
                                    encoding="utf-8")
    print(f"{len(results)} trang → {out}")


# ── từng trang ────────────────────────────────────────────────────────────────────────────────────────────────

def _write_pages(results: list, folder: Path) -> None:
    for result in results:
        tail = re.sub(r"[^a-zA-Z0-9-]+", "_", result.url.rstrip("/").rsplit("/", 1)[-1])[:70] or "trang"
        name = f"{tail}_{hashlib.sha1(result.url.encode()).hexdigest()[:6]}.md"
        path = folder / result.code / name
        path.parent.mkdir(parents=True, exist_ok=True)
        head = (f"<!-- url: {result.url} | tầng {result.tier} | {result.category} | lý do bỏ: {result.reason or '-'} "
                f"| {result.text_len} ký tự -->\n# {result.title}\n\n")
        path.write_text(head + result.text + "\n", encoding="utf-8")


# ── mục 6: khối lặp ───────────────────────────────────────────────────────────────────────────────────────────

def block_key(line: str) -> str:
    text = unicodedata.normalize("NFC", line).lower()
    text = re.sub(r"^[#\-|*\s]+|[|\s]+$", "", text)
    return re.sub(r"\s+", " ", text)


def repeat_blocks(results: list) -> list[Block]:
    """Dòng (đã chuẩn hoá, ≥ 30 ký tự) xuất hiện ở ≥ 5 trang của cùng hãng; phân loại + chọn trang chính."""
    found: dict[tuple[str, str], Block] = {}
    by_url = {result.url: result for result in results}
    for result in results:
        for line in dict.fromkeys(result.text.splitlines()):
            key = block_key(line)
            if len(key) < MIN_BLOCK_CHARS:
                continue
            block = found.setdefault((result.code, key), Block(result.code, key, line.strip()))
            block.pages.append(result.url)
    blocks = [block for block in found.values() if len(set(block.pages)) >= MIN_BLOCK_PAGES]
    for block in blocks:
        block.pages = sorted(set(block.pages))
        block.kind = classify_block(block.text, block.key in {block_key(line) for line in _link_lines(block, by_url)})
        if block.kind == "nội dung":
            block.primary = min(block.pages, key=lambda url: (by_url[url].tier, by_url[url].orphan, len(url), url))
    return sorted(blocks, key=lambda block: (-len(block.pages), block.code, block.key))


def _link_lines(block: Block, by_url: dict) -> list[str]:
    return [line for url in block.pages[:1] for line in by_url[url].link_lines]


def classify_block(text: str, mostly_link: bool) -> str:
    """giao diện: nhiều link / mẫu menu, chân trang, nút — và không có số liệu; còn lại: nội dung."""
    has_number = bool(NUMBER.search(text))
    is_rule = len(text.split()) >= 8 and bool(RULE_WORDS.search(text))
    if URL_ONLY.match(text):                         # link mạng xã hội: có số trong URL nhưng không phải số liệu
        return "giao diện"
    if "@" in text:                                  # dòng email liên hệ: thông tin cần giữ
        return "nội dung"
    if (mostly_link or INTERFACE.search(text)) and not has_number:
        return "giao diện"
    if has_number or is_rule:
        return "nội dung"
    return "giao diện" if len(text.split()) < 8 else "nội dung"


def strip_blocks(result, blocks: list[Block]) -> str:
    """Văn bản trang nếu ÁP DỤNG mục 6 (chưa áp dụng thật): bỏ khối giao diện, bỏ khối nội dung ở trang không phải trang chính."""
    drop = {block.key for block in blocks if block.code == result.code and result.url in block.pages
            and (block.kind == "giao diện" or block.primary != result.url)}
    return "\n".join(line for line in result.text.splitlines() if block_key(line) not in drop)


# ── các mục của summary.md ────────────────────────────────────────────────────────────────────────────────────

def _reasons(results: list, baseline: dict) -> str:
    moves = Counter((baseline[result.url]["reason"] or "giữ", result.reason or "giữ") for result in results)
    rows = [f"| {old} | {new} | {count} |" for (old, new), count in sorted(moves.items(), key=lambda item: -item[1])]
    changed = [result for result in results if (baseline[result.url]["reason"] or "") != (result.reason or "")]
    lines = [f"- {result.code} {baseline[result.url]['reason'] or 'giữ'} → {result.reason or 'giữ'}: {result.url}"
             for result in changed]
    return "## Lý do bỏ trang (cũ → mới)\n\n| Cũ | Mới | Trang |\n|---|---|---|\n" + "\n".join(rows) + \
        "\n\nTrang đổi lý do:\n" + ("\n".join(lines) or "(không có)")


def _length_changes(results: list, baseline: dict) -> str:
    rows = []
    for result in results:
        old = baseline[result.url]["text_len"]
        if old and abs(result.text_len - old) > LENGTH_CHANGE * old:
            rows.append((result.text_len / old, result, old))
    rows.sort(key=lambda row: row[0])
    lines = [f"| {result.code} | {old} | {result.text_len} | {_cause(baseline[result.url]['text'], result.text)} | "
             f"{result.url.split('/vi/')[-1][:90]} |" for _, result, old in rows]
    return (f"## Độ dài thay đổi > 30% ({len(rows)} trang)\n\n| Hãng | Cũ | Mới | Lý do | Trang |\n|---|---|---|---|---|\n"
            + "\n".join(lines))


def _cause(old: str, new: str) -> str:
    causes = []
    if "related-news" in old and "related-news" not in new:
        causes.append("bỏ widget Tin liên quan / nổi bật")
    if "Tìm chuyến bay" in old and "Tìm chuyến bay" not in new:
        causes.append("bỏ widget Tìm chuyến bay")
    old_rows, new_rows = old.count("\n|"), new.count("\n|")
    if old_rows != new_rows or (new_rows and ": " in new and old.count(": ") != new.count(": ")):
        causes.append(f"bảng ({old_rows} → {new_rows} hàng; nhãn cột)")
    if re.search(r"(?m)^## \d+$", old) and not re.search(r"(?m)^## \d+$", new):
        causes.append("FAQ ## số → ### câu hỏi")
    return "; ".join(causes) or "khác"


def _title_changes(results: list, baseline: dict) -> str:
    changed = [result for result in results if result.title != baseline[result.url]["old_title"]]
    lines = [f"| {result.code} | {baseline[result.url]['old_title'][:70]} | {result.title[:70]} |" for result in changed]
    return (f"## Tiêu đề thay đổi ({len(changed)} / {len(results)} trang)\n\n"
            "Tiêu đề cũ = title trong final_urls (H1 lúc discover, không có thì <title>).\n\n"
            "| Hãng | Cũ | Mới |\n|---|---|---|\n" + "\n".join(lines))


def _blocks_section(blocks: list[Block]) -> str:
    kinds = Counter((block.code, block.kind) for block in blocks)
    lines = [f"| {len(block.pages)} | {block.code} | {block.kind} | {(block.primary.split('/vi/')[-1][:60] or '–')} | "
             f"{block.text[:120].replace('|', '/')} |" for block in blocks[:TOP_BLOCKS]]
    return (f"## Khối lặp ≥ {MIN_BLOCK_PAGES} trang (CHƯA áp dụng) — {len(blocks)} khối: "
            + ", ".join(f"{code} {kind} {count}" for (code, kind), count in sorted(kinds.items()))
            + f"\n\nDanh sách đủ + trang đã bỏ: `repeat_blocks.json`. Top {TOP_BLOCKS}:\n\n"
            "| Số trang | Hãng | Loại | Trang chính | 120 ký tự đầu |\n|---|---|---|---|---|\n" + "\n".join(lines))


def _help_desk_section(results: list, blocks: list[Block]) -> str:
    pages = [result for result in results if HELP_DESK in result.url.lower()]
    texts = {result.url: strip_blocks(result, blocks).splitlines() for result in pages}
    pairs = []
    for index, first in enumerate(pages):
        for second in pages[index + 1:]:
            ratio = difflib.SequenceMatcher(None, texts[first.url], texts[second.url], autojunk=False).ratio()
            if ratio > SIMILAR_PAGES:
                pairs.append((ratio, first.url, second.url))
    pairs.sort(reverse=True)
    lines = [f"- {ratio:.2f} | {first.split('common-topics/')[-1]} ↔ {second.split('common-topics/')[-1]}"
             for ratio, first, second in pairs]
    return (f"## help-desk/common-topics sau khi bỏ khối lặp (mô phỏng): {len(pages)} trang, {len(pairs)} cặp giống > 70%\n\n"
            + ("\n".join(lines) or "(không còn cặp nào)"))


def _table_section(results: list, baseline: dict) -> str:
    """Không mất chữ khi đổi cách đọc bảng: mọi câu (≥ 3 từ) của bản cũ còn nguyên trong bản mới, cùng tập từ, cùng số liệu.
    So theo CÂU vì bản cũ dồn cả bảng con vào 1 ô dài (tiêu đề dính câu sau) — so theo dòng / ô sẽ báo thiếu giả."""
    result = next(result for result in results if PREMIUM_ECONOMY in result.url)
    old = baseline[result.url]["text"]
    old_sentences = set(sentences(old))
    new_flat = _plain(result.text)
    missing = sorted(sentence for sentence in old_sentences if sentence not in new_flat)
    old_words, new_words = set(re.findall(r"\w+", old.lower())), set(re.findall(r"\w+", result.text.lower()))
    old_numbers, new_numbers = set(re.findall(r"\d[\d.,]*", old)), set(re.findall(r"\d[\d.,]*", result.text))
    return ("## Bước 4 — bảng: " + PREMIUM_ECONOMY + "\n\n"
            f"- Trước: {len(old)} ký tự, {len(set(old.splitlines()))} dòng duy nhất (chữ bảng con in lặp ở mỗi tầng bảng); "
            f"sau: {len(result.text)} ký tự, {len(set(result.text.splitlines()))} dòng duy nhất.\n"
            f"- Câu (≥ 3 từ) của bản cũ: {len(old_sentences)}; không còn nguyên văn trong bản mới: {len(missing)}"
            + (": " + " / ".join(missing[:10]) if missing else "") + "\n"
            f"- Từ có ở bản cũ mà mất ở bản mới: {sorted(old_words - new_words) or 'không'}\n"
            f"- Số liệu trước: {len(old_numbers)}, sau: {len(new_numbers)}; mất: {sorted(old_numbers - new_numbers) or 'không'}"
            f"; mới xuất hiện: {sorted(new_numbers - old_numbers) or 'không'}")


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;:])\s+|\n", re.sub(r"[#|*]", " ", text))
    return [re.sub(r"\s+", " ", part).strip(" -").lower() for part in parts if len(part.split()) >= 3]


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[#|*]|^\s*-\s", " ", text, flags=re.M)).lower()


def _not_vietnamese_section(results: list, baseline: dict) -> str:
    lines = []
    for result in results:
        if any(key in result.url for key in NOT_VI_PAGES):
            lines.append(f"- {result.url.split('/vi/')[-1]}: cũ {baseline[result.url]['reason'] or 'giữ'} → mới "
                         f"{result.reason or 'giữ'} ({result.text_len} ký tự, tiêu đề «{result.title}»)")
    adm = next(result for result in results if "DOT/ADM-tong-hop" in result.url)
    return ("## Bước 7 — NOT_VIETNAMESE\n\n" + "\n".join(lines) +
            f"\n\nDOT/ADM-tong-hop (chưa quyết): tiêu đề «{adm.title}»\n\n```\n{adm.text[:500]}\n```")


def _hub_section(results: list) -> str:
    hubs = sorted((result for result in results if result.reason == "HUB"), key=lambda result: result.text_len)
    lines = [f"### {result.text_len} ký tự — {result.url.split('/vi/')[-1]}\n```\n{result.text[:300]}\n```" for result in hubs]
    return f"## Bước 8 — HUB ({len(hubs)} trang, theo độ dài)\n\n" + "\n".join(lines)
