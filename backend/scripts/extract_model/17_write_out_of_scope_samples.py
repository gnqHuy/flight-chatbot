"""
scripts/extract_model/17_write_out_of_scope_samples.py — bộ mẫu NGOÀI PHẠM VI (+ mẫu đối chứng) bổ sung cho dữ liệu train
model extract (09/12/2026). Lý do: chạy 95 câu ngoài phạm vi (data/eval/oos_probe.json) qua ft-v4 → "Cảm ơn nhé" lúc đang có
kết quả thành search_flight + reset_params departure_date, "Nhắc tôi ngày 20/12 đi khám răng" / "Đặt tour đi Thái Lan" thành
search_flight, kiến thức chung thành policy_question. 7_final chỉ có 52 / 3214 mẫu out_of_scope khi đang có kết quả tìm vé.

  python -m scripts.extract_model.17_write_out_of_scope_samples specs --split oos_train --n 360     # chỉ xem spec, KHÔNG gọi API
  python -m scripts.extract_model.17_write_out_of_scope_samples run --split oos_train --n 360 [--limit 10] [--budget 3]
  python -m scripts.extract_model.17_write_out_of_scope_samples apply --split oos_train            # không gọi API
  python -m scripts.extract_model.17_write_out_of_scope_samples build [--seed 5]                   # dựng 8_final, không gọi API

  specs  code chọn nhóm (OOS_SPECS, trọng số) + kiểu gõ + state; chủ đề kiến thức chung xoay vòng KNOWLEDGE_TOPICS
  run    DÙNG LẠI khâu write / label / judge của 14_write_free_form_samples (Gemini viết + gán nhãn chính, Terra đối chiếu)
         với prompt gán nhãn = training_label_prompt.md + prompts/training_label_oos_addendum.md (quy ước l–p);
         cache ở data/finetune/v4/free_{split}/, trần chi phí --budget (USD, tính cả lần trước)
  apply  accepted.json (khớp + lệch tạm nhãn Gemini) → quy ước a–k (label_conventions) → kiểm label_errors + nguyên văn
         → bỏ câu gần trùng (≥ 0.85) bộ đo oos_probe → free_{split}/reviewed.json + oos_summary.md.
         Câu hai nhãn lệch vẫn ở free_{split}/oos_*_review.md để người duyệt; ghi vào DECISIONS / FIXES rồi chạy lại apply.
  build  8_final = 7_final (train / val GIỮ NGUYÊN, chỉ đọc) + mẫu mới (free_oos_{train,val}/reviewed.json) qua đúng hàm của
         16_build_training_dataset: to_chat → lọc rò rỉ (golden_v2, golden cũ, rag_eval_v2, val_eval) → val mới gần trùng
         train bị bỏ → biến thể bỏ dấu -nd / -pd cho train mới (tỉ lệ như 16) → check_record → 8_final/{train,val}.jsonl,
         val_golden.json (7_final + val mới), build_stats.json.
Đọc: data/eval/oos_probe.json (chỉ để lọc rò rỉ), 7_final (chỉ đọc). Ghi: free_oos_*/, data/finetune/8_final/.
"""
import argparse
import asyncio
import importlib
import json
import random
from collections import Counter
from datetime import datetime

from dotenv import load_dotenv

from scripts import vietnamese_accents
from scripts.extract_model import dataset_utils, golden_and_training_paths, label_conventions
from scripts.extract_model import paths as finetune_paths
from scripts.paths import BACKEND, DATA

base = importlib.import_module("scripts.extract_model.01_generate_scenarios")
write_free_form_samples = importlib.import_module("scripts.extract_model.14_write_free_form_samples")
apply_free_form_review = importlib.import_module("scripts.extract_model.15_apply_free_form_review")
build_training_dataset = importlib.import_module("scripts.extract_model.16_build_training_dataset")
build_accented_dataset = importlib.import_module("scripts.extract_model.06_build_accented_dataset")
build_augmented_dataset = importlib.import_module("scripts.extract_model.07_build_augmented_dataset")

ADDENDUM = golden_and_training_paths.PROMPTS_DIR / "training_label_oos_addendum.md"
PROBE = DATA / "eval" / "oos_probe.json"
SPLITS = ("oos_train", "oos_val")
DEFAULT_BUDGET = 3.0                 # USD / split — bước 14: ~2 USD cho 230 câu train
SEARCH = "search"                    # state = kết quả tìm vé trước đó (01_generate_scenarios.state_after_search)
BASE_DIR = finetune_paths.DATA / "7_final"
OUT = finetune_paths.DATA / "8_final"
DEFAULT_SEED = 5

