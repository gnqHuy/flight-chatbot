"""
scripts/extract_model/07_build_augmented_dataset.py — dữ liệu model extract v3: 5_final → 6_final. Không gọi API, không ghi DB.

    python -m scripts.extract_model.07_build_augmented_dataset [--seed 3]

Đọc 5_final/{train,val}.jsonl (nhãn đã có dấu), test/golden_test.json + data/eval/rag_eval.jsonl (chỉ để loại gần trùng).
Ghi 6_final/{train,val}.jsonl, build_stats.json. KHÔNG ghi 4_final / 5_final; val_eval.json không đụng.
Train (val = val 5_final giữ nguyên — biến thể chỉ sinh từ train):
  1) mẫu gốc = train 5_final bỏ bản -nd / -pd; sửa nhãn LABEL_FIXES (thay hãng đang chọn → reset trường đang chứa hãng cũ);
     mẫu gốc gần trùng bộ chấm (≥ BASE_NEAR_DUP) → bỏ;
  2) biến thể cho luật thiếu mẫu (FAMILIES), sinh bằng code từ mẫu gốc: đổi cụm trong user_message + query_context và
     sửa nhãn tương ứng. Mỗi biến thể phải qua rule_violations (luật EXTRACT_PROMPT_FT), không gần trùng bộ chấm
     (≥ VARIANT_NEAR_DUP), không trùng mẫu có sẵn → không thì loại, đếm lý do. ~VARIANT_PLAIN_SHARE biến thể bỏ hết dấu;
  3) bỏ dấu trên các mẫu gõ có dấu (gốc + biến thể): FULL_SHARE bỏ hết (-nd), PARTIAL_SHARE bỏ 30–70 % (-pd). Trước
     tiên đủ MIN_PER_FRAME mẫu không dấu mỗi khung giờ (06_build_accented_dataset.pick_for_frames), còn lại chọn THAM LAM: mẫu có nhiều
     từ có dấu chưa từng gặp ở dạng không dấu nhất (nhãn của câu không dấu), hết từ mới → ngẫu nhiên theo group;
  4) kiểm mọi mẫu (system = EXTRACT_PROMPT_FT từng ký tự, schema, query_context nằm trong câu sau fold) rồi mới ghi.
"""
import importlib
import argparse
import bisect
import copy
import hashlib
import heapq
import json
import random
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher

import tiktoken

import app.ai_orchestrator.graph.nodes.extract_intent_node as extract_mod
from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT
from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
from scripts.evaluation import paths as eval_paths
from scripts.extract_model import paths
label_accented_queries = importlib.import_module("scripts.extract_model.05_label_accented_queries")
build_base_dataset = importlib.import_module("scripts.extract_model.04_build_base_dataset")
build_accented_dataset = importlib.import_module("scripts.extract_model.06_build_accented_dataset")

OUT_DIR = paths.V3_DIR
TRAIN_PATH, VAL_PATH, STATS_PATH = paths.V3_TRAIN, paths.V3_VAL, paths.V3_STATS
FULL_SHARE = 0.30
PARTIAL_SHARE = 0.10
BASE_NEAR_DUP = 0.90
VARIANT_NEAR_DUP = 0.85          # biến thể đổi ít chữ của mẫu gốc → dễ sát bộ chấm hơn, lọc chặt hơn
VARIANT_PLAIN_SHARE = 0.5
RESET_ALL = ["preferred_airlines", "excluded_airlines", "max_price", "non_stop", "start_hour", "end_hour",
             "sort_preference"]
RESET_OK = {"origin", "destination", "departure_date", "return_date", "round_trip", "travel_class", "adults", "children",
            "infants", "preferred_airlines", "excluded_airlines", "max_price", "non_stop", "start_hour", "end_hour",
            "sort_preference"}
