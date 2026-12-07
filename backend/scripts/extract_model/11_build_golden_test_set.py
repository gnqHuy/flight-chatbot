"""
scripts/extract_model/11_build_golden_test_set.py — dựng golden_test_v2 (400 ô) từ khung data/finetune/v4/test_v2/golden_test_v2_skeleton.json.

  python -m scripts.extract_model.11_build_golden_test_set [--stages write,accent,label,check] [--limit 10 | --ids G001,G002]

  2a write   gpt-5.6-terra (reasoning_effort low) viết user_message + message_accented (lô 25 ô); code kiểm bỏ dấu 2 câu
             phải trùng (lệch → viết lại ô đó, tối đa 2 lần) → written.jsonl. Ô đổi nội dung khung (sha ô) → viết lại.
  2a' accent gemini-3.1-pro-preview soát message_accented của mọi câu noisy (lô 25); bản sửa phải bỏ dấu ra đúng user_message
             (không thì giữ bản cũ + cờ) → accent_check.jsonl
  2b label   Gemini (thinking_level low) gán expected_output (lô 10 ô; KHÔNG thấy requirement); code cắt
             query_context_accented từ bản có dấu cuối cùng, kiểm check_golden_test + label_rules.rule_violations; lỗi → CHỈ gán lại
             nhãn (tối đa 2 lần, kèm lỗi lần trước), không viết lại câu → labeled.jsonl. Đổi prompt (sha) → gán lại.
  2c check   Gemini chấm câu khớp requirement (match có/không + style ok/warn_style; chỉ match "không" là cờ), gần trùng
             ≥ 0.85 (trong bộ, golden cũ, rag_eval, rag_eval_v2, 6_final train/val) → golden_test_v2_draft.json, review_v2.md
             (ô có cờ lên đầu), stats_v2.json

Gọi API thật (OpenAI + Gemini), trần chi phí BUDGET_USD (tính cả lần chạy trước, đọc usage.jsonl). Cache theo id:
chạy lại chỉ gọi ô chưa xong. Không dùng gpt-5.6-luna ở bước này. Chỉ ĐỌC dữ liệu cũ; đầu ra dưới data/finetune/v4/test_v2/.
"""
import argparse
import asyncio
import contextlib
import hashlib
import io
import json
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime

from dotenv import load_dotenv
from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel

from app.core import llm_setup
from app.core.llm_models import MODEL_PRICES
from scripts import vietnamese_accents
from scripts.extract_model import paths as finetune_paths
from scripts.extract_model import check_golden_test
from scripts.extract_model import dataset_utils
from scripts.extract_model import golden_and_training_paths
from scripts.extract_model import label_rules
from scripts.paths import BACKEND

WRITE_MODEL = "gpt-5.6-terra"
WRITE_EFFORT = "low"
GEMINI_MODEL = "gemini-3.1-pro-preview"
GEMINI_THINKING = "low"
# Gemini 3.1 Pro preview, prompt ≤ 200K token — tra ai.google.dev 01/12/2026 (token suy nghĩ tính giá ra)
GEMINI_PRICE = (2.00, 12.00)
FORBIDDEN_MODEL = "gpt-5.6-luna"     # người dùng cấm dùng ở bước 2 (Luna là model đang được đánh giá)
BUDGET_USD = 3.5                     # trần bước 2 (gồm cả chạy thử), người dùng duyệt 01/12/2026 — chạm trần thì dừng

WRITE_BATCH = 25
ACCENT_BATCH = 25
LABEL_BATCH = 10                     # ô / lần gọi Gemini lần đầu; gán lại thì từng ô
CHECK_BATCH = 25
MAX_ATTEMPTS = 3                     # 1 lần đầu + 2 lần làm lại (đã chốt 30/11/2026)
WRITE_TIMEOUT_S = 300                # lô 25 ô với reasoning low có thể > 30 s mặc định của llm_setup
# ví dụ mẫu lấy từ golden cũ — đã kiểm không vi phạm luật mới (bỏ T022, T030)
FEW_SHOT_IDS = ("T023", "T039", "T058", "T063", "T073", "T128", "T145", "T179")
USAGE_LOG = golden_and_training_paths.TEST_V2_DIR / "usage.jsonl"

# loại cờ trong review_v2.md / stats (warn_style KHÔNG phải cờ — chỉ ghi chú, quyết định 01/12/2026)
FLAG_WRITE = "write_failed"
FLAG_LABEL = "label_failed"
FLAG_REQUIREMENT = "requirement"
FLAG_NOTE = "gemini_note"
FLAG_NEAR_DUP = "near_dup"
FLAG_ACCENT_FIXED = "accent_fixed"
FLAG_ACCENT_INVALID = "accent_fix_invalid"


class BudgetExceeded(RuntimeError):
    pass


class WrittenItem(BaseModel):
    id: str
    user_message: str
    message_accented: str