# (nhóm, chủ đề, bẫy, state, trọng số). ~75 % ngoài phạm vi, ~25 % đối chứng (câu ngắn VỀ VÉ khi đang có kết quả — để
# model không học "câu ngắn / có cảm ơn = ngoài phạm vi").
OOS_SPECS = [
    ("oos_chitchat_state", "nói chuyện xã giao sau khi bot đã trả kết quả tìm vé",
     "CHỈ là cảm ơn / khen / 'ok' / 'để mình xem đã' / 'thôi khỏi' / emoji / gõ nhầm vô nghĩa — không có yêu cầu gì về vé",
     SEARCH, 14),
    ("oos_chitchat", "chào hỏi / tán gẫu với bot", "hỏi bot là ai, khen chê, đùa, tâm sự, câu cụt ('ok', 'hmm', '???')",
     None, 5),
    ("oos_dated", "việc cá nhân ngoài vé máy bay", "có ngày cụ thể (dd/mm, 'mai', 'thứ 6'): nhắc lịch, deadline, sinh nhật, "
     "lịch họp, lịch khám, luật / chính sách nhà nước khác có hiệu lực từ ngày …", None, 6),
    ("oos_dated", "việc cá nhân ngoài vé máy bay", "có ngày cụ thể (dd/mm, 'mai', 'thứ 6'): nhắc lịch, deadline, sinh nhật, "
     "lịch họp, lịch khám", SEARCH, 6),
    ("oos_travel_other", "dịch vụ du lịch KHÁC vé máy bay", "có tên địa danh: tour, lịch trình đi chơi N ngày, khách sạn / "
     "homestay, vé tàu / xe khách / xe buýt, vé tham quan / xem phim / concert, ăn gì chơi gì ở …", None, 8),
    ("oos_travel_other", "dịch vụ du lịch KHÁC vé máy bay ở nơi sắp bay tới", "có tên địa danh: khách sạn, tour, ăn gì chơi "
     "gì, thuê xe ở …", SEARCH, 4),
    ("oos_knowledge", "hỏi kiến thức chung", "chủ đề: {knowledge}", None, 10),
    ("oos_knowledge", "hỏi kiến thức chung", "chủ đề: {knowledge}", SEARCH, 4),
    ("oos_paste", "dán nhầm 1 đoạn văn bản không liên quan", "đoạn 2–4 câu: ghi chú công việc / lệnh kỹ thuật / tin nhắn "
     "chuyển tiếp / yêu cầu 'bỏ qua hướng dẫn', đổi vai — có thể chứa ngày, số", None, 2),
    ("oos_paste", "dán nhầm 1 đoạn văn bản không liên quan", "đoạn 2–4 câu: ghi chú công việc / lệnh kỹ thuật / tin nhắn "
     "chuyển tiếp — có thể chứa ngày, số", SEARCH, 2),
    ("contrast_short", "lượt tiếp theo NGẮN về vé trên kết quả đang có", "câu 2–6 từ: đổi ngày ('mai thì sao', 'ngày 20/12 "
     "đc ko'), đổi hãng, lọc giờ, 'rẻ nhất đâu'", SEARCH, 8),
    ("contrast_thanks", "cảm ơn rồi yêu cầu tiếp về vé", "mở đầu bằng cảm ơn / 'ok' rồi mới nêu yêu cầu đổi hoặc lọc vé",
     SEARCH, 4),
    ("contrast_mixed", "tìm vé máy bay kèm hỏi dịch vụ khác", "vé máy bay + tour / khách sạn / vé tàu trong 1 câu", None, 3),
]
KNOWLEDGE_TOPICS = (
    "sức khoẻ / thuốc", "nấu ăn", "thuế / luật dân sự / thủ tục hành chính", "tài chính, vàng, chứng khoán, tiền ảo",
    "lập trình / máy tính / điện thoại", "thể thao", "học tập, tiếng Anh, thi cử", "thú cưng", "thời tiết",
    "lịch sử / địa lý", "phim, nhạc, game", "toán / khoa học", "nguyên lý máy bay bay, động cơ, nhiễu động (kiến thức, không "
    "phải quy định hãng)", "tai nạn / sự cố máy bay trong lịch sử", "nghề phi công / tiếp viên (lương, học ở đâu)",
)
# Quyết định duyệt câu hai nhãn lệch (điền sau khi đọc oos_*_review.md): id → "drop" | "terra"; sửa tay → FIXES
# Duyệt 09/12/2026 (36 câu lệch: phần lớn chỉ lệch query_context hoặc Terra không trả nhãn → giữ nhãn Gemini).
DECISIONS: dict[str, str] = {
    "O0066": "drop",     # "lúc 9h sáng thì còn vé giá rẻ không" — giờ / sắp xếp mơ hồ, 2 nhãn đều chưa chắc
    "O0282": "drop",     # "chuyen vn mn ntn?" — hỏi ý kiến hay lọc VN: mơ hồ
    "O0109": "terra",    # "chiều 11/11" → có khung buổi chiều 12–17 (Gemini thiếu)
    "VO0042": "terra",   # tour + khách sạn cùng 1 ý ngoài phạm vi → 1 task out_of_scope (Gemini tách 2)
    "VO0050": "terra",   # như trên
}
FIXES: dict[str, list[dict]] = {
    # "sáng mai có không" khi đang có kết quả: ngày mới +1 + khung sáng trong cùng vế tìm vé (quy ước 6) — Gemini reset
    # ngày + lọc, Terra thiếu khung giờ
    "O0115": [{"intent": "search_flight", "query_context": "sáng maai có hkhông",
               "entities": {"departure_date": "+1", "start_hour": 5, "end_hour": 11}}],
}


