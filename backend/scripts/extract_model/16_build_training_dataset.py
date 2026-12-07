"""
scripts/extract_model/16_build_training_dataset.py — C4–C6: dựng 7_final (dữ liệu train model extract v4).

  python -m scripts.extract_model.16_build_training_dataset [--stages merge,verify,accent,build] [--seed 4]

  merge   2_gemini_v4/out/*.txt (Gem viết câu cho kịch bản 1_scenarios_v4) → 3_build_v4/realized.jsonl
  segment Gem không trả spans → câu 1 task: span = cả câu (quy ước j cắt lời chào / dấu câu); câu nhiều task:
          gemini-3.1-pro-preview tách vế nguyên văn theo parts của kịch bản → spans.jsonl (cache theo id)
  verify  luật span / ngày của pipeline cũ (verify.rule_verdict) + judge JUDGE_MODEL (gpt-5.6-terra, reasoning low, prompt
          JUDGE_PROMPT cũ: câu có đúng kịch bản không) → 3_build_v4/verified.jsonl (cache theo id)
  accent  câu gõ không dấu → gemini-3.1-pro-preview viết bản có dấu (chỉ thêm dấu, code kiểm) → accented.jsonl
          (nhãn query_context của 6_final là bản CÓ DẤU — model học viết lại có dấu)
  build   train = step1/train.jsonl (6_final đã sửa sau bước 1) + train A + train B (free_train/reviewed.json)
          val   = val kịch bản + val tự do (free_val/reviewed.json)
          1) train A / val kịch bản: quy ước a–k (label_conventions) → check_golden_test + label_rules + query_context nguyên văn
          2) lọc rò rỉ ≥ 0.85: train / val MỚI với golden_v2, golden cũ, rag_eval_v2, val_eval; phần 6_final chỉ với
             golden_v2, golden cũ, rag_eval_v2 (KHÔNG val_eval — 211 câu trùng khuôn, người dùng chốt 01/12/2026: val_eval
             bỏ khỏi chọn / báo cáo v4); val ≥ 0.85 với train → loại khỏi val
          3) bỏ dấu A + B như 07_build_augmented_dataset (-nd hết dấu ~25 %, -pd một phần ~10 % số câu có dấu; tham lam theo từ chưa gặp
             ở dạng không dấu)
          4) kiểm từng bản ghi (07_build_augmented_dataset.check_record) → data/finetune/7_final/{train,val}.jsonl, build_stats.json, card.md,
             val_golden.json (val định dạng golden cho evaluate_extract_intent --data)
Gọi API ở verify / accent (cache, chạy lại không gọi lại). Chỉ ĐỌC dữ liệu cũ (6_final, golden, eval).
"""
import importlib
import argparse
import asyncio
import json
import random
from collections import Counter
from datetime import datetime

from dotenv import load_dotenv

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT
from app.core import llm_setup
from app.core.config import JUDGE_MODEL
from app.core.llm_models import MODEL_PRICES
from scripts import vietnamese_accents
from scripts.extract_model import paths as finetune_paths
build_base_dataset = importlib.import_module("scripts.extract_model.04_build_base_dataset")
build_accented_dataset = importlib.import_module("scripts.extract_model.06_build_accented_dataset")
build_augmented_dataset = importlib.import_module("scripts.extract_model.07_build_augmented_dataset")
verify_teacher_samples = importlib.import_module("scripts.extract_model.03_verify_teacher_samples")
from scripts.extract_model.prompts.teacher_prompts import JUDGE_PROMPT
from scripts.extract_model import dataset_utils, label_conventions
write_free_form_samples = importlib.import_module("scripts.extract_model.14_write_free_form_samples")
build_golden_test_set = importlib.import_module("scripts.extract_model.11_build_golden_test_set")
from scripts.extract_model import golden_and_training_paths
from scripts.paths import BACKEND

