"""
scripts/evaluation/evaluate_extract_checkpoints.py — đánh giá model extract v4 theo tiêu chí chốt trong 7_final/card.md.

  # a) mọi checkpoint GGUF trên 7_final/val (tự bật / tắt llama-server từng file) → chọn theo state EM, hoà → frame EM
  python -m scripts.evaluation.evaluate_extract_checkpoints val --gguf D:/models/v4/*.gguf
  python -m scripts.evaluation.evaluate_extract_checkpoints select

  # b) golden_test_v2 — ĐÚNG 1 LẦN mỗi nhãn (đã có kết quả → dừng); model local tự bật llama-server
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label v4-best --gguf <checkpoint đã chọn>.gguf
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label ft-v3-q4 --gguf <qwen35-2b-extract-v3.Q4_K_M.gguf>
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label qwen35-2b-base-q4 --gguf <base Q4 gguf> --llama-prompt mini
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label luna56 --model gpt-5.6-luna --reasoning-effort none   # GỌI OPENAI
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label luna6 --model gpt-6-luna --reasoning-effort none      # GỌI OPENAI
  python -m scripts.evaluation.evaluate_extract_checkpoints golden --label 41mini --model gpt-4.1-mini                           # GỌI OPENAI

  # c) rag_eval_v2 chế độ extract với v4 (current_time cố định như lần chạy v3, cache_prompt=false) → results_v4/
  python -m scripts.evaluation.evaluate_extract_checkpoints rag --gguf <checkpoint đã chọn>.gguf

Chạy evaluate_extract_intent / evaluate_retrieval_benchmark trong tiến trình này, thay local_extract.completion_body → cache_prompt=false (chỉ trong
tiến trình đánh giá; code hệ thống không đổi). Kết quả evaluate_extract_intent: data/eval/out/<nhãn>_<bộ>.jsonl + _summary.json.
llama-server: LLAMA_SERVER_BIN (.env), cùng tham số scripts/maintenance/start_llama_server.sh; cổng 8080 đang có server → dừng.
"""
import argparse
import asyncio
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values, load_dotenv
from google import genai
from google.genai import types as genai_types

from app.ai_orchestrator.llm import local_extract
from app.schemas.chat_state import ExtractionOutput
from scripts.evaluation import evaluate_extract_intent
from scripts.extract_model import paths as finetune_paths
from scripts.extract_model import dataset_utils
from scripts.extract_model import golden_and_training_paths
from scripts.paths import BACKEND

VAL_GOLDEN = finetune_paths.DATA / "7_final" / "val_golden.json"
SELECTION = finetune_paths.DATA / "7_final" / "checkpoint_selection.json"
OUT_DIR = evaluate_extract_intent.OUT_DIR
HOST, PORT = "127.0.0.1", 8080
HEALTH_TIMEOUT_S = 300                # nạp model 2B lên GPU thường < 30 s; để dư cho máy chậm / CPU
VAL_LABEL_PREFIX = "v4-val-"
DEFAULT_CONTEXT = 2048               # như start_llama_server.sh (prompt FT + mẫu dài nhất ~975 token)
MINI_CONTEXT = 4096                  # EXTRACT_PROMPT_MINI + câu ~2 550 token (lần 1 với 2048: 400/400 lỗi exceed_context_size)
GEMINI_CONCURRENCY = 4               # Tier 1: tránh 429 theo phút; with_retry lo phần còn lại