class WrittenBatch(BaseModel):
    items: list[WrittenItem]


def main() -> None:
    dataset_utils.setup_console()
    load_dotenv(BACKEND / ".env")
    args = parse_args()
    assert FORBIDDEN_MODEL not in (WRITE_MODEL, GEMINI_MODEL)
    if dataset_utils.sha256_of(golden_and_training_paths.SKELETON) != golden_and_training_paths.SKELETON_SHA256:
        sys.exit("Khung golden_test_v2_skeleton.json khác sha256 đã chốt — dừng.")
    cells = json.loads(golden_and_training_paths.SKELETON.read_text(encoding="utf-8"))
    chosen = choose_cells(cells, args)
    print(f"{len(chosen)} ô; đã tiêu trước {spent_usd():.4f} USD / trần {BUDGET_USD}")
    try:
        if "write" in args.stages:
            asyncio.run(run_write(chosen, args.concurrency))
        if "accent" in args.stages:
            asyncio.run(run_accent(chosen, args.concurrency))
        if "label" in args.stages:
            asyncio.run(run_label(chosen, args.concurrency))
        if "check" in args.stages:
            asyncio.run(run_check(cells, chosen, args.concurrency))
    except BudgetExceeded as error:
        print(f"DỪNG: {error}")
    print_usage()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dựng golden_test_v2 (gọi API thật)")
    parser.add_argument("--stages", default="write,accent,label,check")
    parser.add_argument("--limit", type=int, help="chạy thử N ô (rải đều các nhóm)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--ids", help="danh sách id, cách nhau dấu phẩy")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    args.stages = set(args.stages.split(","))
    return args


def choose_cells(cells: list[dict], args) -> list[dict]:
    if args.ids:
        wanted = set(args.ids.split(","))
        return [cell for cell in cells if cell["id"] in wanted]
    if not args.limit:
        return cells
    by_group = defaultdict(list)
    for cell in cells:
        by_group[cell["group"]].append(cell)
    rng = random.Random(args.seed)
    for group_cells in by_group.values():
        rng.shuffle(group_cells)
    picked, round_index = [], 0
    while len(picked) < args.limit:          # vòng lần lượt qua các nhóm → mẫu thử phủ nhiều nhóm
        for group in sorted(by_group):
            if round_index < len(by_group[group]) and len(picked) < args.limit:
                picked.append(by_group[group][round_index])
        round_index += 1
    return sorted(picked, key=lambda cell: cell["id"])


# ── 2a: Terra viết câu ────────────────────────────────────────────────────────────────────────────────────────

async def run_write(cells: list[dict], concurrency: int) -> None:
    llm = llm_setup.openai_chat(WRITE_MODEL, reasoning_effort=WRITE_EFFORT, timeout=WRITE_TIMEOUT_S, max_retries=0)
    chain = llm.with_structured_output(WrittenBatch, method="json_schema", include_raw=True)
    system = golden_and_training_paths.WRITE_PROMPT.read_text(encoding="utf-8")
    semaphore = asyncio.Semaphore(concurrency)

    async def write_batch(batch: list[dict], latest: dict) -> None:
        payload = [{key: cell[key] for key in ("id", "group", "requirement", "noisy", "difficulty", "current_time",
                                               "current_filters", "chat_history", "policy_topics")} for cell in batch]
        messages = [("system", system), ("user", json.dumps(payload, ensure_ascii=False, indent=1))]
        async with semaphore:
            ensure_budget()
            result = await dataset_utils.with_retry(lambda: chain.ainvoke(messages), "write")
        log_openai_usage("write", result["raw"], len(batch))
        items = {item.id: item for item in (result["parsed"].items if result["parsed"] else [])}
        for cell in batch:
            dataset_utils.append_jsonl(golden_and_training_paths.WRITTEN, written_row(cell, items.get(cell["id"]), latest.get(cell["id"])))

    for _ in range(MAX_ATTEMPTS):
        latest = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.WRITTEN))
        pending = [cell for cell in cells if write_needed(cell, latest.get(cell["id"]))]
        print(f"[write] cần viết {len(pending)} ô")
        if not pending:
            break
        batches = [pending[start:start + WRITE_BATCH] for start in range(0, len(pending), WRITE_BATCH)]
        await asyncio.gather(*(write_batch(batch, latest) for batch in batches))
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "2a_write", {
        "model": WRITE_MODEL, "reasoning_effort": WRITE_EFFORT, "temperature": "mặc định API (effort ≠ none)",
        "batch": WRITE_BATCH, "max_attempts": MAX_ATTEMPTS, "prompt_sha256": text_sha(system)},
        {"skeleton": golden_and_training_paths.SKELETON, "write_prompt": golden_and_training_paths.WRITE_PROMPT})


def write_needed(cell: dict, latest: dict | None) -> bool:
    if latest is None or latest.get("cell_sha") != cell_sha(cell):
        return True                              # chưa viết, hoặc khung ô đã đổi (vd 5 ô khứ hồi 01/12/2026)
    return not latest["ok"] and latest["attempt"] < MAX_ATTEMPTS