SCENARIO_DIR = golden_and_training_paths.V4_DATA / "1_scenarios_v4"
GEMINI_DIR = golden_and_training_paths.V4_DATA / "2_gemini_v4"
WORK = golden_and_training_paths.V4_DATA / "3_build_v4"
OUT = finetune_paths.DATA / "7_final"
PARTS = ("train_a", "val_s")
JUDGE_EFFORT = "low"                  # gpt-5.6-terra: effort ≠ none → không gửi temperature (API trả 400)
ACCENT_PROMPT = golden_and_training_paths.PROMPTS_DIR / "training_accent_prompt.md"
SEGMENT_PROMPT = golden_and_training_paths.PROMPTS_DIR / "training_segment_prompt.md"
SEGMENT_BATCH = 20
# tách vế + thêm dấu: gemini-3.1-pro-preview hết hạn mức ngày (Tier 1: 250 request / model / ngày, 01/12/2026) →
# dùng gpt-5.6-terra (reasoning low) — model nhãn đối chiếu của train B; không dùng gpt-5.6-luna
HELPER_MODEL = "gpt-5.6-terra"
HELPER_EFFORT = "low"
ACCENT_BATCH = 25
MAX_ATTEMPTS = 3
FULL_SHARE, PARTIAL_SHARE = 0.25, 0.10    # người dùng 01/12/2026 (07_build_augmented_dataset: 0.30 / 0.10)
NEAR_DUP = dataset_utils.NEAR_DUP


def main() -> None:
    dataset_utils.setup_console()
    load_dotenv(BACKEND / ".env")
    parser = argparse.ArgumentParser(description="Dựng 7_final (gọi API ở verify / accent)")
    parser.add_argument("--stages", default="merge,segment,verify,accent,build")
    parser.add_argument("--seed", type=int, default=4)
    parser.add_argument("--concurrency", type=int, default=6)
    args = parser.parse_args()
    stages = set(args.stages.split(","))
    if "merge" in stages:
        merge()
    # mọi khâu gọi API chạy trong 1 event loop: langchain giữ httpx client async gắn với loop đầu tiên → asyncio.run
    # lần 2 báo "Event loop is closed"
    asyncio.run(api_stages(stages, args.concurrency))
    if "build" in stages:
        build_all(args.seed)
    print("chi phí verify + accent:", usage_cost())


async def api_stages(stages: set[str], concurrency: int) -> None:
    if "segment" in stages:
        await segment_all()
    if "verify" in stages:
        await verify_all(concurrency)
    if "accent" in stages:
        await accent_all()


# ── merge ────────────────────────────────────────────────────────────────────────────────────────────────────

def scenarios() -> dict[str, dict]:
    rows = {}
    for part in PARTS:
        for row in dataset_utils.read_jsonl(SCENARIO_DIR / f"{part}.jsonl"):
            rows[row["id"]] = {**row, "part": part}
    return rows


def merge() -> None:
    """Như 02_generate_gemini_batches.merge (pipeline cũ) nhưng đọc / ghi thư mục v4. Ghi lại toàn bộ mỗi lần (out/ là nguồn)."""
    scenario = scenarios()
    got, problems = {}, []
    for out_file in sorted((GEMINI_DIR / "out").glob("*.txt")):
        wanted = {json.loads(line)["id"] for line in (GEMINI_DIR / "in" / out_file.name).read_text(encoding="utf-8")
                  .splitlines()[1:]}
        seen = set()
        for line in out_file.read_text(encoding="utf-8").splitlines():
            line = line.strip().strip(",")
            if not line.startswith("{"):
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"{out_file.name}: JSON lỗi {line[:60]}")
                continue
            # Gem trả {"id", "message"} (không spans) dù hướng dẫn yêu cầu {"id", "user_message", "spans"} → nhận cả hai;
            # thiếu spans thì khâu segment tách vế
            sample_id = item.get("id")
            message, spans = item.get("user_message") or item.get("message") or "", item.get("spans") or []
            if sample_id not in wanted:
                problems.append(f"{out_file.name}: id lạ {sample_id}")
                continue
            got[sample_id] = {"id": sample_id, "user_message": message, "spans": spans, "teacher": "gemini-web"}
            seen.add(sample_id)
        if wanted - seen:
            problems.append(f"{out_file.name}: thiếu {sorted(wanted - seen)}")
    WORK.mkdir(parents=True, exist_ok=True)
    with (WORK / "realized.jsonl").open("w", encoding="utf-8") as file:
        for sample_id in sorted(got):
            file.write(json.dumps(got[sample_id], ensure_ascii=False) + "\n")
    missing = set(scenario) - set(got)
    print(f"[merge] {len(got)}/{len(scenario)} kịch bản có câu · thiếu {len(missing)}")
    for problem in problems:
        print("  ", problem)


