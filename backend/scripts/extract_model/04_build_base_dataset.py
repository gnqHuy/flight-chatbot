"""
scripts/extract_model/04_build_base_dataset.py — bước 4 (cuối) của dữ liệu finetune extract_intent: mẫu đã kiểm → file chat train / val.

  scenarios.py → 02_generate_gemini_batches.py (realized.jsonl) → verify.py (verified.jsonl) → build.py

Đọc data/finetune/3_verified/verified.jsonl (chỉ verified=true), data/eval/dev.json (gộp hết vào val) và
data/finetune/test/golden_test.json (chỉ để loại mẫu gần trùng). Ghi data/finetune/4_final/train.jsonl, val.jsonl, build_stats.json
(đường dẫn: paths.py).
Không gọi API, không ghi DB.

  python -m scripts.extract_model.04_build_base_dataset [--seed 1] [--val-ratio 0.12]

Mỗi dòng: {"id", "group", "template_id", "messages": [system, user, assistant]}
  system    = EXTRACT_PROMPT_FT
  user      = extract_intent_node.build_user_text — CÙNG hàm với node chạy thật và evaluate_extract_intent.py (thời gian dạng
              "2026-11-19 (Thứ Năm) 09:30" lấy từ current_time của mẫu, current_filters JSON hoặc "{}", 4 lượt lịch sử,
              câu bot cắt 200 ký tự)
  assistant = expected_output dạng JSON gọn (separators (",", ":"), giữ tiếng Việt), khoá theo thứ tự ví dụ trong prompt
Thứ tự xử lý:
  1) bỏ mẫu expected_output sai schema (ExtractionOutput); với verified bỏ thêm mẫu nhãn mâu thuẫn ngữ cảnh
     (lỗi sinh kịch bản, xem drop_label_conflicts): age_mismatch, filter_noop;
  2) khử trùng trên user_message chuẩn hoá (chữ thường, bỏ dấu, bỏ dấu câu, gộp khoảng trắng), xem dedupe():
     - gần trùng (SequenceMatcher ratio ≥ NEAR_DUP_RATIO) golden_test.json → bỏ (dev lẫn verified);
     - verified gần trùng dev → bỏ (dev nằm trong val);
     - trùng nội bộ: câu chuẩn hoá GIỐNG HỆT và current_filters giống nhau → giữ mẫu đến trước. Không dùng ngưỡng:
       câu ngắn kiểu "hãng nào cũng được" khác current_filters là mẫu khác (nhãn reset khác nhau), câu gần giống
       nhưng khác thành phố / ngày cũng là mẫu khác;
  3) chia train / val theo template_id trong từng group (xem split_group).
Số token: tiktoken o200k_base — ước lượng (tokenizer của Qwen khác, chênh vài %).
"""
import argparse
import bisect
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import tiktoken

import app.ai_orchestrator.graph.nodes.extract_intent_node as extract_mod
from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT
from app.schemas.chat_state import ExtractionOutput
from scripts.extract_model import paths

VERIFIED_PATH = paths.VERIFIED
DEV_PATH = paths.EVAL_DEV
TEST_PATH = paths.GOLDEN_TEST
TRAIN_PATH = paths.TRAIN
VAL_PATH = paths.VAL
STATS_PATH = paths.BUILD_STATS

DEFAULT_VAL_RATIO = 0.12
NEAR_DUP_RATIO = 0.9
# ratio = 2·khớp / (len a + len b) ≤ 2·ngắn / (tổng) → chuỗi dài hơn quá 2/0.9 − 1 ≈ 22 % không thể đạt ngưỡng
NEAR_DUP_MAX_LENGTH_FACTOR = 2 / NEAR_DUP_RATIO - 1
DEV_TEMPLATE_ID = "dev"
DROP_INVALID = "sai schema"
DROP_EXACT = "trùng nội bộ"
DROP_NEAR_TEST = "gần trùng test"
DROP_NEAR_DEV = "gần trùng dev"
DROP_AGE_MISMATCH = "age_mismatch"
DROP_FILTER_NOOP = "filter_noop"
DROP_REASONS = (DROP_INVALID, DROP_AGE_MISMATCH, DROP_FILTER_NOOP, DROP_EXACT, DROP_NEAR_TEST, DROP_NEAR_DEV)
# age_mismatch: bot vừa hỏi tuổi (câu của scenarios.g_age_answer) sau khi khách nói "N người lớn và K bé"
AGE_QUESTION_TEXT = "tuổi của các bé"
KIDS_IN_PREVIOUS_TURN = re.compile(r"người lớn và (\d) bé")
TOKENIZER = "o200k_base"


