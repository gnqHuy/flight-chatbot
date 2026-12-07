"""
scripts/extract_model/15_apply_free_form_review.py — áp quyết định duyệt train B (b_review.md) + val tự do (val_review.md) và quy ước
a–k (label_conventions) cho TOÀN BỘ câu đã nhận (kể cả câu hai nhãn khớp). Không gọi API.

  python -m scripts.extract_model.15_apply_free_form_review

Đọc data/finetune/v4/free_{train,val}/: accepted.json (nhãn Gemini), label_terra.jsonl, label_gemini.jsonl, written.jsonl.
Ghi free_{split}/reviewed.json (bộ cuối của phần viết tự do) + free_review_summary.md (số liệu cho chương).
"""
import importlib
import copy
import json
from collections import Counter

from scripts.extract_model import dataset_utils, label_conventions
write_free_form_samples = importlib.import_module("scripts.extract_model.14_write_free_form_samples")
build_golden_test_set = importlib.import_module("scripts.extract_model.11_build_golden_test_set")
from scripts.extract_model import golden_and_training_paths

SPLIT_SIZE = {"train": 230, "val": 165}
SF, FS, AN, PQ, PR, OS = ("search_flight", "filter_sort_flights", "analyze_flights", "policy_question", "promo_search",
                          "out_of_scope")

# ── quyết định duyệt train B (người dùng 01/12/2026) ─────────────────────────────────────────────────────────
TRAIN_GEMINI = ("B0001 B0005 B0010 B0015 B0021 B0024 B0026 B0056 B0057 B0062 B0064 B0067 B0080 B0091 B0093 B0095 B0096 "
                "B0098 B0102 B0115 B0121 B0123 B0126 B0135 B0137 B0146 B0155 B0158 B0161 B0163 B0166 B0167 B0169 B0170 "
                "B0174 B0183 B0189 B0202 B0204 B0207 B0222 B0228 B0230").split()
TRAIN_FIXED = ("B0028 B0042 B0045 B0086 B0089 B0097 B0104 B0105 B0127 B0150 B0177 B0193 B0201").split()
TRAIN_DROP = {"B0008": "câu mâu thuẫn state", "B0029": "'trước 9h hoặc sau 8h' không biểu diễn được",
              "B0048": "mơ hồ hãng", "B0178": "địa danh không rõ", "B0077": "câu 'hang x x' lỗi"}
# label_rules báo nhầm (câu lẫn chữ không dấu "1 tre em" / gõ sai "chòn 23 tháng") → nhận nhãn Gemini
RULES_FALSE_POSITIVE = ("B0214", "VF0015")
# ── quyết định duyệt val tự do ───────────────────────────────────────────────────────────────────────────────
VAL_GEMINI = ("VF0003 VF0005 VF0007 VF0009 VF0019 VF0024 VF0027 VF0030 VF0049 VF0058 VF0064 VF0066 VF0075 VF0106 "
              "VF0108 VF0143 VF0159 VF0165").split()
VAL_TERRA = ("VF0012 VF0014 VF0018 VF0021 VF0042 VF0043 VF0045 VF0050 VF0085 VF0093 VF0102 VF0117 VF0130 VF0156 "
             "VF0163").split()
VAL_FIXED = ("VF0034", "VF0054", "VF0118")