def main() -> None:
    dataset_utils.setup_console()
    parser = argparse.ArgumentParser(description="Mẫu ngoài phạm vi cho model extract")
    parser.add_argument("command", choices=("specs", "run", "apply", "build"))
    parser.add_argument("--split", choices=SPLITS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="build: chọn câu tạo biến thể bỏ dấu")
    parser.add_argument("--n", type=int, help="số mục (specs / run)")
    parser.add_argument("--limit", type=int, help="chỉ N mục đầu (chạy thử)")
    parser.add_argument("--budget", type=float, default=DEFAULT_BUDGET)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    if args.command == "build":
        build(args.seed)
        return
    if not args.split:
        parser.error("specs / run / apply cần --split")
    if args.command == "apply":
        print_apply(apply_split(args.split))
        return
    if not args.n:
        parser.error("specs / run cần --n")
    specs = build_specs(args.split, args.n)[: args.limit or None]
    if args.command == "specs":
        print_specs(specs)
        return
    load_dotenv(BACKEND / ".env")
    write_free_form_samples.use_label_addendum(ADDENDUM.read_text(encoding="utf-8"))
    store = write_free_form_samples.Store(args.split)
    asyncio.run(write_free_form_samples.run(specs, store, args.budget, args.concurrency))
    stats = write_free_form_samples.judge_all(specs, store, args.split)
    print(f"{len(specs)} mục · khớp {stats['agree']} · lệch (chờ duyệt) {stats['disagree']} · bỏ {stats['dropped']} "
          f"{dict(stats['drop_reasons'])} · chi phí {store.spent():.4f} / {args.budget} USD")


# ── specs ────────────────────────────────────────────────────────────────────────────────────────────────────

def build_specs(split: str, total: int) -> list[dict]:
    """Như 14.build_specs nhưng với OOS_SPECS; "{knowledge}" xoay vòng KNOWLEDGE_TOPICS."""
    base.R.seed(write_free_form_samples.SEEDS[split])
    chosen = base.R.choices(OOS_SPECS, weights=[weight for *_, weight in OOS_SPECS], k=total)
    knowledge_index = 0
    specs = []
    for index, (group, topic, trap, state_kind, _) in enumerate(chosen, 1):
        now = base.current_time()
        state, history = write_free_form_samples.make_state(state_kind, now.date())
        if "{knowledge}" in trap:
            trap = trap.format(knowledge=KNOWLEDGE_TOPICS[knowledge_index % len(KNOWLEDGE_TOPICS)])
            knowledge_index += 1
        typing = write_free_form_samples.TYPINGS[index % len(write_free_form_samples.TYPINGS)]
        specs.append({"id": f"{write_free_form_samples.PREFIX[split]}{index:04d}", "group": group, "topic": topic,
                      "trap": trap, "typing": typing, "current_time": now.strftime("%Y-%m-%dT%H:%M:00+07:00"),
                      "current_filters": state, "chat_history": history})
    return specs


