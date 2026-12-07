"""
scripts/extract_model/10_audit_labels_with_llm.py — bước 1 dữ liệu extract v4: gpt-5.6-luna rà NHÃN CODE của train / val 6_final.

    python -m scripts.extract_model.10_audit_labels_with_llm --limit 20        # chạy thử (chọn ngẫu nhiên cố định theo seed)
    python -m scripts.extract_model.10_audit_labels_with_llm                   # toàn bộ 3.056 mẫu (cache: mẫu đã gọi không gọi lại)
    python -m scripts.extract_model.10_audit_labels_with_llm --report-only     # chỉ dựng lại báo cáo từ cache, không gọi API

GỌI OPENAI THẬT (CHAT_MODEL = gpt-5.6-luna, reasoning_effort EXTRACT_REASONING_EFFORT). Đường gọi = lúc chấm Luna trong
evaluate_extract_intent: system = EXTRACT_PROMPT_MINI (không phải prompt FT), user = phần user của chính mẫu 6_final (build_user_text với
current_time của mẫu), chain = evaluate_extract_intent.make_chain (function_calling, ExtractionOutput). So bằng evaluate_extract_intent.score_sample
(frame / state). query_context so sau khi bỏ dấu + dấu câu; lệch ranh giới ≤ 3 từ ở mép chỉ đếm (không đưa duyệt). Không sửa train.
Phân loại sẵn bằng 07_build_augmented_dataset.rule_violations: nhãn code qua luật mà Luna trái luật → "nhiều khả năng Luna sai" (xếp cuối
review); nhãn code trái luật → đầu.
Đọc: data/finetune/6_final/{train,val}.jsonl. Ghi: data/finetune/v4/audit/ — cache/luna_raw.jsonl, luna_audit.jsonl,
audit_summary.md, disagreements_review.md, run_config.json.
"""
import importlib
import argparse
import asyncio
import copy
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage, SystemMessage

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_MINI, PROMPT_VERSION
from app.core.config import CHAT_MODEL, EXTRACT_REASONING_EFFORT
from app.core.llm_models import MODEL_PRICES
from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
from scripts.evaluation import evaluate_extract_intent
from scripts.extract_model import paths
build_base_dataset = importlib.import_module("scripts.extract_model.04_build_base_dataset")
build_accented_dataset = importlib.import_module("scripts.extract_model.06_build_accented_dataset")
build_augmented_dataset = importlib.import_module("scripts.extract_model.07_build_augmented_dataset")
from scripts.extract_model import dataset_utils
from scripts.extract_model import golden_and_training_paths as v4_paths

EXPECTED_MODEL = "gpt-5.6-luna"
CACHE = v4_paths.AUDIT_CACHE
AUDIT_PATH = v4_paths.AUDIT_JSONL
SUMMARY_PATH = v4_paths.AUDIT_SUMMARY
REVIEW_PATH = v4_paths.AUDIT_REVIEW
RUN_CONFIG = v4_paths.AUDIT_CONFIG
BUDGET_USD = 2.5                 # trần bước 1, người dùng duyệt 01/12/2026
CONCURRENCY = 5
DEFAULT_SEED = 11
# loại lệch → các trường entity
FIELD_KIND = {"preferred_airlines": "hãng", "excluded_airlines": "hãng", "compare_airlines": "hãng",
              "departure_date": "ngày", "return_date": "ngày", "round_trip": "ngày",
              "adults": "số khách", "children": "số khách", "infants": "số khách", "need_age_confirmation": "số khách",
              "max_price": "bộ lọc", "non_stop": "bộ lọc", "start_hour": "bộ lọc", "end_hour": "bộ lọc",
              "sort_preference": "bộ lọc", "travel_class": "bộ lọc", "origin": "chặng", "destination": "chặng",
              "reset_params": "reset", "compare_flights": "so sánh", "analysis_criteria": "so sánh"}
# query_context (so sau bỏ dấu + bỏ dấu câu — build.normalize_text): chạy thử 20 mẫu 30/11/2026 thì 11 mẫu "lệch" chỉ vì
# dấu chấm cuối / thừa thiếu 1–2 từ ở mép ("với …", "Xin vui lòng …") → ranh giới lệch ≤ QC_EDGE_WORDS từ chỉ đếm, không đưa duyệt
QC_SAME, QC_EDGE, QC_DIFFERENT = "same", "edge", "different"
QC_EDGE_WORDS = 3
LIKELY_LUNA = "nhiều khả năng Luna sai"
CODE_RULE = "nhãn code trái luật"
REVIEW = "cần duyệt"


