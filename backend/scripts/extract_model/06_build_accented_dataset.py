"""
scripts/extract_model/06_build_accented_dataset.py — bước 5b (cuối) của model extract v2: 4_final + nhãn có dấu → 5_final.

    python -m scripts.extract_model.06_build_accented_dataset [--seed 1]

Không gọi API, không ghi DB. Giữ nguyên cách chia train / val của 4_final (mẫu sinh thêm nằm cùng tập với mẫu gốc):
  1) system = EXTRACT_PROMPT_FT hiện tại; query_context không dấu → bản có dấu (pipeline/accents.py). Còn nhãn chờ duyệt →
     bỏ mẫu (đếm DROP_PENDING). Entity, user giữ nguyên từng ký tự;
  2) bỏ mẫu gần trùng (build.is_near_duplicate trên chuỗi bỏ dấu, ≥ 0.9) golden_test và câu hỏi rag_eval (dev + test);
  3) bỏ dấu phẩy trước "và" nối 2 task ở ~ COMMA_RATIO số mẫu đủ điều kiện (sửa tại chỗ, chỉ <user_message>, seed cố định):
     train gần như luôn viết ", và" nên ft-v1 coi dấu phẩy là ranh giới task, câu "… và …" không phẩy bị gộp 1 task
     (9 / 10 câu multi_intent_2 sai của golden_test). "và" bên trong 1 task ("2 người lớn và 1 bé") không đụng;
  4) tăng cường từ mẫu gõ có dấu, seed cố định, CHỈ đổi <user_message> (chat_history giữ nguyên):
       nd  bỏ hết dấu            ~ FULL_RATIO số mẫu có dấu — ưu tiên đủ MIN_PER_FRAME mẫu không dấu cho từng khung giờ
                                   của filter_sort_flights (train), còn lại chia theo tỉ lệ group
       pd  bỏ dấu 30–70 % số từ  ~ PARTIAL_RATIO
     Nhãn query_context = câu có dấu của mẫu gốc;
  5) kiểm toàn bộ (check_record) rồi mới ghi; sai 1 mẫu → dừng, không ghi.
Đọc: 4_final/{train,val}.jsonl, accents/*.jsonl, test/golden_test.json, data/eval/rag_eval.jsonl.
Ghi: data/finetune/5_final/train.jsonl, val.jsonl, build_stats.json.
"""
import importlib
import argparse
import copy
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime

import tiktoken

from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT
from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
from scripts.evaluation import paths as eval_paths
from scripts.extract_model import paths
label_accented_queries = importlib.import_module("scripts.extract_model.05_label_accented_queries")
build_base_dataset = importlib.import_module("scripts.extract_model.04_build_base_dataset")

FULL_RATIO = 0.10
PARTIAL_RATIO = 0.05
COMMA_RATIO = 0.5
PARTIAL_WORD_SHARE = (0.3, 0.7)      # tỉ lệ số từ CÓ DẤU bị bỏ dấu
MIN_PER_FRAME = 5
FULL_SUFFIX, PARTIAL_SUFFIX = "-nd", "-pd"
FILTER_INTENT = "filter_sort_flights"
FILTER_GROUP = "filter_sort"
# khung giờ → cụm từ trong query_context có dấu ("tối đa / tối thiểu" không phải buổi tối)
TIME_FRAMES = {"sáng": r"\bsáng\b", "trưa": r"\btrưa\b", "chiều": r"\bchiều\b(?! (đi|về))", "tối": r"\btối\b(?! (đa|thiểu))",
               "đêm": r"\bđêm\b", "ban ngày": r"\bban ngày\b"}
