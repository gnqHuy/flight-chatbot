"""
scripts/extract_model/09_analyze_validation_errors.py — C0: điểm yếu của ft-v3 CHỈ trên val_eval (không dùng golden cũ / golden_v2 để
tránh rò rỉ khi chọn dữ liệu train v4).

  python -m scripts.extract_model.09_analyze_validation_errors [--pred data/eval/out/ft-v3-q4_val_eval.jsonl]

Đọc val_eval.json + file dự đoán của evaluate_extract_intent (đã chạy, không gọi model). So nhãn ↔ dự đoán bằng
10_audit_labels_with_llm.compare_tasks (ghép task cùng intent, liệt kê trường khác theo loại). Ghi data/finetune/v4/c0_val_eval_errors.md
+ .json: bảng theo nhóm, loại lệch, kiểu gõ, nhóm × loại.
"""
import importlib
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.schemas.chat_state import ExtractionOutput
from scripts.evaluation import evaluate_extract_intent
from scripts.extract_model import paths as finetune_paths
audit_labels_with_llm = importlib.import_module("scripts.extract_model.10_audit_labels_with_llm")
from scripts.extract_model import dataset_utils
from scripts.extract_model import golden_and_training_paths
from scripts.paths import BACKEND

DEFAULT_PRED = BACKEND / "data" / "eval" / "out" / "ft-v3-q4_val_eval.jsonl"
OUT_MD = golden_and_training_paths.V4_DATA / "c0_val_eval_errors.md"
OUT_JSON = golden_and_training_paths.V4_DATA / "c0_val_eval_errors.json"


def main() -> None:
    dataset_utils.setup_console()
    parser = argparse.ArgumentParser(description="Phân tích lỗi ft-v3 trên val_eval (không gọi model)")
    parser.add_argument("--pred", type=Path, default=DEFAULT_PRED)
    args = parser.parse_args()
    rows = {row["id"]: row for row in json.loads(finetune_paths.VAL_EVAL.read_text(encoding="utf-8"))}
    predictions = {row["id"]: row for row in dataset_utils.read_jsonl(args.pred)}
    results = [analyse(rows[sample_id], prediction) for sample_id, prediction in predictions.items()]
    report = build_report(results)
    dataset_utils.write_json(OUT_JSON, report)
    OUT_MD.write_text(render(report, args.pred), encoding="utf-8")
    print(f"{len(results)} mẫu → {OUT_MD}")


def analyse(row: dict, prediction: dict) -> dict:
    sample = evaluate_extract_intent._sample(row)
    scores = prediction["scores"]
    result = audit_labels_with_llm.Audit(id=row["id"], split="val_eval", group=row["group"], record={}, prediction={})
    parsed = (prediction["output"] or {}).get("parsed")
    if parsed:
        predicted = ExtractionOutput.model_validate(parsed).tasks
        audit_labels_with_llm.compare_tasks(sample, predicted, result)
    kinds = Counter(diff.split(":")[0] for diff in result.diffs)
    if result.qc_diffs:
        kinds["query_context"] += len(result.qc_diffs)
    if not parsed:
        kinds["không parse được"] += 1
    return {"id": row["id"], "group": row["group"], "typing": typing_of(row), "frame_em": scores["frame_em"],
            "state_em": scores["state_em"], "kinds": dict(kinds), "diffs": result.diffs, "qc_diffs": result.qc_diffs,
            "accent_words": scores.get("accent_words", 0), "accent_hits": scores.get("accent_word_hits", 0)}


def typing_of(row: dict) -> str:
    """Kiểu gõ của mẫu val_eval: variant base có dấu / base không dấu sẵn (noisy) / -nd bỏ hết dấu / -pd bỏ một phần."""
    variant = row.get("variant", "base")
    if variant != "base":
        return {"nd": "bỏ hết dấu (-nd)", "pd": "bỏ một phần (-pd)", "ev": "bỏ hết dấu (-ev, chỉ đo)"}.get(variant, variant)
    return "có dấu" if row.get("accented") else "gốc không dấu / viết tắt"


def build_report(results: list[dict]) -> dict:
    def table(key: str) -> dict:
        buckets = defaultdict(list)
        for result in results:
            buckets[result[key]].append(result)
        return {name: summary(items) for name, items in sorted(buckets.items())}

    kinds = Counter()
    group_kind = defaultdict(Counter)
    for result in results:
        for kind, count in result["kinds"].items():
            kinds[kind] += count
            group_kind[result["group"]][kind] += count
    examples = defaultdict(list)
    for result in results:
        for diff in result["diffs"] + [f"query_context: {qc}" for qc in result["qc_diffs"]]:
            kind = diff.split(":")[0]
            if len(examples[kind]) < 6:
                examples[kind].append(f"{result['id']} ({result['group']}): {diff}")
    return {"total": summary(results), "by_group": table("group"), "by_typing": table("typing"),
            "kinds": dict(kinds.most_common()), "group_kind": {group: dict(counter) for group, counter in group_kind.items()},
            "examples": dict(examples)}


def summary(items: list[dict]) -> dict:
    words = sum(item["accent_words"] for item in items)
    return {"n": len(items), "frame_em": round(sum(item["frame_em"] for item in items) / len(items), 3),
            "state_em": round(sum(item["state_em"] for item in items) / len(items), 3),
            "sai": sum(1 for item in items if not (item["frame_em"] and item["state_em"])),
            "qc_accent_word_acc": round(sum(item["accent_hits"] for item in items) / words, 3) if words else None}


def render(report: dict, pred_path: Path) -> str:
    lines = ["# C0 — điểm yếu ft-v3 trên val_eval", "",
             f"Nguồn: {finetune_paths.short(pred_path)} (đã chạy, không gọi model) · val_eval {report['total']['n']} mẫu. "
             "Chỉ dùng val_eval để chọn điểm yếu (golden cũ / golden_v2 không dùng — tránh rò rỉ).", "",
             f"Tổng: frame EM {report['total']['frame_em']} · state EM {report['total']['state_em']} · "
             f"sai {report['total']['sai']} · qc_accent_word_acc {report['total']['qc_accent_word_acc']}", ""]
    for title, key in (("Theo nhóm", "by_group"), ("Theo kiểu gõ", "by_typing")):
        lines += [f"## {title}", "", "| | n | sai | frame EM | state EM | qc_accent |", "|---|---|---|---|---|---|"]
        rows = sorted(report[key].items(), key=lambda item: item[1]["state_em"])
        lines += [f"| {name} | {value['n']} | {value['sai']} | {value['frame_em']} | {value['state_em']} | "
                  f"{value['qc_accent_word_acc']} |" for name, value in rows]
        lines.append("")
    lines += ["## Theo loại lệch (số trường / task)", "", "| loại | số |", "|---|---|"]
    lines += [f"| {kind} | {count} |" for kind, count in report["kinds"].items()]
    lines += ["", "## Nhóm × loại lệch", ""]
    for group, counter in sorted(report["group_kind"].items(), key=lambda item: -sum(item[1].values())):
        lines.append(f"- {group}: " + ", ".join(f"{kind} {count}" for kind, count in
                                                sorted(counter.items(), key=lambda item: -item[1])))
    lines += ["", "## Ví dụ theo loại", ""]
    for kind, items in report["examples"].items():
        lines += [f"### {kind}", *[f"- {item}" for item in items], ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
