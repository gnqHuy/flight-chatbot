"""
scripts/knowledge_base/14_deduplicate_chunks.py — giai đoạn E3 (28/11/2026, người dùng duyệt): khử trùng toàn kho, KHÔNG gọi LLM.

    EMBED_DEVICE=cuda KB_DIR=data/kb python -m scripts.knowledge_base.14_deduplicate_chunks

Đọc data/kb/chunks/e2_chunks.jsonl (chunk E1 + context_line). Hai luật, chỉ trong CÙNG hãng (gộp khác hãng làm mất
thông tin hãng — truy xuất lọc theo hãng) VÀ CÙNG tiêu đề trang (duyệt E3 28/11/2026: gộp 2 trang điều kiện giá vé khác
khu vực / hạng thì bản giữ chỉ mang header 1 khu vực; cùng trang ⇒ cùng tiêu đề):
  1. trùng tuyệt đối: nội dung chuẩn hoá (chữ thường, bỏ dấu câu / ký hiệu danh sách, gộp khoảng trắng) giống hệt;
  2. gần trùng: cosine ≥ NEAR_THRESHOLD trên vector CHỈ NỘI DUNG (không header / câu ngữ cảnh) VÀ header giống nhau sau
     chuẩn hoá (normalize_header) VÀ tập số liệu của nội
     dung giống hệt (bảng phí theo khu vực cùng khuôn khác số → giữ cả hai).
Giữ bản tầng cao hơn (tier nhỏ hơn), hoà → nội dung dài hơn → id; URL của bản bị gộp (khác URL bản giữ) vào alt_urls.
Không gom cụm bắc cầu: xét cặp theo cosine giảm dần, bản đã bị gộp không giữ bản khác, bản đã giữ bản khác không bị
gộp — mỗi bản bị gộp đều giống TRỰC TIẾP bản giữ.
Embed bằng AITeamVN/Vietnamese_Embedding (rag/embeddings.embed_documents; EMBED_DEVICE đặt trên dòng lệnh).
Ghi: data/kb/chunks/e3_chunks.jsonl; data/kb_stats/2026-11-28/e3_dedup/ (summary.md, merged_pairs.md, near_miss.md).
"""
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from scripts.paths import DATA

CHUNK_DIR = DATA / "kb" / "chunks"
REPORT_DIR = DATA / "kb_stats" / "2026-11-28" / "e3_dedup"
NEAR_THRESHOLD = 0.92
CANDIDATE_FLOOR = 0.85            # cặp từ ngưỡng này trở lên mới xét / báo cáo gần ngưỡng
NEAR_MISS_SHOWN = 20
EMBED_BATCH = 32
NO_TIER = 9                       # chunk không có tầng xếp sau mọi tầng
# gần trùng: bản bị gộp dài hơn bản giữ quá 1,2 lần → KHÔNG gộp. Chạy E3 đầu (28/11/2026): bản tầng cao là câu trả lời
# sơ sài ("Đáp: Câu hỏi về giấy tờ cần chuẩn bị…") còn bản tầng thấp đủ danh sách giấy tờ — gộp là mất nội dung
KEEPER_MIN_SHARE = 1.2
PUNCTUATION = re.compile(r"[^\w\s]", re.U)
HEADER_SEPARATOR = " › "              # chunk_v6.make_header
LEADING_NUMBER = re.compile(r"^\s*(?:\d{1,3}|[a-zđ])(?:[.)]\s*|\s+)", re.I)   # "7. ", "a) ", "01 "
LIST_MARKER = re.compile(r"(?m)^\s*[-*•+]\s*")


@dataclass
class Merge:
    keeper: str
    removed: str
    rule: str                     # exact | near
    cosine: float | None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb")
        return 1
    chunks = [json.loads(line) for line in open(CHUNK_DIR / "e2_chunks.jsonl", encoding="utf-8")]
    by_id = {chunk["id"]: chunk for chunk in chunks}
    exact_merges = exact_duplicates(chunks)
    removed = {merge.removed for merge in exact_merges}
    remaining = [chunk for chunk in chunks if chunk["id"] not in removed]
    started = time.time()
    vectors = embed_contents(remaining)
    embed_seconds = time.time() - started
    candidates = candidate_pairs(remaining, vectors)
    near_merges, near_miss = near_duplicates(remaining, candidates, locked=keepers_of(exact_merges))
    merges = exact_merges + near_merges
    result = apply_merges(chunks, merges)
    write_jsonl(CHUNK_DIR / "e3_chunks.jsonl", result)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    write_summary(chunks, result, exact_merges, near_merges, near_miss, candidates, embed_seconds)
    write_pairs(by_id, near_merges, exact_merges)
    write_near_miss(by_id, near_miss)
    print(f"{len(chunks)} → {len(result)} chunk (trùng tuyệt đối {len(exact_merges)}, gần trùng {len(near_merges)}); "
          f"embed {embed_seconds:.0f} s")
    return 0


# ── trùng tuyệt đối ────────────────────────────────────────────────────────────────────────────────────────────