def written_row(cell: dict, item: WrittenItem | None, latest: dict | None) -> dict:
    same_cell = latest is not None and latest.get("cell_sha") == cell_sha(cell)
    attempt = latest["attempt"] + 1 if same_cell else 1
    base = {"id": cell["id"], "attempt": attempt, "cell_sha": cell_sha(cell), "model": WRITE_MODEL}
    if item is None:
        return {**base, "ok": False, "problem": "thiếu trong kết quả"}
    message, accented = item.user_message.strip(), item.message_accented.strip()
    if vietnamese_accents.has_mark(message):
        # câu có dấu: query_context chép nguyên văn, bản có dấu không dùng → lấy chính câu (Terra hay "sửa" lỗi gõ /
        # viết tắt cố ý ở bản này — G236 "khônng", G271 "đc" bị loại oan lần chạy 01/12/2026)
        accented = message
    problem = None
    if not message:
        problem = "user_message rỗng"
    elif not same_letters(message, accented):
        problem = "bỏ dấu message_accented ≠ user_message"
    return {**base, "ok": problem is None, "problem": problem, "user_message": message, "message_accented": accented}


# ── 2a': Gemini soát bản có dấu ──────────────────────────────────────────────────────────────────────────────

async def run_accent(cells: list[dict], concurrency: int) -> None:
    written = ok_written()
    system = golden_and_training_paths.ACCENT_PROMPT.read_text(encoding="utf-8")
    version = text_sha(system)
    done = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.ACCENT_CHECK))
    pending = [cell for cell in cells if cell["noisy"] and cell["id"] in written
               and not accent_current(done.get(cell["id"]), written[cell["id"]], version)]
    print(f"[accent] soát {len(pending)} câu noisy")
    client = gemini_client()
    semaphore = asyncio.Semaphore(concurrency)

    async def accent_batch(batch: list[dict]) -> None:
        payload = [{"id": cell["id"], "user_message": written[cell["id"]]["user_message"],
                    "message_accented": written[cell["id"]]["message_accented"]} for cell in batch]
        async with semaphore:
            parsed, raw_error = await call_gemini(client, system, json.dumps(payload, ensure_ascii=False, indent=1),
                                                  "accent", len(batch))
        items = by_id(parsed)
        for cell in batch:
            dataset_utils.append_jsonl(golden_and_training_paths.ACCENT_CHECK, accent_row(written[cell["id"]], items.get(cell["id"]), raw_error,
                                                               version))

    batches = [pending[start:start + ACCENT_BATCH] for start in range(0, len(pending), ACCENT_BATCH)]
    await asyncio.gather(*(accent_batch(batch) for batch in batches))
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "2a_accent", {
        "model": GEMINI_MODEL, "thinking_level": GEMINI_THINKING, "batch": ACCENT_BATCH, "prompt_sha256": version},
        {"written": golden_and_training_paths.WRITTEN, "accent_prompt": golden_and_training_paths.ACCENT_PROMPT})


def accent_current(row: dict | None, written: dict, version: str) -> bool:
    return (row is not None and row.get("prompt_sha") == version and row.get("error") is None
            and row["user_message"] == written["user_message"] and row["accented_before"] == written["message_accented"])


def accent_row(written: dict, item: dict | None, raw_error: str | None, version: str) -> dict:
    row = {"id": written["id"], "user_message": written["user_message"], "accented_before": written["message_accented"],
           "prompt_sha": version, "model": GEMINI_MODEL}
    if item is None or not isinstance(item.get("message_accented"), str):
        return {**row, "error": raw_error or "thiếu trong kết quả", "fixed": False, "valid": True}
    after = item["message_accented"].strip()
    fixed = after != written["message_accented"]
    valid = same_letters(written["user_message"], after)      # bản sửa đổi chữ → bỏ, giữ bản cũ + cờ
    return {**row, "error": None, "accented_after": after, "fixed": fixed, "valid": valid, "note": item.get("note")}


def final_accented(written: dict, accent: dict | None) -> str:
    if accent and accent.get("fixed") and accent.get("valid") and accent["accented_before"] == written["message_accented"]:
        return accent["accented_after"]
    return written["message_accented"]


# ── 2b: Gemini gán nhãn ──────────────────────────────────────────────────────────────────────────────────────

