"""
scripts/evaluation/report_retrieval_benchmark.py — BƯỚC 2.3 (chạy lại A–E): đối chứng "cận trên" + báo cáo + phân tích + xuất file.

    python -m scripts.evaluation.report_retrieval_benchmark control   # câu FAQ GỐC làm câu tìm (phần A, 4 cấu hình, lọc như raw) → results/control_faq/
    python -m scripts.evaluation.report_retrieval_benchmark report    # results_summary.md + part_e_review.md + misses_all_d4_extract.jsonl

control: gọi lại item_tasks(mode="faq") / run_item / score_item của evaluate_retrieval_benchmark (cùng hàm truy xuất của hệ thống),
  nạp embedding + reranker, chỉ đọc Qdrant. report: CHỈ đọc file kết quả (per_item, extract_queries, run_config,
  reproducibility của các lần chạy trước) + dữ liệu; đọc Qdrant lấy nội dung chunk cho ví dụ trượt. Không gọi LLM.
Phân tích: bootstrap 95 % (10.000 lần, seed 42, lấy mẫu lại theo câu); McNemar chính xác (nhị thức 2 phía) trên các cặp
  câu ghép; nhóm theo overlap_word (A + B chia 3 nhóm theo phân vị 1/3, 2/3; E là nhóm 4); BM25 ↔ dense cứu nhau (Hit@10).
Ghi: results/results_summary.md (thay bản do evaluate_retrieval_benchmark tự sinh), results/misses_all_d4_extract.jsonl,
  part_e_review.md (thư mục rag_eval_v2).
"""
import argparse
import asyncio
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np

from scripts.evaluation import build_retrieval_benchmark as base
from scripts.evaluation import evaluate_retrieval_benchmark as run

RESULTS = run.RESULTS
CONTROL_DIR = RESULTS / "control_faq"
RUN1 = base.OUT_DIR / "results_run1"
RUN2 = RESULTS / "run2_now_time"
CHECK_DIR = RESULTS / "check_fixed_time"
REVIEW_FILE = base.OUT_DIR / "part_e_review.md"
MISSES_ALL = RESULTS / "misses_all_d4_extract.jsonl"
BOOTSTRAP_ROUNDS = 10_000
BOOTSTRAP_SEED = 42
METRICS = ("hit@1", "hit@5", "hit@10", "rr")
METRIC_NAMES = {"hit@1": "Hit@1", "hit@5": "Hit@5", "hit@10": "Hit@10", "rr": "MRR@10", "ndcg@10": "nDCG@10"}
MCNEMAR_PAIRS = ((("d4", "extract"), ("d4", "raw")), (("d4", "extract"), ("hybrid_norerank", "extract")),
                 (("d4", "extract"), ("dense_only", "extract")),
                 (("hybrid_norerank", "extract"), ("dense_only", "extract")),
                 (("d4", "extract"), ("d4_top10", "extract")), (("d4_top10", "extract"), ("dense_only", "extract")))
RESCUE_EXAMPLES = 5
# thí nghiệm nguyên nhân (30/11/2026, llama-server, chỉ model local): cùng prompt gọi 2 lần / đổi giờ 17:14 ↔ 21:12
DETERMINISM_FACTS = {"same_prompt_twice_differs": "0 / 90", "time_change_items": "20 / 45",
                     "cache_on_check": "19 / 20 (2 lần, kể cả gửi câu làm nóng trước mỗi câu)",
                     "cache_off_check": "20 / 20"}


def main() -> None:
    parser = argparse.ArgumentParser(description="rag_eval_v2: đối chứng cận trên + báo cáo + phân tích")
    parser.add_argument("command", choices=("control", "report"))
    command = parser.parse_args().command
    digest = run.verify_dataset(run.ALL_PARTS)
    items = [json.loads(line) for line in run.DATASET.open(encoding="utf-8")]
    if command == "control":
        asyncio.run(run_control([item for item in items if item["part"] == "A"], digest))
    else:
        write_report(items)


# ── đối chứng cận trên ───────────────────────────────────────────────────────────────────────────────────────

async def run_control(items: list[dict], digest: dict) -> None:
    run.check_qdrant()
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    settings = run.config_settings()
    started_at = datetime.now().isoformat(timespec="seconds")
    run.embeddings.warm_up()
    for config_name in run.CONFIGS:
        rows = []
        for item in items:
            tasks = run.item_tasks(item, None, "faq")
            item_run = await run.run_item(config_name, tasks, settings[config_name])
            if item_run.errors:
                raise SystemExit(f"{config_name} {item['id']}: {item_run.errors[0]} — DỪNG")
            rows.append(run.score_item(item, item_run, tasks, "faq"))
        run.write_jsonl(CONTROL_DIR / f"per_item_{config_name}_faq.jsonl", rows)
        print(f"xong {config_name}/faq", flush=True)
    (CONTROL_DIR / "run_config.json").write_text(json.dumps({
        "purpose": "đối chứng cận trên: câu hỏi FAQ GỐC (nguyên văn, bỏ số mục đầu câu) làm câu tìm, phần A",
        "filters": "như chế độ raw: VN + VJ (d4 tách riêng từng hãng), phạm vi detect_scope, category chính sách",
        "configs": {name: settings[name].as_dict() for name in run.CONFIGS}, "sha256": digest,
        "started_at": started_at, "finished_at": datetime.now().isoformat(timespec="seconds")},
        ensure_ascii=False, indent=1), encoding="utf-8")


