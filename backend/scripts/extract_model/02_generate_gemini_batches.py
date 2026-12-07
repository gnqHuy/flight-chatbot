"""
scripts/extract_model/02_generate_gemini_batches.py — bước 2: sinh câu bằng Gemini (giao diện web, không cần API).

  1) Chia lô:   python -m scripts.extract_model.02_generate_gemini_batches split --size 50
       → data/finetune/2_gemini/in/batch_001.txt ... (mỗi file: dán nguyên vào Gem "Realize vé máy bay")
  2) Dán câu trả lời của Gemini vào data/finetune/2_gemini/out/batch_001.txt (cùng tên file).
  3) Ghép:      python -m scripts.extract_model.02_generate_gemini_batches merge
       → data/finetune/2_gemini/realized.jsonl (định dạng realize.py) + in lô nào thiếu id / dòng lỗi để dán lại.
"""
import argparse
import json

from scripts.extract_model import paths

IN, OUT = paths.GEMINI_IN, paths.GEMINI_OUT


def compact(s: dict) -> dict:
    """Chỉ gửi những gì cần để viết câu (không gửi nhãn)."""
    item = {"id": s["id"], "style": s["style"],
            "parts": [{"brief": p["brief"], "hints": p["hints"], "task": p["has_task"]} for p in s["parts"]]}
    if s["chat_history"]:
        item["context"] = {"filters": s["current_filters"], "last_user": s["chat_history"][-1]["user"],
                           "last_bot": s["chat_history"][-1]["bot"][:200]}
    return item


def split(size: int):
    rows = [json.loads(l) for l in open(paths.SCENARIOS, encoding="utf-8")]
    done = {json.loads(l)["id"] for l in open(paths.REALIZED, encoding="utf-8")} if paths.REALIZED.exists() else set()
    rows = [r for r in rows if r["id"] not in done]
    paths.ensure_dir(IN); paths.ensure_dir(OUT)
    for k in range(0, len(rows), size):
        lines = [json.dumps(compact(r), ensure_ascii=False) for r in rows[k:k + size]]
        (IN / f"batch_{k // size + 1:03d}.txt").write_text(
            f"Viết tin nhắn cho {len(lines)} kịch bản sau, mỗi kịch bản 1 dòng JSON, đúng thứ tự:\n" + "\n".join(lines),
            encoding="utf-8")
    print(f"{len(rows)} kịch bản → {-(-len(rows) // size)} lô trong {IN}")


def merge():
    scen = {json.loads(l)["id"]: json.loads(l) for l in open(paths.SCENARIOS, encoding="utf-8")}
    got, problems = {}, []
    for f in sorted(OUT.glob("batch_*.txt")):
        want = {json.loads(l)["id"] for l in (IN / f.name).read_text(encoding="utf-8").splitlines()[1:]}
        seen = set()
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip().strip(",")
            if not line.startswith("{"):
                continue                                   # bỏ dòng ```json, lời dẫn...
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"{f.name}: dòng JSON lỗi: {line[:80]}"); continue
            sid, msg, spans = o.get("id"), o.get("user_message", ""), o.get("spans", [])
            need = sum(p["has_task"] for p in scen.get(sid, {"parts": []})["parts"])
            if sid not in want:
                problems.append(f"{f.name}: id lạ {sid}"); continue
            if len(spans) != need or not all(sp and sp in msg for sp in spans) or \
                    [msg.find(sp) for sp in spans] != sorted(msg.find(sp) for sp in spans):
                problems.append(f"{f.name}: {sid} spans không khớp"); continue
            got[sid] = {"id": sid, "user_message": msg, "spans": spans, "teacher": "gemini-web"}
            seen.add(sid)
        if want - seen:
            problems.append(f"{f.name}: thiếu {len(want - seen)} id: {sorted(want - seen)[:5]}...")
    with open(paths.ensure_parent(paths.REALIZED), "a", encoding="utf-8") as w:
        for r in got.values():
            w.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Ghép {len(got)} mẫu → {paths.REALIZED}")
    print("\n".join(problems) or "Không có lỗi.")
    print("Mẫu lỗi / thiếu: chạy lại `split` để tạo lô mới chỉ gồm các id chưa có.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=f"Chia lô kịch bản cho Gemini web ({paths.short(IN)}) / ghép câu trả lời ({paths.short(OUT)})")
    ap.add_argument("cmd", choices=["split", "merge"])
    ap.add_argument("--size", type=int, default=50)
    a = ap.parse_args()
    split(a.size) if a.cmd == "split" else merge()