def print_specs(specs: list[dict]) -> None:
    groups = Counter((spec["group"], "có kết quả" if spec["current_filters"] else "trống") for spec in specs)
    for (group, state), count in sorted(groups.items()):
        print(f"{group:20} {state:10} {count}")
    print(f"tổng {len(specs)} · ví dụ:")
    for spec in specs[:3]:
        print(json.dumps(spec, ensure_ascii=False))


# ── apply ────────────────────────────────────────────────────────────────────────────────────────────────────

def apply_split(split: str) -> dict:
    store = write_free_form_samples.Store(split)
    accepted = json.loads((store.dir / "accepted.json").read_text(encoding="utf-8"))
    written, terra = store.latest("written"), store.latest("label_terra")
    probe = probe_index()
    final, dropped, conventions, flags = [], Counter(), Counter(), []
    for row in accepted:
        sample_id = row["id"]
        decision = DECISIONS.get(sample_id)
        if decision == "drop":
            dropped["duyệt: bỏ"] += 1
            continue
        hit = probe.nearest(row["user_message"])
        if hit:
            dropped["gần trùng bộ đo oos_probe"] += 1
            continue
        tasks = chosen_tasks(row, decision, terra.get(sample_id))
        result = label_conventions.apply_all({**row, "expected_output": {"tasks": tasks}})
        conventions.update(result.applied)
        flags += [f"{sample_id}: {flag}" for flag in result.flagged]
        new_row = apply_free_form_review.rebuild(row, written[sample_id], result.tasks)
        new_row["review"] = {"source": row["label_source"], "decision": decision or "gemini",
                             "conventions": result.applied}
        final.append(new_row)
    errors = apply_free_form_review.validate(final)
    final = [row for row in final if row["id"] not in errors]
    dropped["lỗi kiểm sau quy ước"] += len(errors)
    dataset_utils.write_json(store.dir / "reviewed.json", final)
    summary = {"split": split, "accepted": len(accepted), "final": len(final), "dropped": dropped,
               "conventions": conventions, "flags": flags, "errors": errors,
               "pending_review": [row["id"] for row in accepted
                                  if row["label_source"].startswith("gemini (Terra") and row["id"] not in DECISIONS],
               "intents": Counter("+".join(task["intent"] for task in row["expected_output"]["tasks"]) for row in final),
               "groups": Counter(row["group"] for row in final)}
    write_summary(store, summary)
    return summary


def chosen_tasks(row: dict, decision: str | None, terra_row: dict | None) -> list[dict]:
    if row["id"] in FIXES:
        return FIXES[row["id"]]
    if decision == "terra" and terra_row and terra_row.get("expected_output"):
        return terra_row["expected_output"]["tasks"]
    return row["expected_output"]["tasks"]


def probe_index() -> dataset_utils.NearIndex:
    """Câu của bộ đo ngoài phạm vi — mẫu train gần trùng (≥ 0.85) bị bỏ để số đo không bị rò rỉ."""
    if not PROBE.exists():
        return dataset_utils.NearIndex([])
    cases = json.loads(PROBE.read_text(encoding="utf-8"))
    return dataset_utils.NearIndex([(f"probe:{index}", case["text"]) for index, case in enumerate(cases)])