@dataclass
class Example:
    id: str
    group: str
    template_id: str
    row: dict                 # dòng gốc (verified.jsonl / dev.json)
    normalized: str = ""      # user_message đã chuẩn hoá để so gần trùng


def main() -> None:
    args = _parse_args()
    verified = [Example(row["id"], row["group"], row["template_id"], row) for row in _verified_rows()]
    dev = [Example(row["id"], row.get("group", ""), DEV_TEMPLATE_ID, row) for row in _read_json(DEV_PATH)]
    dropped: Counter = Counter()

    test_texts = [normalize_text(row["user_message"]) for row in _read_json(TEST_PATH)]
    verified_ok = drop_label_conflicts(drop_invalid(verified, dropped), dropped)
    dev_kept, verified_kept = dedupe(drop_invalid(dev, dropped), verified_ok, test_texts, dropped)

    train, val = split_train_val(verified_kept, args.val_ratio, args.seed)
    val += dev_kept

    encoder = tiktoken.get_encoding(TOKENIZER)
    train_records = [to_chat_record(example) for example in train]
    val_records = [to_chat_record(example) for example in val]
    _write_jsonl(TRAIN_PATH, train_records)
    _write_jsonl(VAL_PATH, val_records)
    stats = build_stats(train_records, val_records, dropped, encoder, len(verified), len(dev))
    paths.ensure_parent(STATS_PATH).write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(stats_text(stats))
    print(f"\nĐã ghi: {TRAIN_PATH}\n        {VAL_PATH}\n        {STATS_PATH}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dựng train / val chat cho finetune extract_intent (không gọi API)")
    parser.add_argument("--seed", type=int, default=1, help="hạt ngẫu nhiên khi chia template")
    parser.add_argument("--val-ratio", type=float, default=DEFAULT_VAL_RATIO, help="tỉ lệ val mỗi group (≈)")
    return parser.parse_args()


# ── đọc / lọc ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _verified_rows() -> list[dict]:
    """verified=true; 1 id nhiều dòng (chấm lại tay) → dòng cuối."""
    by_id = {}
    with VERIFIED_PATH.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                row = json.loads(line)
                by_id[row["id"]] = row
    return [row for row in by_id.values() if row.get("verified") is True]


def drop_invalid(examples: list[Example], dropped: Counter) -> list[Example]:
    kept = []
    for example in examples:
        try:
            ExtractionOutput.model_validate(example.row["expected_output"])
        except ValueError as error:      # pydantic.ValidationError là ValueError
            dropped[DROP_INVALID] += 1
            print(f"  bỏ {example.id} (sai schema): {str(error).splitlines()[0]}")
            continue
        kept.append(example)
    return kept


def drop_label_conflicts(examples: list[Example], dropped: Counter) -> list[Example]:
    """Bỏ mẫu verified có nhãn mâu thuẫn ngữ cảnh — lỗi sinh kịch bản, judge chấm theo kịch bản nên không bắt được.
    Chỉ áp cho verified (dev là bộ viết tay, không qua scenarios.py)."""
    kept = []
    for example in examples:
        if is_age_mismatch(example.row):
            dropped[DROP_AGE_MISMATCH] += 1
        elif is_filter_noop(example.row):
            dropped[DROP_FILTER_NOOP] += 1
        else:
            kept.append(example)
    return kept


def is_age_mismatch(row: dict) -> bool:
    """Bot hỏi tuổi "các bé" sau lượt "N người lớn và K bé" nhưng nhãn task đầu đếm children + infants khác K
    (scenarios.g_age_answer chọn số bé trong câu trả lời độc lập với số bé ở lượt trước)."""
    history = row.get("chat_history") or []
    if not history or AGE_QUESTION_TEXT not in history[-1]["bot"]:
        return False
    match = KIDS_IN_PREVIOUS_TURN.search(history[-1]["user"])
    if not match:
        return False
    tasks = row["expected_output"]["tasks"]
    entities = (tasks[0].get("entities") or {}) if tasks else {}
    kids = entities.get("children", 0) + entities.get("infants", 0)
    return kids != int(match.group(1))


def is_filter_noop(row: dict) -> bool:
    """1 task filter_sort_flights mà mọi entity trùng giá trị đang có trong current_filters (không reset) — nhãn
    vi phạm quy tắc "chỉ ghi thông tin mới" (scenarios.g_filter chọn bộ lọc không xét state)."""
    tasks = row["expected_output"]["tasks"]
    if len(tasks) != 1 or tasks[0]["intent"] != "filter_sort_flights":
        return False
    entities = tasks[0].get("entities") or {}
    if not entities or "reset_params" in entities:
        return False
    current_filters = row.get("current_filters") or {}
    return all(key in current_filters and current_filters[key] == value for key, value in entities.items())