@dataclass
class Audit:
    id: str
    split: str
    group: str
    record: dict
    prediction: dict                      # cache row
    frame_em: bool = False
    state_em: bool = False
    diffs: list[str] = field(default_factory=list)          # "kind: chi tiết"
    qc_diffs: list[str] = field(default_factory=list)
    qc_edges: list[str] = field(default_factory=list)       # chỉ lệch ranh giới ≤ QC_EDGE_WORDS từ (không tính lệch)
    topic_diffs: list[str] = field(default_factory=list)
    code_rules: list[str] = field(default_factory=list)
    luna_rules: list[str] = field(default_factory=list)
    verdict: str = ""

    @property
    def disagrees(self) -> bool:
        return not (self.frame_em and self.state_em) or bool(self.qc_diffs)


def main() -> int:
    dataset_utils.setup_console()
    args = _parser().parse_args()
    if CHAT_MODEL != EXPECTED_MODEL:
        raise SystemExit(f"CHAT_MODEL = {CHAT_MODEL}, cần {EXPECTED_MODEL} (đường gọi lúc chấm Luna)")
    records = load_records()
    cache = dataset_utils.latest_by_id(dataset_utils.read_jsonl(CACHE))
    chosen = select(records, args)
    if not args.report_only:
        spent = cached_cost(cache)
        usage = asyncio.run(call_all([r for r in chosen if _needs_call(cache, r["id"])], cache, args.concurrency,
                                     args.budget_usd - spent))
        if usage.over_budget:
            print(f"DỪNG: chạm trần {args.budget_usd} USD (đã tiêu trước {spent:.4f}) — còn mẫu chưa gọi, chạy lại để tiếp")
        write_config(args, chosen, usage)
        print(f"Gọi: {usage.by_model}; "
              f"chi phí tối đa {usage.cost(MODEL_PRICES)} USD (token cache tính như thường)")
    audits = [audit(record, cache.get(record["id"])) for record in chosen if cache.get(record["id"])]
    write_outputs(audits, len(chosen))
    print(f"{len(audits)} mẫu có kết quả, lệch {sum(a.disagrees for a in audits)} → {paths.short(SUMMARY_PATH)}, "
          f"{paths.short(REVIEW_PATH)}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Luna rà nhãn 6_final (GỌI OPENAI)")
    parser.add_argument("--limit", type=int, help="chỉ N mẫu chọn ngẫu nhiên cố định (chạy thử)")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--concurrency", type=int, default=CONCURRENCY)
    parser.add_argument("--budget-usd", type=float, default=BUDGET_USD, help="trần chi phí (tính cả lần chạy trước)")
    parser.add_argument("--report-only", action="store_true", help="không gọi API, dựng báo cáo từ cache")
    return parser


def load_records() -> list[dict]:
    records = []
    for split, path in (("train", paths.V3_TRAIN), ("val", paths.V3_VAL)):
        for record in dataset_utils.read_jsonl(path):
            records.append({**record, "split": split})
    return records


def select(records: list[dict], args) -> list[dict]:
    if args.ids:
        wanted = set(args.ids)
        return [record for record in records if record["id"] in wanted]
    if args.limit:
        return random.Random(args.seed).sample(records, args.limit)
    return records


def cached_cost(cache: dict) -> float:
    """Chi phí các lần gọi đã có trong cache (token cache tính như thường — cận trên)."""
    price_in, price_out = MODEL_PRICES[EXPECTED_MODEL]
    return sum(row["tokens_in"] * price_in + row["tokens_out"] * price_out for row in cache.values()) / 1e6


def _needs_call(cache: dict, sample_id: str) -> bool:
    row = cache.get(sample_id)
    return row is None or (row.get("error") or "").startswith("api:")


# ── gọi Luna ─────────────────────────────────────────────────────────────────────────────────────────────────