async def run_label(cells: list[dict], concurrency: int) -> None:
    written = ok_written()
    accents = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.ACCENT_CHECK))
    cells = [cell for cell in cells if cell["id"] in written]
    system = label_system_prompt()
    version = text_sha(system)
    client = gemini_client()
    semaphore = asyncio.Semaphore(concurrency)

    async def label_batch(batch: list[dict], latest: dict) -> None:
        payload = [label_input(cell, written[cell["id"]]["user_message"]) for cell in batch]
        prompt = json.dumps(payload, ensure_ascii=False, indent=1)
        previous = latest.get(batch[0]["id"])
        if len(batch) == 1 and same_label_version(previous, written[batch[0]["id"]], version):
            prompt += ("\n\nLần gán trước của ô này bị lỗi kiểm tra: " + "; ".join(previous["errors"]) +
                       "\nHãy gán lại đúng quy tắc.")
        async with semaphore:
            parsed, raw_error = await call_gemini(client, system, prompt, "label", len(batch))
        items = by_id(parsed)
        for cell in batch:
            write = written[cell["id"]]
            accented = final_accented(write, accents.get(cell["id"]))
            row = label_row(cell, write, accented, items.get(cell["id"]), raw_error, latest.get(cell["id"]), version)
            dataset_utils.append_jsonl(golden_and_training_paths.LABELED, row)

    for attempt_round in range(MAX_ATTEMPTS):
        latest = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.LABELED))
        pending = [cell for cell in cells if label_needed(latest.get(cell["id"]), written[cell["id"]], version)]
        print(f"[label] lượt {attempt_round + 1}: {len(pending)} ô")
        if not pending:
            break
        relabel = [cell for cell in pending if same_label_version(latest.get(cell["id"]), written[cell["id"]], version)]
        first_time = [cell for cell in pending if cell not in relabel]
        batches = [first_time[start:start + LABEL_BATCH] for start in range(0, len(first_time), LABEL_BATCH)]
        batches += [[cell] for cell in relabel]
        await asyncio.gather(*(label_batch(batch, latest) for batch in batches))
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "2b_label", {
        "model": GEMINI_MODEL, "thinking_level": GEMINI_THINKING, "temperature": "mặc định API",
        "batch": LABEL_BATCH, "max_attempts": MAX_ATTEMPTS, "few_shot": list(FEW_SHOT_IDS),
        "system_prompt_sha256": version},
        {"written": golden_and_training_paths.WRITTEN, "accent_check": golden_and_training_paths.ACCENT_CHECK, "label_prompt": golden_and_training_paths.LABEL_PROMPT,
         "golden_old": golden_and_training_paths.GOLDEN_OLD})


def same_label_version(row: dict | None, written: dict, version: str) -> bool:
    """Nhãn gán bằng prompt hiện tại cho đúng câu hiện tại (đổi prompt / viết lại câu → gán lại từ lần 1)."""
    return row is not None and row.get("prompt_sha") == version and row.get("user_message") == written["user_message"]


def label_needed(row: dict | None, written: dict, version: str) -> bool:
    if not same_label_version(row, written, version):
        return True
    return not row["ok"] and row["attempt"] < MAX_ATTEMPTS


def label_system_prompt(prompt_path=None, few_shot_ids=FEW_SHOT_IDS) -> str:
    """Prompt gán nhãn + 8 ví dụ golden cũ. prompt_path: mặc định golden_label_prompt.md (golden_v2, giữ nguyên);
    7_final dùng training_label_prompt.md (thêm quy ước chốt khi duyệt golden_v2)."""
    old ={row["id"]: row for row in json.loads(golden_and_training_paths.GOLDEN_OLD.read_text(encoding="utf-8"))}
    examples = []
    for example_id in few_shot_ids:
        row = old[example_id]
        problems = label_rules.rule_violations(dataset_utils.golden_as_record(row))
        assert not problems, (example_id, problems)
        examples.append(json.dumps(label_input(row, row["user_message"]), ensure_ascii=False) + "\n→ " +
                        json.dumps({"id": row["id"], "expected_output": row["expected_output"]}, ensure_ascii=False))
    return (prompt_path or golden_and_training_paths.LABEL_PROMPT).read_text(encoding="utf-8").replace("{FEW_SHOT}", "\n\n".join(examples))


def label_input(cell: dict, message: str) -> dict:
    """Gemini KHÔNG thấy requirement / group (tránh gán nhãn theo ý đồ người viết thay vì theo câu)."""
    return {"id": cell["id"], "current_time": cell["current_time"], "current_filters": cell["current_filters"],
            "chat_history": cell["chat_history"], "user_message": message}


def label_row(cell: dict, written: dict, accented: str, item: dict | None, raw_error: str | None,
              previous: dict | None, version: str) -> dict:
    attempt = previous["attempt"] + 1 if same_label_version(previous, written, version) else 1
    base = {"id": cell["id"], "attempt": attempt, "prompt_sha": version, "user_message": written["user_message"],
            "model": GEMINI_MODEL}
    if item is None or not isinstance(item.get("expected_output"), dict):
        return {**base, "ok": False, "errors": [raw_error or "thiếu / sai JSON"]}
    golden = golden_row(cell, written["user_message"], accented, item["expected_output"])
    errors = label_errors(golden)
    return {**base, "ok": not errors, "errors": errors, "note": item.get("note"),
            "expected_output": item["expected_output"], "query_context_accented": golden.get("query_context_accented")}