def main() -> None:
    dataset_utils.setup_console()
    parser = argparse.ArgumentParser(description="Đánh giá extract v4 (7_final/val, golden_test_v2, rag_eval_v2)")
    sub = parser.add_subparsers(dest="command", required=True)
    val = sub.add_parser("val", help="mọi checkpoint trên 7_final/val")
    val.add_argument("--gguf", nargs="+", required=True)
    sub.add_parser("select", help="chọn checkpoint: state EM cao nhất, hoà → frame EM")
    golden = sub.add_parser("golden", help="golden_test_v2 — đúng 1 lần / nhãn")
    golden.add_argument("--label", required=True)
    golden.add_argument("--gguf", help="model local (llama-server); không có → OpenAI (--model)")
    golden.add_argument("--llama-prompt", default="ft", choices=("ft", "mini"))
    golden.add_argument("--model")
    golden.add_argument("--reasoning-effort")
    golden.add_argument("--gemini", help="model Gemini (google.genai), vd gemini-3.5-flash-lite — GỌI API")
    golden.add_argument("--thinking-level", default="minimal", help="(Gemini) mức thinking thấp nhất model nhận")
    golden.add_argument("--limit", type=int, help="chạy thử N ô đầu → nhãn <label>-smokeN (không tính lượt 1 lần)")
    rag = sub.add_parser("rag", help="rag_eval_v2 chế độ extract với v4")
    rag.add_argument("--gguf", required=True)
    args = parser.parse_args()
    disable_prompt_cache()
    {"val": run_val, "select": run_select, "golden": run_golden, "rag": run_rag}[args.command](args)


def disable_prompt_cache() -> None:
    """Đánh giá: llama-server không dùng bộ nhớ đệm prompt (kết quả không phụ thuộc câu chạy trước) — như evaluate_retrieval_benchmark."""
    original = local_extract.completion_body

    def body(prompt: str) -> dict:
        return {**original(prompt), "cache_prompt": False}

    local_extract.completion_body = body


# ── a) 7_final/val ───────────────────────────────────────────────────────────────────────────────────────────

def run_val(args) -> None:
    files = sorted({path for pattern in args.gguf for path in glob.glob(pattern)})
    if not files:
        sys.exit("Không thấy file .gguf nào")
    for gguf in files:
        label = VAL_LABEL_PREFIX + Path(gguf).stem
        with llama_server(gguf):
            run_eval_intent(["--provider", "llamacpp", "--label", label, "--data", str(VAL_GOLDEN)])
    run_select(args)


def run_select(_args) -> None:
    rows = []
    for summary_path in OUT_DIR.glob(f"{VAL_LABEL_PREFIX}*_{VAL_GOLDEN.stem}_summary.json"):
        overall = json.loads(summary_path.read_text(encoding="utf-8"))["overall"]
        label = summary_path.name.removesuffix(f"_{VAL_GOLDEN.stem}_summary.json")
        rows.append({"label": label, **{key: overall[key] for key in ("state_em", "frame_em", "qc_accent_word_acc",
                                                                     "intent_f1", "entity_f1", "parsed_ok")}})
    if not rows:
        sys.exit("Chưa có kết quả 7_final/val — chạy lệnh val trước")
    rows.sort(key=lambda row: (row["state_em"], row["frame_em"]), reverse=True)
    for row in rows:
        print(f"{row['label']:<45} state {row['state_em']:.4f} · frame {row['frame_em']:.4f} · "
              f"accent {row['qc_accent_word_acc']} · intent F1 {row['intent_f1']} · entity F1 {row['entity_f1']}")
    dataset_utils.write_json(SELECTION, {"rule": "state EM cao nhất trên 7_final/val; hoà → frame EM", "chosen": rows[0],
                                  "all": rows, "val_golden_sha256": dataset_utils.sha256_of(VAL_GOLDEN)})
    print(f"→ chọn {rows[0]['label']} ({SELECTION})")


# ── b) golden_test_v2 ────────────────────────────────────────────────────────────────────────────────────────