async def call_all(records: list[dict], cache: dict, concurrency: int, budget_left: float) -> dataset_utils.Usage:
    chain = evaluate_extract_intent.make_chain()
    semaphore = asyncio.Semaphore(concurrency)
    usage = dataset_utils.Usage()

    usage.over_budget = False

    async def one(record: dict) -> None:
        async with semaphore:
            if usage.by_model and usage.cost(MODEL_PRICES)["tổng"] >= budget_left:
                usage.over_budget = True          # trần do người dùng đặt 01/12/2026 — dừng, không gọi thêm
                return
            prediction = await call_with_retry(chain, record)
        usage.add(EXPECTED_MODEL, prediction.tokens_in, prediction.tokens_out, prediction.tokens_cached,
                  prediction.tokens_reasoning)
        row = {"id": record["id"], "split": record["split"], "parsed": evaluate_extract_intent._dump(prediction.parsed),
               "error": prediction.error, "raw": prediction.raw_text, "tokens_in": prediction.tokens_in,
               "tokens_cached": prediction.tokens_cached, "tokens_out": prediction.tokens_out,
               "latency_ms": prediction.latency_ms}
        cache[record["id"]] = row
        dataset_utils.append_jsonl(CACHE, row)

    await asyncio.gather(*(one(record) for record in records))
    return usage


async def call_with_retry(chain, record: dict) -> evaluate_extract_intent.Prediction:
    messages = [SystemMessage(EXTRACT_PROMPT_MINI), HumanMessage(record["messages"][1]["content"])]
    prediction = evaluate_extract_intent.Prediction()
    # evaluate_extract_intent.predict nuốt lỗi API vào Prediction.error → tự thử lại (lỗi parse của Luna là kết quả, không thử lại)
    for wait in (*dataset_utils.RETRY_WAITS_S, None):
        prediction = await evaluate_extract_intent.predict(chain, messages)
        if prediction.error is None or prediction.error.startswith("parse:"):
            return prediction
        if wait is not None:
            await asyncio.sleep(wait)
    prediction.error = f"api: {prediction.error}"
    return prediction


def write_config(args, chosen: list[dict], usage: dataset_utils.Usage) -> None:
    dataset_utils.update_run_config(RUN_CONFIG, "audit_luna", {
        "model": EXPECTED_MODEL, "reasoning_effort": EXTRACT_REASONING_EFFORT,
        "temperature": 0 if EXTRACT_REASONING_EFFORT == "none" else "mặc định", "method": "function_calling",
        "system_prompt": f"EXTRACT_PROMPT_MINI ({PROMPT_VERSION})",
        "system_prompt_sha256": hashlib.sha256(EXTRACT_PROMPT_MINI.encode()).hexdigest(),
        "selection": {"limit": args.limit, "ids": args.ids, "seed": args.seed, "n": len(chosen)},
        "usage_by_model": usage.by_model, "cost_usd_max": usage.cost(MODEL_PRICES)},
        {"6_final/train.jsonl": paths.V3_TRAIN, "6_final/val.jsonl": paths.V3_VAL})


# ── so sánh ──────────────────────────────────────────────────────────────────────────────────────────────────

def audit(record: dict, row: dict) -> Audit:
    sample = to_sample(record)
    parsed = ExtractionOutput.model_validate(row["parsed"]) if row.get("parsed") else None
    prediction = evaluate_extract_intent.Prediction(parsed=parsed, error=row.get("error"))
    score = evaluate_extract_intent.score_sample(sample, prediction)
    result = Audit(record["id"], record["split"], record["group"], record, row, score.frame_em, score.state_em)
    if parsed is None:
        result.diffs.append(f"lỗi: {row.get('error')}")
    else:
        compare_tasks(sample, parsed.tasks, result)
    result.code_rules = build_augmented_dataset.rule_violations(record)
    result.luna_rules = build_augmented_dataset.rule_violations(with_tasks(record, row["parsed"]["tasks"])) if parsed else []
    result.verdict = verdict(result)
    return result


def to_sample(record: dict) -> evaluate_extract_intent.Sample:
    user = record["messages"][1]["content"]
    moment = evaluate_extract_intent._parse_moment(re.search(r"<current_time>(.*?)</current_time>", user).group(1))
    return evaluate_extract_intent.Sample(id=record["id"], group=record["group"], noisy=not build_accented_dataset.is_accented(record), moment=moment,
                              turns=[], current_filters=build_augmented_dataset.filters_of(record),
                              user_message=build_augmented_dataset.message_of(record),
                              expected=ExtractionOutput.model_validate_json(record["messages"][2]["content"]))