def golden_row(cell: dict, message: str, accented: str, expected_output: dict) -> dict:
    """Dòng định dạng golden cũ (+ group, requirement, difficulty, policy_topics). Câu không dấu: query_context giữ
    nguyên văn, bản có dấu cắt từ bản có dấu cuối cùng ở đúng vị trí (common.slice_accented)."""
    row = {key: value for key, value in cell.items() if key != "expected_output"}
    row["user_message"] = message
    row["expected_output"] = expected_output
    if not vietnamese_accents.has_mark(message):
        tasks = expected_output.get("tasks") or []
        row["query_context_accented"] = [dataset_utils.slice_accented(message, accented, task.get("query_context", ""))
                                         for task in tasks]
    return row


def label_errors(row: dict) -> list[str]:
    errors = []
    if None in (row.get("query_context_accented") or []):
        return ["không cắt được query_context có dấu (query_context không phải đoạn con của câu)"]
    try:
        errors += check_test_errors(row)
        errors += label_rules.rule_violations(dataset_utils.golden_as_record(row))    # bản sửa đếm trẻ (duyệt 01/12/2026)
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        errors.append(f"nhãn sai cấu trúc: {error}")
    return errors


def check_test_errors(row: dict) -> list[str]:
    """Chạy đúng check_golden_test.main trên 1 dòng (file tạm trong test_v2/), đọc dòng "  <id>: <lỗi>"."""
    temp = golden_and_training_paths.TEST_V2_DIR / f"_check_{row['id']}.json"
    dataset_utils.write_json(temp, [row])
    output = io.StringIO()
    argv = sys.argv
    try:
        sys.argv = ["check_test", str(temp)]
        with contextlib.redirect_stdout(output):
            check_golden_test.main()
    finally:
        sys.argv = argv
        temp.unlink(missing_ok=True)
    prefix = f"  {row['id']}: "
    return [line[len(prefix):] for line in output.getvalue().splitlines() if line.startswith(prefix)]


# ── 2c: chấm requirement, gần trùng, xuất ─────────────────────────────────────────────────────────────────────

async def run_check(all_cells: list[dict], chosen: list[dict], concurrency: int) -> None:
    written = ok_written()
    await judge_requirements([cell for cell in chosen if cell["id"] in written], written, concurrency)
    rows, flags, notes = assemble(all_cells)
    dataset_utils.write_json(golden_and_training_paths.GOLDEN_V2_DRAFT, rows)     # bản cuối do apply_review.py dựng (bản nháp + quyết định duyệt)
    write_review(rows, flags, notes)
    dataset_utils.write_json(golden_and_training_paths.STATS_V2, build_stats(rows, flags, notes))
    filled = sum(1 for row in rows if row["user_message"])
    print(f"[check] {filled}/{len(rows)} ô đã có câu + nhãn, {len(flags)} ô có cờ → {finetune_paths.short(golden_and_training_paths.REVIEW_V2)}")
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "2c_check", {
        "judge_model": GEMINI_MODEL, "thinking_level": GEMINI_THINKING, "near_dup": dataset_utils.NEAR_DUP,
        "requirement_prompt_sha256": text_sha(golden_and_training_paths.REQUIREMENT_PROMPT.read_text(encoding="utf-8")),
        "filled": filled, "flagged": len(flags), "sha256_locked": False},
        {"labeled": golden_and_training_paths.LABELED, "requirement_prompt": golden_and_training_paths.REQUIREMENT_PROMPT, "rag_eval": golden_and_training_paths.RAG_EVAL,
         "rag_eval_v2": golden_and_training_paths.RAG_EVAL_V2, "train_6": golden_and_training_paths.TRAIN_6, "val_6": golden_and_training_paths.VAL_6})


async def judge_requirements(cells: list[dict], written: dict, concurrency: int) -> None:
    system = golden_and_training_paths.REQUIREMENT_PROMPT.read_text(encoding="utf-8")
    version = text_sha(system)
    done = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.REQUIREMENT_CHECK))
    pending = [cell for cell in cells if not judged_current(done.get(cell["id"]), written[cell["id"]], version)]
    print(f"[check] chấm requirement {len(pending)} ô")
    if not pending:
        return
    client = gemini_client()
    semaphore = asyncio.Semaphore(concurrency)

    async def judge_batch(batch: list[dict]) -> None:
        payload = [{**{key: cell[key] for key in ("id", "requirement", "noisy", "current_time", "current_filters",
                                                  "chat_history")}, "user_message": written[cell["id"]]["user_message"]}
                   for cell in batch]
        async with semaphore:
            parsed, raw_error = await call_gemini(client, system, json.dumps(payload, ensure_ascii=False, indent=1),
                                                  "requirement", len(batch))
        verdicts = by_id(parsed)
        for cell in batch:
            verdict = verdicts.get(cell["id"]) or {"match": "lỗi", "reason": raw_error or "thiếu trong kết quả"}
            dataset_utils.append_jsonl(golden_and_training_paths.REQUIREMENT_CHECK, {
                "id": cell["id"], "user_message": written[cell["id"]]["user_message"], "match": verdict.get("match"),
                "style": verdict.get("style"), "reason": verdict.get("reason"), "prompt_sha": version,
                "model": GEMINI_MODEL})

    batches = [pending[start:start + CHECK_BATCH] for start in range(0, len(pending), CHECK_BATCH)]
    await asyncio.gather(*(judge_batch(batch) for batch in batches))