# ── segment ──────────────────────────────────────────────────────────────────────────────────────────────────

def realized_with_spans() -> dict[str, dict]:
    realized = {row["id"]: row for row in dataset_utils.read_jsonl(WORK / "realized.jsonl")}
    spans = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "spans.jsonl"))
    for sample_id, row in realized.items():
        if not row["spans"] and (spans.get(sample_id) or {}).get("spans"):
            row["spans"] = spans[sample_id]["spans"]
    return realized


def whole_message_span(message: str) -> str:
    """Câu 1 task: cả câu trừ lời chào đầu (vế task=false của kịch bản) và dấu câu cuối — như quy ước j."""
    head = label_conventions.GREETING.match(message)
    span = message[head.end():] if head and message[head.end():].strip() else message
    return label_conventions.END_PUNCTUATION.sub("", span.strip())


async def segment_all() -> None:
    scenario = scenarios()
    realized = {row["id"]: row for row in dataset_utils.read_jsonl(WORK / "realized.jsonl")}
    done = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "spans.jsonl"))
    single, multi = [], []
    for sample_id, row in realized.items():
        if row["spans"] or sample_id in done:
            continue
        task_parts = [part for part in scenario[sample_id]["parts"] if part["has_task"]]
        (single if len(task_parts) == 1 else multi).append((row, task_parts))
    for row, _ in single:
        dataset_utils.append_jsonl(WORK / "spans.jsonl", {"id": row["id"], "spans": [whole_message_span(row["user_message"])],
                                                   "method": "cả câu (1 task)"})
    print(f"[segment] 1 task: {len(single)} · nhiều task cần tách: {len(multi)}")
    if not multi:
        return
    system = SEGMENT_PROMPT.read_text(encoding="utf-8")
    for start in range(0, len(multi), SEGMENT_BATCH):
        batch = multi[start:start + SEGMENT_BATCH]
        payload = [{"id": row["id"], "user_message": row["user_message"],
                    "parts": [{"brief": part["brief"], "hints": part["hints"]} for part in parts]} for row, parts in batch]
        parsed, error = await call_helper(system, payload, "segment")
        items = build_golden_test_set.by_id(parsed)
        for row, _ in batch:
            spans = [str(span).strip() for span in (items.get(row["id"]) or {}).get("spans") or []]
            dataset_utils.append_jsonl(WORK / "spans.jsonl", {"id": row["id"], "spans": spans, "method": HELPER_MODEL,
                                                       "error": None if spans else error})


async def call_helper(system: str, payload: list, stage: str) -> tuple[list | None, str | None]:
    llm = llm_setup.openai_chat(HELPER_MODEL, reasoning_effort=HELPER_EFFORT, timeout=300, max_retries=0)
    messages = [("system", system), ("user", json.dumps(payload, ensure_ascii=False, indent=1))]
    response = await dataset_utils.with_retry(lambda: llm.ainvoke(messages), stage)
    log_usage(stage, HELPER_MODEL, response.usage_metadata or {})
    return write_free_form_samples.parse_array(response.content)


# ── verify ───────────────────────────────────────────────────────────────────────────────────────────────────

async def verify_all(concurrency: int) -> None:
    scenario = scenarios()
    realized = realized_with_spans()
    done = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "verified.jsonl"))
    pending = [sample_id for sample_id in realized if sample_id not in done]
    print(f"[verify] {len(pending)} câu chưa chấm")
    llm = llm_setup.openai_chat(JUDGE_MODEL, reasoning_effort=JUDGE_EFFORT, timeout=120, max_retries=0).bind(
        response_format={"type": "json_object"})
    semaphore = asyncio.Semaphore(concurrency)

    async def one(sample_id: str) -> None:
        candidate = verify_teacher_samples.Candidate(scenario[sample_id], realized[sample_id]["user_message"],
                                     list(realized[sample_id]["spans"] or []))
        verdict = verify_teacher_samples.rule_verdict(candidate)
        if verdict is None:
            messages = [("system", JUDGE_PROMPT), ("user", verify_teacher_samples.judge_input(candidate))]
            async with semaphore:
                response = await dataset_utils.with_retry(lambda: llm.ainvoke(messages), "judge")
            log_usage("verify", JUDGE_MODEL, response.usage_metadata or {})
            try:
                verdict = verify_teacher_samples.parse_judge_reply(response.content)
            except (ValueError, json.JSONDecodeError) as error:
                verdict = verify_teacher_samples.Verdict(False, f"judge trả lỗi: {error}")
        dataset_utils.append_jsonl(WORK / "verified.jsonl", {"id": sample_id, "verified": verdict.verified,
                                                      "reason": verdict.reason, "judge": JUDGE_MODEL})

    await asyncio.gather(*(one(sample_id) for sample_id in pending))
    rows = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "verified.jsonl"))
    print(f"[verify] đạt {sum(row['verified'] for row in rows.values())}/{len(rows)}")