def normalize(content: str) -> str:
    text = unicodedata.normalize("NFC", content).lower()
    text = LIST_MARKER.sub(" ", text)
    text = PUNCTUATION.sub(" ", text)
    return " ".join(text.split())


def content_hash(content: str) -> str:
    """Hash nội dung đã chuẩn hoá (không header / context_line) — payload; retrieval gộp chunk cùng hash sau rerank."""
    return hashlib.sha1(normalize(content).encode("utf-8")).hexdigest()


def keep_order(chunk: dict) -> tuple:
    """Bản được giữ: tầng cao hơn (số nhỏ), rồi nội dung dài hơn, rồi id."""
    return (chunk["tier"] if chunk["tier"] is not None else NO_TIER, -len(chunk["content"]), chunk["id"])


def exact_duplicates(chunks: list[dict]) -> list[Merge]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for chunk in chunks:
        groups[(chunk["airline"], chunk["title"], normalize(chunk["content"]))].append(chunk)
    merges = []
    for members in groups.values():
        if len(members) < 2:
            continue
        keeper, *others = sorted(members, key=keep_order)
        merges += [Merge(keeper["id"], other["id"], "exact", None) for other in others]
    return merges


def keepers_of(merges: list[Merge]) -> set[str]:
    return {merge.keeper for merge in merges}


# ── gần trùng ──────────────────────────────────────────────────────────────────────────────────────────────────

def embed_contents(chunks: list[dict]):
    import numpy as np

    from app.ai_orchestrator.rag import embeddings

    vectors = embeddings.embed_documents([chunk["content"] for chunk in chunks], batch_size=EMBED_BATCH)
    return np.asarray(vectors, dtype="float32")        # đã chuẩn hoá → tích vô hướng = cosine


def candidate_pairs(chunks: list[dict], vectors) -> list[tuple[float, int, int]]:
    """Cặp (cosine, i, j) cùng hãng + cùng tiêu đề, cosine ≥ CANDIDATE_FLOOR, i < j — tính theo khối để không giữ cả ma trận."""
    import numpy as np

    groups = np.array([f"{chunk['airline']}|{chunk['title']}" for chunk in chunks])     # cùng hãng + cùng tiêu đề
    pairs = []
    block = 1024
    for start in range(0, len(chunks), block):
        scores = vectors[start:start + block] @ vectors.T
        rows, columns = np.nonzero(scores >= CANDIDATE_FLOOR)
        for row, column in zip(rows, columns):
            i = start + int(row)
            j = int(column)
            if i < j and groups[i] == groups[j]:
                pairs.append((float(scores[row, column]), i, j))
    return sorted(pairs, reverse=True)


def content_numbers(content: str) -> frozenset[str]:
    from app.services.data_pipeline.steps import number_check
    return frozenset(number_check.numbers(content))


def normalize_header(header: str) -> str:
    """Header "<tiêu đề> › <path>" để so gần trùng (duyệt 28/11/2026: chỉ gộp gần trùng khi header GIỐNG NHAU — 2 mục
    khác tên cùng trang, vd "Nâng hạng mua trước" và "Nâng hạng giờ chót", nội dung gần giống vẫn là 2 thông tin):
    bỏ số thứ tự đầu mỗi phần ("7." "a." "01"), chữ thường, gộp khoảng trắng."""
    parts = [LEADING_NUMBER.sub("", part).lower() for part in header.split(HEADER_SEPARATOR)]
    return HEADER_SEPARATOR.join(" ".join(part.split()) for part in parts)


def near_duplicates(chunks: list[dict], candidates, locked: set[str]) -> tuple[list[Merge], list[tuple]]:
    """Gộp cặp ≥ NEAR_THRESHOLD có cùng tập số; không bắc cầu (xem docstring file). Trả (gộp, cặp gần ngưỡng
    không gộp kèm lý do)."""
    numbers = [content_numbers(chunk["content"]) for chunk in chunks]
    removed: set[str] = set()
    keepers: set[str] = set(locked)
    merges, near_miss = [], []
    for score, i, j in candidates:
        first, second = chunks[i], chunks[j]
        if score < NEAR_THRESHOLD:
            near_miss.append((score, first["id"], second["id"], "dưới ngưỡng cosine"))
            continue
        if numbers[i] != numbers[j]:
            near_miss.append((score, first["id"], second["id"], "khác số liệu"))
            continue
        if normalize_header(first["header"]) != normalize_header(second["header"]):
            near_miss.append((score, first["id"], second["id"], "khác header"))
            continue
        keeper, other = sorted((first, second), key=keep_order)
        if len(other["content"]) > KEEPER_MIN_SHARE * len(keeper["content"]):
            near_miss.append((score, first["id"], second["id"], "bản tầng thấp dài hơn rõ — gộp sẽ mất nội dung"))
            continue
        if keeper["id"] in removed or other["id"] in removed or other["id"] in keepers:
            near_miss.append((score, first["id"], second["id"], "bỏ qua — tránh bắc cầu"))
            continue
        merges.append(Merge(keeper["id"], other["id"], "near", score))
        removed.add(other["id"])
        keepers.add(keeper["id"])
    return merges, near_miss