def run_golden(args) -> None:
    if dataset_utils.sha256_of(golden_and_training_paths.GOLDEN_V2) != golden_and_training_paths.GOLDEN_V2_SHA256:
        sys.exit("golden_test_v2.json khác sha256 đã khoá — dừng.")
    if args.limit:
        args.label = f"{args.label}-smoke{args.limit}"
    done = OUT_DIR / f"{args.label}_{golden_and_training_paths.GOLDEN_V2.stem}.jsonl"
    if done.exists() and not args.limit:
        sys.exit(f"{done.name} đã có — golden_test_v2 chỉ chạy 1 lần / nhãn (tiêu chí chốt trong 7_final/card.md).")
    if args.gemini:
        asyncio.run(run_gemini(args.label, args.gemini, args.thinking_level, args.limit))
        return
    base = ["--label", args.label, "--data", str(golden_and_training_paths.GOLDEN_V2)] + (["--limit", str(args.limit)] if args.limit else [])
    if args.gguf:
        # prompt mini (~2 530 token) vượt -c 2048 của start_llama_server.sh (chỉ tính cho prompt FT) → 4096
        context = MINI_CONTEXT if args.llama_prompt == "mini" else DEFAULT_CONTEXT
        with llama_server(args.gguf, context):
            run_eval_intent(["--provider", "llamacpp", "--llama-prompt", args.llama_prompt, *base])
        return
    if not args.model:
        sys.exit("cần --gguf (model local) hoặc --model (OpenAI)")
    extra = ["--reasoning-effort", args.reasoning_effort] if args.reasoning_effort else []
    run_eval_intent(["--provider", "openai", "--prompt", evaluate_extract_intent.CURRENT_PROMPT, "--model", args.model, *extra, *base])