# ── accent ───────────────────────────────────────────────────────────────────────────────────────────────────

async def accent_all() -> None:
    realized = {row["id"]: row for row in dataset_utils.read_jsonl(WORK / "realized.jsonl")}
    verified = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "verified.jsonl"))
    system = ACCENT_PROMPT.read_text(encoding="utf-8")
    for attempt in range(MAX_ATTEMPTS):
        done = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "accented.jsonl"))
        pending = [realized[sample_id] for sample_id, row in verified.items() if row["verified"]
                   and not vietnamese_accents.has_mark(realized[sample_id]["user_message"])
                   and not (done.get(sample_id) or {}).get("ok")
                   and (done.get(sample_id) or {}).get("attempt", 0) < MAX_ATTEMPTS]
        if not pending:
            break
        print(f"[accent] lượt {attempt + 1}: {len(pending)} câu")
        for start in range(0, len(pending), ACCENT_BATCH):
            batch = pending[start:start + ACCENT_BATCH]
            payload = [{"id": row["id"], "user_message": row["user_message"]} for row in batch]
            parsed, error = await call_helper(system, payload, "accent")
            items = build_golden_test_set.by_id(parsed)
            for row in batch:
                accented = str((items.get(row["id"]) or {}).get("message_accented") or "").strip()
                ok = bool(accented) and build_golden_test_set.same_letters(row["user_message"], accented)
                dataset_utils.append_jsonl(WORK / "accented.jsonl", {
                    "id": row["id"], "attempt": (done.get(row["id"]) or {}).get("attempt", 0) + 1, "ok": ok,
                    "user_message": row["user_message"], "message_accented": accented,
                    "problem": None if ok else (error or "bỏ dấu ≠ câu gốc")})


# ── build ────────────────────────────────────────────────────────────────────────────────────────────────────

def build_all(seed: int) -> None:
    rng = random.Random(seed)
    dropped = Counter()
    conventions = Counter()
    gem_rows = realized_rows(dropped, conventions)
    train_a = [row for row in gem_rows if row["part"] == "train_a"]
    val_s = [row for row in gem_rows if row["part"] == "val_s"]
    train_b = load_reviewed("train")
    val_free = load_reviewed("val")
    old_train = dataset_utils.read_jsonl(golden_and_training_paths.V4_DATA / "step1" / "train.jsonl")
    new_train = [to_chat(row, "train_a") for row in train_a] + [to_chat(row, "train_b") for row in train_b]
    new_val = [to_chat(row, "val_s") for row in val_s] + [to_chat(row, "val_free") for row in val_free]
    exam = exam_index()
    old_train = leak_filter(old_train, exam_index(with_val_eval=False), dropped, "6_final (step1)")
    new_train = leak_filter(new_train, exam, dropped, "train mới")
    new_val = leak_filter(new_val, exam, dropped, "val mới")
    train_index = dataset_utils.NearIndex([(record["id"], build_augmented_dataset.message_of(record)) for record in old_train + new_train])
    kept_val = []
    for record in new_val:
        hit = train_index.nearest(build_augmented_dataset.message_of(record))
        if hit:
            dropped[f"val mới: gần trùng train ({hit[1].split('-')[0][:1]}…)"] += 1
            continue
        kept_val.append(record)
    nd, pd = strip_accents(new_train, old_train + new_train, rng)
    train = old_train + new_train + nd + pd
    origins = {record["id"]: record for record in new_train}
    for record in train:
        build_augmented_dataset.check_record(record, origins.get(build_accented_dataset.base_id(record)) if record["id"] not in origins else None)
    for record in kept_val:
        build_augmented_dataset.check_record(record, None)
    write(train, kept_val, stats(old_train, train_a, train_b, val_s, val_free, new_train, nd, pd, train, kept_val,
                                 dropped, conventions, seed))
    write_val_golden(kept_val, val_s + val_free)