def compare_tasks(sample: evaluate_extract_intent.Sample, predicted: list, result: Audit) -> None:
    """Ghép task nhãn ↔ task Luna cùng intent (query_context giống nhất sau bỏ dấu), liệt kê trường khác."""
    unused = list(predicted)
    for gold in sample.expected.tasks:
        candidates = [task for task in unused if evaluate_extract_intent._intent(task) == evaluate_extract_intent._intent(gold)]
        if not candidates:
            result.diffs.append(f"intent: thiếu task {evaluate_extract_intent._intent(gold)}")
            continue
        best = max(candidates, key=lambda task: _similarity(task.query_context, gold.query_context))
        unused.remove(best)
        _compare_entities(gold, best, sample, result)
        kind = qc_difference(gold.query_context, best.query_context)
        if kind == QC_EDGE:
            result.qc_edges.append(f"{gold.query_context!r} → {best.query_context!r}")
        elif kind == QC_DIFFERENT:
            result.qc_diffs.append(f"{gold.query_context!r} → {best.query_context!r}")
        gold_topic, luna_topic = evaluate_extract_intent._topic(gold), evaluate_extract_intent._topic(best)
        if gold_topic and evaluate_extract_intent._jaccard(gold_topic, luna_topic) < evaluate_extract_intent.TOPIC_JACCARD_MIN:
            result.topic_diffs.append(f"{gold_topic!r} → {luna_topic!r}")
    for task in unused:
        result.diffs.append(f"intent: thừa task {evaluate_extract_intent._intent(task)}")


def qc_difference(gold: str, predicted: str) -> str:
    gold_words, luna_words = build_base_dataset.normalize_text(gold).split(), build_base_dataset.normalize_text(predicted).split()
    if gold_words == luna_words:
        return QC_SAME
    shorter, longer = sorted((gold_words, luna_words), key=len)
    extra = len(longer) - len(shorter)
    contained = any(longer[start:start + len(shorter)] == shorter for start in range(extra + 1))
    return QC_EDGE if contained and extra <= QC_EDGE_WORDS else QC_DIFFERENT


def _compare_entities(gold, predicted, sample: evaluate_extract_intent.Sample, result: Audit) -> None:
    gold_items = dict(evaluate_extract_intent._entity_items(gold, sample.today))
    luna_items = dict(evaluate_extract_intent._entity_items(predicted, sample.today))
    for name in sorted(set(gold_items) | set(luna_items)):
        if gold_items.get(name) != luna_items.get(name):
            result.diffs.append(f"{FIELD_KIND.get(name, name)}: {name} {gold_items.get(name)!r} → {luna_items.get(name)!r}")


def _similarity(left: str, right: str) -> float:
    left_words, right_words = set(vietnamese_accents.fold(left).split()), set(vietnamese_accents.fold(right).split())
    return len(left_words & right_words) / (len(left_words | right_words) or 1)


def with_tasks(record: dict, tasks: list[dict]) -> dict:
    copied = copy.deepcopy(record)
    build_augmented_dataset.set_tasks(copied, tasks)
    return copied


def verdict(result: Audit) -> str:
    if result.code_rules:
        return CODE_RULE
    if result.luna_rules:
        return LIKELY_LUNA
    return REVIEW


# ── báo cáo ──────────────────────────────────────────────────────────────────────────────────────────────────

def write_outputs(audits: list[Audit], selected: int) -> None:
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_PATH.open("w", encoding="utf-8") as file:
        for item in audits:
            file.write(json.dumps({"id": item.id, "split": item.split, "group": item.group,
                                   "code_label": json.loads(item.record["messages"][2]["content"]),
                                   "luna": item.prediction.get("parsed"), "error": item.prediction.get("error"),
                                   "frame_em": item.frame_em, "state_em": item.state_em, "diffs": item.diffs,
                                   "query_context_diffs": item.qc_diffs, "query_context_edges": item.qc_edges,
                                   "topic_diffs": item.topic_diffs,
                                   "code_rule_violations": item.code_rules, "luna_rule_violations": item.luna_rules,
                                   "verdict": item.verdict if item.disagrees else ""}, ensure_ascii=False) + "\n")
    SUMMARY_PATH.write_text(summary_text(audits, selected), encoding="utf-8")
    REVIEW_PATH.write_text(review_text([item for item in audits if item.disagrees]), encoding="utf-8")


