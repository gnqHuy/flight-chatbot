"""Thử nhanh model extract chạy local (raw prompt) qua Ollama hoặc llama-server.

    python -m scripts.extract_model.smoke_test_local_model --model extract-v1-q4 --n 50
    python -m scripts.extract_model.smoke_test_local_model --backend llama --n 50     # llama-server :8080
"""
import argparse
import json
import statistics
import subprocess
import time
import urllib.error
import urllib.request

from app.ai_orchestrator.llm.local_extract import (N_PREDICT, NO_THINK, STOP, completion_body, completion_url,
                                                   render_chatml)
from scripts.extract_model.paths import VAL

OLLAMA = "http://127.0.0.1:11434/api/generate"
LLAMA = completion_url()       # {LLAMACPP_URL}/completion (core/config.py)


def render(system: str, user: str, think_block: bool) -> str:
    """render_chatml (định dạng duy nhất, như node chạy thật); --no-think-block bỏ khối think rỗng để thử."""
    prompt = render_chatml(system, user)
    return prompt if think_block else prompt.removesuffix(NO_THINK)


def _post(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code}: {e.read().decode(errors='replace')[:500]}")


def call(backend: str, model: str, prompt: str, schema: bool = True) -> dict:
    """Trả về dict chuẩn hoá: response, prompt_s, gen_tps."""
    if backend == "llama":
        body = completion_body(prompt)
        if schema:
            body["json_schema"] = {"type": "object"}
        r = _post(LLAMA, body)
        t = r.get("timings", {})
        return {"response": r.get("content", ""), "prompt_s": t.get("prompt_ms", 0) / 1000,
                "gen_tps": t.get("predicted_per_second", 0), "n_out": r.get("tokens_predicted", 0)}
    r = _post(OLLAMA, {"model": model, "prompt": prompt, "raw": True, "stream": False, "format": "json",
                       "keep_alive": "30m",
                       "options": {"temperature": 0, "num_ctx": 2048, "num_predict": N_PREDICT, "stop": STOP}})
    return {"response": r.get("response", ""), "prompt_s": r.get("prompt_eval_duration", 0) / 1e9,
            "gen_tps": r.get("eval_count", 0) / max(r.get("eval_duration", 1) / 1e9, 1e-9),
            "n_out": r.get("eval_count", 0)}


def vram() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader"],
                              capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        return "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["ollama", "llama"], default="ollama")
    ap.add_argument("--model", default="", help="tên model Ollama (bỏ qua với --backend llama)")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--no-think-block", action="store_true")
    ap.add_argument("--no-schema", action="store_true", help="tắt ràng buộc JSON (grammar)")
    a = ap.parse_args()

    rows = [json.loads(line) for line in open(VAL, encoding="utf-8")][: a.n]
    lat, prefill, gen, nout, ok, frame = [], [], [], [], 0, 0
    for i, r in enumerate(rows):
        sys_, user, gold = (m["content"] for m in r["messages"])
        t = time.perf_counter()
        res = call(a.backend, a.model, render(sys_, user, not a.no_think_block), not a.no_schema)
        lat.append(time.perf_counter() - t)
        if i:   # bỏ lượt đầu (nạp model)
            prefill.append(res["prompt_s"]); gen.append(res["gen_tps"]); nout.append(res["n_out"])
        try:
            pred = json.loads(res["response"]); ok += 1
            strip = lambda o: [{k: v for k, v in t.items() if k != "query_context"} for t in o.get("tasks", [])]
            frame += strip(pred) == strip(json.loads(gold))
        except (json.JSONDecodeError, AttributeError):
            print("  parse lỗi", r["id"], repr(res.get("response", ""))[:150])
        if i == 0:
            print("mẫu 1:", res.get("response", "")[:300])

    print(f"\n{a.model or a.backend}: parse {ok}/{len(rows)} · frame {frame}/{len(rows)}")
    print(f"latency TB {statistics.mean(lat[1:]):.2f}s (lượt đầu {lat[0]:.1f}s) · "
          f"prefill TB {statistics.mean(prefill):.2f}s · sinh {statistics.mean(gen):.0f} tok/s · "
          f"token ra TB {statistics.mean(nout):.0f} (max {max(nout)})")
    print("VRAM:", vram())


if __name__ == "__main__":
    main()