def judged_current(row: dict | None, written: dict, version: str) -> bool:
    return (row is not None and row.get("prompt_sha") == version and row["user_message"] == written["user_message"]
            and row.get("match") in ("có", "không"))


def assemble(cells: list[dict]) -> tuple[list[dict], dict[str, list[tuple[str, str]]], dict[str, list[str]]]:
    """Ô xong (viết + nhãn đúng phiên bản, kiểm lại sạch) → dòng golden; ô chưa xong → để trống + cờ.
    flags: id → [(loại cờ, chi tiết)]; notes: id → ghi chú không phải cờ (warn_style, số lần gán)."""
    latest_written = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.WRITTEN))
    accents = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.ACCENT_CHECK))
    labeled = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.LABELED))
    judged = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.REQUIREMENT_CHECK))
    label_version = text_sha(label_system_prompt())
    rows, flags, notes = [], defaultdict(list), defaultdict(list)
    for cell in cells:
        write = latest_written.get(cell["id"])
        if write is None or write.get("cell_sha") != cell_sha(cell):
            rows.append(blank_row(cell))
            continue
        if not write["ok"]:
            flags[cell["id"]].append((FLAG_WRITE, f"sau {write['attempt']} lần: {write['problem']}"))
            rows.append(blank_row(cell))
            continue
        accent = accents.get(cell["id"])
        add_accent_flags(cell["id"], write, accent, flags)
        label = labeled.get(cell["id"])
        if not same_label_version(label, write, label_version):
            rows.append(blank_row(cell))
            continue
        row = blank_row(cell)
        if label["ok"]:
            row = golden_row(cell, write["user_message"], final_accented(write, accent), label["expected_output"])
            recheck = label_errors(row)
            if recheck:
                flags[cell["id"]].append((FLAG_LABEL, "kiểm lại sau soát dấu: " + "; ".join(recheck)))
                row = blank_row(cell)
        else:
            flags[cell["id"]].append((FLAG_LABEL, f"sau {label['attempt']} lần: {'; '.join(label['errors'])}"))
            if label.get("expected_output"):
                proposal = json.dumps(label["expected_output"], ensure_ascii=False)
                notes[cell["id"]].append(f"nhãn đề xuất lần cuối, chưa đưa vào golden: `{proposal}`")
        rows.append(row)
        if label.get("note"):
            flags[cell["id"]].append((FLAG_NOTE, label["note"]))
        if label["attempt"] > 1:
            notes[cell["id"]].append(f"gán nhãn {label['attempt']} lần")
        add_requirement_marks(cell["id"], write, judged.get(cell["id"]), flags, notes)
    for cell_id, problem in near_duplicates(rows).items():
        flags[cell_id].append((FLAG_NEAR_DUP, problem))
    return rows, dict(flags), dict(notes)


def blank_row(cell: dict) -> dict:
    return {**cell, "user_message": "", "expected_output": {"tasks": []}}


def add_accent_flags(cell_id: str, write: dict, accent: dict | None, flags: dict) -> None:
    if not accent or accent["accented_before"] != write["message_accented"] or not accent.get("fixed"):
        return
    if vietnamese_accents.has_mark(write["user_message"]):
        return                     # câu có dấu: bản có dấu không dùng (query_context chép nguyên văn) → không cờ
    if accent["valid"]:
        flags[cell_id].append((FLAG_ACCENT_FIXED, f"«{accent['accented_before']}» → «{accent['accented_after']}»"
                                                  + (f" ({accent['note']})" if accent.get("note") else "")))
    else:
        flags[cell_id].append((FLAG_ACCENT_INVALID, f"bản sửa đổi chữ, giữ bản cũ: «{accent['accented_after']}»"))


def add_requirement_marks(cell_id: str, write: dict, verdict: dict | None, flags: dict, notes: dict) -> None:
    if not verdict or verdict["user_message"] != write["user_message"]:
        return
    if verdict.get("match") != "có":
        flags[cell_id].append((FLAG_REQUIREMENT, f"{verdict.get('match')} — {verdict.get('reason')}"))
    if verdict.get("style") == "warn_style":
        notes[cell_id].append(f"warn_style: {verdict.get('reason')}")