DROP_PENDING = "nhãn chờ duyệt"
DROP_NEAR_TEST = "gần trùng golden_test"
DROP_NEAR_RAG = "gần trùng rag_eval"
COMMA_AND = re.compile(r",(\s+(?:và|va)\b)", re.I)
USER_OPEN, USER_CLOSE = "<user_message>", "</user_message>"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Dựng 5_final (model extract v2) từ 4_final, không gọi API")
    parser.add_argument("--seed", type=int, default=1, help="hạt ngẫu nhiên của phần tăng cường")
    args = parser.parse_args()
    labels = label_accented_queries.load_labels()
    exam = exam_indexes()
    records, stats = {}, {}
    for split, path in (("train", paths.TRAIN), ("val", paths.VAL)):
        source = label_accented_queries.read_jsonl(path)
        dropped, relabeled = Counter(), Counter()
        base = [record for record in (relabel(record, split, labels, dropped, relabeled) for record in source)
                if record is not None and not near_exam(record, exam, dropped)]
        # rng riêng: đổi phần dấu phẩy không làm đổi lựa chọn mẫu tăng cường
        commas = drop_commas(base, random.Random(f"{args.seed}:{split}:comma"))
        added, frames = augment(base, random.Random(f"{args.seed}:{split}"), fill_frames=split == "train")
        records[split] = base + added
        originals = {record["id"]: record for record in source}
        for record in records[split]:
            check_record(record, originals[base_id(record)])
        stats[split] = split_stats(source, base, records[split], dropped, relabeled, frames)
        stats[split]["comma_before_and"] = commas
    write(records, stats, args.seed)
    print(stats_text(stats))
    print(f"\nĐã ghi: {paths.V2_TRAIN}\n        {paths.V2_VAL}\n        {paths.V2_STATS}")
    return 0


# ── nhãn có dấu ───────────────────────────────────────────────────────────────────────────────────────────────

def relabel(record: dict, split: str, labels: dict[str, dict], dropped: Counter, relabeled: Counter) -> dict | None:
    output = json.loads(record["messages"][2]["content"])
    kinds = Counter()
    for index, task in enumerate(output["tasks"]):
        kind = label_accented_queries.label_kind(task["query_context"])
        if kind is None:
            continue
        accented = label_accented_queries.accented_for(labels, f"{split}:{record['id']}:{index}", task["query_context"])
        if accented is None:
            dropped[DROP_PENDING] += 1
            return None
        task["query_context"] = accented
        kinds[kind] += 1
    relabeled.update(kinds)
    new = copy.deepcopy(record)
    new["messages"][0]["content"] = EXTRACT_PROMPT_FT
    new["messages"][2]["content"] = build_base_dataset.assistant_content(output)
    return new


# ── gần trùng bộ chấm ─────────────────────────────────────────────────────────────────────────────────────────

def exam_indexes() -> list[tuple[str, "build_base_dataset._LengthIndex"]]:
    golden = [row["user_message"] for row in json.loads(paths.GOLDEN_TEST.read_text(encoding="utf-8"))]
    rag = [row["question"] for row in label_accented_queries.read_jsonl(eval_paths.RAG_EVAL)]
    return [(DROP_NEAR_TEST, build_base_dataset._LengthIndex(map(build_base_dataset.normalize_text, golden))),
            (DROP_NEAR_RAG, build_base_dataset._LengthIndex(map(build_base_dataset.normalize_text, rag)))]


def near_exam(record: dict, exam: list, dropped: Counter) -> bool:
    """Mẫu sinh thêm chỉ khác dấu nên chuỗi bỏ dấu y hệt mẫu gốc → lọc mẫu gốc là đủ."""
    message = build_base_dataset.normalize_text(label_accented_queries.message_of(record))
    for reason, index in exam:
        if index.has_near(message):
            dropped[reason] += 1
            return True
    return False


# ── dấu phẩy trước "và" ────────────────────────────────────────────────────────────────────────────────────────

def drop_commas(base: list[dict], rng: random.Random) -> dict:
    """Sửa tại chỗ ~ COMMA_RATIO số mẫu có ", và" giữa 2 task, chia đều theo (group, có dấu / không dấu). → thống kê."""
    strata: dict[tuple[str, bool], list[dict]] = defaultdict(list)
    for record in base:
        if without_boundary_commas(record) != label_accented_queries.message_of(record):
            strata[record["group"], is_accented(record)].append(record)
    changed, carry = [], 0.0
    for key in sorted(strata):
        exact = len(strata[key]) * COMMA_RATIO + carry       # phần lẻ dồn sang nhóm sau → tổng vẫn ~ một nửa
        count = min(int(exact), len(strata[key]))
        carry = exact - count
        changed += rng.sample(strata[key], count)
    for record in changed:
        record["messages"][1]["content"] = replace_message(record, without_boundary_commas(record))
    return {"đủ điều kiện": sum(map(len, strata.values())), "đã đổi": len(changed),
            "đã đổi, câu không dấu": sum(not is_accented(record) for record in changed),
            "đã đổi theo group": dict(sorted(Counter(record["group"] for record in changed).items())),
            "ids": sorted(record["id"] for record in changed)}