def realized_rows(dropped: Counter, conventions: Counter) -> list[dict]:
    """Kịch bản đạt verify → dòng golden (span = query_context) → quy ước a–k → kiểm."""
    scenario = scenarios()
    realized = realized_with_spans()
    verified = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "verified.jsonl"))
    accented = dataset_utils.latest_by_id(dataset_utils.read_jsonl(WORK / "accented.jsonl"))
    rows = []
    for sample_id, verdict in sorted(verified.items()):
        part = scenario[sample_id]["part"]
        if not verdict["verified"]:
            reason = "luật" if verdict["reason"].startswith(verify_teacher_samples.RULE_PREFIX) else "judge"
            dropped[f"{part}: verify ({reason})"] += 1
            continue
        message = realized[sample_id]["user_message"]
        message_accented = message
        if not vietnamese_accents.has_mark(message):
            accent = accented.get(sample_id) or {}
            if not accent.get("ok"):
                dropped[f"{part}: thiếu bản có dấu"] += 1
                continue
            message_accented = accent["message_accented"]
        candidate = verify_teacher_samples.Candidate(scenario[sample_id], message, realized[sample_id]["spans"])
        tasks = verify_teacher_samples.to_row(candidate, verify_teacher_samples.Verdict(True, ""))["expected_output"]["tasks"]
        cell = {key: scenario[sample_id][key] for key in ("id", "group", "template_id", "current_time",
                                                          "current_filters", "chat_history", "style", "part")}
        row = build_golden_test_set.golden_row(cell, message, message_accented, {"tasks": tasks})
        result = label_conventions.apply_all(row)
        conventions.update(f"{part}:{code}" for code in result.applied)
        row = build_golden_test_set.golden_row(cell, message, message_accented, {"tasks": result.tasks})
        problems = build_golden_test_set.label_errors(row) + [f"không nguyên văn: {task['query_context']}"
                                                  for task in result.tasks if task["query_context"] not in message]
        if problems:
            dropped[f"{part}: nhãn sau quy ước lỗi"] += 1
            print(f"  [build] bỏ {sample_id}: {problems[:2]}")
            continue
        rows.append(row)
    return rows


def load_reviewed(split: str) -> list[dict]:
    return json.loads((golden_and_training_paths.V4_DATA / f"free_{split}" / "reviewed.json").read_text(encoding="utf-8"))


def to_chat(row: dict, source: str) -> dict:
    """Dòng golden → bản ghi chat như 6_final: query_context của câu gõ không dấu = bản có dấu."""
    tasks = [dict(task) for task in row["expected_output"]["tasks"]]
    for task, accented in zip(tasks, row.get("query_context_accented") or []):
        task["query_context"] = accented
    row_for_user = {**row, "chat_history": row.get("chat_history") or []}
    messages = [{"role": "system", "content": EXTRACT_PROMPT_FT},
                {"role": "user", "content": build_base_dataset.user_content(row_for_user)},
                {"role": "assistant", "content": build_base_dataset.assistant_content({"tasks": tasks})}]
    return {"id": row["id"], "group": row["group"], "template_id": row.get("template_id") or f"v4:{source}",
            "source": source, "messages": messages}


def write_val_golden(kept_val: list[dict], rows: list[dict]) -> None:
    """7_final/val ở định dạng golden (query_context nguyên văn + query_context_accented) cho evaluate_extract_intent --data."""
    by_id = {row["id"]: row for row in rows}
    golden = []
    for record in kept_val:
        row = {key: value for key, value in by_id[record["id"]].items() if key != "review"}
        row.setdefault("noisy", not vietnamese_accents.has_mark(row["user_message"]))
        golden.append(row)
    dataset_utils.write_json(OUT / "val_golden.json", golden)
    print(f"val_golden.json: {len(golden)} câu · sha256 {dataset_utils.sha256_of(OUT / 'val_golden.json')}")


