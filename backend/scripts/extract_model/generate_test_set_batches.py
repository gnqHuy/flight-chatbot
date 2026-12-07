"""
scripts/extract_model/generate_test_set_batches.py — sinh bộ test bằng LLM web (ChatGPT / Claude — KHÔNG dùng model đã sinh train).
Đường dẫn ở paths.py (data/finetune/test/).
  python -m scripts.extract_model.generate_test_set_batches split [--size 25]
       → data/finetune/test/in/batch_01.txt ... (dán: scripts/extract_model/prompts/test_set_generation_prompt.md + nội dung lô)
  (dán câu trả lời của LLM vào data/finetune/test/out/batch_01.txt, cùng tên)
  python -m scripts.extract_model.generate_test_set_batches merge
       → điền vào data/finetune/test/golden_test.json (giữ nguyên ô chưa có kết quả), in ô có "note"
Sau đó: python -m scripts.extract_model.check_golden_test và đọc lại TỪNG câu.
"""
import argparse
import json
import re

from scripts.extract_model import paths

SKEL, OUTF = paths.TEST_SKELETON, paths.GOLDEN_TEST
IN, OUT = paths.TEST_IN, paths.TEST_OUT
KEYS = ("id", "group", "requirement", "noisy", "current_time", "current_filters", "chat_history")


def split(size=25):
    rows = json.loads((OUTF if OUTF.exists() else SKEL).read_text(encoding="utf-8"))
    todo = [{k: r[k] for k in KEYS} for r in rows if not r["user_message"].strip()]
    paths.ensure_dir(IN); paths.ensure_dir(OUT)
    for k in range(0, len(todo), size):
        (IN / f"batch_{k // size + 1:02d}.txt").write_text(json.dumps(todo[k:k + size], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(todo)} ô chưa điền → {-(-len(todo) // size)} lô trong {IN}/")


def merge():
    rows = json.loads((OUTF if OUTF.exists() else SKEL).read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in rows}
    filled, notes = 0, []
    for f in sorted(OUT.glob("batch_*.txt")):
        text = f.read_text(encoding="utf-8")
        m = re.search(r"\[.*\]", text, re.S)
        try:
            items = json.loads(m.group(0)) if m else []
        except json.JSONDecodeError as e:
            print(f"{f.name}: JSON lỗi ({e}) — dán lại lô này"); continue
        for it in items:
            r = by_id.get(it.get("id"))
            if not r or not it.get("user_message"):
                continue
            r["user_message"], r["expected_output"] = it["user_message"], it.get("expected_output", {"tasks": []})
            if it.get("note"):
                r["note"] = it["note"]; notes.append(f"{r['id']}: {it['note']}")
            filled += 1
    OUTF.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Điền {filled} ô → {OUTF}. Còn trống: {sum(not r['user_message'].strip() for r in rows)}")
    if notes:
        print("Ô LLM không chắc (kiểm tra kỹ):\n  " + "\n  ".join(notes))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=f"Chia lô bộ test cho LLM web ({paths.short(IN)}) / ghép câu trả lời ({paths.short(OUT)}) vào {OUTF.name}")
    ap.add_argument("cmd", choices=["split", "merge"])
    ap.add_argument("--size", type=int, default=25)
    a = ap.parse_args()
    split(a.size) if a.cmd == "split" else merge()