# ── kết quả ────────────────────────────────────────────────────────────────────────────────────────────────────

def apply_merges(chunks: list[dict], merges: list[Merge]) -> list[dict]:
    by_id = {chunk["id"]: chunk for chunk in chunks}
    removed = {merge.removed for merge in merges}
    absorbed: dict[str, list[Merge]] = defaultdict(list)
    for merge in merges:
        absorbed[merge.keeper].append(merge)
    result = []
    for chunk in chunks:
        if chunk["id"] in removed:
            continue
        alt_urls = list(chunk.get("alt_urls") or [])
        merged = []
        for merge in absorbed.get(chunk["id"], []):
            other = by_id[merge.removed]
            if other["url"] != chunk["url"] and other["url"] not in alt_urls:
                alt_urls.append(other["url"])
            merged.append({"id": other["id"], "url": other["url"], "rule": merge.rule, "cosine": merge.cosine})
        result.append({**chunk, "alt_urls": alt_urls, "merged_duplicates": merged,
                       "content_hash": content_hash(chunk["content"])})
    return result


def write_jsonl(path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_summary(chunks, result, exact_merges, near_merges, near_miss, candidates, embed_seconds) -> None:
    def count_by_airline(rows):
        counts = defaultdict(int)
        for row in rows:
            counts[row["airline"]] += 1
        return dict(sorted(counts.items()))
    rejected_numbers = sum(1 for item in near_miss if item[3] == "khác số liệu")
    rejected_bridge = sum(1 for item in near_miss if item[3].startswith("bỏ qua"))
    lines = ["# E3 — khử trùng toàn kho\n",
             "| Bước | Số chunk | Theo hãng |", "|---|---|---|",
             f"| Trước (E2) | {len(chunks)} | {count_by_airline(chunks)} |",
             f"| Bỏ trùng tuyệt đối | −{len(exact_merges)} | |",
             f"| Bỏ gần trùng (cosine ≥ {NEAR_THRESHOLD} + cùng số liệu) | −{len(near_merges)} | |",
             f"| Sau | {len(result)} | {count_by_airline(result)} |\n",
             f"- Cặp cùng hãng cosine ≥ {CANDIDATE_FLOOR}: {len(candidates)}; ≥ {NEAR_THRESHOLD} nhưng khác số liệu "
             f"(giữ cả hai — vd bảng phí theo khu vực): {rejected_numbers}; bỏ qua để tránh bắc cầu: {rejected_bridge}",
             f"- Chunk giữ có alt_urls: {sum(1 for row in result if row['alt_urls'])}",
             f"- Embed nội dung: {embed_seconds:.0f} s (EMBED_DEVICE={os.getenv('EMBED_DEVICE', 'auto')})",
             "- Chi tiết: merged_pairs.md (cặp đã gộp, 2 bản cạnh nhau), near_miss.md (20 cặp gần ngưỡng không gộp)"]
    (REPORT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _side_by_side(keeper: dict, other: dict, title: str) -> list[str]:
    def cell(chunk):
        return (f"{chunk['airline']} tầng {chunk['tier']} · {chunk['url']}<br>**{chunk['header'][:150]}**<br>"
                + chunk["content"][:700].replace("|", "\\|").replace("\n", "<br>"))
    return [title, "", "| Giữ | Gộp vào bản giữ |", "|---|---|", f"| {cell(keeper)} | {cell(other)} |", ""]


def write_pairs(by_id, near_merges, exact_merges) -> None:
    lines = [f"# Cặp gần trùng ĐÃ GỘP ({len(near_merges)}), cosine giảm dần\n"]
    for number, merge in enumerate(near_merges, start=1):
        lines += _side_by_side(by_id[merge.keeper], by_id[merge.removed],
                               f"## {number}. cosine {merge.cosine:.4f}")
    lines.append(f"\n# Trùng tuyệt đối ĐÃ GỘP ({len(exact_merges)})\n")
    lines.append("| Giữ (URL › header) | Gộp (URL › header) |")
    lines.append("|---|---|")
    for merge in exact_merges:
        keeper, other = by_id[merge.keeper], by_id[merge.removed]
        lines.append(f"| {keeper['url']} › {keeper['header'][:90]} | {other['url']} › {other['header'][:90]} |")
    (REPORT_DIR / "merged_pairs.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_near_miss(by_id, near_miss) -> None:
    shown = sorted(near_miss, key=lambda item: abs(item[0] - NEAR_THRESHOLD))[:NEAR_MISS_SHOWN]
    shown.sort(reverse=True)
    lines = [f"# {len(shown)} cặp gần ngưỡng {NEAR_THRESHOLD} KHÔNG gộp (cosine gần ngưỡng nhất)\n"]
    for number, (score, first_id, second_id, reason) in enumerate(shown, start=1):
        lines += _side_by_side(by_id[first_id], by_id[second_id], f"## {number}. cosine {score:.4f} — {reason}")
    (REPORT_DIR / "near_miss.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