def near_duplicates(rows: list[dict]) -> dict[str, str]:
    filled = [row for row in rows if row["user_message"]]
    outside = [("golden cũ " + row["id"], row["user_message"])
               for row in json.loads(golden_and_training_paths.GOLDEN_OLD.read_text(encoding="utf-8"))]
    outside += [("rag_eval " + row["id"], row["question"]) for row in dataset_utils.read_jsonl(golden_and_training_paths.RAG_EVAL)]
    outside += [("rag_eval_v2 " + row["id"], row["question"]) for row in dataset_utils.read_jsonl(golden_and_training_paths.RAG_EVAL_V2)]
    for split, path in (("train", golden_and_training_paths.TRAIN_6), ("val", golden_and_training_paths.VAL_6)):
        outside += [(f"6_final {split} {record['id']}", dataset_utils.chat_message(record)) for record in dataset_utils.read_jsonl(path)]
    outside_index = dataset_utils.NearIndex(outside)
    inside_index = dataset_utils.NearIndex([(row["id"], row["user_message"]) for row in filled])
    problems = {}
    for row in filled:
        hit = inside_index.nearest(row["user_message"], skip=row["id"]) or outside_index.nearest(row["user_message"])
        if hit:
            problems[row["id"]] = f"{hit[0]} với {hit[1]}"
    return problems


def write_review(rows: list[dict], flags: dict, notes: dict) -> None:
    shown = [row for row in rows if row["user_message"] or row["id"] in flags]       # ô chưa chạy tới → không liệt kê
    ordered = [row for row in shown if row["id"] in flags] + [row for row in shown if row["id"] not in flags]
    flag_counts = Counter(kind for cell_flags in flags.values() for kind, _ in cell_flags)
    lines = ["# Duyệt golden_test_v2", "",
             f"{datetime.now():%d/%m/%Y %H:%M} · {sum(1 for row in rows if row['user_message'])}/{len(rows)} ô có câu + nhãn · "
             f"{len(flags)} ô có cờ (lên đầu): {dict(flag_counts)}. warn_style chỉ là ghi chú, không phải cờ. "
             "sha256 CHƯA khoá — chờ duyệt.", "", "Mỗi ô: [ ] giữ · [ ] sửa câu · [ ] sửa nhãn · [ ] bỏ", ""]
    for row in ordered:
        lines += review_block(row, flags.get(row["id"]) or [], notes.get(row["id"]) or [])
    golden_and_training_paths.REVIEW_V2.write_text("\n".join(lines), encoding="utf-8")


def review_block(row: dict, flags: list[tuple[str, str]], notes: list[str]) -> list[str]:
    mark = "⚠ " if flags else ""
    lines = [f"## {mark}{row['id']} · {row['group']} · {row['difficulty']} · {'noisy' if row['noisy'] else 'có dấu'}",
             f"- requirement: {row['requirement']}", f"- current_time: {row['current_time']}"]
    if row["current_filters"]:
        lines.append(f"- current_filters: `{json.dumps(row['current_filters'], ensure_ascii=False)}`")
    for turn in row["chat_history"]:
        lines.append(f"- lịch sử: User: {turn['user']} / Bot: {turn['bot']}")
    lines.append(f"- **user_message**: {row['user_message'] or '(trống)'}")
    if row.get("query_context_accented"):
        lines.append(f"- query_context có dấu: {row['query_context_accented']}")
    for task in row["expected_output"]["tasks"]:
        entities = json.dumps(task.get("entities") or {}, ensure_ascii=False)
        lines.append(f"  - `{task['intent']}` «{task['query_context']}» `{entities}`")
    lines += [f"- ⚠ [{kind}] {detail}" for kind, detail in flags]
    lines += [f"- ({note})" for note in notes]
    lines += ["- [ ] giữ · [ ] sửa câu · [ ] sửa nhãn · [ ] bỏ", ""]
    return lines


def build_stats(rows: list[dict], flags: dict, notes: dict) -> dict:
    filled = [row for row in rows if row["user_message"]]
    typing = Counter()
    for row in filled:
        style = row["requirement"].split("kiểu gõ:")[-1].strip() if "kiểu gõ:" in row["requirement"] else None
        typing["có dấu" if not row["noisy"] else (style or "noisy (không ghi kiểu)")] += 1
    labeled = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.LABELED))
    return {"filled": len(filled), "total": len(rows),
            "group": Counter(row["group"] for row in filled), "difficulty": Counter(row["difficulty"] for row in filled),
            "typing": typing, "unaccented_messages": sum(1 for row in filled if not vietnamese_accents.has_mark(row["user_message"])),
            "tasks_per_row": Counter(len(row["expected_output"]["tasks"]) for row in filled),
            "intents": Counter(task["intent"] for row in filled for task in row["expected_output"]["tasks"]),
            "policy_topics": Counter(topic for row in filled for topic in row.get("policy_topics") or []),
            "flagged_cells": len(flags),
            "flags_by_kind": Counter(kind for cell_flags in flags.values() for kind, _ in cell_flags),
            "warn_style": sum(1 for cell_notes in notes.values() for note in cell_notes if note.startswith("warn_style")),
            "label_attempts": Counter(row["attempt"] for row in labeled.values())}