AIRLINE_FIELDS = ("preferred_airlines", "excluded_airlines")
OTHER_AIRLINE = {"VN": "VJ", "VJ": "VN", "QH": "VN", "VU": "VJ"}
# 6 mẫu filter_sort: bộ lọc đang có hãng, khách chọn hãng khác mà nhãn thiếu reset (duyệt 27/11/2026). S00509 = tìm vé
# mới → giữ. Luật reset hãng (duyệt 27/11/2026): CHỈ reset trường đang chứa hãng cũ trong current_filters — đang loại X →
# chỉ xem Y: ["excluded_airlines"]; đang chỉ xem X → loại Y: ["preferred_airlines"]; cùng loại trường: chính trường đó
# (khớp ví dụ dev / golden "đang chọn VN → chọn VJ": ["preferred_airlines"]). Bộ kiểm: _airline_change
LABEL_FIXES = ("S00502", "S02125", "S01671", "S01507", "S00187", "S01823")
# khung giờ (luật EXTRACT_PROMPT_MINI / scenarios.HOURS) — cụm có dấu, chữ thường
FRAMES = {"buổi sáng": (5, 11), "sáng sớm": (5, 8), "buổi trưa": (11, 13), "buổi chiều": (12, 17), "buổi tối": (18, 23),
          "đêm khuya": (21, 23), "ban ngày": (6, 17)}
RESET_PHRASE = re.compile(r"(bỏ|xoá|xóa|huỷ|hủy)( hết| tất cả| toàn bộ| sạch)( các)? (bộ )?lọc")
RESET_ALTERNATIVES = ("xoá hết bộ lọc", "bỏ tất cả bộ lọc", "huỷ hết các bộ lọc", "bỏ toàn bộ bộ lọc", "xoá sạch bộ lọc")
UNKNOWN_KID = ("1 bé nữa", "1 đứa nhỏ nữa", "các cháu", "con nít")
INFANT_AGES = (("1 tuổi", "1 tuổi"), ("10 tháng", "10 tháng"), ("18 tháng", "18 tháng"), ("sơ sinh", "sơ sinh"))
PER_SOURCE = 3                    # tối đa biến thể / mẫu gốc / họ — không để vài câu chiếm cả họ


@dataclass
class Family:
    code: str            # hậu tố id: "<id gốc>-<code><n>"
    title: str
    target: int


FAMILIES = [Family("rs", "bỏ hết bộ lọc", 30), Family("hg", "thay hãng đang chọn", 30),
            Family("ng", "ngày N thiếu tháng", 25), Family("kg", "khung giờ", 30),
            Family("tu", "trẻ không rõ tuổi → need_age_confirmation", 20), Family("sb", "trẻ < 2 tuổi → infants", 15)]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Dựng 6_final (model extract v3) từ 5_final, không gọi API")
    parser.add_argument("--seed", type=int, default=3)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    dropped: Counter = Counter()
    exam = ExamIndex.load()

    source = [record for record in label_accented_queries.read_jsonl(paths.V2_TRAIN) if record["id"] == build_accented_dataset.base_id(record)]
    base = []
    for record in source:
        if exam.near(message_of(record), BASE_NEAR_DUP):
            dropped["mẫu gốc gần trùng bộ chấm (0.9)"] += 1
        else:
            base.append(record)
    fixed = fix_labels(base)
    variants, variant_drops = make_variants(base, exam, rng)
    dropped.update(variant_drops)
    pool = base + variants
    nd, pd = pick_stripped(pool, rng)
    train = pool + nd + pd
    val = label_accented_queries.read_jsonl(paths.V2_VAL)
    originals = {record["id"]: record for record in pool}
    for record in train:
        check_record(record, originals.get(build_accented_dataset.base_id(record)))
    for record in val:
        check_record(record, None)
    write(train, val, stats(source, base, fixed, variants, nd, pd, train, val, dropped, args.seed))
    print_samples(variants, nd, rng)
    return 0


# ── sửa nhãn ──────────────────────────────────────────────────────────────────────────────────────────────────

def fix_labels(base: list[dict]) -> list[str]:
    """LABEL_FIXES: reset_params hãng = các trường đang chứa hãng cũ (current_filters); báo lỗi nếu id không còn."""
    by_id = {record["id"]: record for record in base}
    for sample_id in LABEL_FIXES:
        record = by_id[sample_id]
        filters, tasks = filters_of(record), tasks_of(record)
        old = {field for field in AIRLINE_FIELDS if filters.get(field)}
        for task in tasks:
            entities = task.get("entities") or {}
            new = {field for field in AIRLINE_FIELDS if entities.get(field)}
            if task["intent"] == "filter_sort_flights" and new and old:
                others = [name for name in entities.get("reset_params") or [] if name not in AIRLINE_FIELDS]
                entities["reset_params"] = others + sorted(old)
        set_tasks(record, tasks)
        problems = rule_violations(record)
        assert not problems, (sample_id, problems)
    return list(LABEL_FIXES)