def without_boundary_commas(record: dict) -> str:
    """user_message bỏ dấu phẩy đứng trước "và" trong các đoạn nối GIỮA 2 query_context liền nhau."""
    message = label_accented_queries.message_of(record)
    plain = vietnamese_accents.strip_marks(message).lower()
    spans, position = [], 0
    for task in json.loads(record["messages"][2]["content"])["tasks"]:
        context = vietnamese_accents.strip_marks(vietnamese_accents.nfc(task["query_context"])).lower()
        start = plain.find(context, position)
        if start < 0:
            return message
        position = start + len(context)
        spans.append((start, position))
    for (_, gap_start), (gap_end, _) in reversed(list(zip(spans, spans[1:]))):       # từ phải sang: vị trí bên trái không lệch
        message = message[:gap_start] + COMMA_AND.sub(r"\1", message[gap_start:gap_end]) + message[gap_end:]
    return message


# ── tăng cường ────────────────────────────────────────────────────────────────────────────────────────────────

def augment(base: list[dict], rng: random.Random, fill_frames: bool) -> tuple[list[dict], dict]:
    """→ (mẫu sinh thêm, số mẫu không dấu mỗi khung giờ trước / sau)."""
    accented = [record for record in base if is_accented(record)]
    before = frame_counts(base)
    chosen: list[dict] = []
    if fill_frames:
        chosen = pick_for_frames(accented, before, rng)
    quota = round(len(accented) * FULL_RATIO)
    chosen += pick_by_group(accented, quota - len(chosen), {record["id"] for record in chosen}, rng)
    partial = pick_by_group(accented, round(len(accented) * PARTIAL_RATIO), {record["id"] for record in chosen}, rng)
    added = [with_message(record, FULL_SUFFIX, vietnamese_accents.strip_marks(vietnamese_accents.nfc(label_accented_queries.message_of(record))))
             for record in chosen]
    added += [with_message(record, PARTIAL_SUFFIX, strip_some(label_accented_queries.message_of(record), rng)) for record in partial]
    return added, {frame: {"trước": before[frame], "sau": frame_counts(base + added)[frame]} for frame in TIME_FRAMES}


def is_accented(record: dict) -> bool:
    return vietnamese_accents.has_mark(label_accented_queries.message_of(record))


def frames_of(record: dict) -> set[str]:
    """Khung giờ trong các task filter_sort_flights có start_hour / end_hour (đọc trên query_context có dấu)."""
    found = set()
    for task in json.loads(record["messages"][2]["content"])["tasks"]:
        entities = task.get("entities") or {}
        if task["intent"] != FILTER_INTENT or not {"start_hour", "end_hour"} & set(entities):
            continue
        text = vietnamese_accents.nfc(task["query_context"]).lower()
        found |= {frame for frame, pattern in TIME_FRAMES.items() if re.search(pattern, text)}
    return found


def frame_counts(records: list[dict]) -> Counter:
    """Số mẫu user_message KHÔNG DẤU của từng khung giờ."""
    return Counter(frame for record in records if not is_accented(record) for frame in frames_of(record))


def pick_for_frames(accented: list[dict], have: Counter, rng: random.Random) -> list[dict]:
    """Bù mỗi khung tới MIN_PER_FRAME: group filter_sort trước, rồi group khác có task lọc theo khung giờ."""
    chosen: dict[str, dict] = {}
    have = Counter(have)
    for frame in TIME_FRAMES:
        candidates = [record for record in accented if frame in frames_of(record) and record["id"] not in chosen]
        rng.shuffle(candidates)
        candidates.sort(key=lambda record: record["group"] != FILTER_GROUP)          # ổn định: giữ thứ tự đã xáo
        for record in candidates[:max(0, MIN_PER_FRAME - have[frame])]:
            chosen[record["id"]] = record
            have.update(frames_of(record))
    return list(chosen.values())