# ── gọi API + chi phí ────────────────────────────────────────────────────────────────────────────────────────

def gemini_client():
    return genai.Client(api_key=os.environ["GOOGLE_API_KEY"])


async def call_gemini(client, system: str, prompt: str, stage: str, n_cells: int) -> tuple[list | None, str | None]:
    config = genai_types.GenerateContentConfig(
        system_instruction=system, response_mime_type="application/json",
        thinking_config=genai_types.ThinkingConfig(thinking_level=GEMINI_THINKING))
    ensure_budget()
    response = await dataset_utils.with_retry(
        lambda: client.aio.models.generate_content(model=GEMINI_MODEL, contents=prompt, config=config), stage)
    meta = response.usage_metadata
    log_usage(stage, GEMINI_MODEL, meta.prompt_token_count or 0, meta.cached_content_token_count or 0,
              (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0), meta.thoughts_token_count or 0, n_cells)
    try:
        parsed = json.loads(response.text)
    except (json.JSONDecodeError, TypeError) as error:
        return None, f"JSON lỗi: {error}"
    return (parsed if isinstance(parsed, list) else None), (None if isinstance(parsed, list) else "JSON không phải mảng")


def by_id(parsed: list | None) -> dict[str, dict]:
    return {item.get("id"): item for item in parsed or [] if isinstance(item, dict)}


def log_openai_usage(stage: str, raw, n_cells: int) -> None:
    meta = getattr(raw, "usage_metadata", None) or {}
    log_usage(stage, WRITE_MODEL, meta.get("input_tokens", 0), (meta.get("input_token_details") or {}).get("cache_read", 0),
              meta.get("output_tokens", 0), (meta.get("output_token_details") or {}).get("reasoning", 0), n_cells)


def log_usage(stage: str, model: str, tokens_in: int, cached: int, tokens_out: int, thinking: int, n_cells: int) -> None:
    dataset_utils.append_jsonl(USAGE_LOG, {"stage": stage, "model": model, "in": tokens_in, "cached": cached, "out": tokens_out,
                                    "thinking": thinking, "cells": n_cells,
                                    "time": datetime.now().isoformat(timespec="seconds")})


def usage_by_stage() -> dict[str, dataset_utils.Usage]:
    usage = defaultdict(dataset_utils.Usage)
    for row in dataset_utils.read_jsonl(USAGE_LOG):
        usage[row["stage"]].add(row["model"], row["in"], row["out"], row["cached"], row["thinking"])
    return usage


def prices() -> dict[str, tuple[float, float]]:
    return {**MODEL_PRICES, GEMINI_MODEL: GEMINI_PRICE}


def spent_usd() -> float:
    return sum(usage.cost(prices())["tổng"] for usage in usage_by_stage().values())


def ensure_budget() -> None:
    """Gọi trước MỖI lần gọi API; chạy song song nên có thể vượt trần tối đa vài lần gọi đang chạy dở."""
    spent = spent_usd()
    if spent >= BUDGET_USD:
        raise BudgetExceeded(f"đã tiêu {spent:.4f} USD ≥ trần {BUDGET_USD} USD — chạy lại sau khi nâng trần để tiếp")


def print_usage() -> None:
    total = 0.0
    for stage, usage in usage_by_stage().items():
        cost = usage.cost(prices())
        total += cost["tổng"]
        print(f"[chi phí] {stage}: {usage.by_model} → {cost} USD")
    print(f"[chi phí] TỔNG bước 2 (gồm chạy thử): {total:.4f} USD / trần {BUDGET_USD}")


# ── tiện ích ─────────────────────────────────────────────────────────────────────────────────────────────────

def ok_written() -> dict[str, dict]:
    skeleton = {cell["id"]: cell for cell in json.loads(golden_and_training_paths.SKELETON.read_text(encoding="utf-8"))}
    latest = dataset_utils.latest_by_id(dataset_utils.read_jsonl(golden_and_training_paths.WRITTEN))
    return {cell_id: row for cell_id, row in latest.items()
            if row["ok"] and cell_id in skeleton and row.get("cell_sha") == cell_sha(skeleton[cell_id])}


def same_letters(message: str, accented: str) -> bool:
    return vietnamese_accents.strip_marks(vietnamese_accents.nfc(message)).lower() == vietnamese_accents.strip_marks(vietnamese_accents.nfc(accented)).lower()


def cell_sha(cell: dict) -> str:
    """Nội dung khung của 1 ô (trừ phần sẽ điền) — đổi khung ô → viết lại câu."""
    frame = {key: value for key, value in cell.items() if key not in ("user_message", "expected_output")}
    return text_sha(json.dumps(frame, ensure_ascii=False, sort_keys=True))


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    main()