# ── biến thể ──────────────────────────────────────────────────────────────────────────────────────────────────

def make_variants(base: list[dict], exam: "ExamIndex", rng: random.Random) -> tuple[list[dict], Counter]:
    seen = {duplicate_key(record) for record in base}
    makers = {"rs": reset_all_variants, "hg": airline_variants, "ng": day_variants, "kg": frame_variants,
              "tu": unknown_age_variants, "sb": infant_variants}
    out, drops = [], Counter()
    for family in FAMILIES:
        candidates = makers[family.code](base, rng)
        rng.shuffle(candidates)
        per_source, kept = Counter(), 0
        for record in candidates:
            if kept >= family.target:
                break
            root = record["id"].rpartition("-")[0]
            if per_source[root] >= PER_SOURCE:
                continue
            reason = variant_drop_reason(record, exam, seen)
            if reason:
                drops[f"biến thể {family.code}: {reason}"] += 1
                continue
            per_source[root] += 1
            kept += 1
            record["id"] = f"{root}-{family.code}{per_source[root]}"
            if rng.random() < VARIANT_PLAIN_SHARE:
                record = replace_message(record, vietnamese_accents.strip_marks(vietnamese_accents.nfc(message_of(record))))
            seen.add(duplicate_key(record))
            out.append(record)
        if kept < family.target:
            drops[f"biến thể {family.code}: thiếu nguồn ({kept}/{family.target})"] += 0
    return out, drops


def variant_drop_reason(record: dict, exam: "ExamIndex", seen: set) -> str | None:
    problems = rule_violations(record)
    if problems:
        return "trái luật (" + problems[0] + ")"
    if exam.near(message_of(record), VARIANT_NEAR_DUP):
        return "gần trùng bộ chấm (0.85)"
    if duplicate_key(record) in seen:
        return "trùng mẫu có sẵn"
    return None


def reset_all_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """Câu "bỏ hết bộ lọc" (nhãn đúng 7 trường) → đổi cách nói; nhãn giữ nguyên."""
    out = []
    for record in base:
        context = next((vietnamese_accents.nfc(task["query_context"]) for task in tasks_of(record)
                        if RESET_PHRASE.search(vietnamese_accents.nfc(task["query_context"]).lower())), None)
        if context is None:
            continue
        match = RESET_PHRASE.search(context.lower())
        old = context[match.start():match.end()]
        for alternative in RESET_ALTERNATIVES:
            if alternative != old.lower():
                out.append(rewrite(record, old, keep_case(old, alternative)))
    return out


def airline_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """1 task filter_sort ghi hãng, bộ lọc chưa có hãng → đặt bộ lọc đang chọn hãng khác (cùng trường) + reset trường đó."""
    out = []
    for record in base:
        filters, tasks = filters_of(record), tasks_of(record)
        airline_tasks = [task for task in tasks if set(task.get("entities") or {}) & set(AIRLINE_FIELDS)]
        if len(airline_tasks) != 1 or airline_tasks[0]["intent"] != "filter_sort_flights":
            continue
        if any(filters.get(field) for field in AIRLINE_FIELDS) or not filters.get("origin"):
            continue                                  # cần đang có kết quả tìm vé (state có chặng)
        entities = airline_tasks[0]["entities"]
        field = next(field for field in AIRLINE_FIELDS if entities.get(field))
        if len(entities[field]) != 1 or entities[field][0] not in OTHER_AIRLINE or "reset_params" in entities:
            continue
        variant = copy.deepcopy(record)
        new_filters = {**filters, field: [OTHER_AIRLINE[entities[field][0]]]}
        task = next(task for task in tasks_of(variant) if set(task.get("entities") or {}) & set(AIRLINE_FIELDS))
        task["entities"]["reset_params"] = [field]
        variant_tasks = [task if set(item.get("entities") or {}) & set(AIRLINE_FIELDS) else item for item in tasks_of(variant)]
        set_tasks(variant, variant_tasks)
        out.append(replace_filters(variant, new_filters, "-x"))
    return out