def dedupe(dev: list[Example], verified: list[Example], test_texts: list[str],
           dropped: Counter) -> tuple[list[Example], list[Example]]:
    """→ (dev giữ lại, verified giữ lại). Lý do bỏ đếm vào dropped (DROP_* — in riêng từng loại)."""
    test_index = _LengthIndex(test_texts)
    seen_keys: set[tuple[str, str]] = set()
    dev_kept = []
    for example in dev:
        example.normalized = normalize_text(example.row["user_message"])
        reason = _drop_reason(example, test_index, None, seen_keys)
        if reason:
            dropped[reason] += 1
        else:
            dev_kept.append(example)
    dev_index = _LengthIndex([example.normalized for example in dev_kept])
    verified_kept = []
    for example in verified:
        example.normalized = normalize_text(example.row["user_message"])
        reason = _drop_reason(example, test_index, dev_index, seen_keys)
        if reason:
            dropped[reason] += 1
        else:
            verified_kept.append(example)
    return dev_kept, verified_kept


def _drop_reason(example: Example, test_index: "_LengthIndex", dev_index: "_LengthIndex | None",
                 seen_keys: set[tuple[str, str]]) -> str | None:
    """Ghi nhận khoá của mẫu được giữ vào seen_keys (thứ tự gọi = thứ tự ưu tiên: dev trước, verified theo file)."""
    if test_index.has_near(example.normalized):
        return DROP_NEAR_TEST
    if dev_index is not None and dev_index.has_near(example.normalized):
        return DROP_NEAR_DEV
    key = (example.normalized, json.dumps(example.row.get("current_filters") or {}, sort_keys=True, ensure_ascii=False))
    if key in seen_keys:
        return DROP_EXACT
    seen_keys.add(key)
    return None


