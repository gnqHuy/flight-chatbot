"""
scripts/evaluation/build_extract_comparison_table.py — Bảng 4.4 mới: so các model extract trên golden_test_v2 (400 câu) từ kết quả evaluate_extract_intent
đã chạy (không gọi model). Chỉ số / chấm dùng chung compare_extract_models (accent chính = evaluate_extract_intent; phụ: "đc" ≡ "dc").

  python -m scripts.evaluation.build_extract_comparison_table

Ghi data/finetune/v4/eval_golden_v2/table_4_4.md.
"""
import json
from collections import defaultdict

from scripts.extract_model import dataset_utils
from scripts.evaluation import compare_extract_models
from scripts.extract_model import golden_and_training_paths

# (nhãn kết quả evaluate_extract_intent, tên hiển thị, ghi chú cách chạy)
MODELS = [
    ("ft-v4-q4", "Qwen3.5-2B ft-v4 (Q4_K_M)", "llama-server, EXTRACT_PROMPT_FT, checkpoint cuối 603/603"),
    ("ft-v3-q4", "Qwen3.5-2B ft-v3 (Q4_K_M)", "llama-server, EXTRACT_PROMPT_FT, checkpoint best eval_loss 440"),
    ("qwen35-2b-base-q4", "Qwen3.5-2B gốc (Q4_K_M)", "llama-server, EXTRACT_PROMPT_MINI (chưa finetune)"),
    ("luna56", "GPT-5.6 Luna", "OpenAI, EXTRACT_PROMPT_MINI, function calling, reasoning none, temperature 0"),
    ("luna6", "GPT-6 Luna", "OpenAI, EXTRACT_PROMPT_MINI, function calling, reasoning none, temperature 0"),
    ("gemini35-flash-lite", "Gemini 3.5 Flash-Lite", "google.genai models/gemini-3.5-flash-lite (3.5-flash-lite-07-2026), "
                                                      "EXTRACT_PROMPT_MINI, response_json_schema, temperature 0, thinking minimal"),
]
PAIRS = [("ft-v4-q4", "luna56"), ("ft-v4-q4", "gemini35-flash-lite"), ("ft-v4-q4", "ft-v3-q4")]


def main() -> None:
    dataset_utils.setup_console()
    golden = {row["id"]: row for row in json.loads(golden_and_training_paths.GOLDEN_V2.read_text(encoding="utf-8"))}
    runs = {label: compare_extract_models.load_run(label, golden) for label, *_ in MODELS}
    ids = sorted(set.intersection(*(set(run) for run in runs.values())))
    names = {label: name for label, name, _ in MODELS}
    lines = ["# Bảng 4.4 (mới) — bóc tách ý định trên golden_test_v2", "",
             f"{len(ids)} câu · golden_test_v2 sha256 `{golden_and_training_paths.GOLDEN_V2_SHA256}` · mỗi model chạy đúng 1 lần · "
             "current_time theo từng ô · cùng bộ chấm eval_intent · llama-server cache_prompt=false.", "",
             "| Model | intent F1 | entity F1 | frame EM | state EM | accent | accent phụ (đc≡dc) | latency TB (ms) | lỗi gọi/parse |",
             "|---|---|---|---|---|---|---|---|---|"]
    for label, name, _ in MODELS:
        rows = [runs[label][i] for i in ids]
        value = compare_extract_models.metrics(rows)
        errors = sum(1 for row in rows if not row["parsed_ok"])
        lines.append(f"| {name} | {value['intent_f1']:.3f} | {value['entity_f1']:.3f} | {value['frame_em']:.3f} | "
                     f"**{value['state_em']:.3f}** | {value['accent']:.3f} | {value['accent_aux']:.3f} | "
                     f"{value['latency_avg']:.0f} | {errors} |")
    lines += ["", "## McNemar (exact, 2 phía) trên state EM", "",
              "| Cặp | A đúng, B sai | A sai, B đúng | p |", "|---|---|---|---|"]
    for left, right in PAIRS:
        only_left = sum(1 for i in ids if runs[left][i]["state_em"] and not runs[right][i]["state_em"])
        only_right = sum(1 for i in ids if runs[right][i]["state_em"] and not runs[left][i]["state_em"])
        lines.append(f"| {names[left]} (A) vs {names[right]} (B) | {only_left} | {only_right} | "
                     f"{compare_extract_models.mcnemar_exact(only_left, only_right):.4g} |")
    lines += ["", "## State EM theo nhóm", "", "| Nhóm | n | " + " | ".join(names[label] for label, *_ in MODELS) + " |",
              "|---|---|" + "---|" * len(MODELS)]
    buckets = defaultdict(list)
    for sample_id in ids:
        buckets[golden[sample_id]["group"]].append(sample_id)
    for group, members in sorted(buckets.items()):
        cells = [f"{sum(runs[label][i]['state_em'] for i in members) / len(members):.3f}" for label, *_ in MODELS]
        lines.append(f"| {group} | {len(members)} | " + " | ".join(cells) + " |")
    lines += ["", "## Cách chạy từng model", ""] + [f"- **{name}**: {note}" for _, name, note in MODELS]
    lines += ["", "## Ghi chú về bộ test", "",
              "- Câu golden_test_v2 do **gpt-5.6-terra** viết (từ khung 400 ô); nhãn do **gemini-3.1-pro-preview** gán (không "
              "thấy yêu cầu viết của ô) và **người duyệt toàn bộ** 400 ô (review_v2 + quyết định duyệt, changes_v2.md).",
              "- **GPT-5.6 Luna / GPT-6 Luna không tham gia tạo bộ test** (không viết câu, không gán / soát nhãn).",
              "- Gemini 3.5 Flash-Lite cùng họ Gemini với model gán nhãn (gemini-3.1-pro-preview) — lưu ý khi đọc kết quả của "
              "model này.",
              "- accent = qc_accent_word_acc của eval_intent (không phân biệt hoa / thường; \"đc\" ≠ \"dc\"); accent phụ coi "
              "\"đc\" ≡ \"dc\" (golden_v2 có 3 câu nhãn đổi \"dc\" → \"đc\").", ""]
    out = golden_and_training_paths.V4_DATA / "eval_golden_v2" / "table_4_4.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"→ {out}")


if __name__ == "__main__":
    main()