def day_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """Câu "ngày N" không tháng (nhãn reset ngày, không ghi ngày) → đổi số ngày; nhãn giữ nguyên."""
    out = []
    for record in base:
        for task in tasks_of(record):
            entities = task.get("entities") or {}
            if task["intent"] != "search_flight" or entities.get("departure_date") or "departure_date" not in (entities.get("reset_params") or []):
                continue
            match = re.search(r"\b([Nn]gày|ngay) (\d{1,2})\b(?![\d/.\-]| ?(tháng|thang|thasng))", task["query_context"])
            if not match or not day_only(task["query_context"]):
                continue
            old = match.group(0)
            for day in rng.sample([d for d in range(2, 29) if str(d) != match.group(2)], 3):
                out.append(rewrite(record, old, f"{match.group(1)} {day}"))
    return out


def frame_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """1 cụm khung giờ trong task (giờ đúng luật) → khung khác (giờ theo FRAMES) hoặc "sau Nh tối / trước Nh sáng"."""
    out = []
    for record in base:
        tasks = tasks_of(record)
        for index, task in enumerate(tasks):
            entities = task.get("entities") or {}
            if task["intent"] not in ("filter_sort_flights", "search_flight"):
                continue
            text = vietnamese_accents.nfc(task["query_context"])
            found = [name for name in FRAMES if name in text.lower()]
            if len(found) != 1 or (entities.get("start_hour"), entities.get("end_hour")) != FRAMES[found[0]]:
                continue
            old = text[text.lower().index(found[0]):][:len(found[0])]
            for name in rng.sample([name for name in FRAMES if name != found[0]], 2):
                out.append(_with_hours(rewrite(record, old, keep_case(old, name)), index, *FRAMES[name]))
            hour = rng.choice((6, 7, 8))
            out.append(_with_hours(rewrite(record, old, keep_case(old, f"sau {hour}h tối")), index, hour + 12, None))
            hour = rng.choice((9, 10, 11))
            out.append(_with_hours(rewrite(record, old, keep_case(old, f"trước {hour}h sáng")), index, None, hour))
    return out


def unknown_age_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """"… người lớn và 1 bé N tuổi" (children 1) → "… và 1 bé nữa / các cháu…": bỏ children, need_age_confirmation."""
    out = []
    for record in base:
        for index, task in enumerate(tasks_of(record)):
            entities = task.get("entities") or {}
            match = re.search(r"(người lớn(,| và| với) )((1|một) )?bé (\d{1,2}) tuổi", vietnamese_accents.nfc(task["query_context"]))
            # em bé đã rõ tuổi (infants) đi kèm vẫn giữ nguyên; chỉ trẻ được đổi sang "chưa rõ tuổi"
            if task["intent"] != "search_flight" or not match or entities.get("children") != 1 \
                    or entities.get("need_age_confirmation") or not 2 <= int(match.group(5)) <= 11:
                continue
            old = match.group(0)
            for phrase in rng.sample(UNKNOWN_KID, 2):
                variant = rewrite(record, old, match.group(1) + phrase)
                tasks = tasks_of(variant)
                tasks[index]["entities"].pop("children")
                tasks[index]["entities"]["need_age_confirmation"] = True
                set_tasks(variant, tasks)
                out.append(variant)
    return out


def infant_variants(base: list[dict], rng: random.Random) -> list[dict]:
    """"1 bé N tuổi" (children 1, N ≥ 2) → "1 bé 10 tháng / 1 tuổi / sơ sinh": children → infants."""
    out = []
    for record in base:
        for index, task in enumerate(tasks_of(record)):
            entities = task.get("entities") or {}
            match = re.search(r"(1|một) bé (\d{1,2}) tuổi", vietnamese_accents.nfc(task["query_context"]))
            if task["intent"] != "search_flight" or not match or entities.get("children") != 1 or entities.get("infants"):
                continue
            for _, age in rng.sample(INFANT_AGES, 2):
                variant = rewrite(record, match.group(0), f"{match.group(1)} bé {age}")
                tasks = tasks_of(variant)
                tasks[index]["entities"].pop("children")
                tasks[index]["entities"]["infants"] = 1
                set_tasks(variant, tasks)
                out.append(variant)
    return out