def normalize_text(text: str) -> str:
    """Chữ thường, bỏ dấu (đ → d), bỏ dấu câu, gom khoảng trắng."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    plain = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return " ".join(re.sub(r"[^\w]+", " ", plain).split())


class _LengthIndex:
    """Chuỗi xếp theo độ dài: chỉ so với chuỗi có độ dài đủ gần để đạt NEAR_DUP_RATIO (2300 mẫu → vài giây)."""

    def __init__(self, texts: list[str] = ()) -> None:
        self._keys: list[tuple[int, str]] = sorted((len(text), text) for text in texts)

    def has_near(self, text: str) -> bool:
        low = int(len(text) / (1 + NEAR_DUP_MAX_LENGTH_FACTOR))
        high = int(len(text) * (1 + NEAR_DUP_MAX_LENGTH_FACTOR)) + 1
        start = bisect.bisect_left(self._keys, (low, ""))
        for length, other in self._keys[start:]:
            if length > high:
                break
            if is_near_duplicate(text, other):
                return True
        return False


def is_near_duplicate(text: str, other: str) -> bool:
    if text == other:
        return True
    matcher = SequenceMatcher(None, text, other, autojunk=False)
    # quick_ratio / real_quick_ratio là cận trên của ratio → loại nhanh cặp chắc chắn khác
    return (matcher.real_quick_ratio() >= NEAR_DUP_RATIO and matcher.quick_ratio() >= NEAR_DUP_RATIO
            and matcher.ratio() >= NEAR_DUP_RATIO)


# ── chia train / val ──────────────────────────────────────────────────────────────────────────────────────────────

def split_train_val(examples: list[Example], val_ratio: float, seed: int) -> tuple[list[Example], list[Example]]:
    by_group: dict[str, list[Example]] = defaultdict(list)
    for example in examples:
        by_group[example.group].append(example)
    rng = random.Random(seed)
    train, val = [], []
    for group in sorted(by_group):
        group_train, group_val = split_group(by_group[group], val_ratio, rng)
        train += group_train
        val += group_val
    return train, val


def split_group(examples: list[Example], val_ratio: float, rng: random.Random) -> tuple[list[Example], list[Example]]:
    """Lấy nguyên template (xáo ngẫu nhiên) vào val tới khi đủ ≈ val_ratio số mẫu của group.

    Template lớn hơn phần còn thiếu → chỉ lấy một phần mẫu của template đó. Bắt buộc vì nhiều group chỉ có 1–2
    template (policy, promo, search_single…: "policy:policy_question" chiếm gần hết group) — chia nguyên template sẽ
    cho val 0 % hoặc ~90 %. Group nhiều template (multi_intent_*) vẫn chia sạch theo template."""
    by_template: dict[str, list[Example]] = defaultdict(list)
    for example in examples:
        by_template[example.template_id].append(example)
    template_ids = sorted(by_template)
    rng.shuffle(template_ids)
    target = round(len(examples) * val_ratio)
    train, val = [], []
    for template_id in template_ids:
        members = by_template[template_id]
        missing = target - len(val)
        if missing >= len(members):
            val += members
        elif missing > 0:
            shuffled = members[:]
            rng.shuffle(shuffled)
            val += shuffled[:missing]
            train += shuffled[missing:]
        else:
            train += members
    return train, val


# ── mẫu chat ──────────────────────────────────────────────────────────────────────────────────────────────────────

def to_chat_record(example: Example) -> dict:
    row = example.row
    messages = [{"role": "system", "content": EXTRACT_PROMPT_FT},
                {"role": "user", "content": user_content(row)},
                {"role": "assistant", "content": assistant_content(row["expected_output"])}]
    return {"id": example.id, "group": example.group, "template_id": example.template_id, "messages": messages}


def user_content(row: dict) -> str:
    """Dựng state như node nhận: chat_history lưu dạng "User: …\\nBot: …" (final_response_node)."""
    turns = [f"User: {turn['user']}{extract_mod.BOT_PREFIX}{turn['bot']}" for turn in row.get("chat_history") or []]
    state = {"search_filters": row.get("current_filters") or {}, "chat_history": {"messages": turns},
             "user_message": row["user_message"]}
    moment = datetime.fromisoformat(row["current_time"])
    return extract_mod.build_user_text(state, extract_mod.format_current_time(moment))


def assistant_content(expected_output: dict) -> str:
    """Khoá theo thứ tự ví dụ trong prompt: intent, query_context, entities (bỏ entities rỗng)."""
    tasks = []
    for task in expected_output["tasks"]:
        ordered = {"intent": task["intent"], "query_context": task["query_context"]}
        if task.get("entities"):
            ordered["entities"] = task["entities"]
        tasks.append(ordered)
    return json.dumps({"tasks": tasks}, separators=(",", ":"), ensure_ascii=False)


# ── thống kê ──────────────────────────────────────────────────────────────────────────────────────────────────────

def build_stats(train: list[dict], val: list[dict], dropped: Counter, encoder, verified_count: int,
                dev_count: int) -> dict:
    groups = sorted({record["group"] for record in train + val})
    by_group = {}
    for group in groups:
        by_group[group] = {
            "train": sum(record["group"] == group for record in train),
            "val": sum(record["group"] == group and record["template_id"] != DEV_TEMPLATE_ID for record in val),
            "val_dev": sum(record["group"] == group and record["template_id"] == DEV_TEMPLATE_ID for record in val),
        }
    return {"created_at": datetime.now().isoformat(timespec="seconds"), "tokenizer": TOKENIZER,
            "input": {"verified_true": verified_count, "dev": dev_count},
            "dropped": {reason: dropped[reason] for reason in DROP_REASONS},
            "train": _token_stats(train, encoder), "val": _token_stats(val, encoder), "by_group": by_group}


def _token_stats(records: list[dict], encoder) -> dict:
    totals, answers = [], []
    for record in records:
        lengths = [len(encoder.encode(message["content"])) for message in record["messages"]]
        totals.append(sum(lengths))
        answers.append(lengths[-1])
    return {"n": len(records), "tokens_avg": _average(totals), "tokens_max": max(totals, default=0),
            "assistant_avg": _average(answers), "assistant_max": max(answers, default=0)}


def _average(values: list[int]) -> float:
    return round(sum(values) / len(values), 1) if values else 0.0


def stats_text(stats: dict) -> str:
    lines = [f"\nĐầu vào: {stats['input']['verified_true']} mẫu verified=true + {stats['input']['dev']} câu dev",
             "Bỏ: " + ", ".join(f"{reason} {count}" for reason, count in stats["dropped"].items()),
             f"\n{'group':<20}{'train':>7}{'val':>6}{'val(dev)':>10}"]
    for group, counts in stats["by_group"].items():
        lines.append(f"{group:<20}{counts['train']:>7}{counts['val']:>6}{counts['val_dev']:>10}")
    lines.append(f"\nToken ({stats['tokenizer']}, cả 3 tin nhắn / riêng assistant):")
    for split in ("train", "val"):
        part = stats[split]
        lines.append(f"  {split:<6} n={part['n']:<5} TB {part['tokens_avg']} / max {part['tokens_max']}"
                     f"   assistant TB {part['assistant_avg']} / max {part['assistant_max']}")
    return "\n".join(lines)


def _read_json(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_jsonl(path: Path, records: list[dict]) -> None:
    paths.ensure_parent(path)
    with path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