async def run_gemini(label: str, model: str, thinking_level: str, limit: int | None) -> None:
    """Gemini qua google.genai, CÙNG đầu vào model API của evaluate_extract_intent (system EXTRACT_PROMPT_MINI + build_user_text) và
    CÙNG schema ExtractionOutput (OpenAI: function calling; Gemini: response_json_schema), temperature 0, thinking thấp
    nhất; chấm bằng evaluate_extract_intent.score_sample, ghi đúng định dạng file của evaluate_extract_intent."""
    load_dotenv(BACKEND / ".env")
    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    samples = evaluate_extract_intent.load_samples(golden_and_training_paths.GOLDEN_V2, limit=limit)
    config = genai_types.GenerateContentConfig(
        temperature=0, response_mime_type="application/json",
        response_json_schema=ExtractionOutput.model_json_schema(),
        thinking_config=genai_types.ThinkingConfig(thinking_level=thinking_level))
    semaphore = asyncio.Semaphore(GEMINI_CONCURRENCY)

    async def predict_one(sample) -> evaluate_extract_intent.Prediction:
        system, user = evaluate_extract_intent.build_messages(sample, evaluate_extract_intent.CURRENT_PROMPT)
        call_config = config.model_copy(update={"system_instruction": system.content})
        async with semaphore:
            started = time.perf_counter()
            try:
                response = await dataset_utils.with_retry(lambda: client.aio.models.generate_content(
                    model=model, contents=user.content, config=call_config), f"gemini {sample.id}")
            except Exception as error:  # noqa: BLE001 — lỗi API 1 câu không dừng cả lượt (như evaluate_extract_intent.predict)
                return evaluate_extract_intent.Prediction(error=f"{type(error).__name__}: {str(error)[:200]}",
                                              latency_ms=int((time.perf_counter() - started) * 1000))
        latency = int((time.perf_counter() - started) * 1000)
        meta = response.usage_metadata
        usage = {"tokens_in": meta.prompt_token_count or 0, "tokens_cached": meta.cached_content_token_count or 0,
                 "tokens_out": (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
                 "tokens_reasoning": meta.thoughts_token_count or 0}
        try:
            parsed = ExtractionOutput.model_validate_json(response.text or "")
            return evaluate_extract_intent.Prediction(parsed=parsed, raw_text=response.text, latency_ms=latency, **usage)
        except ValueError as error:
            return evaluate_extract_intent.Prediction(raw_text=response.text or "", error=f"parse: {str(error)[:200]}",
                                          latency_ms=latency, **usage)

    predictions = await asyncio.gather(*(predict_one(sample) for sample in samples))
    scores = [evaluate_extract_intent.score_sample(sample, prediction) for sample, prediction in zip(samples, predictions)]
    run = evaluate_extract_intent.RunInfo(name=label, prompt=evaluate_extract_intent.PROMPT_LABEL[evaluate_extract_intent.CURRENT_PROMPT], model=model,
                              method="google.genai response_json_schema", strict=False,
                              reasoning_effort=f"thinking_level={thinking_level}")
    summary = evaluate_extract_intent.build_summary(run, golden_and_training_paths.GOLDEN_V2.stem, samples, predictions, scores)
    jsonl_path, summary_path = evaluate_extract_intent.write_outputs(f"{label}_{golden_and_training_paths.GOLDEN_V2.stem}", samples, predictions,
                                                         scores, summary)
    print(evaluate_extract_intent.summary_table(summary))
    print(f"Đã ghi: {jsonl_path}")


# ── c) rag_eval_v2 chế độ extract ────────────────────────────────────────────────────────────────────────────

def run_rag(args) -> None:
    from scripts.evaluation import evaluate_retrieval_benchmark as rag     # import tại chỗ: nạp qdrant / module truy xuất, chỉ lệnh rag cần
    rag.RESULTS = rag.base.OUT_DIR / "results_v4"       # không ghi đè results/ của v3
    rag.EXTRACT_FILE = rag.RESULTS / "extract_queries.jsonl"
    with llama_server(args.gguf):
        call_main(rag.main, ["extract"])
    call_main(rag.main, ["retrieve", "--modes", "extract"])
    call_main(rag.main, ["summarize"])


# ── tiện ích ─────────────────────────────────────────────────────────────────────────────────────────────────

def run_eval_intent(argv: list[str]) -> None:
    print("eval_intent", " ".join(argv))
    call_main(evaluate_extract_intent.main, argv)


def call_main(function, argv: list[str]) -> None:
    saved = sys.argv
    try:
        sys.argv = ["eval", *argv]
        function()
    finally:
        sys.argv = saved


class llama_server:
    """Bật llama-server cho 1 file GGUF (tham số như start_llama_server.sh), chờ /health ok; ra khỏi khối → tắt."""

    def __init__(self, gguf: str, context: int = 2048) -> None:
        self.gguf = gguf
        self.context = context
        self.process = None

    def __enter__(self):
        if port_busy():
            sys.exit(f"Cổng {PORT} đang có server — tắt llama-server đang chạy trước (mỗi checkpoint cần server riêng).")
        binary = windows_path(os.environ.get("LLAMA_SERVER_BIN") or dotenv_values(BACKEND / ".env").get("LLAMA_SERVER_BIN"))
        if not binary or not Path(binary).exists():
            sys.exit("Thiếu LLAMA_SERVER_BIN (.env)")
        print(f"llama-server ← {self.gguf}")
        self.process = subprocess.Popen([binary, "-m", self.gguf, "-ngl", "99", "-c", str(self.context), "-np", "1", "-lv", "1",
                                         "--host", HOST, "--port", str(PORT)])
        deadline = time.monotonic() + HEALTH_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                sys.exit(f"llama-server thoát sớm (mã {self.process.returncode})")
            if health_ok():
                return self
            time.sleep(2)
        self.process.terminate()
        sys.exit("llama-server không sẵn sàng sau thời gian chờ")

    def __exit__(self, *_exc) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=30)


def windows_path(path: str | None) -> str | None:
    """.env viết kiểu Git Bash "/d/…" (start_llama_server.sh chạy bằng bash) → "D:/…" cho Python trên Windows."""
    if path and len(path) > 2 and path[0] == "/" and path[2] == "/" and path[1].isalpha():
        return f"{path[1].upper()}:{path[2:]}"
    return path


def health_ok() -> bool:
    try:
        return httpx.get(f"http://{HOST}:{PORT}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def port_busy() -> bool:
    try:
        httpx.get(f"http://{HOST}:{PORT}/health", timeout=2)
        return True
    except httpx.HTTPError:
        return False


if __name__ == "__main__":
    main()