def _with_hours(record: dict, index: int, start: int | None, end: int | None) -> dict:
    tasks = tasks_of(record)
    entities = tasks[index]["entities"]
    for field, value in (("start_hour", start), ("end_hour", end)):
        if value is None:
            entities.pop(field, None)
        else:
            entities[field] = value
    set_tasks(record, tasks)
    return record


# ── kiểm luật (EXTRACT_PROMPT_FT) ─────────────────────────────────────────────────────────────────────────────

def rule_violations(record: dict) -> list[str]:
    """Luật của prompt kiểm được bằng code trên 1 mẫu (đọc query_context có dấu, entity, current_filters)."""
    problems = []
    try:
        ExtractionOutput.model_validate({"tasks": tasks_of(record)})
    except ValueError as error:
        return [f"sai schema: {str(error).splitlines()[0]}"]
    filters = filters_of(record)
    for task in tasks_of(record):
        entities, text = task.get("entities") or {}, vietnamese_accents.nfc(task["query_context"]).lower()
        reset = entities.get("reset_params") or []
        problems += _empty_values(entities) + [f"reset lạ {name}" for name in reset if name not in RESET_OK]
        if RESET_PHRASE.search(text) and sorted(reset) != sorted(RESET_ALL):
            problems.append(f"bỏ hết bộ lọc → reset {sorted(reset)}")
        if RESET_PHRASE.search(text) and set(entities) - {"reset_params"}:
            problems.append("bỏ hết bộ lọc mà còn trường khác")
        problems += _airline_change(task, entities, filters) + _hours(text, entities) + _passengers(task, text, entities)
        if task["intent"] == "search_flight" and day_only(text) and (entities.get("departure_date") or entities.get("return_date")):
            problems.append("ngày thiếu tháng mà vẫn ghi ngày")
    return problems


def _empty_values(entities: dict) -> list[str]:
    return [f"{key} rỗng/false" for key, value in entities.items() if value in (None, False, "", [])]


def _airline_change(task: dict, entities: dict, filters: dict) -> list[str]:
    old = {field for field in AIRLINE_FIELDS if filters.get(field)}
    new = {field for field in AIRLINE_FIELDS if entities.get(field)}
    """Thay hãng đang chọn (filter_sort): reset hãng phải ĐÚNG các trường đang chứa hãng cũ — không thiếu, không thêm."""
    if task["intent"] != "filter_sort_flights" or not (old and new):
        return []
    reset = {name for name in entities.get("reset_params") or [] if name in AIRLINE_FIELDS}
    if reset != old:
        return [f"thay hãng: reset hãng {sorted(reset)} ≠ trường hãng cũ {sorted(old)}"]
    return []


def _hours(text: str, entities: dict) -> list[str]:
    found = [name for name in FRAMES if name in text]
    if len(found) == 1 and not re.search(r"\d+\s*(h|giờ)", text):
        if (entities.get("start_hour"), entities.get("end_hour")) != FRAMES[found[0]] and \
                ("start_hour" in entities or "end_hour" in entities):
            return [f"khung {found[0]} → giờ {entities.get('start_hour')}-{entities.get('end_hour')}"]
    match = re.search(r"sau (\d{1,2})h (tối|chiều)", text)
    if match and entities.get("start_hour") != int(match.group(1)) + 12:
        return ["sau Nh tối/chiều → start_hour sai"]
    match = re.search(r"trước (\d{1,2})h sáng", text)
    if match and entities.get("end_hour") != int(match.group(1)):
        return ["trước Nh sáng → end_hour sai"]
    return []


KID = r"(bé|cháu|con nít|đứa nhỏ|trẻ em|em bé)"