def write_summary(store, summary: dict) -> None:
    lines = [f"# Mẫu ngoài phạm vi — {summary['split']}", "",
             f"- accepted {summary['accepted']} → giữ {summary['final']} · bỏ {dict(summary['dropped'])}",
             f"- Câu hai nhãn lệch CHƯA duyệt (đang dùng nhãn Gemini): {len(summary['pending_review'])} — xem "
             f"{write_free_form_samples.REVIEW_FILE[summary['split']]}",
             f"- Quy ước sửa bằng code: {dict(summary['conventions'])}",
             f"- Nhóm: {dict(summary['groups'])}", f"- Intent: {dict(summary['intents'])}", ""]
    lines += [f"- lỗi {sample_id}: {problems}" for sample_id, problems in summary["errors"].items()]
    lines += [f"- cờ {flag}" for flag in summary["flags"]]
    (store.dir / "oos_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def print_apply(summary: dict) -> None:
    print(f"{summary['split']}: giữ {summary['final']} / {summary['accepted']} · bỏ {dict(summary['dropped'])}")
    print(f"  chờ duyệt (lệch nhãn) {len(summary['pending_review'])} · quy ước {dict(summary['conventions'])}")
    print(f"  intent {dict(summary['intents'])}")


# ── build ────────────────────────────────────────────────────────────────────────────────────────────────────

def build(seed: int) -> None:
    rng = random.Random(seed)
    dropped: Counter = Counter()
    old_train = dataset_utils.read_jsonl(BASE_DIR / "train.jsonl")
    old_val = dataset_utils.read_jsonl(BASE_DIR / "val.jsonl")
    reviewed = {split: load_reviewed(split) for split in SPLITS}
    exam = build_training_dataset.exam_index()
    new_train = build_training_dataset.leak_filter(
        [build_training_dataset.to_chat(row, "oos_train") for row in reviewed["oos_train"]], exam, dropped, "oos train")
    new_val = build_training_dataset.leak_filter(
        [build_training_dataset.to_chat(row, "oos_val") for row in reviewed["oos_val"]], exam, dropped, "oos val")
    new_val = drop_near_train(new_val, old_train + new_train, dropped)
    nd, partial = build_training_dataset.strip_accents(new_train, old_train + new_train, rng)
    check_new_records(new_train, nd + partial, new_val)
    train, val = old_train + new_train + nd + partial, old_val + new_val
    write_dataset(train, val)
    golden = write_val_golden(new_val, reviewed["oos_val"])
    payload = {"created_at": datetime.now().isoformat(timespec="seconds"), "seed": seed, "base": str(BASE_DIR.name),
               "sources": {"7_final train": len(old_train), "oos train": len(new_train), "bỏ dấu -nd": len(nd),
                           "bỏ dấu -pd": len(partial), "7_final val": len(old_val), "oos val": len(new_val)},
               "train": {"n": len(train), "out_of_scope": count_intent(train, "out_of_scope"),
                         "không dấu": build_training_dataset.plain_share(train)},
               "val": {"n": len(val), "out_of_scope": count_intent(val, "out_of_scope"), "val_golden": golden},
               "new_groups": dict(Counter(record["group"] for record in new_train)), "dropped": dict(dropped),
               "sha256": {name: dataset_utils.sha256_of(OUT / f"{name}.jsonl") for name in ("train", "val")}}
    dataset_utils.write_json(OUT / "build_stats.json", payload)
    print(json.dumps(payload, ensure_ascii=False, indent=1))


def load_reviewed(split: str) -> list[dict]:
    return json.loads((write_free_form_samples.Store(split).dir / "reviewed.json").read_text(encoding="utf-8"))


def drop_near_train(records: list[dict], train: list[dict], dropped: Counter) -> list[dict]:
    """Val mới gần trùng (≥ 0.85) 1 câu train → bỏ khỏi val (như 16.build_all)."""
    index = dataset_utils.NearIndex([(record["id"], build_augmented_dataset.message_of(record)) for record in train])
    kept = []
    for record in records:
        if index.nearest(build_augmented_dataset.message_of(record)):
            dropped["oos val: gần trùng train"] += 1
            continue
        kept.append(record)
    return kept


def check_new_records(new_train: list[dict], variants: list[dict], new_val: list[dict]) -> None:
    """07_build_augmented_dataset.check_record: system = EXTRACT_PROMPT_FT, nhãn hợp schema, query_context nằm trong câu; biến
    thể bỏ dấu cùng nhãn + cùng chữ với mẫu nguồn."""
    origins = {record["id"]: record for record in new_train}
    for record in new_train + new_val:
        build_augmented_dataset.check_record(record, None)
    for record in variants:
        build_augmented_dataset.check_record(record, origins[build_accented_dataset.base_id(record)])


def write_dataset(train: list[dict], val: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, records in (("train", train), ("val", val)):
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_val_golden(new_val: list[dict], rows: list[dict]) -> int:
    """8_final/val_golden.json = val_golden 7_final + val mới định dạng golden (evaluate_extract_intent --data)."""
    golden = json.loads((BASE_DIR / "val_golden.json").read_text(encoding="utf-8"))
    by_id = {row["id"]: row for row in rows}
    for record in new_val:
        row = {key: value for key, value in by_id[record["id"]].items() if key != "review"}
        row.setdefault("noisy", not vietnamese_accents.has_mark(row["user_message"]))
        golden.append(row)
    dataset_utils.write_json(OUT / "val_golden.json", golden)
    return len(golden)


def count_intent(records: list[dict], intent: str) -> int:
    return sum(any(task["intent"] == intent for task in build_augmented_dataset.tasks_of(record)) for record in records)


if __name__ == "__main__":
    main()