# ── đọc kết quả ──────────────────────────────────────────────────────────────────────────────────────────────

def load_jsonl(path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def load_results() -> dict[tuple[str, str], list[dict]]:
    return {(config_name, mode): load_jsonl(RESULTS / f"per_item_{config_name}_{mode}.jsonl")
            for config_name in run.CONFIGS for mode in run.MODES}


def select(rows: list[dict], parts: str) -> list[dict]:
    return [row for row in rows if row["part"] in parts]


def mean(values) -> float:
    values = list(values)
    return statistics.mean(values) if values else float("nan")


def metric_values(rows: list[dict]) -> dict:
    return {key: mean(row[key] for row in rows) for key in METRICS + ("ndcg@10",)} | {"n": len(rows)}


def cells(values: dict, keys=("hit@1", "hit@5", "hit@10", "rr", "ndcg@10")) -> str:
    return " | ".join(f"{values[key]:.3f}" for key in keys) + f" | {values['n']}"


HEADER = "| Hit@1 | Hit@5 | Hit@10 | MRR@10 | nDCG@10 | n |"
RULE = "|---|---|---|---|---|---|"


# ── báo cáo ──────────────────────────────────────────────────────────────────────────────────────────────────

def write_report(items: list[dict]) -> None:
    by_id = {item["id"]: item for item in items}
    results = load_results()
    extracted = load_jsonl(RESULTS / run.EXTRACT_FILE.name)
    config_record = json.loads((RESULTS / "run_config.json").read_text(encoding="utf-8"))
    lines = header_lines(items, config_record)
    lines += main_tables(results)
    lines += part_tables(results, by_id)
    lines += part_c_tables(results, by_id)
    lines += part_d_table(results)
    lines += breakdown_tables(results, by_id)
    lines += stability_table(results, by_id)
    lines += latency_table(results)
    lines += extract_section(extracted, by_id)
    lines += miss_example_lines(results[("d4", "extract")], by_id)
    # thư mục kết quả riêng (RAG_EVAL_RESULTS_DIR) không có các lần chạy cũ → chỉ kiểm tái lập trong chính lần chạy này
    lines += reproducibility_section(results) if RUN2.exists() else self_check_section()
    lines += analysis_sections(results, by_id)
    lines += reading_notes(items)
    (RESULTS / "results_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_part_e_review(items)
    copy_misses()
    print(f"Ghi {RESULTS / 'results_summary.md'}, {REVIEW_FILE}, {MISSES_ALL}")


def header_lines(items: list[dict], config_record: dict) -> list[str]:
    parts = Counter(item["part"] for item in items)
    return [f"# rag_eval_v2 — kết quả truy xuất A–E (chạy lại, {datetime.now():%d/%m/%Y})", "",
            f"Bộ dữ liệu rag_eval_v2.jsonl: {len(items)} câu (A {parts['A']}, B {parts['B']}, C {parts['C']}, "
            f"D {parts['D']}, E {parts['E']}); sha256 A–D `{config_record['sha256_AD']}`, A–E "
            f"`{config_record['sha256_AE']}` (khớp thẻ dữ liệu). Kho {config_record['collection']} → "
            f"{config_record['collection_target']}.",
            f"Extract: current_time CỐ ĐỊNH {run.FIXED_TIME} ({', '.join(config_record.get('extract_current_time', []))}), "
            "llama-server không dùng bộ nhớ đệm prompt (cache_prompt = false — xem mục 12). "
            f"Chế độ đã chạy: {', '.join(config_record.get('modes_run', []))}; extract: "
            f"{config_record.get('models', {}).get('extract', '?')}.",
            "Chấm nghiêm ngặt, không giám khảo: đoạn đúng = relevant ∪ equivalent. A, B, E: top 10 sau gộp (nhiều tác vụ / "
            "hãng: điểm giảm dần, bỏ trùng). C: mỗi hãng chấm trên danh sách riêng của hãng (mục 4).", ""]


def main_tables(results: dict) -> list[str]:
    lines = ["## 1. Bảng chính — phần A + B", "", "| Cấu hình | Chế độ " + HEADER, "|---|---" + RULE]
    for (config_name, mode), rows in results.items():
        lines.append(f"| {config_name} | {mode} | " + cells(metric_values(select(rows, "AB"))) + " |")
    lines += ["", "## 2. Phần E riêng (50 câu \"trùng từ\", thêm sau lần chạy đầu)", "",
              "| Cấu hình | Chế độ " + HEADER, "|---|---" + RULE]
    for (config_name, mode), rows in results.items():
        lines.append(f"| {config_name} | {mode} | " + cells(metric_values(select(rows, "E"))) + " |")
    lines += ["", "## 3. A + B (bảng chính) và A + B + E đặt cạnh nhau", "",
              "| Cấu hình | Chế độ | A+B Hit@1 | A+B Hit@5 | A+B Hit@10 | A+B MRR@10 | A+B nDCG@10 | A+B+E Hit@1 | "
              "A+B+E Hit@5 | A+B+E Hit@10 | A+B+E MRR@10 | A+B+E nDCG@10 |", "|---|---|" + "---|" * 10]
    for (config_name, mode), rows in results.items():
        ab, abe = metric_values(select(rows, "AB")), metric_values(select(rows, "ABE"))
        keys = ("hit@1", "hit@5", "hit@10", "rr", "ndcg@10")
        lines.append(f"| {config_name} | {mode} | " + " | ".join(f"{ab[key]:.3f}" for key in keys) + " | "
                     + " | ".join(f"{abe[key]:.3f}" for key in keys) + " |")
    lines.append("")
    return lines


def part_tables(results: dict, by_id: dict) -> list[str]:
    lines = ["## 3b. d4 theo phần", "", "| Chế độ | Phần " + HEADER, "|---|---" + RULE]
    for mode in run.MODES:
        for part in "ABE":
            lines.append(f"| {mode} | {part} | " + cells(metric_values(select(results[("d4", mode)], part))) + " |")
    lines.append("")
    return lines


def part_c_tables(results: dict, by_id: dict) -> list[str]:
    lines = ["## 4. Phần C (23 câu, đáp án của 2 hãng)", "",
             "Cách chấm (sửa trước lần chạy lại): hệ thống GIỮ RIÊNG từng hãng — rag/retrieval.py:224-232 tìm + rerank "
             "riêng từng hãng, :324-332 mỗi hãng giữ top_k, :254-255 context gồm mọi chunk được chọn của mọi hãng, "
             ":542-545 mục \"▶ HÃNG XX\" riêng; final_response_node.py:144 → policy_by_airline sinh riêng từng hãng. → "
             "mỗi hãng chấm trên danh sách CỦA HÃNG (top 10 theo điểm). Lần chạy 1 cắt top 10 chung cho 2 hãng (chặt hơn "
             "hệ thống) — cột \"top 10 chung\" giữ để đối chiếu. Cấu hình không tách hãng (baseline): danh sách của hãng = "
             "phần thuộc hãng đó trong 10 kết quả tìm chung.", "",
             "| Cấu hình | Chế độ | Hit@10 đủ hãng (theo hãng) | Hit@10 ≥ 1 hãng (theo hãng) | Hit@10 đủ hãng (top 10 chung) |",
             "|---|---|---|---|---|"]
    for (config_name, mode), rows in results.items():
        c_rows = select(rows, "C")
        shared = mean(all_airlines_in_top10(row, by_id[row["id"]]) for row in c_rows)
        lines.append(f"| {config_name} | {mode} | {mean(row['hit@10_all_airlines'] for row in c_rows):.3f} | "
                     f"{mean(row['hit@10_any_airline'] for row in c_rows):.3f} | {shared:.3f} |")
    lines.append("")
    return lines


def all_airlines_in_top10(row: dict, item: dict) -> bool:
    ids = {ranked["chunk_id"] for ranked in row["top10"]}
    gold = run.gold_by_airline(item)
    return all(ids & chunks for chunks in gold.values())


def part_d_table(results: dict) -> list[str]:
    threshold = run.config_settings()["d4"].min_rerank
    lines = ["## 5. Phần D — điểm rerank cao nhất (d4)", "",
             f"Ngưỡng của hệ thống min_rerank = {threshold}: chunk dưới ngưỡng không được chọn (nhiều hãng mà không hãng nào "
             f"qua ngưỡng → vẫn đưa {run.retrieval.POLICY_FALLBACK_CHUNKS} chunk cao nhất).", "",
             "| id | Câu | raw | extract |", "|---|---|---|---|"]
    raw = {row["id"]: row for row in select(results[("d4", "raw")], "D")}
    extract = {row["id"]: row for row in select(results[("d4", "extract")], "D")}
    questions = {item["id"]: item["question"] for item in map(json.loads, run.DATASET.open(encoding="utf-8"))}
    for item_id in raw:
        lines.append(f"| {item_id} | {base.cell(questions[item_id])} | {score_text(raw[item_id], threshold)} | "
                     f"{score_text(extract[item_id], threshold)} |")
    for mode, rows in (("raw", raw), ("extract", extract)):
        above = sum(1 for row in rows.values() if row["max_rerank"] is not None and row["max_rerank"] >= threshold)
        lines.append(f"| **{mode}** | **vượt ngưỡng** | | **{above} / {len(rows)}** |" if mode == "extract"
                     else f"| **{mode}** | **vượt ngưỡng** | **{above} / {len(rows)}** | |")
    lines.append("")
    return lines


def score_text(row: dict, threshold: float) -> str:
    if row["max_rerank"] is None:
        return "– (không truy xuất)"
    return f"{row['max_rerank']:.4f}{' ≥' if row['max_rerank'] >= threshold else ' <'}"


def breakdown_tables(results: dict, by_id: dict) -> list[str]:
    rows = select(results[("d4", "extract")], "AB")
    lines = ["## 6. d4 + extract — theo hãng, kiểu viết, topic (A + B)", ""]
    for title, key in (("Hãng", lambda row: by_id[row["id"]]["airlines"][0]),
                       ("Kiểu viết", lambda row: by_id[row["id"]]["style"]),
                       ("Topic", lambda row: by_id[row["id"]]["topic"])):
        groups = defaultdict(list)
        for row in rows:
            groups[key(row)].append(row)
        lines += [f"### {title}", "", f"| {title} " + HEADER, "|---" + RULE]
        lines += [f"| {name} | " + cells(metric_values(members)) + " |"
                  for name, members in sorted(groups.items(), key=lambda pair: -len(pair[1]))]
        lines.append("")
    return lines


def stability_table(results: dict, by_id: dict) -> list[str]:
    lines = ["## 7. Phần B — độ ổn định 4 biến thể", "",
             "| Cấu hình | Chế độ | Cả 4 biến thể Hit@5 | " + " | ".join(f"Hit@5 {s}" for s in run.STYLES) + " |",
             "|---|---|---|" + "---|" * len(run.STYLES)]
    for (config_name, mode), rows in results.items():
        b_rows = select(rows, "B")
        groups = defaultdict(list)
        for row in b_rows:
            groups[row["id"].rsplit("-", 1)[0]].append(row)
        stable = sum(all(member["hit@5"] for member in members) for members in groups.values())
        styles = [mean(row["hit@5"] for row in b_rows if by_id[row["id"]]["style"] == style) for style in run.STYLES]
        lines.append(f"| {config_name} | {mode} | {stable / len(groups):.3f} ({stable}/{len(groups)}) | "
                     + " | ".join(f"{value:.3f}" for value in styles) + " |")
    lines.append("")
    return lines


def latency_table(results: dict) -> list[str]:
    lines = ["## 8. Độ trễ (ms / câu, không tính extract)", "",
             "Embed (CPU theo .env) và rerank (GPU) = TỔNG thời gian các lần gọi (step_timer); d4 lọc 2 hãng (mọi câu raw, "
             "câu extract không nêu hãng) rerank 2 hãng SONG SONG → không tách được phần tìm kiếm (\"song song\").", "",
             "| Cấu hình | Chế độ | Tổng p50 | Tổng p90 | Embed p50 | Tìm + khác p50 | Rerank p50 | Rerank p90 | Câu song song |",
             "|---|---|---|---|---|---|---|---|---|"]
    for (config_name, mode), rows in results.items():
        rows = [row for row in rows if row["n_tasks"]]
        sequential = [row for row in rows if row["total_ms"] >= row["embed_ms"] + row["rerank_ms"]]
        search = [row["total_ms"] - row["embed_ms"] - row["rerank_ms"] for row in sequential]
        lines.append(f"| {config_name} | {mode} | {run.percentile([r['total_ms'] for r in rows], .5):.0f} | "
                     f"{run.percentile([r['total_ms'] for r in rows], .9):.0f} | "
                     f"{run.percentile([r['embed_ms'] for r in rows], .5):.0f} | "
                     f"{run.percentile(search, .5):.0f} | {run.percentile([r['rerank_ms'] for r in rows], .5):.0f} | "
                     f"{run.percentile([r['rerank_ms'] for r in rows], .9):.0f} | {len(rows) - len(sequential)} |")
    lines.append("")
    return lines


def extract_section(extracted: list[dict], by_id: dict) -> list[str]:
    with_tasks = [row for row in extracted if row["tasks"]]
    intents = Counter(intent for row in extracted for intent in row["intents"])
    lines = ["## 9. Pha 1 — extract (llama-server, model v3, current_time cố định)", "",
             f"- {len(extracted)} câu; **{len(with_tasks)} câu có tác vụ truy xuất**; lỗi model local "
             f"{sum(1 for row in extracted if row['error'])}.",
             "- Intent (mọi tác vụ): " + ", ".join(f"{name} {count}" for name, count in intents.most_common()) + ".",
             f"- Độ trễ extract (không bộ nhớ đệm prompt) p50 {run.percentile([r['latency_ms'] for r in extracted], .5):.0f} "
             f"ms, p90 {run.percentile([r['latency_ms'] for r in extracted], .9):.0f} ms.", "",
             "### Câu A / B / C / E không ra tác vụ truy xuất — tính TRƯỢT ở chế độ extract", "",
             "| id | Câu | Intent | Lỗi |", "|---|---|---|---|"]
    for row in extracted:
        if not row["tasks"] and by_id[row["id"]]["part"] != "D":
            lines.append(f"| {row['id']} | {base.cell(by_id[row['id']]['question'])} | {', '.join(row['intents']) or '–'} | "
                         f"{row['error'] or ''} |")
    lines += ["", "E-VN-012: model local trả JSON hỏng (\"JSON lỗi\") ở cả 3 lần chạy — giữ nguyên, tính trượt ở chế độ "
                  "extract (không fallback OpenAI).", ""]
    return lines


def miss_example_lines(rows: list[dict], by_id: dict) -> list[str]:
    missed = [row for row in rows if (row["part"] in "ABE" and not row["hit@10"])
              or (row["part"] == "C" and not row["hit@10_all_airlines"])]
    sample = sorted(random.Random(run.SEED).sample(missed, min(run.MISS_EXAMPLES, len(missed))), key=lambda r: r["id"])
    wanted = {chunks[0] for row in sample for chunks in by_id[row["id"]]["relevant"].values() if chunks}
    wanted |= {row["top10"][0]["chunk_id"] for row in sample if row["top10"]}
    texts = run.chunk_texts(wanted)
    lines = [f"## 10. Ví dụ trượt (d4 + extract, seed {run.SEED}; tổng trượt {len(missed)})", "",
             "| id | Câu hỏi | Đoạn đúng | Top 1 |", "|---|---|---|---|"]
    for row in sample:
        item = by_id[row["id"]]
        gold_id = next((chunks[0] for chunks in item["relevant"].values() if chunks), None)
        top = texts.get(row["top10"][0]["chunk_id"]) if row["top10"] else None
        lines.append(f"| {row['id']} | {base.cell(item['question'])} | {base.cell(run.where(texts.get(gold_id, {})))} | "
                     f"{base.cell(run.where(top)) if top else '(không truy xuất)'} |")
    lines.append("")
    return lines


# ── tái lập ──────────────────────────────────────────────────────────────────────────────────────────────────

def reproducibility_section(results: dict) -> list[str]:
    run1_vs_run2 = json.loads((RUN2 / "reproducibility.json").read_text(encoding="utf-8"))
    lines = ["## 12. Tái lập", "",
             "Ba lần chạy: **lần 1** (30/11 chiều, results_run1/: A–D 17:1x, E 21:00; extract current_time = giờ thực), "
             "**lần 2** (30/11 tối, results/run2_now_time/: A–E, current_time = giờ thực), **lần chính thức** (bảng trên: "
             f"current_time cố định {run.FIXED_TIME}, không bộ nhớ đệm prompt; chế độ raw dùng per_item của lần 2).", "",
             "### Lần 1 ↔ lần 2 (số câu khác / 586)", "", "| Cấu hình | Chế độ | Top 10 khác | Hit khác |", "|---|---|---|---|"]
    for key, value in run1_vs_run2["retrieval"].items():
        config_name, mode = key.split("/")
        lines.append(f"| {config_name} | {mode} | {value['top10_diff']} | {value['hit_diff']} |")
    lines += ["", f"- **Truy xuất tất định**: chế độ raw 0 câu khác ở cả 4 cấu hình (kể cả d4 rerank fp16 trên GPU); mọi "
                  f"câu khác ở chế độ extract đều nằm trong {len(run1_vs_run2['extract'])} câu có tác vụ extract khác.",
              f"- **Extract nhạy với current_time**: cùng prompt gọi 2 lần → {DETERMINISM_FACTS['same_prompt_twice_differs']} "
              f"lần khác; chỉ đổi giờ 17:14 ↔ 21:12 → {DETERMINISM_FACTS['time_change_items']} câu đổi kết quả (prompt ghi "
              "giờ tới phút).",
              "- **Bộ nhớ đệm prompt của llama-server** (cache_prompt = true như hệ thống thật) cũng gây dao động: kiểm 20 "
              f"câu ngẫu nhiên với current_time cố định → {DETERMINISM_FACTS['cache_on_check']}; tắt bộ nhớ đệm trong "
              f"script đánh giá → {DETERMINISM_FACTS['cache_off_check']}.",
              f"- Ảnh hưởng tới độ đo (A + B, extract, lần 1 → lần 2): {run1_run2_deltas()}.",
              f"- **Các lần chạy chính thức dùng current_time cố định {run.FIXED_TIME} và cache_prompt = false** (cả khi "
              "chạy model extract mới v4 sau này).", ""]
    lines += official_vs_run2(results)
    return lines


def self_check_section() -> list[str]:
    """Tái lập trong lần chạy: Pha 1 chạy lại cho 50 câu ngẫu nhiên (--sample, check_fixed_time/) → so tác vụ với Pha 1 chính."""
    check_file = CHECK_DIR / run.EXTRACT_FILE.name
    lines = ["## 12. Tái lập", ""]
    if not check_file.exists():
        return lines + ["(Chưa chạy kiểm tái lập: `run_rag_eval_v2 extract --sample 50`.)", ""]
    main = {row["id"]: row for row in load_jsonl(RESULTS / run.EXTRACT_FILE.name)}
    check = load_jsonl(check_file)
    differ = [row["id"] for row in check if row.get("tasks") != main.get(row["id"], {}).get("tasks")]
    lines += [f"Pha 1 chạy lại cho {len(check)} câu ngẫu nhiên (seed {run.SAMPLE_SEED}), cùng current_time cố định "
              f"{run.FIXED_TIME}, cache_prompt = false: **{len(differ)} / {len(check)} câu có tác vụ khác** lần chạy chính"
              + (f" ({', '.join(differ)})." if differ else "."), ""]
    return lines


def run1_run2_deltas() -> str:
    parts = []
    worst = 0.0
    for config_name in run.CONFIGS:
        old = select(load_jsonl(RUN1 / f"per_item_{config_name}_extract.jsonl"), "AB")
        new = select(load_jsonl(RUN2 / f"per_item_{config_name}_extract.jsonl"), "AB")
        deltas = {key: 100 * (mean(r[key] for r in new) - mean(r[key] for r in old)) for key in ("hit@1", "hit@5", "hit@10")}
        worst = max(worst, max(abs(value) for value in deltas.values()))
        if config_name == "d4":
            parts.append("d4 " + ", ".join(f"{METRIC_NAMES[k]} {v:+.1f}" for k, v in deltas.items()) + " điểm %")
    parts.append(f"mọi cấu hình lệch tối đa {worst:.1f} điểm % ở Hit@k")
    return "; ".join(parts)


def official_vs_run2(results: dict) -> list[str]:
    lines = ["### Lần chính thức (current_time cố định) ↔ lần 2 (giờ thực) — chế độ extract, A + B", "",
             "| Cấu hình | Hit@1 lần 2 → chính thức | Hit@5 | Hit@10 |", "|---|---|---|---|"]
    for config_name in run.CONFIGS:
        old = select(load_jsonl(RUN2 / f"per_item_{config_name}_extract.jsonl"), "AB")
        new = select(results[(config_name, "extract")], "AB")
        lines.append(f"| {config_name} | " + " | ".join(
            f"{mean(r[key] for r in old):.3f} → {mean(r[key] for r in new):.3f}" for key in ("hit@1", "hit@5", "hit@10"))
            + " |")
    lines.append("")
    return lines


# ── phân tích bổ sung ────────────────────────────────────────────────────────────────────────────────────────

def analysis_sections(results: dict, by_id: dict) -> list[str]:
    lines = ["## 13. Phân tích bổ sung", ""]
    lines += bootstrap_lines(results)
    lines += mcnemar_lines(results)
    lines += overlap_group_lines(results, by_id)
    lines += upper_bound_lines()
    lines += rescue_lines(results, by_id)
    lines += part_e_topic_lines(results, by_id)
    return lines


def bootstrap_ci(values: np.ndarray, rng: np.random.Generator) -> tuple[float, float]:
    indices = rng.integers(0, len(values), size=(BOOTSTRAP_ROUNDS, len(values)))
    means = values[indices].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def bootstrap_lines(results: dict) -> list[str]:
    lines = [f"### 13.1 Khoảng tin cậy 95 % (bootstrap {BOOTSTRAP_ROUNDS:,} lần, seed {BOOTSTRAP_SEED}, lấy mẫu lại theo câu)",
             ""]
    for parts, title in (("AB", "A + B"), ("E", "Phần E")):
        lines += [f"#### {title}", "", "| Cấu hình | Chế độ | Hit@1 | Hit@5 | Hit@10 | MRR@10 |", "|---|---|---|---|---|---|"]
        rng = np.random.default_rng(BOOTSTRAP_SEED)
        for (config_name, mode), rows in results.items():
            rows = select(rows, parts)
            texts = []
            for key in METRICS:
                values = np.array([float(row[key]) for row in rows])
                low, high = bootstrap_ci(values, rng)
                texts.append(f"{values.mean():.3f} [{low:.3f}, {high:.3f}]")
            lines.append(f"| {config_name} | {mode} | " + " | ".join(texts) + " |")
        lines.append("")
    return lines


def mcnemar_exact(b: int, c: int) -> float:
    """McNemar chính xác: p 2 phía của nhị thức(b + c, 0,5) tại min(b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def mcnemar_lines(results: dict) -> list[str]:
    lines = ["### 13.2 McNemar (A + B, 504 câu ghép; chính xác, 2 phía)", "",
             "b = chỉ cấu hình 1 đúng, c = chỉ cấu hình 2 đúng.", "",
             "| So sánh | Độ đo | Cấu hình 1 | Cấu hình 2 | b | c | p |", "|---|---|---|---|---|---|---|"]
    for left, right in MCNEMAR_PAIRS:
        left_rows = {row["id"]: row for row in select(results[left], "AB")}
        right_rows = {row["id"]: row for row in select(results[right], "AB")}
        for key in ("hit@5", "hit@1"):
            b = sum(1 for item_id in left_rows if left_rows[item_id][key] and not right_rows[item_id][key])
            c = sum(1 for item_id in left_rows if not left_rows[item_id][key] and right_rows[item_id][key])
            lines.append(f"| {'/'.join(left)} vs {'/'.join(right)} | {METRIC_NAMES[key]} | "
                         f"{mean(r[key] for r in left_rows.values()):.3f} | {mean(r[key] for r in right_rows.values()):.3f} | "
                         f"{b} | {c} | {format_p(mcnemar_exact(b, c))} |")
    lines.append("")
    return lines


def format_p(p: float) -> str:
    return "< 0,0001" if p < 1e-4 else f"{p:.4f}"


def overlap_group_lines(results: dict, by_id: dict) -> list[str]:
    ab_overlaps = sorted(by_id[row["id"]]["overlap_word"] for row in select(results[("d4", "extract")], "AB"))
    low, high = np.percentile(ab_overlaps, [100 / 3, 200 / 3])

    def group(item: dict) -> str:
        if item["part"] == "E":
            return f"4. E (TB {mean(i['overlap_word'] for i in by_id.values() if i['part'] == 'E'):.2f})"
        value = item["overlap_word"]
        if value < low:
            return f"1. A+B thấp (< {low:.2f})"
        return f"2. A+B vừa ({low:.2f}–{high:.2f})" if value < high else f"3. A+B cao (≥ {high:.2f})"

    lines = ["### 13.3 Theo mức trùng từ (overlap_word với câu FAQ gốc)", "",
             f"A + B chia 3 nhóm theo phân vị 1/3, 2/3 ({low:.2f}, {high:.2f}); phần E là nhóm 4. Hit@5.", "",
             "| Nhóm | n | " + " | ".join(f"{c}/{m}" for c, m in results) + " |", "|---|---|" + "---|" * len(results)]
    groups = defaultdict(lambda: defaultdict(list))
    for key, rows in results.items():
        for row in select(rows, "ABE"):
            groups[group(by_id[row["id"]])][key].append(row["hit@5"])
    for name in sorted(groups):
        n = len(groups[name][("d4", "extract")])
        lines.append(f"| {name} | {n} | " + " | ".join(f"{mean(groups[name][key]):.3f}" for key in results) + " |")
    lines.append("")
    return lines


def upper_bound_lines() -> list[str]:
    lines = ["### 13.4 Cận trên — câu hỏi FAQ GỐC làm câu tìm (phần A, chế độ raw)", "",
             "Đối chứng: câu FAQ nguyên văn (bỏ số mục) — chính dòng \"Hỏi:\" trong chunk đáp án → cận trên khi khách hỏi "
             "đúng từ ngữ tài liệu. So với phần A viết lại (raw / extract) ở bảng chính.", "",
             "| Cấu hình | Câu tìm " + HEADER, "|---|---" + RULE]
    results = load_results()
    for config_name in run.CONFIGS:
        control = load_jsonl(CONTROL_DIR / f"per_item_{config_name}_faq.jsonl")
        lines.append(f"| {config_name} | **FAQ gốc (cận trên)** | " + cells(metric_values(control)) + " |")
        for mode in run.MODES:
            lines.append(f"| {config_name} | A viết lại, {mode} | "
                         + cells(metric_values(select(results[(config_name, mode)], "A"))) + " |")
    lines.append("")
    return lines


def rescue_lines(results: dict, by_id: dict) -> list[str]:
    lines = ["### 13.5 BM25 cứu dense và ngược lại (Hit@10, A + B + E)", "",
             "| Chế độ | Chỉ BM25 đúng | Chỉ dense đúng | Cả hai đúng | Cả hai trượt |", "|---|---|---|---|---|"]
    examples = []
    for mode in run.MODES:
        bm25 = {row["id"]: row for row in select(results[("bm25_only", mode)], "ABE")}
        dense = {row["id"]: row for row in select(results[("dense_only", mode)], "ABE")}
        only_bm25 = [item_id for item_id in bm25 if bm25[item_id]["hit@10"] and not dense[item_id]["hit@10"]]
        only_dense = [item_id for item_id in bm25 if dense[item_id]["hit@10"] and not bm25[item_id]["hit@10"]]
        both = sum(1 for item_id in bm25 if bm25[item_id]["hit@10"] and dense[item_id]["hit@10"])
        lines.append(f"| {mode} | {len(only_bm25)} | {len(only_dense)} | {both} | "
                     f"{len(bm25) - len(only_bm25) - len(only_dense) - both} |")
        if mode == "extract":
            examples = [("BM25", item_id) for item_id in only_bm25[:RESCUE_EXAMPLES]] + \
                       [("dense", item_id) for item_id in only_dense[:RESCUE_EXAMPLES]]
    lines += ["", f"Ví dụ (extract, tối đa {RESCUE_EXAMPLES} mỗi chiều):", "", "| Chỉ đúng ở | id | Câu |", "|---|---|---|"]
    lines += [f"| {who} | {item_id} | {base.cell(by_id[item_id]['question'])} |" for who, item_id in examples]
    lines.append("")
    return lines


def part_e_topic_lines(results: dict, by_id: dict) -> list[str]:
    rows = select(results[("d4", "extract")], "E")
    groups = defaultdict(list)
    for row in rows:
        groups[by_id[row["id"]]["topic"]].append(row)
    lines = ["### 13.6 Phần E theo topic (d4 + extract)", "", "| Topic " + HEADER, "|---" + RULE]
    lines += [f"| {topic} | " + cells(metric_values(members)) + " |"
              for topic, members in sorted(groups.items(), key=lambda pair: -len(pair[1]))]
    lines.append("")
    return lines


def reading_notes(items: list[dict]) -> list[str]:
    e_topics = Counter(item["topic"] for item in items if item["part"] == "E")
    top_topic, top_count = e_topics.most_common(1)[0]
    return ["## 14. Lưu ý khi đọc kết quả", "",
            "- **Thiết kế viết lại giảm trùng từ → bất lợi cho BM25**: câu phần A, B được viết lại để overlap từ với câu FAQ "
            "gốc thấp (gọi lại khi overlap > 0,7 / bigram > 0,5), nên BM25 (khớp từ) bị thiệt nhiều hơn dense. Phần E (trùng "
            "từ, overlap TB ~0,85) và mục 13.4 (câu FAQ gốc) cho thấy chiều ngược lại.",
            f"- **RAG_MIN_CHUNK_WORDS = {run.config.RAG_MIN_CHUNK_WORDS}** trong .env (cấu hình đang chạy thật — d4 dùng "
            "giá trị này), khác giá trị 15 ghi trong CLAUDE.md.",
            f"- **Lệch topic của phần E**: \"{top_topic}\" chiếm {top_count} / {sum(e_topics.values())} câu (phần A chỉ lấy "
            "ít câu topic này nên còn nhiều suất khi chọn ngẫu nhiên với giới hạn topic) — kết quả phần E nghiêng về topic này.",
            "- Phần C: cách chấm theo hãng khác lần chạy 1 (mục 4) — không so trực tiếp với số của lần 1.",
            "- Chế độ extract không fallback OpenAI; extract chạy không bộ nhớ đệm prompt (khác hệ thống thật) để tái lập.", ""]


# ── xuất file ────────────────────────────────────────────────────────────────────────────────────────────────

def write_part_e_review(items: list[dict]) -> None:
    rows = [item for item in items if item["part"] == "E"]
    lines = [f"# Phần E — duyệt tay ({len(rows)} câu \"trùng từ\")", "",
             "Cột **Đánh giá**: `đạt` / `sửa` / `loại` (sửa → ghi câu đúng vào Ghi chú). Tiêu chí phần E: GIỮ thuật ngữ / cụm "
             "danh từ chính của câu gốc, chỉ đổi khung câu sang giọng khách, có tên hãng, đúng kiểu viết.", "",
             "| # | id | Kiểu | Topic | Câu gốc | Câu mới | Overlap từ / bigram | Đánh giá | Ghi chú |",
             "|---|---|---|---|---|---|---|---|---|"]
    for number, item in enumerate(rows, 1):
        lines.append(f"| {number} | {item['id']} | {item['style']} | {item['topic']} | "
                     f"{base.cell(base.strip_numbering(item['faq_questions'][0]))} | {base.cell(item['question'])} | "
                     f"{item['overlap_word']} / {item['overlap_bigram']} |  |  |")
    REVIEW_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def copy_misses() -> None:
    """misses_d4_extract.jsonl do evaluate_retrieval_benchmark ghi (A, B, E trượt Hit@10; C trượt Hit@10 đủ hãng — chấm theo hãng)
    → misses_all_d4_extract.jsonl cho bước 2.4."""
    MISSES_ALL.write_text((RESULTS / "misses_d4_extract.jsonl").read_text(encoding="utf-8"), encoding="utf-8")


if __name__ == "__main__":
    main()