def _passengers(task: dict, text: str, entities: dict) -> list[str]:
    """Trẻ < 2 tuổi → infants; 2–11 → children; trẻ không rõ tuổi → need_age_confirmation, không đếm."""
    if task["intent"] != "search_flight":
        return []
    problems = []
    # "N tháng" chỉ là tuổi khi đứng ngay sau từ chỉ trẻ / có chữ "tuổi" ("ngày 1 tháng 10" là ngày bay)
    infants = len(re.findall(KID + r"( nhỏ)? \d{1,2} tháng|\b\d{1,2} tháng tuổi", text)) + len(re.findall(r"sơ sinh", text)) + \
        sum(1 for age in re.findall(r"\b(\d{1,2}) tuổi", text) if int(age) < 2)
    children = sum(1 for age in re.findall(r"\b(\d{1,2}) tuổi", text) if 2 <= int(age) <= 11)
    unknown = re.search(rf"\b(1|một|các) {KID}( nữa)?(?! *\d)(?! *sơ sinh)", text) or \
        re.search(r"\bcon nít\b|đứa nhỏ nữa|\b(\d|hai|ba|các) (con|đứa nhỏ)\b(?! *\d)", text)
    if infants and entities.get("infants", 0) < infants:
        problems.append(f"trẻ < 2 tuổi: {infants}, infants {entities.get('infants')}")
    if children and entities.get("children", 0) != children and not re.search(r"\d+ (bé|cháu|con) \d", text):
        problems.append(f"trẻ 2–11 tuổi: {children}, children {entities.get('children')}")
    if unknown and not entities.get("need_age_confirmation"):
        problems.append("trẻ không rõ tuổi thiếu need_age_confirmation")
    if entities.get("need_age_confirmation") and not unknown and not re.search(KID + r"(?! *\d)", text):
        problems.append("need_age_confirmation mà không có trẻ chưa rõ tuổi")
    return problems


def day_only(text: str) -> bool:
    """"ngày N" không kèm tháng / dạng +N."""
    plain = vietnamese_accents.fold(text)
    return bool(re.search(r"\bngay \d{1,2}\b", plain)) and not re.search(
        r"\d{1,2}\s*/\s*\d{1,2}|th\w*ng \d|ngay \d+ th|\d+ ngay nua", plain)


# ── bỏ dấu (-nd / -pd) ───────────────────────────────────────────────────────────────────────────────────────

def pick_stripped(pool: list[dict], rng: random.Random) -> tuple[list[dict], list[dict]]:
    accented = [record for record in pool if build_accented_dataset.is_accented(record)]
    nd_quota, pd_quota = round(len(accented) * FULL_SHARE), round(len(accented) * PARTIAL_SHARE)
    chosen = build_accented_dataset.pick_for_frames(accented, build_accented_dataset.frame_counts(pool), rng)
    covered = covered_words(pool)
    for record in chosen:
        covered |= marked_words(record)
    taken = {record["id"] for record in chosen}
    chosen += greedy_pick(accented, nd_quota - len(chosen), covered, taken, rng)
    partial = greedy_pick(accented, pd_quota, covered, taken, rng)
    nd = [build_accented_dataset.with_message(record, build_accented_dataset.FULL_SUFFIX, vietnamese_accents.strip_marks(vietnamese_accents.nfc(message_of(record))))
          for record in chosen]
    pd = [build_accented_dataset.with_message(record, build_accented_dataset.PARTIAL_SUFFIX, build_accented_dataset.strip_some(message_of(record), rng))
          for record in partial]
    return nd, pd


def covered_words(pool: list[dict]) -> set[str]:
    """Từ có dấu đã gặp ở dạng không dấu: nhãn query_context (có dấu) của các câu gõ không dấu."""
    words = set()
    for record in pool:
        if not build_accented_dataset.is_accented(record):
            for task in tasks_of(record):
                words |= {word for word in vietnamese_accents.accent_words(task["query_context"]) if vietnamese_accents.has_mark(word)}
    return words


def marked_words(record: dict) -> set[str]:
    return {word for word in vietnamese_accents.accent_words(message_of(record)) if vietnamese_accents.has_mark(word)}


def greedy_pick(candidates: list[dict], quota: int, covered: set[str], taken: set[str], rng: random.Random) -> list[dict]:
    """Lấy lần lượt mẫu thêm nhiều từ chưa phủ nhất (heap, tính lại khi lấy ra); hết từ mới → ngẫu nhiên theo group."""
    order = [record for record in candidates if record["id"] not in taken]
    rng.shuffle(order)
    heap = [(-len(marked_words(record) - covered), index, record) for index, record in enumerate(order)]
    heapq.heapify(heap)
    picked = []
    while heap and len(picked) < quota:
        negative_gain, index, record = heapq.heappop(heap)
        gain = len(marked_words(record) - covered)
        if gain == 0:
            break
        if gain < -negative_gain:                     # lợi ích đã giảm từ lần tính trước → đưa lại vào heap
            heapq.heappush(heap, (-gain, index, record))
            continue
        picked.append(record)
        taken.add(record["id"])
        covered |= marked_words(record)
    if len(picked) < quota:
        rest = build_accented_dataset.pick_by_group([r for r in candidates if r["id"] not in taken], quota - len(picked), set(), rng)
        taken.update(record["id"] for record in rest)
        picked += rest
    return picked