def exam_index(with_val_eval: bool = True) -> dataset_utils.NearIndex:
    items = [("golden_v2 " + row["id"], row["user_message"])
             for row in json.loads(golden_and_training_paths.GOLDEN_V2.read_text(encoding="utf-8"))]
    items += [("golden cũ " + row["id"], row["user_message"])
              for row in json.loads(golden_and_training_paths.GOLDEN_OLD.read_text(encoding="utf-8"))]
    items += [("rag_eval_v2 " + row["id"], row["question"]) for row in dataset_utils.read_jsonl(golden_and_training_paths.RAG_EVAL_V2)]
    if with_val_eval:
        items += [("val_eval " + row["id"], row["user_message"])
                  for row in json.loads(finetune_paths.VAL_EVAL.read_text(encoding="utf-8"))]
    return dataset_utils.NearIndex(items)


def leak_filter(records: list[dict], exam: dataset_utils.NearIndex, dropped: Counter, label: str) -> list[dict]:
    kept = []
    for record in records:
        hit = exam.nearest(build_augmented_dataset.message_of(record))
        if hit:
            dropped[f"{label}: rò rỉ {hit[1].split()[0]}"] += 1
            continue
        kept.append(record)
    return kept


def strip_accents(new_train: list[dict], pool: list[dict], rng: random.Random) -> tuple[list[dict], list[dict]]:
    """Như 07_build_augmented_dataset.pick_stripped nhưng chỉ chọn trong A + B, tỉ lệ người dùng chốt; "từ đã gặp ở dạng không dấu" tính
    trên cả train (6_final + mới) để ưu tiên câu có từ mới."""
    accented = [record for record in new_train if build_accented_dataset.is_accented(record)]
    nd_quota, pd_quota = round(len(accented) * FULL_SHARE), round(len(accented) * PARTIAL_SHARE)
    chosen = build_accented_dataset.pick_for_frames(accented, build_accented_dataset.frame_counts(pool), rng)[:nd_quota]
    covered = build_augmented_dataset.covered_words(pool)
    for record in chosen:
        covered |= build_augmented_dataset.marked_words(record)
    taken = {record["id"] for record in chosen}
    chosen += build_augmented_dataset.greedy_pick(accented, nd_quota - len(chosen), covered, taken, rng)
    partial = build_augmented_dataset.greedy_pick(accented, pd_quota, covered, taken, rng)
    nd = [build_accented_dataset.with_message(record, build_accented_dataset.FULL_SUFFIX,
                                vietnamese_accents.strip_marks(vietnamese_accents.nfc(build_augmented_dataset.message_of(record)))) for record in chosen]
    pd = [build_accented_dataset.with_message(record, build_accented_dataset.PARTIAL_SUFFIX, build_accented_dataset.strip_some(build_augmented_dataset.message_of(record), rng))
          for record in partial]
    return nd, pd


# ── ghi + thống kê ───────────────────────────────────────────────────────────────────────────────────────────