def fix_tasks(sample_id: str, tasks: list[dict], terra: list[dict] | None) -> list[dict]:
    """Sửa tay theo quyết định (nhãn gốc = Gemini; B0028 lấy bản tách 2 policy của Terra)."""
    tasks = copy.deepcopy(tasks)
    if sample_id == "B0028":
        tasks = copy.deepcopy(terra)
        for task in tasks:
            task.setdefault("entities", {})["preferred_airlines"] = ["VN"]
    elif sample_id == "B0042":
        tasks[0]["entities"]["origin"] = "UIH"
        tasks[1]["entities"] = {"topic_keyword": "hành lý xách tay"}
    elif sample_id == "B0045":
        tasks[0]["entities"] = {"preferred_airlines": ["VJ"], "topic_keyword": "điều kiện nâng hạng"}
    elif sample_id == "B0086":
        tasks[0]["entities"].update({"start_hour": 17, "end_hour": 23})        # "chiều tối"
    elif sample_id == "B0089":
        tasks[0]["entities"]["adults"] = 3
    elif sample_id == "B0105":
        tasks[0]["entities"]["adults"] = 4
    elif sample_id == "B0097":
        tasks[0]["entities"]["round_trip"] = True
    elif sample_id in ("B0104", "B0075", "B0211"):
        tasks[0]["intent"] = SF
    elif sample_id == "B0127":
        tasks[0].pop("entities", None)
    elif sample_id == "B0150":
        tasks[0]["entities"].pop("return_date", None)
        tasks[0]["entities"]["reset_params"] = ["return_date"]
    elif sample_id == "B0193":
        tasks[0]["entities"]["analysis_criteria"] = ["BAGGAGE"]
    elif sample_id == "B0201":
        tasks[0] = {"intent": AN, "query_context": tasks[0]["query_context"],
                    "entities": {"compare_airlines": ["VN", "VJ"], "analysis_criteria": ["FLEXIBILITY"]}}
    elif sample_id == "B0148":
        tasks[2]["entities"] = {"topic_keyword": "hành lý xách tay"}
    elif sample_id == "B0226":
        tasks[0]["entities"]["topic_keyword"] = "vé 0 đồng Đà Nẵng Đà Lạt"
    elif sample_id == "VF0034":
        tasks = [{"intent": SF, "query_context": "minh can tim ve cho ngay m2 t6 nay tu hn vao sg ban nha. t di chuyen "
                                                 "cua VNA hoac Vj cung ok a",
                  "entities": {"origin": "HAN", "destination": "SGN", "departure_date": "02/06",
                               "preferred_airlines": ["VN", "VJ"]}}]
    elif sample_id == "VF0054":
        for task, context in zip(tasks, ["b xem vé sg hn hnay bn tiền dc k",
                                         "tiện thể check xem vna có km gì cho học sinh r",
                                         "m hỏi xíu về ksan gần sân bay nha"]):
            task["query_context"] = context
    elif sample_id in POLICY_TOPIC_FIXES:
        policy = next(task for task in tasks if task["intent"] == PQ)
        policy.setdefault("entities", {})["topic_keyword"] = POLICY_TOPIC_FIXES[sample_id]
    elif sample_id == "VF0118":
        tasks[1]["entities"] = {"topic_keyword": "xe đẩy em bé"}
    # B0177: gộp "cho 2 vé" vào task 1 = quy ước h (label_conventions.rule_h) — không sửa tay
    return tasks


# quy ước b: hai nhãn khớp nhưng cùng bỏ trống topic_keyword của policy → điền (chủ đề rõ trong câu)
POLICY_TOPIC_FIXES = {"VF0039": "suất ăn nóng", "VF0040": "chọn chỗ ngồi", "VF0116": "phụ nữ mang thai"}
AGREED_FIXES = ("B0075", "B0211", "B0148", "B0226", *POLICY_TOPIC_FIXES)       # hai nhãn khớp nhưng sai


def main() -> None:
    dataset_utils.setup_console()
    summary = {}
    for split in ("train", "val"):
        summary[split] = review_split(split)
    write_summary(summary)
    for split, info in summary.items():
        print(f"{split}: {info['final']} câu · bỏ {info['dropped']} · quy ước đã sửa {dict(info['conventions'])} · "
              f"còn lỗi kiểm {len(info['errors'])} · cờ {len(info['flags'])}")
        for sample_id, problems in info["errors"].items():
            print(f"  ⚠ {sample_id}: {problems}")
        for flag in info["flags"]:
            print(f"  cờ {flag}")


def review_split(split: str) -> dict:
    store = write_free_form_samples.Store(split)
    accepted = {row["id"]: row for row in json.loads((store.dir / "accepted.json").read_text(encoding="utf-8"))}
    terra = store.latest("label_terra")
    written = store.latest("written")
    stats = json.loads((store.dir / "judge_stats.json").read_text(encoding="utf-8"))
    disagree = {sample_id for sample_id, row in accepted.items() if row["label_source"].startswith("gemini (Terra")}
    decided = decisions(split)
    dropped_agreed = {sample_id for sample_id, choice in decided.items() if choice == "drop"}   # vd B0077: khớp nhưng câu lỗi
    missing = disagree - set(decided)
    extra = set(decided) - disagree - set(AGREED_FIXES) - set(RULES_FALSE_POSITIVE) - dropped_agreed
    assert not missing and not extra, (split, sorted(missing), sorted(extra))
    rows = dict(accepted)
    rows.update(rescued_rows(split, store))
    final, conventions, flags, choices = [], Counter(), [], Counter()
    for sample_id, row in sorted(rows.items()):
        choice = decided.get(sample_id, "gemini")
        if sample_id in disagree:
            choices[choice] += 1
        if choice == "drop":
            continue
        tasks = row["expected_output"]["tasks"]
        if choice == "terra":
            tasks = copy.deepcopy(terra[sample_id]["expected_output"]["tasks"])
        if choice == "fixed" or sample_id in AGREED_FIXES:
            tasks = fix_tasks(sample_id, tasks, (terra.get(sample_id, {}).get("expected_output") or {}).get("tasks"))
        result = label_conventions.apply_all({**row, "expected_output": {"tasks": tasks}})
        conventions.update(result.applied)
        flags += [f"{sample_id}: {flag}" for flag in result.flagged]
        new_row = rebuild(row, written[sample_id], result.tasks)
        new_row["review"] = {"choice": choice if sample_id in disagree else "khớp",
                             "agreed_fix": sample_id in AGREED_FIXES, "conventions": result.applied}
        final.append(new_row)
    errors = validate(final)
    dataset_utils.write_json(store.dir / "reviewed.json", final)
    return {"specs": stats["specs"], "agree": stats["agree"], "disagree": len(disagree), "choices": choices,
            "dropped": stats["dropped"] - len([i for i in RULES_FALSE_POSITIVE if i in rows])
            + sum(1 for choice in decided.values() if choice == "drop"),
            "final": len(final), "conventions": conventions, "flags": flags, "errors": errors}


