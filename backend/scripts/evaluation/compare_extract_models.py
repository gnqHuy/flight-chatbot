"""
scripts/evaluation/compare_extract_models.py — so 2 model extract trên golden_test_v2 từ kết quả evaluate_extract_intent đã chạy (không gọi
model): intent F1, entity F1, frame EM, state EM, qc accent (chính + phụ), latency; theo nhóm / độ khó / kiểu gõ;
ô sai khác nhau + McNemar (exact, 2 phía) trên state EM.

  python -m scripts.evaluation.compare_extract_models --a ft-v3-q4 --b ft-v4-q4

qc accent CHÍNH = evaluate_extract_intent (vietnamese_accents.accent_word_hits: chữ thường — đã không phân biệt hoa / thường; "đc" ≠ "dc").
qc accent PHỤ (thêm 01/12/2026, người dùng): như chính nhưng coi "đc" ≡ "dc" — nhãn golden_v2 có 3 câu đổi "dc" → "đc"
trong khi 6_final (dữ liệu v3) luôn giữ "dc". Chỉ số chính vẫn là chỉ số báo cáo chính; áp như nhau cho mọi model.
Đọc data/eval/out/<nhãn>_golden_test_v2.jsonl + golden_test_v2.json. Ghi data/finetune/v4/eval_golden_v2/compare_<a>_vs_<b>.md.
"""
import argparse
import json
import math
import statistics
from collections import defaultdict
from difflib import SequenceMatcher

from scripts import vietnamese_accents
from scripts.evaluation import evaluate_extract_intent
from scripts.extract_model import dataset_utils
from scripts.extract_model import golden_and_training_paths

OUT = golden_and_training_paths.V4_DATA / "eval_golden_v2"
EQUIVALENT_WORDS = {"đc": "dc"}          # chỉ số phụ: viết tắt "được" có / không dấu coi như nhau


def main() -> None:
    dataset_utils.setup_console()
    parser = argparse.ArgumentParser(description="So 2 model trên golden_test_v2 (không gọi model)")
    parser.add_argument("--a", required=True, help="nhãn model A (vd ft-v3-q4)")
    parser.add_argument("--b", required=True, help="nhãn model B (vd ft-v4-q4)")
    args = parser.parse_args()
    golden = {row["id"]: row for row in json.loads(golden_and_training_paths.GOLDEN_V2.read_text(encoding="utf-8"))}
    runs = {label: load_run(label, golden) for label in (args.a, args.b)}
    report = render(args.a, args.b, runs, golden)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"compare_{args.a}_vs_{args.b}.md"
    path.write_text(report, encoding="utf-8")
    print(report)
    print(f"→ {path}")


def load_run(label: str, golden: dict) -> dict[str, dict]:
    rows = {}
    for row in dataset_utils.read_jsonl(evaluate_extract_intent.OUT_DIR / f"{label}_{golden_and_training_paths.GOLDEN_V2.stem}.jsonl"):
        sample = evaluate_extract_intent._sample(golden[row["id"]])
        parsed = (row.get("output") or {}).get("parsed") or {"tasks": []}
        rows[row["id"]] = {**row["scores"], "latency_ms": row.get("latency_ms", 0),
                           "aux_hits": aux_accent_hits(sample, parsed["tasks"]), "parsed": parsed}
    return rows


def aux_accent_hits(sample, predicted_tasks: list[dict]) -> int:
    """Như evaluate_extract_intent._accent_scores (ghép task cùng intent đúng nhiều từ nhất) nhưng "đc" ≡ "dc"."""
    hits = 0
    unused = list(predicted_tasks)
    for gold, label in zip(sample.expected.tasks, sample.accented or []):
        intent = gold.intent.value if hasattr(gold.intent, "value") else gold.intent
        candidates = [task for task in unused if task.get("intent") == intent]
        if not candidates:
            continue
        best = max(candidates, key=lambda task: word_hits(task.get("query_context", ""), label))
        hits += word_hits(best.get("query_context", ""), label)
        unused.remove(best)
    return hits


def word_hits(predicted: str, gold: str) -> int:
    predicted_words = [EQUIVALENT_WORDS.get(word, word) for word in vietnamese_accents.accent_words(predicted)]
    gold_words = [EQUIVALENT_WORDS.get(word, word) for word in vietnamese_accents.accent_words(gold)]
    matcher = SequenceMatcher(None, [vietnamese_accents.strip_marks(word) for word in predicted_words],
                              [vietnamese_accents.strip_marks(word) for word in gold_words], autojunk=False)
    return sum(predicted_words[block.a + offset] == gold_words[block.b + offset]
               for block in matcher.get_matching_blocks() for offset in range(block.size))


# ── chỉ số ───────────────────────────────────────────────────────────────────────────────────────────────────