def write(train: list[dict], val: list[dict], payload: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, records in (("train", train), ("val", val)):
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
    payload["sha256"] = {name: dataset_utils.sha256_of(OUT / f"{name}.jsonl") for name in ("train", "val")}
    dataset_utils.write_json(OUT / "build_stats.json", payload)
    write_card(payload)
    print(json.dumps({key: payload[key] for key in ("sources", "train", "val", "dropped", "sha256")},
                     ensure_ascii=False, indent=1))


def plain_share(records: list[dict]) -> float:
    return round(sum(not build_accented_dataset.is_accented(record) for record in records) / len(records), 3) if records else 0.0


def stats(old_train, train_a, train_b, val_s, val_free, new_train, nd, pd, train, val, dropped, conventions, seed) -> dict:
    def topics(records):
        return Counter(json.loads(task_json)["entities"]["topic_keyword"] for record in records
                       for task_json in [json.dumps(task) for task in build_augmented_dataset.tasks_of(record)]
                       if json.loads(task_json)["intent"] == "policy_question"
                       and json.loads(task_json).get("entities", {}).get("topic_keyword"))
    return {
        "created_at": datetime.now().isoformat(timespec="seconds"), "seed": seed,
        "params": {"full_share": FULL_SHARE, "partial_share": PARTIAL_SHARE, "near_dup": NEAR_DUP,
                   "judge": f"{JUDGE_MODEL} (reasoning {JUDGE_EFFORT})", "segment_accent": f"{HELPER_MODEL} (reasoning {HELPER_EFFORT})"},
        "sources": {"6_final đã sửa (step1) giữ": len(old_train), "train A (kịch bản, Gem)": len(train_a),
                    "train B (viết tự do)": len(train_b), "bỏ dấu -nd": len(nd), "bỏ dấu -pd": len(pd),
                    "val kịch bản": len(val_s), "val tự do": len(val_free)},
        "train": {"n": len(train), "không dấu": plain_share(train), "mới (A+B+biến thể)": len(new_train) + len(nd) + len(pd),
                  "nhóm": dict(sorted(Counter(record["group"] for record in train).items())),
                  "nguồn": dict(Counter(record.get("source", "6_final") for record in train))},
        "val": {"n": len(val), "không dấu": plain_share(val),
                "nhóm": dict(sorted(Counter(record["group"] for record in val).items())),
                "nguồn": dict(Counter(record["source"] for record in val))},
        "new_train_plain_share": plain_share(new_train + nd + pd),
        "policy_topics_new_train": dict(topics(new_train).most_common()),
        "conventions_applied": dict(conventions), "dropped": dict(dropped),
    }


def usage_cost() -> dict:
    usage = dataset_utils.Usage()
    for row in dataset_utils.read_jsonl(WORK / "usage.jsonl"):
        usage.add(row["model"], row["in"], row["out"], row.get("cached", 0))
    prices = {**MODEL_PRICES, build_golden_test_set.GEMINI_MODEL: build_golden_test_set.GEMINI_PRICE}
    return usage.cost(prices) if usage.by_model else {"tổng": 0.0}


def log_usage(stage: str, model: str, meta: dict) -> None:
    dataset_utils.append_jsonl(WORK / "usage.jsonl", {"id": f"{stage}-{datetime.now().isoformat()}", "stage": stage,
                                               "model": model, "in": meta.get("input_tokens", 0),
                                               "out": meta.get("output_tokens", 0),
                                               "cached": (meta.get("input_token_details") or {}).get("cache_read", 0)})


def write_card(payload: dict) -> None:
    free_costs = {split: write_free_form_samples.Store(split).costs()["tổng"] for split in ("train", "val")}
    lines = [
        "# 7_final — dữ liệu train model extract v4", "",
        f"- train.jsonl: {payload['train']['n']} mẫu · sha256 `{payload['sha256']['train']}`",
        f"- val.jsonl: {payload['val']['n']} mẫu · sha256 `{payload['sha256']['val']}`",
        "- Định dạng như 6_final: system = EXTRACT_PROMPT_FT, user = build_user_text, assistant = nhãn (query_context câu "
        "gõ không dấu = bản có dấu). Dựng {:%d/%m/%Y} bằng scripts/extract_model/16_build_training_dataset.py (seed {}).".format(
            datetime.now(), payload["seed"]), "",
        "## Nguồn", "",
        "- **6_final đã sửa sau bước 1** (`data/finetune/v4/step1/train.jsonl`): Luna rà 3.056 mẫu, duyệt 656 nhóm lệch, "
        "sửa 6 mẫu (step1_summary.md). Val 6_final KHÔNG dùng (val mới thay thế).",
        "- **Train A** (kịch bản + nhãn code, Gem web viết câu + spans): `scenarios_v4.py` seed 4001 — dồn vào điểm yếu "
        "ft-v3 trên val_eval (c0_val_eval_errors.md) + danh sách bổ sung; verify luật + judge "
        f"{payload['params']['judge']}; Gem không trả spans → câu 1 task lấy cả câu, câu nhiều task tách vế bằng "
        f"{payload['params']['segment_accent']}; câu không dấu: cùng model thêm dấu (code kiểm chỉ thêm dấu). "
        "(Gemini 3.1 Pro hết hạn mức ngày Tier 1 lúc dựng.)",
        "- **Train B** (viết tự do, không hints): Gemini 3.1 Pro viết (nhiệt độ 1.3, 4 kiểu gõ); nhãn chính Gemini + "
        "training_label_prompt, đối chiếu gpt-5.6-terra; khớp → nhận, lệch → người duyệt (free_review_summary.md).",
        "- **Val** = val kịch bản (`scenarios_v4.py` seed 4002, nửa phân bố chung / nửa điểm yếu) + val tự do (như train B, "
        "seed 4102; câu khó không bỏ — duyệt tay).",
        "- Quy ước nhãn: rules_v4 + conventions_v4 (a–k) + training_label_prompt (quy ước chốt khi duyệt golden_v2).", "",
        "## Số mẫu", "",
        *[f"- {key}: {value}" for key, value in payload["sources"].items()],
        f"- Train không dấu: {payload['train']['không dấu']:.1%} (phần mới: {payload['new_train_plain_share']:.1%}); "
        f"val không dấu: {payload['val']['không dấu']:.1%}", "",
        "## Loại", "",
        *[f"- {key}: {value}" for key, value in sorted(payload["dropped"].items())],
        f"- Ngưỡng gần trùng {NEAR_DUP} (sau bỏ dấu). Train / val MỚI: với golden_test_v2 (khoá dc44c1c5…), golden cũ, "
        "rag_eval_v2, val_eval. Phần 6_final: với golden_test_v2, golden cũ, rag_eval_v2 (KHÔNG val_eval — xem dưới). "
        "Val mới không gần trùng train.", "",
        "## val_eval không dùng cho v4", "",
        "- val_eval (dựng từ val 5_final) trùng khuôn với train 6_final: 211 câu 6_final ≥ 0.85 với val_eval (câu sinh "
        "cùng khuôn kịch bản, vd \"Ban so sanh giup minh giua hai hang Vietnam Airlines va Vietjet…\" trùng 1.0). "
        "→ val_eval KHÔNG dùng để chọn checkpoint / báo cáo v4; chỉ giữ làm số tham khảo lịch sử của v2 / v3. "
        "211 câu này giữ lại trong train (người dùng chốt 01/12/2026).", "",
        "## Tiêu chí chọn mô hình (chốt trước khi chạy golden_test_v2)", "",
        "- **v4 dùng checkpoint CUỐI: step 603/603 (hết 3 epoch)** — người dùng chốt 01/12/2026, trước khi chạy golden_v2. "
        "Lý do: eval_loss best (step 400: 0,0734) và cuối (step 603: 0,0738) chênh trong mức nhiễu trên 160 câu val của "
        "lần train; loss đi ngang từ step 400, không có dấu hiệu quá khớp. File: "
        "`models/qwen35-2b-extract-v4.Q4_K_M.gguf`.",
        "- v3 dùng checkpoint best theo eval_loss (step 440 / ~501).",
        "- Bảng eval_loss theo step: log_history.csv của lần train v4 (chưa có trong repo — chép vào "
        "`data/finetune/7_final/log_history.csv` để lưu cùng card). Hai điểm đã biết:", "",
        "  | step | eval_loss |", "  |---|---|", "  | 400 | 0,0734 (best) |", "  | 603 (cuối) | 0,0738 |", "",
        "- (Tiêu chí ban đầu — chọn theo state EM trên 7_final/val — thay bằng checkpoint cuối như trên; lệnh "
        "`eval_v4 val / select` vẫn giữ để tham khảo.)",
        "- golden_test_v2 (sha256 dc44c1c5e01de891d12e5ee8ebb230cb98a0cdd13f0f26db35ec8b769b78fafe) chạy **đúng 1 lần** "
        "trên checkpoint đã chọn: current_time theo từng ô, llama-server cache_prompt=false "
        "(scripts/evaluation/evaluate_extract_checkpoints.py). Không dùng golden_test_v2 để chọn checkpoint / chỉnh dữ liệu.",
        "- Cấu hình train v3 để lặp lại y hệt: train_config_v3.md.", "",
        "## Phân bố", "",
        f"- Train theo nhóm: {payload['train']['nhóm']}",
        f"- Train theo nguồn: {payload['train']['nguồn']}",
        f"- Val theo nhóm: {payload['val']['nhóm']}",
        f"- Val theo nguồn: {payload['val']['nguồn']}",
        f"- Chủ đề chính sách (phần mới): {payload['policy_topics_new_train']}",
        f"- Quy ước a–k sửa bằng code (train A / val kịch bản): {payload['conventions_applied']}", "",
        "## Chi phí API (USD, cận trên)", "",
        f"- Câu viết tự do + 2 nhãn: train {free_costs['train']:.4f}, val {free_costs['val']:.4f}",
        f"- Verify + thêm dấu (build_v4): {usage_cost()['tổng']:.4f}",
        "- Gem web (train A, val kịch bản): không tính API.", ""]
    (OUT / "card.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