# ── tiện ích mẫu ──────────────────────────────────────────────────────────────────────────────────────────────

def message_of(record: dict) -> str:
    return label_accented_queries.message_of(record)


def tasks_of(record: dict) -> list[dict]:
    return json.loads(record["messages"][2]["content"])["tasks"]


def set_tasks(record: dict, tasks: list[dict]) -> None:
    record["messages"][2]["content"] = build_base_dataset.assistant_content({"tasks": tasks})


def filters_of(record: dict) -> dict:
    match = re.search(r"<current_filters>(.*?)</current_filters>", record["messages"][1]["content"], re.S)
    return json.loads(match.group(1)) if match and match.group(1).strip() else {}


def replace_filters(record: dict, filters: dict, suffix: str) -> dict:
    user = record["messages"][1]["content"]
    new_block = f"<current_filters>{extract_mod.filters_text(filters)}</current_filters>"
    record["messages"][1]["content"] = re.sub(r"<current_filters>.*?</current_filters>", lambda _: new_block, user, count=1, flags=re.S)
    record["id"] += suffix
    return record


def rewrite(record: dict, old: str, new: str) -> dict:
    """Đổi 1 cụm (có trong user_message và query_context của đúng 1 task) — copy, id tạm "<id>-x"."""
    variant = copy.deepcopy(record)
    message = vietnamese_accents.nfc(message_of(variant))
    tasks = tasks_of(variant)
    task = next(task for task in tasks if old in vietnamese_accents.nfc(task["query_context"]))
    context = vietnamese_accents.nfc(task["query_context"])
    start = _span_in_message(message, context) + context.index(old)
    written = message[start:start + len(old)]
    # câu khách gõ không dấu (nhãn có dấu) → chèn bản không dấu vào câu, nhãn giữ có dấu
    inserted = new if vietnamese_accents.has_mark(written) or written == old else vietnamese_accents.strip_marks(new)
    variant = replace_message(variant, message[:start] + inserted + message[start + len(old):])
    task["query_context"] = context.replace(old, new, 1)
    set_tasks(variant, tasks)
    variant["id"] = record["id"] + "-x"
    return variant


def _span_in_message(message: str, context: str) -> int:
    """Vị trí query_context trong câu (so sau bỏ dấu + chữ thường; strip_marks giữ độ dài từng ký tự NFC)."""
    start = vietnamese_accents.strip_marks(message).lower().find(vietnamese_accents.strip_marks(context).lower())
    assert start >= 0, (message, context)
    return start


def replace_message(record: dict, message: str) -> dict:
    record = copy.deepcopy(record)
    record["messages"][1]["content"] = build_accented_dataset.replace_message(record, message)
    return record


def keep_case(old: str, new: str) -> str:
    return new[:1].upper() + new[1:] if old[:1].isupper() else new


def duplicate_key(record: dict) -> tuple[str, str]:
    return build_base_dataset.normalize_text(message_of(record)), json.dumps(filters_of(record), sort_keys=True, ensure_ascii=False)


class ExamIndex:
    """Câu golden_test + câu hỏi rag_eval (dev + test) đã bỏ dấu — so gần trùng ở ngưỡng tuỳ chọn."""

    def __init__(self, texts: list[str]) -> None:
        self._keys = sorted((len(text), text) for text in texts)

    @classmethod
    def load(cls) -> "ExamIndex":
        golden = [row["user_message"] for row in json.loads(paths.GOLDEN_TEST.read_text(encoding="utf-8"))]
        rag = [row["question"] for row in label_accented_queries.read_jsonl(eval_paths.RAG_EVAL)]
        return cls([build_base_dataset.normalize_text(text) for text in golden + rag])

    def near(self, message: str, ratio: float) -> bool:
        text = build_base_dataset.normalize_text(message)
        factor = 2 / ratio - 1                       # chuỗi dài hơn quá mức này không thể đạt ngưỡng
        start = bisect.bisect_left(self._keys, (int(len(text) / (1 + factor)), ""))
        for length, other in self._keys[start:]:
            if length > len(text) * (1 + factor) + 1:
                break
            matcher = SequenceMatcher(None, text, other, autojunk=False)
            if matcher.real_quick_ratio() >= ratio and matcher.quick_ratio() >= ratio and matcher.ratio() >= ratio:
                return True
        return False