def metrics(rows: list[dict]) -> dict:
    def f1(prefix: str) -> float:
        tp = sum(row[f"{prefix}_tp"] for row in rows)
        predicted, gold = sum(row[f"{prefix}_pred"] for row in rows), sum(row[f"{prefix}_gold"] for row in rows)
        precision, recall = (tp / predicted if predicted else 0), (tp / gold if gold else 0)
        return 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    words = sum(row["accent_words"] for row in rows)
    latencies = sorted(row["latency_ms"] for row in rows)
    return {"n": len(rows), "intent_f1": f1("intent"), "entity_f1": f1("entity"),
            "frame_em": sum(row["frame_em"] for row in rows) / len(rows),
            "state_em": sum(row["state_em"] for row in rows) / len(rows),
            "accent": sum(row["accent_word_hits"] for row in rows) / words if words else None,
            "accent_aux": sum(row["aux_hits"] for row in rows) / words if words else None,
            "latency_avg": statistics.mean(latencies), "latency_p90": latencies[int(0.9 * (len(latencies) - 1))]}


def typing_of(row: dict) -> str:
    if not row["noisy"]:
        return "có dấu"
    return row["requirement"].split("kiểu gõ:")[-1].strip() if "kiểu gõ:" in row["requirement"] else "noisy"


def mcnemar_exact(b: int, c: int) -> float:
    """p 2 phía của kiểm định McNemar chính xác (nhị thức, p = 0.5) trên các cặp bất đồng b, c."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


# ── xuất ─────────────────────────────────────────────────────────────────────────────────────────────────────

def render(label_a: str, label_b: str, runs: dict, golden: dict) -> str:
    ids = sorted(set(runs[label_a]) & set(runs[label_b]))
    lines = [f"# golden_test_v2: {label_a} vs {label_b}", "",
             f"{len(ids)} ô · cùng current_time theo ô · llama-server cache_prompt=false · golden sha256 "
             f"{golden_and_training_paths.GOLDEN_V2_SHA256[:12]}… · mỗi model chạy 1 lần.", "",
             "qc accent chính = eval_intent (không phân biệt hoa / thường; \"đc\" ≠ \"dc\"); phụ = như chính, \"đc\" ≡ \"dc\".", ""]
    lines += table("Tổng", {"": ids}, runs, label_a, label_b, latency=True)
    for title, key in (("Theo nhóm", lambda i: golden[i]["group"]), ("Theo độ khó", lambda i: golden[i]["difficulty"]),
                       ("Theo kiểu gõ", lambda i: typing_of(golden[i]))):
        buckets = defaultdict(list)
        for sample_id in ids:
            buckets[key(sample_id)].append(sample_id)
        lines += table(title, dict(sorted(buckets.items())), runs, label_a, label_b)
    only_a = [i for i in ids if runs[label_a][i]["state_em"] and not runs[label_b][i]["state_em"]]
    only_b = [i for i in ids if runs[label_b][i]["state_em"] and not runs[label_a][i]["state_em"]]
    lines += ["## McNemar trên state EM", "",
              f"- {label_b} đúng, {label_a} sai: **{len(only_b)}** · {label_a} đúng, {label_b} sai: **{len(only_a)}** · "
              f"p (exact, 2 phía) = **{mcnemar_exact(len(only_a), len(only_b)):.4g}**", ""]
    for title, chosen, good, bad in ((f"{label_b} sai, {label_a} đúng", only_a, label_a, label_b),
                                     (f"{label_b} đúng, {label_a} sai", only_b, label_b, label_a)):
        lines += [f"### {title} ({len(chosen)})", ""]
        for sample_id in chosen:
            row = golden[sample_id]
            lines.append(f"- **{sample_id}** · {row['group']} · {row['difficulty']} · {typing_of(row)} — {row['user_message']}")
            lines.append(f"  - nhãn: `{compact(row['expected_output']['tasks'])}`")
            lines.append(f"  - {bad}: `{compact(runs[bad][sample_id]['parsed']['tasks'])}`")
        lines.append("")
    return "\n".join(lines)


def table(title: str, buckets: dict, runs: dict, label_a: str, label_b: str, latency: bool = False) -> list[str]:
    columns = ["intent_f1", "entity_f1", "frame_em", "state_em", "accent", "accent_aux"]
    header = "| | n | " + " | ".join(f"{name} {label_a} / {label_b}" for name in columns)
    header += " | latency TB (p90) ms |" if latency else " |"
    lines = [f"## {title}", "", header, "|" + "---|" * (len(columns) + 2 + (1 if latency else 0))]
    for name, ids in buckets.items():
        values = {label: metrics([runs[label][i] for i in ids]) for label in (label_a, label_b)}
        cells = [f"{fmt(values[label_a][column])} / {fmt(values[label_b][column])}" for column in columns]
        line = f"| {name or 'tất cả'} | {len(ids)} | " + " | ".join(cells)
        if latency:
            line += (f" | {values[label_a]['latency_avg']:.0f} ({values[label_a]['latency_p90']}) / "
                     f"{values[label_b]['latency_avg']:.0f} ({values[label_b]['latency_p90']})")
        lines.append(line + " |")
    return lines + [""]


def fmt(value) -> str:
    return "–" if value is None else f"{value:.3f}"


def compact(tasks: list[dict]) -> str:
    return json.dumps([{key: task[key] for key in ("intent", "entities") if task.get(key)} for task in tasks],
                      ensure_ascii=False)


if __name__ == "__main__":
    main()