def pick_by_group(records: list[dict], quota: int, taken: set[str], rng: random.Random) -> list[dict]:
    """quota mẫu chưa dùng, chia theo tỉ lệ group (phần dư lớn nhất trước)."""
    by_group: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        if record["id"] not in taken:
            by_group[record["group"]].append(record)
    total = sum(map(len, by_group.values()))
    if quota <= 0 or not total:
        return []
    exact = {group: quota * len(members) / total for group, members in by_group.items()}
    counts = {group: int(value) for group, value in exact.items()}
    for group in sorted(exact, key=lambda name: (counts[name] - exact[name], name))[:quota - sum(counts.values())]:
        counts[group] += 1
    picked = []
    for group in sorted(by_group):
        picked += rng.sample(by_group[group], min(counts[group], len(by_group[group])))
    return picked


def strip_some(message: str, rng: random.Random) -> str:
    """Bỏ dấu 30–70 % số từ có dấu (ít nhất 1 từ, chừa lại ít nhất 1 từ khi có ≥ 2)."""
    message = vietnamese_accents.nfc(message)
    marked = [match.span() for match in re.finditer(r"\S+", message) if vietnamese_accents.has_mark(match.group())]
    count = max(1, round(len(marked) * rng.uniform(*PARTIAL_WORD_SHARE)))
    count = min(count, max(1, len(marked) - 1))
    for start, end in rng.sample(marked, count):
        message = message[:start] + vietnamese_accents.strip_marks(message[start:end]) + message[end:]
    return message


def with_message(record: dict, suffix: str, message: str) -> dict:
    new = copy.deepcopy(record)
    new["id"] += suffix
    new["messages"][1]["content"] = replace_message(new, message)
    return new


def replace_message(record: dict, message: str) -> str:
    """Phần user với <user_message> mới, mọi thứ đứng trước giữ nguyên."""
    head = record["messages"][1]["content"].rpartition(USER_OPEN)[0]
    return f"{head}{USER_OPEN}{message}{USER_CLOSE}"


def base_id(record: dict) -> str:
    return record["id"].removesuffix(FULL_SUFFIX).removesuffix(PARTIAL_SUFFIX)


# ── kiểm trước khi ghi ────────────────────────────────────────────────────────────────────────────────────────

def check_record(record: dict, original: dict) -> None:
    """So với mẫu gốc 4_final: chỉ được khác system prompt, dấu của query_context, dấu phẩy trước "và" giữa 2 task và (mẫu sinh thêm) dấu của
    user_message."""
    system, user, assistant = (message["content"] for message in record["messages"])
    sample_id = record["id"]
    assert system == EXTRACT_PROMPT_FT, f"{sample_id}: system khác EXTRACT_PROMPT_FT"
    ExtractionOutput.model_validate_json(assistant)
    message, old_message = label_accented_queries.message_of(record), label_accented_queries.message_of(original)
    old_user = original["messages"][1]["content"]
    allowed = (old_message, without_boundary_commas(original))
    assert vietnamese_accents.fold(message) in map(vietnamese_accents.fold, allowed), f"{sample_id}: user_message đổi chữ"
    assert user.rpartition(USER_OPEN)[0] == old_user.rpartition(USER_OPEN)[0], f"{sample_id}: phần trước user_message đổi"
    if sample_id == original["id"]:
        assert message in allowed, f"{sample_id}: mẫu gốc bị đổi phần user"
    tasks, old_tasks = json.loads(assistant)["tasks"], json.loads(original["messages"][2]["content"])["tasks"]
    assert len(tasks) == len(old_tasks)
    for task, old_task in zip(tasks, old_tasks):
        assert (task["intent"], task.get("entities")) == (old_task["intent"], old_task.get("entities")), f"{sample_id}: entity đổi"
        assert vietnamese_accents.fold(task["query_context"]) == vietnamese_accents.fold(old_task["query_context"]), f"{sample_id}: query_context đổi chữ"
        assert vietnamese_accents.fold(task["query_context"]) in vietnamese_accents.fold(message), f"{sample_id}: query_context không nằm trong câu"