def check_record(record: dict, origin: dict | None) -> None:
    system, user, assistant = (message["content"] for message in record["messages"])
    assert system == EXTRACT_PROMPT_FT, f"{record['id']}: system khác EXTRACT_PROMPT_FT"
    output = ExtractionOutput.model_validate_json(assistant)
    message = message_of(record)
    for task in output.tasks:
        assert vietnamese_accents.fold(task.query_context) in vietnamese_accents.fold(message), f"{record['id']}: query_context ngoài câu"
    if origin is not None and record["id"] != origin["id"]:          # -nd / -pd: chỉ khác dấu của user_message
        assert record["messages"][2] == origin["messages"][2], f"{record['id']}: nhãn khác mẫu nguồn"
        assert vietnamese_accents.fold(message) == vietnamese_accents.fold(message_of(origin)), f"{record['id']}: đổi chữ"


# ── ghi + thống kê ────────────────────────────────────────────────────────────────────────────────────────────

def write(train: list[dict], val: list[dict], payload: dict) -> None:
    for path, records in ((TRAIN_PATH, train), (VAL_PATH, val)):
        with paths.ensure_parent(path).open("w", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
    payload["sha1"] = {path.name: hashlib.sha1(path.read_bytes()).hexdigest() for path in (TRAIN_PATH, VAL_PATH)}
    STATS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({key: payload[key] for key in ("sources", "train", "val", "dropped", "sha1")}, ensure_ascii=False, indent=1))


def stats(source, base, fixed, variants, nd, pd, train, val, dropped, seed) -> dict:
    encoder = tiktoken.get_encoding(build_base_dataset.TOKENIZER)
    family_counts = Counter(record["id"].rpartition("-")[2].rstrip("0123456789") for record in variants)
    plain = lambda records: round(sum(not build_accented_dataset.is_accented(r) for r in records) / len(records), 3)  # noqa: E731
    return {"created_at": datetime.now().isoformat(timespec="seconds"), "seed": seed, "tokenizer": build_base_dataset.TOKENIZER,
            "params": {"full_share": FULL_SHARE, "partial_share": PARTIAL_SHARE, "base_near_dup": BASE_NEAR_DUP,
                       "variant_near_dup": VARIANT_NEAR_DUP, "variant_plain_share": VARIANT_PLAIN_SHARE},
            "sources": {"5_final gốc": len(source), "gốc giữ": len(base), "sửa nhãn": len(fixed),
                        "biến thể": {family.code + " " + family.title: family_counts[family.code] for family in FAMILIES},
                        "biến thể (tổng)": len(variants), "biến thể bỏ dấu sẵn": sum(not build_accented_dataset.is_accented(r) for r in variants),
                        "-nd": len(nd), "-pd": len(pd)},
            "train": {**build_base_dataset._token_stats(train, encoder), "không dấu": plain(train)},
            "val": {**build_base_dataset._token_stats(val, encoder), "không dấu": plain(val), "nguồn": "5_final/val.jsonl (giữ nguyên)"},
            "dropped": dict(dropped), "unaccented_by_intent": build_accented_dataset.unaccented_share(train),
            "time_frames_unaccented": dict(build_accented_dataset.frame_counts(train)), "by_group": dict(sorted(Counter(r["group"] for r in train).items())),
            "fixed_ids": fixed}


def print_samples(variants: list[dict], nd: list[dict], rng: random.Random) -> None:
    show = lambda r: f"{r['id']} | lọc {json.dumps(filters_of(r), ensure_ascii=False)} | {message_of(r)}\n      → {r['messages'][2]['content']}"  # noqa: E731
    print("\n=== 20 biến thể ngẫu nhiên")
    for record in random.Random(99).sample(variants, min(20, len(variants))):
        print("  " + show(record))
    print("\n=== 10 mẫu -nd ngẫu nhiên")
    for record in random.Random(98).sample(nd, min(10, len(nd))):
        print("  " + show(record))


if __name__ == "__main__":
    sys.exit(main())