def summary_text(audits: list[Audit], selected: int) -> str:
    n = len(audits)
    lines = [f"# Luna rà nhãn 6_final — {n} / {selected} mẫu có kết quả", "",
             f"- Frame EM: {_rate(sum(a.frame_em for a in audits), n)} · State EM: {_rate(sum(a.state_em for a in audits), n)}",
             f"- Mẫu lệch (frame / state sai hoặc query_context khác sau bỏ dấu): {sum(a.disagrees for a in audits)}",
             f"- Lỗi gọi / parse: {sum(1 for a in audits if a.prediction.get('error'))}",
             f"- Chỉ khác topic_keyword (không tính lệch): {sum(1 for a in audits if a.topic_diffs and not a.disagrees)}",
             f"- query_context chỉ lệch ranh giới ≤ {QC_EDGE_WORDS} từ / dấu câu (không tính lệch): "
             f"{sum(1 for a in audits if a.qc_edges and not a.disagrees)} mẫu", "",
             "## Theo nhóm", "", "| nhóm | n | lệch | frame EM | state EM |", "|---|---|---|---|---|"]
    by_group = defaultdict(list)
    for item in audits:
        by_group[item.group].append(item)
    for group, items in sorted(by_group.items()):
        lines.append(f"| {group} | {len(items)} | {sum(a.disagrees for a in items)} | "
                     f"{_rate(sum(a.frame_em for a in items), len(items))} | {_rate(sum(a.state_em for a in items), len(items))} |")
    kinds = Counter(diff.split(":")[0] for a in audits for diff in a.diffs)
    kinds["query_context"] = sum(1 for a in audits if a.qc_diffs)
    lines += ["", "## Theo loại lệch (số trường / task)", "", "| loại | số |", "|---|---|"]
    lines += [f"| {kind} | {count} |" for kind, count in kinds.most_common()]
    verdicts = Counter(a.verdict for a in audits if a.disagrees)
    lines += ["", "## Phân loại sẵn (mẫu lệch)", ""] + [f"- {name}: {count}" for name, count in verdicts.most_common()]
    return "\n".join(lines) + "\n"


def review_text(disagreeing: list[Audit]) -> str:
    """Gộp theo mẫu gốc (bản -nd / -pd chung nhãn); nhãn code trái luật → cần duyệt → nhiều khả năng Luna sai."""
    groups: dict[str, list[Audit]] = defaultdict(list)
    for item in disagreeing:
        groups[build_accented_dataset.base_id(item.record)].append(item)
    order = {CODE_RULE: 0, REVIEW: 1, LIKELY_LUNA: 2}
    ranked = sorted(groups.items(), key=lambda pair: (min(order[a.verdict] for a in pair[1]), pair[0]))
    lines = ["# Mẫu Luna lệch nhãn code — duyệt", "", f"{len(disagreeing)} mẫu lệch, {len(ranked)} nhóm (gộp -nd / -pd). "
             "Thứ tự: nhãn code trái luật → cần duyệt → nhiều khả năng Luna sai.", ""]
    for number, (base, items) in enumerate(ranked, 1):
        first = items[0]
        record = first.record
        lines += [f"## {number}. {base} — {first.group} — {min((a.verdict for a in items), key=order.get)}", "",
                  f"- Bối cảnh: bộ lọc `{json.dumps(build_augmented_dataset.filters_of(record), ensure_ascii=False)}`",
                  f"- Lịch sử: {_history(record)}"]
        for item in items:
            lines += [f"- **{item.id}** ({item.split}): {build_augmented_dataset.message_of(item.record)}",
                      f"  - nhãn code: `{json.dumps(json.loads(item.record['messages'][2]['content'])['tasks'], ensure_ascii=False)}`",
                      f"  - Luna: `{json.dumps((item.prediction.get('parsed') or {}).get('tasks'), ensure_ascii=False)}`",
                      f"  - khác: {'; '.join(item.diffs + ['query_context ' + d for d in item.qc_diffs]) or '-'}"]
            if item.code_rules or item.luna_rules:
                lines.append(f"  - luật: code {item.code_rules or '[]'} · Luna {item.luna_rules or '[]'}")
        lines += ["", "quyết định: [ ] giữ  [ ] sửa câu  [ ] sửa nhãn  [ ] bỏ — ghi chú:", ""]
    return "\n".join(lines)


def _history(record: dict) -> str:
    match = re.search(r"<chat_history>\n(.*?)\n</chat_history>", record["messages"][1]["content"], re.S)
    return (match.group(1).replace("\n", " ⏎ ") if match else "")[:300] or "-"


def _rate(hits: int, total: int) -> str:
    return f"{hits / total:.3f}" if total else "-"


if __name__ == "__main__":
    raise SystemExit(main())