def decisions(split: str) -> dict[str, str]:
    if split == "train":
        return {**{i: "gemini" for i in TRAIN_GEMINI}, **{i: "fixed" for i in TRAIN_FIXED},
                **{i: "drop" for i in TRAIN_DROP}}
    return {**{i: "gemini" for i in VAL_GEMINI}, **{i: "terra" for i in VAL_TERRA}, **{i: "fixed" for i in VAL_FIXED}}


def rescued_rows(split: str, store) -> dict[str, dict]:
    """Câu bị bỏ chỉ vì label_rules báo nhầm → dựng lại dòng từ nhãn Gemini cuối cùng."""
    specs = {spec["id"]: spec for spec in write_free_form_samples.build_specs(split, SPLIT_SIZE[split])}
    gemini, written = store.latest("label_gemini"), store.latest("written")
    rows = {}
    for sample_id in RULES_FALSE_POSITIVE:
        if sample_id in specs and gemini.get(sample_id, {}).get("expected_output"):
            row = write_free_form_samples.golden_row(specs[sample_id], written[sample_id], gemini[sample_id]["expected_output"])
            rows[sample_id] = {**row, "label_source": "gemini (rules_v4 báo nhầm — duyệt nhận)"}
    return rows


def rebuild(row: dict, written: dict, tasks: list[dict]) -> dict:
    """Dựng lại dòng golden (query_context_accented cắt lại theo query_context mới)."""
    cell = {key: value for key, value in row.items()
            if key not in ("user_message", "expected_output", "query_context_accented", "review")}
    return build_golden_test_set.golden_row(cell, written["user_message"], written["message_accented"], {"tasks": tasks})


def validate(rows: list[dict]) -> dict[str, list[str]]:
    errors = {}
    for row in rows:
        problems = build_golden_test_set.label_errors(row)
        if row["id"] in RULES_FALSE_POSITIVE:
            problems = [problem for problem in problems if "tuổi" not in problem and "need_age" not in problem]
        problems += [f"không nguyên văn: {task['query_context']}" for task in row["expected_output"]["tasks"]
                     if task["query_context"] not in row["user_message"]]
        if problems:
            errors[row["id"]] = problems
    return errors


def write_summary(summary: dict) -> None:
    lines = ["# Duyệt câu viết tự do (train B, val tự do) — tóm tắt cho chương", "",
             "Nhãn chính gemini-3.1-pro-preview + training_label_prompt; đối chiếu gpt-5.6-terra (reasoning low) cùng prompt. "
             "Khớp (frame + state, query_context sau bỏ dấu) → nhận; lệch → người duyệt chọn Gemini / Terra / sửa / bỏ. "
             "Sau duyệt áp quy ước a–k bằng code cho mọi câu (conventions_v4.py).", ""]
    for split, info in summary.items():
        name = "Train B" if split == "train" else "Val tự do"
        total_disagree = sum(info["choices"].values())
        rate = info["agree"] / info["specs"]
        lines += [f"## {name}", "",
                  f"- Câu viết: {info['specs']} · hai nhãn khớp: {info['agree']} ({rate:.1%}) · lệch: {info['disagree']}",
                  "- Duyệt câu lệch: " + ", ".join(f"{choice} {count} ({count / total_disagree:.0%})"
                                                     for choice, count in info["choices"].most_common()),
                  f"- Bỏ (tổng, gồm nhãn lỗi sau 3 lần + duyệt bỏ): {info['dropped']} · còn lại: {info['final']}",
                  f"- Quy ước sửa bằng code (số câu): {dict(info['conventions'])}",
                  f"- Còn lỗi check_test / rules_v4: {len(info['errors'])} · cờ chỉ báo: {len(info['flags'])}", ""]
        lines += [f"  - {flag}" for flag in info["flags"]]
        lines.append("")
    (golden_and_training_paths.V4_DATA / "free_review_summary.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