# ── ghi + thống kê ────────────────────────────────────────────────────────────────────────────────────────────

def write(records: dict[str, list[dict]], stats: dict, seed: int) -> None:
    for split, path in (("train", paths.V2_TRAIN), ("val", paths.V2_VAL)):
        with paths.ensure_parent(path).open("w", encoding="utf-8") as file:
            for record in records[split]:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
    payload = {"created_at": datetime.now().isoformat(timespec="seconds"), "seed": seed,
               "params": {"full_ratio": FULL_RATIO, "partial_ratio": PARTIAL_RATIO, "partial_word_share": PARTIAL_WORD_SHARE,
                          "min_per_frame": MIN_PER_FRAME, "comma_ratio": COMMA_RATIO, "near_dup_ratio": build_base_dataset.NEAR_DUP_RATIO},
               "tokenizer": build_base_dataset.TOKENIZER, **stats}
    paths.V2_STATS.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def split_stats(source: list[dict], base: list[dict], final: list[dict], dropped: Counter, relabeled: Counter,
                frames: dict) -> dict:
    encoder = tiktoken.get_encoding(build_base_dataset.TOKENIZER)
    return {"n_4_final": len(source), "n_base": len(base),
            "n_full_stripped": sum(record["id"].endswith(FULL_SUFFIX) for record in final),
            "n_partial_stripped": sum(record["id"].endswith(PARTIAL_SUFFIX) for record in final),
            "tokens": build_base_dataset._token_stats(final, encoder),
            "dropped": {reason: dropped[reason] for reason in (DROP_PENDING, DROP_NEAR_TEST, DROP_NEAR_RAG)},
            "relabeled_query_context": {"không dấu": relabeled[label_accented_queries.FULL], "tên thành phố không dấu": relabeled[label_accented_queries.PARTIAL]},
            "unaccented_by_intent": {"4_final": unaccented_share(source), "5_final": unaccented_share(final)},
            "time_frames_unaccented": frames,
            "by_group": dict(sorted(Counter(record["group"] for record in final).items()))}


def unaccented_share(records: list[dict]) -> dict[str, dict]:
    """Mỗi intent: số task, số task nằm trong câu gõ KHÔNG DẤU, tỉ lệ."""
    total, plain = Counter(), Counter()
    for record in records:
        for task in json.loads(record["messages"][2]["content"])["tasks"]:
            total[task["intent"]] += 1
            plain[task["intent"]] += not is_accented(record)
    return {intent: {"task": total[intent], "không dấu": plain[intent], "tỉ lệ": round(plain[intent] / total[intent], 3)}
            for intent in sorted(total)}


def stats_text(stats: dict) -> str:
    lines = []
    for split, part in stats.items():
        lines.append(f"\n{split}: 4_final {part['n_4_final']} → giữ {part['n_base']} + bỏ hết dấu {part['n_full_stripped']} + "
                     f"bỏ một phần {part['n_partial_stripped']} = {part['tokens']['n']} (token max {part['tokens']['tokens_max']})")
        lines.append(f"  bỏ: {part['dropped']}   nhãn thêm dấu: {part['relabeled_query_context']}")
        lines.append("  task trong câu không dấu: " + ", ".join(
            f"{intent} {values['tỉ lệ']:.0%} (trước {part['unaccented_by_intent']['4_final'][intent]['tỉ lệ']:.0%})"
            for intent, values in part["unaccented_by_intent"]["5_final"].items()))
        commas = part["comma_before_and"]
        lines.append(f"  bỏ dấu phẩy trước 'và': {commas['đã đổi']} / {commas['đủ điều kiện']} mẫu (không dấu "
                     f"{commas['đã đổi, câu không dấu']}), theo group {commas['đã đổi theo group']}")
        lines.append("  khung giờ không dấu: " + ", ".join(
            f"{frame} {values['trước']}→{values['sau']}" for frame, values in part["time_frames_unaccented"].items()))
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
