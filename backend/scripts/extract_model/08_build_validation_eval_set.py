"""
scripts/extract_model/08_build_validation_eval_set.py — dựng bộ ĐO val_eval từ val của 5_final (không dùng để train).

    python -m scripts.extract_model.08_build_validation_eval_set [--share 0.3] [--seed 7]

val_eval = mọi mẫu val 5_final + bản BỎ HẾT DẤU (id "<id>-ev") của ~share số mẫu gõ có dấu chưa có bản -nd. Định dạng như
dev.json để evaluate_extract_intent --data chấm được: current_time / current_filters / chat_history lấy từ nguồn gốc (3_verified, dev.json),
user_message + expected_output lấy từ 5_final (query_context đã có dấu). Mỗi mẫu kiểm: phần user evaluate_extract_intent dựng lại
TRÙNG TỪNG KÝ TỰ phần user trong 5_final (bản -ev: trùng sau khi thay user_message) → sai 1 mẫu thì dừng, không ghi.
Trường thêm: variant (base | nd | pd | ev), accented (user_message có dấu), noisy (= không dấu, để eval tách nhóm).
Đọc: 5_final/val.jsonl, 3_verified/verified.jsonl, data/eval/dev.json. Ghi: data/finetune/val_eval/val_eval.json.
Không gọi API, không DB.
"""
import importlib
import argparse
import json
import random
import sys

from scripts import vietnamese_accents
from scripts.evaluation import evaluate_extract_intent
from scripts.extract_model import paths
label_accented_queries = importlib.import_module("scripts.extract_model.05_label_accented_queries")
build_accented_dataset = importlib.import_module("scripts.extract_model.06_build_accented_dataset")

OUT_PATH = paths.VAL_EVAL
DEFAULT_SHARE = 0.3
DEFAULT_SEED = 7
EVAL_SUFFIX = "-ev"
SOURCE_KEYS = ("current_time", "current_filters", "chat_history")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Dựng val_eval (đo, không train) từ val 5_final")
    parser.add_argument("--share", type=float, default=DEFAULT_SHARE, help="tỉ lệ mẫu có dấu sinh bản bỏ hết dấu")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    records = label_accented_queries.read_jsonl(paths.V2_VAL)
    sources = source_rows()
    rows = [to_row(record, sources[build_accented_dataset.base_id(record)]) for record in records]
    rows += stripped_rows(rows, records, args.share, random.Random(args.seed))
    for row, record in zip(rows, records + [None] * len(rows)):
        check_row(row, record)
    paths.ensure_parent(OUT_PATH).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = {variant: sum(row["variant"] == variant for row in rows) for variant in ("base", "nd", "pd", "ev")}
    plain = sum(not row["accented"] for row in rows)
    print(f"val_eval: {len(rows)} mẫu {counts}; không dấu {plain} ({plain / len(rows):.0%}) → {paths.short(OUT_PATH)}")
    return 0


def source_rows() -> dict[str, dict]:
    rows = {row["id"]: row for row in label_accented_queries.read_jsonl(paths.VERIFIED)}
    rows.update({row["id"]: row for row in json.loads(paths.EVAL_DEV.read_text(encoding="utf-8"))})
    return rows


def to_row(record: dict, source: dict) -> dict:
    message = label_accented_queries.message_of(record)
    variant = record["id"].rpartition("-")[2] if record["id"] != build_accented_dataset.base_id(record) else "base"
    return {"id": record["id"], "group": record["group"], "variant": variant,
            "accented": vietnamese_accents.has_mark(message), "noisy": not vietnamese_accents.has_mark(message),
            **{key: source.get(key) for key in SOURCE_KEYS}, "user_message": message,
            "expected_output": json.loads(record["messages"][2]["content"])}


def stripped_rows(rows: list[dict], records: list[dict], share: float, rng: random.Random) -> list[dict]:
    """Bản bỏ hết dấu của ~share mẫu gốc có dấu (bỏ mẫu đã có bản -nd trong val — tránh đo trùng)."""
    has_nd = {build_accented_dataset.base_id(row) for row in rows if row["variant"] == "nd"}
    candidates = [row for row in rows if row["variant"] == "base" and row["accented"] and row["id"] not in has_nd]
    picked = rng.sample(candidates, round(len(candidates) * share))
    out = []
    for row in sorted(picked, key=lambda item: item["id"]):
        plain = vietnamese_accents.strip_marks(vietnamese_accents.nfc(row["user_message"]))
        out.append({**row, "id": row["id"] + EVAL_SUFFIX, "variant": "ev", "accented": False, "noisy": True,
                    "user_message": plain})
    return out


def check_row(row: dict, record: dict | None) -> None:
    """Phần user evaluate_extract_intent dựng == phần user lúc train (bản -ev: chỉ khác user_message)."""
    sample = evaluate_extract_intent._sample(row)
    rebuilt = evaluate_extract_intent.user_text(sample)
    if record is not None:
        assert rebuilt == record["messages"][1]["content"], f"{row['id']}: phần user lệch 5_final"
    else:
        assert rebuilt.endswith(f"<user_message>{row['user_message']}</user_message>"), row["id"]
    for task in row["expected_output"]["tasks"]:
        assert vietnamese_accents.fold(task["query_context"]) in vietnamese_accents.fold(row["user_message"]), row["id"]


if __name__ == "__main__":
    sys.exit(main())
