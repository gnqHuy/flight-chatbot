"""
scripts/evaluation/evaluate_retrieval_benchmark.py — BƯỚC 2.3: chạy truy xuất trên bộ rag_eval_v2 ĐÃ CHỐT và tính độ đo (chấm nghiêm ngặt,
không giám khảo). Gọi lại đúng hàm truy xuất của hệ thống — không viết lại logic, không sửa .env / code hệ thống.

    python -m scripts.evaluation.evaluate_retrieval_benchmark extract    # Pha 1: llama-server (model extract v3) ĐANG CHẠY ở LLAMACPP_URL
    python -m scripts.evaluation.evaluate_retrieval_benchmark retrieve   # Pha 2: 4 cấu hình × 2 chế độ (nạp embedding + reranker)
    … --parts E                                        # chỉ phần E (thêm sau lần chạy 2.3) → results/part_e/
Mặc định --parts ABCD (= lần chạy 2.3, ghi results/). sha256 kiểm theo phần: A–D so với sha256 "A–D" của thẻ dữ liệu
(tính trên các dòng part != "E", giữ thứ tự, nguyên văn); có E → toàn file so với sha256 "A–E".

Trước mỗi pha: sha256 của rag_eval_v2.jsonl phải khớp rag_eval_v2_card.md, không khớp → dừng.
Pha 1: mỗi câu → extract đúng như node (build_user_text: không lịch sử, current_filters rỗng, current_time = lúc chạy;
  extract_with_local_model: llama-server → sanitize → schema) — KHÔNG fallback OpenAI (không gọi API tính phí): lỗi
  model local → ghi lỗi, câu đó trượt ở chế độ extract. Rồi dựng câu truy vấn như node policy / promo
  (question_text.search_query = topic_keyword + query_context; hãng = _target_airlines; phạm vi = detect_scope).
Pha 2: cấu hình bm25_only / dense_only / hybrid_norerank / d4 × chế độ raw (câu nguyên văn, lọc VN + VJ, phạm vi
  detect_scope) / extract (tác vụ của Pha 1). Nhiều tác vụ / nhiều hãng → gộp theo điểm của cấu hình (d4: điểm rerank)
  giảm dần, bỏ trùng chunk, lấy top 10. Đường truy xuất không có cache Redis (Redis chỉ lưu vé) → không có gì phải tắt.
Chấm: đoạn đúng = relevant ∪ equivalent theo hãng; A, B: Hit@1/5/10, MRR@10, nDCG@10 (nhị phân, lý tưởng =
  min(|relevant|, 10), cắt ≤ 1); B: cả 4 biến thể Hit@5, Hit@5 theo kiểu; C: Hit@10 đủ hãng / ≥ 1 hãng; D: điểm rerank
  cao nhất (d4) so với ngưỡng min_rerank.
Đọc: rag_eval_v2.jsonl, rag_eval_v2_card.md, Qdrant (chỉ đọc), flight_promotions (chỉ đọc, luồng khuyến mãi).
Ghi: <OUT_DIR>/results/extract_queries.jsonl, run_config.json, per_item_<config>_<mode>.jsonl, misses_d4_extract.jsonl,
  results_summary.md.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from qdrant_client import models

from app.ai_orchestrator.graph import question_text
from app.ai_orchestrator.graph.nodes import extract_intent_node as extract_node
from app.ai_orchestrator.graph.nodes import policy_retrieval_node as policy_node
from app.ai_orchestrator.graph.nodes import pomo_retrieval_node as promo_node
from app.ai_orchestrator.llm import local_extract
from app.ai_orchestrator.rag import embeddings, retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, PROMO_CATEGORIES, build_filter, detect_scope, hybrid_search
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE, get_async_client, get_client
from app.ai_orchestrator.rag.sparse import query_sparse
from app.core import config
from app.core.constants import SUPPORTED_AIRLINES
from app.core.enums import ChatIntent
from app.services.tracing import step_timer
from app.utils.helpers import intent_of
from scripts.evaluation import build_retrieval_benchmark as base

DATASET = base.OUT_DIR / "rag_eval_v2.jsonl"
CARD = base.OUT_DIR / "rag_eval_v2_card.md"
# RAG_EVAL_RESULTS_DIR (tuỳ chọn): ghi lần chạy ra thư mục khác, không đè results/ của các lần trước
RESULTS = Path(os.environ["RAG_EVAL_RESULTS_DIR"]) if os.getenv("RAG_EVAL_RESULTS_DIR") else base.OUT_DIR / "results"
EXTRACT_FILE = RESULTS / "extract_queries.jsonl"
TOP_K = 10
HIT_LEVELS = (1, 5, 10)
RETRIEVAL_INTENTS = {ChatIntent.POLICY_QUESTION: "policy", ChatIntent.PROMO_SEARCH: "promo"}
# d4_top10: như d4 nhưng TẮT ngưỡng rerank (min_rerank = rel_threshold = 0, không giới hạn token) → luôn đủ top 10 —
# so Hit@10 công bằng với dense_only (d4 lọc ngưỡng nên trung bình chỉ trả ~4,5 đoạn)
CONFIGS = ("bm25_only", "dense_only", "hybrid_norerank", "d4", "d4_top10")
NO_THRESHOLD_TOKENS = 10**6
ALL_PARTS = "ABCDE"
DEFAULT_PARTS = "ABCD"               # = bộ đã chốt dùng cho bước 2.3
HIT_PARTS = "ABE"                    # phần chấm Hit@k / MRR / nDCG (C chấm đủ hãng, D không có đáp án)
MODES = ("raw", "extract")
# chế độ đối chứng "cận trên": câu hỏi FAQ GỐC (nguyên văn, bỏ số mục) làm câu tìm, lọc như raw — chỉ phần A
EXTRA_MODES = ("faq",)
STYLES = ("co_dau", "khong_dau", "viet_tat", "sai_chinh_ta")
MISS_EXAMPLES = 10
SEED = 42
# current_time CỐ ĐỊNH trong prompt extract (người dùng 30/11/2026): prompt ghi giờ tới phút → 2 lần chạy cách 4 tiếng cho
# model đầu vào khác, 20 / 45 câu đổi kết quả khi chỉ đổi giờ (lần chạy 1 ↔ 2). Mọi lần chạy chính thức (cả model v4 sau
# này) dùng đúng mốc này để tái lập được.
FIXED_TIME = "2026-11-30T09:00:00+07:00"
SYSTEM_COMPLETION_BODY = local_extract.completion_body      # bản gốc của hệ thống, trước khi script thay (no_cache_body)
SAMPLE_SEED = 42
EXPECTED_POINTS = 6137               # số point kho v2_d (thẻ dữ liệu) — khác → kho chưa sẵn sàng / sai kho, dừng
# lần chạy 30/11/2026 17:3x: Qdrant tắt giữa chừng, mọi câu bm25 ghi "All connection attempts failed" rồi chạy tiếp
# → lỗi kết nối phải DỪNG cả lần chạy, không ghi lỗi vào từng câu
CONNECTION_ERRORS = ("connection attempts failed", "ConnectError", "ConnectTimeout", "ResponseHandlingException")


@dataclass
class SearchTask:
    """1 lần truy xuất: câu TÌM + bộ lọc như node đưa vào retrieve()."""
    kind: str                       # policy | promo
    query: str
    question: str
    airlines: list[str]
    categories: list[str]
    scope: str | None


@dataclass
class Ranked:
    chunk_id: str
    score: float
    url: str | None
    section: str | None
    airline: str | None


@dataclass
class ItemRun:
    ranked: list[Ranked] = field(default_factory=list)
    total_ms: float = 0.0
    embed_ms: float = 0.0
    rerank_ms: float = 0.0
    max_rerank: float | None = None
    errors: list[str] = field(default_factory=list)
    pooled: list[Ranked] = field(default_factory=list)    # mọi chunk các tác vụ / hãng trả, CHƯA cắt top 10 chung


def main() -> None:
    parser = argparse.ArgumentParser(description="rag_eval_v2 bước 2.3: extract + truy xuất + độ đo")
    parser.add_argument("phase", choices=("extract", "retrieve", "summarize"))
    parser.add_argument("--limit", type=int, help="chạy thử N câu đầu, ghi vào results/smoke/ (không phải lần chạy chính)")
    parser.add_argument("--parts", default=DEFAULT_PARTS,
                        help=f"các phần cần chạy (mặc định {DEFAULT_PARTS} = lần chạy 2.3; E → results/part_e/)")
    parser.add_argument("--fixed-time", default=FIXED_TIME, help=f"current_time của prompt extract (mặc định {FIXED_TIME})")
    parser.add_argument("--modes", default=",".join(MODES),
                        help="chế độ Pha 2 cần chạy (mặc định raw,extract); chế độ không chạy giữ file per_item đã có")
    parser.add_argument("--sample", type=int,
                        help=f"Pha 1 cho N câu ngẫu nhiên (seed {SAMPLE_SEED}) → results/check_fixed_time/ (kiểm tái lập)")
    args = parser.parse_args()
    fixed_time = datetime.fromisoformat(args.fixed_time)
    modes = tuple(mode for mode in MODES + EXTRA_MODES if mode in args.modes.split(","))
    parts = "".join(sorted(set(args.parts.upper())))
    if not parts or set(parts) - set(ALL_PARTS):
        raise SystemExit(f"--parts chỉ gồm các chữ {ALL_PARTS}")
    digest = verify_dataset(parts)
    items = [item for item in map(json.loads, DATASET.open(encoding="utf-8")) if item["part"] in parts]
    out_dir = results_dir(parts) / "smoke" if args.limit else results_dir(parts)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.limit:
        items = items[:args.limit]
    if args.sample:
        items = sorted(random.Random(SAMPLE_SEED).sample(items, args.sample), key=lambda item: item["id"])
        out_dir = RESULTS / "check_fixed_time"
        out_dir.mkdir(parents=True, exist_ok=True)
    if args.phase == "extract":
        asyncio.run(run_extract(items, out_dir, fixed_time))
    elif args.phase == "summarize":
        rewrite_summary(items, out_dir)
        if "E" in parts:
            write_part_e_section(out_dir)
    else:
        asyncio.run(run_retrieve(items, digest, out_dir, modes))
        if "E" in parts and parts != ALL_PARTS and not args.limit:      # chạy đủ A–E: không có bảng phần E rời
            write_part_e_section(out_dir)


def results_dir(parts: str):
    """ABCD (lần chạy 2.3) và ABCDE (chạy lại toàn bộ) → results/; phần lẻ → results/part_<phần>/."""
    return RESULTS if parts in (DEFAULT_PARTS, ALL_PARTS) else RESULTS / f"part_{parts.lower()}"


def verify_dataset(parts: str) -> dict:
    """Thẻ dữ liệu ghi sha256 A–D (bản chốt dùng cho 2.3) và A–E (sau khi nối phần E). A–D tính trên các dòng part != "E"
    (giữ thứ tự, nguyên văn) → luôn phải khớp; chạy phần E → toàn file phải khớp A–E. Khác → dừng.
    → {"parts", "sha256_parts" (các dòng của phần đã chạy), "sha256_AD", "sha256_AE"}."""
    data = DATASET.read_bytes()
    lines = [line for line in data.split(b"\n") if line.strip()]
    def lines_hash(selected: str) -> str:
        kept = [line for line in lines if json.loads(line.decode("utf-8"))["part"] in selected]
        return hashlib.sha256(b"".join(line + b"\n" for line in kept)).hexdigest()
    card = CARD.read_text(encoding="utf-8")
    recorded_ad = re.search(r"sha256 A–D[^`]*`([0-9a-f]{64})`", card) or re.search(r"sha256: `([0-9a-f]{64})`", card)
    recorded_ae = re.search(r"sha256 A–E[^`]*`([0-9a-f]{64})`", card)
    ad_hash, full_hash = lines_hash("ABCD"), hashlib.sha256(data).hexdigest()
    if not recorded_ad or recorded_ad.group(1) != ad_hash:
        raise SystemExit(f"sha256 phần A–D ({ad_hash}) KHÁC thẻ dữ liệu — DỪNG")
    if "E" in parts and (not recorded_ae or recorded_ae.group(1) != full_hash):
        raise SystemExit(f"sha256 toàn file ({full_hash}) KHÁC sha256 A–E của thẻ dữ liệu — DỪNG")
    print(f"sha256 khớp thẻ dữ liệu: A–D {ad_hash}" + (f", A–E {full_hash}" if "E" in parts else ""))
    return {"parts": parts, "sha256_parts": lines_hash(parts), "sha256_AD": ad_hash,
            "sha256_AE": recorded_ae.group(1) if recorded_ae else None}


# ── Pha 1: extract ───────────────────────────────────────────────────────────────────────────────────────────

async def run_extract(items: list[dict], out_dir, fixed_time: datetime) -> None:
    local_extract.completion_body = no_cache_body     # chỉ trong tiến trình script đánh giá — xem no_cache_body
    await local_extract.startup()
    health = await local_extract.check_health()
    if not health.ok:
        raise SystemExit(f"llama-server chưa sẵn sàng ({health.detail}) — DỪNG")
    rows = []
    for index, item in enumerate(items, 1):
        rows.append(await extract_item(item, fixed_time))
        if index % 50 == 0:
            print(f"  extract {index}/{len(items)}", flush=True)
    await local_extract.shutdown()
    with (out_dir / EXTRACT_FILE.name).open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    with_retrieval = sum(1 for row in rows if row["tasks"])
    errors = sum(1 for row in rows if row["error"])
    print(f"Xong Pha 1: {len(rows)} câu, {with_retrieval} có tác vụ truy xuất, {errors} lỗi model local")


def no_cache_body(prompt: str) -> dict:
    """Body /completion của hệ thống (local_extract.completion_body) nhưng cache_prompt = false: mỗi câu tính lại TOÀN BỘ
    prompt → kết quả không phụ thuộc các câu chạy trước trong phiên llama-server. Có bộ nhớ đệm (như hệ thống thật), câu
    được tính tiếp từ phần prompt đã lưu → phép tính GPU chia lô khác → token gần hoà đổi lựa chọn: kiểm 20 câu ngẫu
    nhiên 30/11/2026 (cùng prompt, cùng current_time) 19 / 20 trùng, kể cả khi gửi câu làm nóng cố định trước mỗi câu.
    Model, prompt, nhiệt độ giữ nguyên — chỉ khác: không dùng lại bộ nhớ đệm (ghi trong run_config.json)."""
    return {**SYSTEM_COMPLETION_BODY(prompt), "cache_prompt": False}


async def extract_item(item: dict, moment: datetime) -> dict:
    """Đúng như extract_intent_node (đường llama-server) + dựng câu truy vấn như node policy / promo. moment = current_time
    CỐ ĐỊNH (FIXED_TIME) thay cho now() của node — tái lập được giữa các lần chạy."""
    state = {"user_message": item["question"], "search_filters": {}, "chat_history": {}}
    current_time = extract_node.format_current_time(moment)
    user_text = extract_node.build_user_text(state, current_time)
    started = time.perf_counter()
    try:
        output = await extract_node.extract_with_local_model(user_text)
    except local_extract.LocalExtractError as error:
        return {"id": item["id"], "part": item["part"], "intents": [], "tasks": [], "airlines_detected": [],
                "error": error.reason, "latency_ms": round((time.perf_counter() - started) * 1000),
                "current_time": current_time}
    latency = round((time.perf_counter() - started) * 1000)
    # gọi hàm riêng của node (_task_order, _target_airlines) để tái hiện ĐÚNG thứ tự tác vụ / cách chọn hãng của node
    tasks = sorted(output.tasks or [], key=extract_node._task_order)
    _, targets = extract_node.apply_extraction(tasks, {}, moment.date())
    state["action_targets"] = targets
    search_tasks = [asdict_task(task, state) for task in tasks if intent_of(task) in RETRIEVAL_INTENTS]
    detected = sorted({airline for task in search_tasks for airline in task["airlines"]})
    return {"id": item["id"], "part": item["part"], "intents": [intent_of(task).value for task in tasks],
            "tasks": search_tasks, "airlines_detected": detected, "error": None, "latency_ms": latency,
            "current_time": current_time,
            "extract_output": [task.model_dump(mode="json", exclude_none=True) for task in tasks]}


def asdict_task(task, state: dict) -> dict:
    kind = RETRIEVAL_INTENTS[intent_of(task)]
    query = question_text.search_query(task, state)
    if kind == "policy":
        airlines, categories, scope = policy_node._target_airlines(task, state), POLICY_CATEGORIES, detect_scope(query)
    else:
        airlines, categories, scope = promo_node._target_airlines(task, state), PROMO_CATEGORIES, None
    return {"kind": kind, "query": query, "question": question_text.question_line(task, state), "airlines": airlines,
            "categories": list(categories), "scope": scope}


# ── Pha 2: truy xuất ─────────────────────────────────────────────────────────────────────────────────────────

def config_settings() -> dict[str, retrieval.RetrievalSettings]:
    """d4 = cấu hình đang chạy thật (settings_from_config đọc .env); 3 cấu hình còn lại chỉ dùng phần tìm / đa dạng."""
    d4 = retrieval.settings_from_config()
    settings = {name: d4 for name in CONFIGS}
    settings["d4_top10"] = replace(d4, min_rerank=0.0, rel_threshold=0.0, context_max_tokens=NO_THRESHOLD_TOKENS)
    return settings


async def run_retrieve(items: list[dict], digest: dict, out_dir, modes: tuple[str, ...] = MODES) -> None:
    """Chạy các chế độ trong `modes`; chế độ không chạy → đọc per_item đã có (chế độ raw tất định, không cần chạy lại)."""
    extracted = {row["id"]: row for row in map(json.loads, (out_dir / EXTRACT_FILE.name).open(encoding="utf-8"))}
    previous = previous_run_config(out_dir)
    check_qdrant()
    settings = config_settings()
    started_at = datetime.now().isoformat(timespec="seconds")
    load_started = time.perf_counter()
    embeddings.warm_up()
    load_seconds = time.perf_counter() - load_started
    results: dict[tuple[str, str], list[dict]] = {}
    for config_name in CONFIGS:
        for mode in MODES + EXTRA_MODES:
            if mode in EXTRA_MODES and mode not in modes:
                continue
            if mode not in modes:
                results[(config_name, mode)] = [json.loads(line) for line in
                                                (out_dir / f"per_item_{config_name}_{mode}.jsonl").open(encoding="utf-8")]
                continue
            rows = []
            for index, item in enumerate(items, 1):
                tasks = item_tasks(item, extracted.get(item["id"]), mode)
                run = await run_item(config_name, tasks, settings[config_name])
                if any(marker in error for error in run.errors for marker in CONNECTION_ERRORS):
                    raise SystemExit(f"Mất kết nối Qdrant ở {config_name}/{mode} câu {item['id']}: {run.errors[0]} — DỪNG")
                rows.append(score_item(item, run, tasks, mode))
                if index % 100 == 0:
                    print(f"  {config_name}/{mode} {index}/{len(items)}", flush=True)
            results[(config_name, mode)] = rows
            write_jsonl(out_dir / f"per_item_{config_name}_{mode}.jsonl", rows)
            print(f"xong {config_name}/{mode}", flush=True)
    write_jsonl(out_dir / "misses_d4_extract.jsonl", await misses(items, results[("d4", "extract")]))
    config_record = run_config(digest, started_at, settings, load_seconds)
    config_record["modes_run"] = list(modes)
    config_record["extract_current_time"] = sorted({row.get("current_time") or "now() lúc chạy (chưa cố định)"
                                                    for row in extracted.values()})
    if set(modes) != set(MODES):
        config_record["modes_kept"] = {mode: f"per_item của lần chạy {previous.get('started_at', '?')} (không chạy lại)"
                                       for mode in MODES if mode not in modes}
    (out_dir / "run_config.json").write_text(json.dumps(config_record, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "results_summary.md").write_text(summary(items, results, list(extracted.values()), settings),
                                                encoding="utf-8")
    print(f"Ghi {out_dir}")


def previous_run_config(out_dir) -> dict:
    path = out_dir / "run_config.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def check_qdrant() -> None:
    """Qdrant phải trả lời và kho có đúng EXPECTED_POINTS point trước khi chạy."""
    try:
        count = get_client().count(COLLECTION_NAME, exact=True).count
    except Exception as error:  # noqa: BLE001
        raise SystemExit(f"Không kết nối được Qdrant ({type(error).__name__}) — bật Qdrant rồi chạy lại") from error
    if count != EXPECTED_POINTS:
        raise SystemExit(f"Kho {COLLECTION_NAME} có {count} point, cần {EXPECTED_POINTS} — DỪNG")
    print(f"Qdrant sẵn sàng: {COLLECTION_NAME} {count} point", flush=True)


def rewrite_summary(items: list[dict], out_dir) -> None:
    """Dựng lại results_summary.md từ per_item_*.jsonl đã có — KHÔNG chạy lại truy xuất (sửa cách trình bày báo cáo)."""
    results = {(config_name, mode): [json.loads(line) for line in
                                     (out_dir / f"per_item_{config_name}_{mode}.jsonl").open(encoding="utf-8")]
               for config_name in CONFIGS for mode in MODES}
    extracted = [json.loads(line) for line in (out_dir / EXTRACT_FILE.name).open(encoding="utf-8")]
    (out_dir / "results_summary.md").write_text(summary(items, results, extracted, config_settings()), encoding="utf-8")
    print(f"Dựng lại {out_dir / 'results_summary.md'} từ per_item (không chạy lại truy xuất)")


def write_part_e_section(part_dir) -> None:
    """Mục 12 của results/results_summary.md (bảng chính A–D): bảng riêng phần E + bảng A+B ĐẶT CẠNH A+B+E (không thay
    bảng chính). Đọc per_item của lần chạy 2.3 (results/) và của phần E (results/part_e/) — không chạy lại truy xuất."""
    main_rows = {(config_name, mode): [json.loads(line) for line in
                                       (RESULTS / f"per_item_{config_name}_{mode}.jsonl").open(encoding="utf-8")]
                 for config_name in CONFIGS for mode in MODES}
    e_rows = {(config_name, mode): [json.loads(line) for line in
                                    (part_dir / f"per_item_{config_name}_{mode}.jsonl").open(encoding="utf-8")]
              for config_name in CONFIGS for mode in MODES}
    title = "## 12. Phần E (thêm sau lần chạy đầu)"
    lines = [title, "",
             "50 câu \"trùng từ\" (25 VJ / 25 VN, overlap từ TB ~0,85) NỐI vào rag_eval_v2.jsonl SAU lần chạy 2.3 — xem "
             "thẻ dữ liệu mục 9. Chạy riêng (Pha 1 extract + Pha 2, cùng tham số 2.3), kết quả ở results/part_e/. Các mục "
             "1–11 ở trên chỉ gồm phần A–D, không đổi.", "",
             "### Phần E riêng", "", "| Cấu hình | Chế độ " + METRIC_HEADER, "|---|---" + METRIC_RULE]
    for config_name in CONFIGS:
        for mode in MODES:
            lines.append(f"| {config_name} | {mode} " + metric_cells(metrics(e_rows[(config_name, mode)])))
    lines += ["", "### A + B (bảng chính) và A + B + E đặt cạnh nhau", "",
              "| Cấu hình | Chế độ | A+B Hit@1 | A+B Hit@5 | A+B Hit@10 | A+B MRR@10 | A+B nDCG@10 | A+B+E Hit@1 | "
              "A+B+E Hit@5 | A+B+E Hit@10 | A+B+E MRR@10 | A+B+E nDCG@10 |", "|---|---|" + "---|" * 10]
    for config_name in CONFIGS:
        for mode in MODES:
            ab = [row for row in main_rows[(config_name, mode)] if row["part"] in "AB"]
            abe = ab + e_rows[(config_name, mode)]
            cells = []
            for values in (metrics(ab), metrics(abe)):
                cells += [f"{values[key]:.3f}" for key in ("hit@1", "hit@5", "hit@10", "mrr@10", "ndcg@10")]
            lines.append(f"| {config_name} | {mode} | " + " | ".join(cells) + " |")
    lines += ["", f"n: A+B = {len([r for r in main_rows[CONFIGS[0], MODES[0]] if r['part'] in 'AB'])}, A+B+E = "
                  f"{len([r for r in main_rows[CONFIGS[0], MODES[0]] if r['part'] in 'AB']) + len(e_rows[CONFIGS[0], MODES[0]])}.",
              ""]
    summary_path = RESULTS / "results_summary.md"
    text = summary_path.read_text(encoding="utf-8")
    if title in text:
        text = text[:text.index(title)].rstrip("\n") + "\n"
    summary_path.write_text(text.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    print(f"Ghi mục 12 vào {summary_path}")


def item_tasks(item: dict, extracted: dict | None, mode: str) -> list[SearchTask]:
    if mode == "faq":
        if item["part"] != "A":
            return []
        question = base.strip_numbering(item["faq_questions"][0])
        return [SearchTask("policy", question, question, list(SUPPORTED_AIRLINES), list(POLICY_CATEGORIES),
                           detect_scope(question))]
    if mode == "raw":
        question = item["question"]
        return [SearchTask("policy", question, question, list(SUPPORTED_AIRLINES), list(POLICY_CATEGORIES),
                           detect_scope(question))]
    if not extracted or not extracted["tasks"]:
        return []                                   # hệ thống thật không truy xuất → trượt
    return [SearchTask(**task) for task in extracted["tasks"]]


async def run_item(config_name: str, tasks: list[SearchTask], settings: retrieval.RetrievalSettings) -> ItemRun:
    run = ItemRun()
    steps = step_timer.start_turn()
    started = time.perf_counter()
    pooled: list[Ranked] = []
    for task in tasks:
        try:
            pooled += await RUNNERS[config_name](task, settings, run)
        except Exception as error:  # noqa: BLE001 — 1 câu lỗi không làm hỏng cả lần chạy, ghi lại
            run.errors.append(f"{type(error).__name__}: {error}")
    run.total_ms = (time.perf_counter() - started) * 1000
    run.embed_ms = steps["embed"].ms if "embed" in steps else 0.0
    run.rerank_ms = steps["rerank"].ms if "rerank" in steps else 0.0
    run.ranked = merge_ranked(pooled)
    run.pooled = pooled
    return run


def merge_ranked(pooled: list[Ranked]) -> list[Ranked]:
    """Gộp nhiều tác vụ / nhiều hãng: điểm giảm dần (hoà → chunk_id), bỏ trùng chunk, top 10."""
    seen, merged = set(), []
    for item in sorted(pooled, key=lambda ranked: (-ranked.score, ranked.chunk_id)):
        if item.chunk_id not in seen:
            seen.add(item.chunk_id)
            merged.append(item)
    return merged[:TOP_K]


async def run_d4(task: SearchTask, settings: retrieval.RetrievalSettings, run: ItemRun) -> list[Ranked]:
    """retrieve() của hệ thống: chunk được chọn (used) — chính sách theo điểm rerank, khuyến mãi theo điểm hybrid."""
    result = await retrieval.retrieve(task.query, task.categories, task.airlines, task.scope, settings=settings,
                                      question=task.question)
    if result.status == "error":
        run.errors.append("retrieve error")
    reranks = [candidate.rerank for candidate in result.candidates if candidate.rerank is not None]
    if reranks:
        run.max_rerank = max(run.max_rerank or float("-inf"), max(reranks))
    used = [candidate for candidate in result.candidates if candidate.used]
    return [Ranked(candidate.chunk_id, candidate.rerank if candidate.rerank is not None else candidate.hybrid_score,
                   candidate.url, candidate.section, candidate.airline) for candidate in used]


async def run_hybrid_norerank(task: SearchTask, settings: retrieval.RetrievalSettings, run: ItemRun) -> list[Ranked]:
    """hybrid_search (prefetch / giữ sau RRF như D4) → bỏ trùng + cắt chunk → choose_chunks theo điểm RRF với ngưỡng rerank
    = 0 (giữ ràng buộc đa dạng của D4: tối đa / trang, họ fare-types, bỏ trùng content_hash), top 10."""
    keep, prefetch = settings.search_sizes()
    hits = await hybrid_search(task.query, task.categories, task.airlines, task.scope, limit=keep, candidates=prefetch)
    if not hits and task.scope:
        hits = await hybrid_search(task.query, task.categories, task.airlines, None, limit=keep, candidates=prefetch)
    unique = retrieval.prune_chunks(retrieval.deduplicate(hits, settings.near_dup_ratio), settings)
    ranked = [(index, float(hit.score)) for index, hit in enumerate(unique)]
    no_rerank = replace(settings, min_rerank=0.0, rel_threshold=0.0, top_k=TOP_K)
    chosen = retrieval.choose_chunks(unique, ranked, no_rerank, fallback=True)
    return [to_ranked(hit) for hit in chosen]


async def run_dense_only(task: SearchTask, settings: retrieval.RetrievalSettings, run: ItemRun) -> list[Ranked]:
    vector = await embeddings.aembed_query(task.query)
    return await single_branch(task, vector, DENSE)


async def run_bm25_only(task: SearchTask, settings: retrieval.RetrievalSettings, run: ItemRun) -> list[Ranked]:
    indices, values = query_sparse(task.query)
    if not indices:
        return []
    return await single_branch(task, models.SparseVector(indices=indices, values=values), SPARSE)


async def single_branch(task: SearchTask, query, using: str) -> list[Ranked]:
    """1 nhánh Qdrant (dense hoặc sparse) với ĐÚNG bộ lọc của hệ thống (build_filter); không ra gì + có lọc phạm vi →
    thử lại không lọc phạm vi (như hybrid trong retrieval)."""
    for scope in ((task.scope, None) if task.scope else (None,)):
        response = await get_async_client().query_points(
            COLLECTION_NAME, query=query, using=using, query_filter=build_filter(task.categories, task.airlines, scope),
            limit=TOP_K, with_payload=True)
        if response.points:
            return [to_ranked(point) for point in response.points]
    return []


def to_ranked(point) -> Ranked:
    payload = point.payload or {}
    return Ranked(str(point.id), float(point.score), payload.get("source_url"), payload.get("section"),
                  payload.get("airline"))


RUNNERS = {"bm25_only": run_bm25_only, "dense_only": run_dense_only, "hybrid_norerank": run_hybrid_norerank,
           "d4": run_d4, "d4_top10": run_d4}


# ── chấm ─────────────────────────────────────────────────────────────────────────────────────────────────────

def gold_by_airline(item: dict) -> dict[str, set[str]]:
    airlines = set(item["relevant"]) | set(item["equivalent"])
    return {airline: set(item["relevant"].get(airline, [])) | set(item["equivalent"].get(airline, []))
            for airline in airlines}


def score_item(item: dict, run: ItemRun, tasks: list[SearchTask], mode: str) -> dict:
    ids = [ranked.chunk_id for ranked in run.ranked]
    gold = gold_by_airline(item)
    gold_all = set().union(*gold.values()) if gold else set()
    first = next((rank for rank, chunk_id in enumerate(ids, 1) if chunk_id in gold_all), None)
    row = {"id": item["id"], "part": item["part"], "mode": mode, "n_tasks": len(tasks),
           "top10": [ranked.__dict__ for ranked in run.ranked], "first_gold_rank": first,
           **{f"hit@{level}": bool(first and first <= level) for level in HIT_LEVELS},
           "rr": 1 / first if first else 0.0, "ndcg@10": ndcg(ids, gold_all, item),
           "total_ms": round(run.total_ms, 1), "embed_ms": round(run.embed_ms, 1), "rerank_ms": round(run.rerank_ms, 1),
           "max_rerank": run.max_rerank, "errors": run.errors}
    if item["part"] == "C":
        # hệ thống GIỮ RIÊNG từng hãng (retrieval._retrieve_policy: mỗi hãng top_k riêng, context "▶ HÃNG XX" riêng,
        # final_response sinh riêng từng hãng) → mỗi hãng chấm trên danh sách CỦA HÃNG ĐÓ (top 10 theo điểm), không cắt
        # top 10 chung (lần chạy 1 cắt chung → chặt hơn hệ thống). Cấu hình không tách hãng (baseline): danh sách của
        # hãng = phần thuộc hãng đó trong kết quả tìm chung.
        by_airline = airline_lists(run.pooled)
        row["top10_by_airline"] = {airline: [ranked.chunk_id for ranked in items] for airline, items in by_airline.items()}
        covered = {airline: any(ranked.chunk_id in chunks for ranked in by_airline.get(airline, []))
                   for airline, chunks in gold.items()}
        row["hit_by_airline"] = covered
        row["hit@10_all_airlines"] = bool(covered) and all(covered.values())
        row["hit@10_any_airline"] = any(covered.values())
    return row


def airline_lists(pooled: list[Ranked]) -> dict[str, list[Ranked]]:
    """Danh sách riêng từng hãng: chunk của hãng, điểm giảm dần (hoà → chunk_id), bỏ trùng, top 10 / hãng."""
    lists: dict[str, list[Ranked]] = defaultdict(list)
    for ranked in merge_all(pooled):
        if len(lists[ranked.airline]) < TOP_K:
            lists[ranked.airline].append(ranked)
    return dict(lists)


def merge_all(pooled: list[Ranked]) -> list[Ranked]:
    seen, merged = set(), []
    for item in sorted(pooled, key=lambda ranked: (-ranked.score, ranked.chunk_id)):
        if item.chunk_id not in seen:
            seen.add(item.chunk_id)
            merged.append(item)
    return merged


def ndcg(ids: list[str], gold_all: set[str], item: dict) -> float:
    """Nhãn nhị phân; lý tưởng = min(|relevant|, 10) vị trí đầu (equivalent là bản thay thế, không cộng vào lý tưởng);
    lấy được cả relevant lẫn equivalent có thể vượt 1 → cắt 1."""
    relevant_count = sum(len(chunks) for chunks in item["relevant"].values())
    if not relevant_count:
        return 0.0
    dcg = sum(1 / math.log2(rank + 1) for rank, chunk_id in enumerate(ids, 1) if chunk_id in gold_all)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(relevant_count, TOP_K) + 1))
    return round(min(dcg / ideal, 1.0), 4)


async def misses(items: list[dict], rows: list[dict]) -> list[dict]:
    """Câu A, B trượt Hit@10, C trượt Hit@10 đủ hãng ở d4 + extract — kèm top 10 và đoạn đúng (đọc nội dung từ Qdrant)."""
    by_id = {item["id"]: item for item in items}
    missed = [row for row in rows if (row["part"] in HIT_PARTS and not row["hit@10"])
              or (row["part"] == "C" and not row["hit@10_all_airlines"])]
    wanted = {ranked["chunk_id"] for row in missed for ranked in row["top10"]}
    for row in missed:
        item = by_id[row["id"]]
        wanted |= {chunk_id for chunks in item["relevant"].values() for chunk_id in chunks}
    texts = chunk_texts(wanted)
    records = []
    for row in missed:
        item = by_id[row["id"]]
        records.append({"id": row["id"], "part": row["part"], "question": item["question"], "style": item["style"],
                        "airlines": item["airlines"], "topic": item["topic"], "faq_questions": item["faq_questions"],
                        "relevant": {airline: [texts.get(chunk_id, {"chunk_id": chunk_id}) for chunk_id in chunks]
                                     for airline, chunks in item["relevant"].items()},
                        "equivalent": item["equivalent"],
                        "top10": [{**ranked, **texts.get(ranked["chunk_id"], {})} for ranked in row["top10"]],
                        "hit_by_airline": row.get("hit_by_airline")})
    return records


def chunk_texts(chunk_ids: set[str]) -> dict[str, dict]:
    points = get_client().retrieve(COLLECTION_NAME, ids=sorted(chunk_ids), with_payload=True) if chunk_ids else []
    return {str(point.id): {"chunk_id": str(point.id), "title": (point.payload or {}).get("title"),
                            "section": (point.payload or {}).get("section"), "url": (point.payload or {}).get("source_url"),
                            "text": (point.payload or {}).get("text")} for point in points}


def write_jsonl(path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ── cấu hình chạy ────────────────────────────────────────────────────────────────────────────────────────────

def run_config(digest: dict, started_at: str, settings: dict, load_seconds: float) -> dict:
    import torch                                    # import trong hàm: chỉ ghi thông tin thiết bị
    aliases = {alias.alias_name: alias.collection_name for alias in get_client().get_aliases().aliases}
    descriptions = {
        "bm25_only": f"1 nhánh sparse BM25 (rag/sparse.query_sparse), bộ lọc build_filter, top {TOP_K}",
        "dense_only": f"1 nhánh dense ({embeddings.EMBED_MODEL_NAME}), bộ lọc build_filter, top {TOP_K}",
        "hybrid_norerank": "hybrid_search (dense + BM25, RRF trong Qdrant; prefetch / rrf_keep như D4) → deduplicate → "
                           "prune_chunks → choose_chunks theo điểm RRF, min_rerank = rel_threshold = 0 (ràng buộc đa dạng "
                           f"D4), top {TOP_K}; không tách theo hãng",
        "d4": "retrieval.retrieve() của hệ thống, settings_from_config() (.env đang chạy); top = chunk được chọn theo "
              "điểm rerank; nhiều hãng tách riêng từng hãng như hệ thống",
        "d4_top10": "như d4 nhưng min_rerank = rel_threshold = 0, không giới hạn token context → luôn lấy đủ top 10 "
                    "(giữ giới hạn đoạn / trang, họ fare-types, bỏ trùng)",
    }
    return {
        "dataset": str(DATASET.name), "parts": digest["parts"], "sha256_parts": digest["sha256_parts"],
        "sha256_AD": digest["sha256_AD"], "sha256_AE": digest["sha256_AE"], "started_at": started_at,
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "collection": COLLECTION_NAME, "collection_target": aliases.get(COLLECTION_NAME, COLLECTION_NAME),
        "configs": {name: {"description": descriptions[name], "settings": settings[name].as_dict()} for name in CONFIGS},
        "modes": {"raw": "câu nguyên văn; lọc VN + VJ (tách riêng từng hãng ở d4); phạm vi detect_scope(câu); "
                         "category chính sách",
                  "extract": "tác vụ policy / promo của Pha 1 (extract_queries.jsonl); không có → trượt"},
        "merge": "nhiều tác vụ / nhiều hãng: gộp theo điểm của cấu hình giảm dần (d4: điểm rerank — cùng 1 model, so được "
                 "giữa các hãng), bỏ trùng chunk_id, top 10",
        "models": {"embedding": embeddings.EMBED_MODEL_NAME, "reranker": embeddings.RERANK_MODEL_NAME,
                   "embed_device": embeddings.resolve_device("EMBED_DEVICE"),
                   "rerank_device": embeddings.resolve_device("RERANK_DEVICE"),
                   "rerank_max_len": config.RAG_RERANK_MAX_LEN, "rerank_fp16": config.RAG_RERANK_FP16,
                   "rerank_batch": config.RAG_RERANK_BATCH,
                   "extract": f"llama-server {config.LLAMACPP_URL}, GGUF {extract_gguf_name()} (prompt FT, temperature 0)"},
        "device": {"cuda": torch.cuda.is_available(),
                   "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None},
        "model_load_seconds": round(load_seconds, 1),
        "notes": ["Embedding chạy CPU theo .env (EMBED_DEVICE=cpu — cấu hình chạy thật, nhường VRAM cho llama-server); "
                  "reranker GPU. llama-server đã tắt trước Pha 2.",
                  "Đường truy xuất không dùng cache Redis (Redis chỉ lưu vé) — không cần tắt; script không ghi Redis.",
                  "Extract KHÔNG fallback OpenAI: lỗi model local → câu đó không có tác vụ (trượt ở chế độ extract).",
                  f"RAG_MIN_CHUNK_WORDS = {config.RAG_MIN_CHUNK_WORDS} theo .env đang chạy."]}


def extract_gguf_name() -> str:
    return os.path.basename(os.getenv("EXTRACT_GGUF", "")) or "(không đọc được EXTRACT_GGUF)"


# ── báo cáo ──────────────────────────────────────────────────────────────────────────────────────────────────

def summary(items: list[dict], results: dict, extracted: list[dict], settings: dict) -> str:
    by_id = {item["id"]: item for item in items}
    lines = [f"# rag_eval_v2 — kết quả truy xuất ({datetime.now():%d/%m/%Y})", "",
             f"Bộ dữ liệu: {DATASET.name} ({len(items)} câu, sha256 khớp thẻ dữ liệu). Chấm nghiêm ngặt: đoạn đúng = "
             "relevant ∪ equivalent; không giám khảo. Top 10 sau gộp (nhiều tác vụ / hãng: điểm giảm dần, bỏ trùng).", ""]
    lines += main_table(results)
    lines += part_tables(results)
    lines += breakdown_tables(results[("d4", "extract")], by_id)
    lines += stability_tables(results, by_id)
    lines += d_tables(results, settings["d4"])
    lines += latency_table(results)
    lines += extract_tables(extracted, by_id)
    lines += miss_examples(results[("d4", "extract")], by_id)
    return "\n".join(lines) + "\n"


def metrics(rows: list[dict]) -> dict:
    if not rows:
        return {}
    return {**{f"hit@{level}": statistics.mean(row[f"hit@{level}"] for row in rows) for level in HIT_LEVELS},
            "mrr@10": statistics.mean(row["rr"] for row in rows), "ndcg@10": statistics.mean(row["ndcg@10"] for row in rows),
            "n": len(rows)}


def metric_cells(values: dict) -> str:
    if not values:
        return "| – | – | – | – | – | 0 |"
    return (f"| {values['hit@1']:.3f} | {values['hit@5']:.3f} | {values['hit@10']:.3f} | {values['mrr@10']:.3f} | "
            f"{values['ndcg@10']:.3f} | {values['n']} |")


METRIC_HEADER = "| Hit@1 | Hit@5 | Hit@10 | MRR@10 | nDCG@10 | n |"
METRIC_RULE = "|---|---|---|---|---|---|"


def main_table(results: dict) -> list[str]:
    present = "".join(sorted({row["part"] for row in results[CONFIGS[0], MODES[0]]} & set(HIT_PARTS)))
    lines = [f"## 1. Bảng chính — phần {' + '.join(present)} gộp", "", "| Cấu hình | Chế độ " + METRIC_HEADER,
             "|---|---" + METRIC_RULE]
    for config_name in CONFIGS:
        for mode in MODES:
            rows = [row for row in results[(config_name, mode)] if row["part"] in HIT_PARTS]
            lines.append(f"| {config_name} | {mode} " + metric_cells(metrics(rows)))
    lines.append("")
    return lines


def part_tables(results: dict) -> list[str]:
    lines = ["## 2. Theo phần — d4", "", "| Chế độ | Phần " + METRIC_HEADER, "|---|---" + METRIC_RULE]
    for mode in MODES:
        for part in "AB":
            rows = [row for row in results[("d4", mode)] if row["part"] == part]
            lines.append(f"| {mode} | {part} " + metric_cells(metrics(rows)))
    lines += ["", "### Phần C (23 câu, đáp án của 2 hãng)", "", "| Cấu hình | Chế độ | Hit@10 đủ hãng | Hit@10 ≥ 1 hãng |",
              "|---|---|---|---|"]
    for config_name in CONFIGS:
        for mode in MODES:
            rows = [row for row in results[(config_name, mode)] if row["part"] == "C"]
            if rows:
                lines.append(f"| {config_name} | {mode} | {statistics.mean(row['hit@10_all_airlines'] for row in rows):.3f} | "
                             f"{statistics.mean(row['hit@10_any_airline'] for row in rows):.3f} |")
    lines.append("")
    return lines


def breakdown_tables(rows: list[dict], by_id: dict) -> list[str]:
    ab = [row for row in rows if row["part"] in "AB"]
    lines = ["## 3. d4 + extract — tách theo hãng, kiểu viết, topic (A + B)", ""]
    for title, key in (("Hãng", lambda row: by_id[row["id"]]["airlines"][0]),
                       ("Kiểu viết", lambda row: by_id[row["id"]]["style"]),
                       ("Topic", lambda row: by_id[row["id"]]["topic"])):
        groups = defaultdict(list)
        for row in ab:
            groups[key(row)].append(row)
        lines += [f"### {title}", "", f"| {title} " + METRIC_HEADER, "|---" + METRIC_RULE]
        for name, members in sorted(groups.items(), key=lambda pair: -len(pair[1])):
            lines.append(f"| {name} " + metric_cells(metrics(members)))
        lines.append("")
    return lines


def stability_tables(results: dict, by_id: dict) -> list[str]:
    lines = ["## 4. Phần B — độ ổn định 4 biến thể", "",
             "| Cấu hình | Chế độ | Câu gốc cả 4 biến thể Hit@5 | " + " | ".join(f"Hit@5 {style}" for style in STYLES) + " |",
             "|---|---|---|" + "---|" * len(STYLES)]
    for config_name in CONFIGS:
        for mode in MODES:
            rows = [row for row in results[(config_name, mode)] if row["part"] == "B"]
            groups = defaultdict(list)
            for row in rows:
                groups[row["id"].rsplit("-", 1)[0]].append(row)
            if not rows:
                continue
            stable = mean_text([all(member["hit@5"] for member in members) for members in groups.values()])
            by_style = [mean_text([row["hit@5"] for row in rows if by_id[row["id"]]["style"] == style]) for style in STYLES]
            lines.append(f"| {config_name} | {mode} | {stable} ({sum(all(m['hit@5'] for m in g) for g in groups.values())}"
                         f"/{len(groups)}) | " + " | ".join(by_style) + " |")
    lines.append("")
    return lines


def d_tables(results: dict, d4: retrieval.RetrievalSettings) -> list[str]:
    lines = ["## 5. Phần D — điểm rerank cao nhất (d4)", "",
             f"Ngưỡng của hệ thống: min_rerank = {d4.min_rerank} (chunk dưới ngưỡng không được chọn; nhiều hãng mà không "
             f"hãng nào qua ngưỡng → vẫn đưa {retrieval.POLICY_FALLBACK_CHUNKS} chunk cao nhất).", "",
             "| Chế độ | id | Điểm rerank cao nhất | Vượt ngưỡng |", "|---|---|---|---|"]
    for mode in MODES:
        rows = [row for row in results[("d4", mode)] if row["part"] == "D"]
        for row in rows:
            score = row["max_rerank"]
            lines.append(f"| {mode} | {row['id']} | {score if score is not None else '–'} | "
                         f"{'có' if score is not None and score >= d4.min_rerank else 'không'} |")
        above = sum(1 for row in rows if row["max_rerank"] is not None and row["max_rerank"] >= d4.min_rerank)
        lines.append(f"| {mode} | **tổng** | | **{above} / {len(rows)} vượt ngưỡng** |")
    lines.append("")
    return lines


def mean_text(values: list) -> str:
    """Trung bình 3 chữ số; nhóm rỗng (chạy thử ít câu) → "–"."""
    return f"{statistics.mean(values):.3f}" if values else "–"


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return ordered[index]


def latency_table(results: dict) -> list[str]:
    lines = ["## 6. Độ trễ (ms / câu, không tính Pha 1 extract)", "",
             "Tổng = thời gian thực của cả câu. Embed (CPU theo .env) và rerank (GPU) đo bằng step_timer của hệ thống = "
             "TỔNG thời gian các lần gọi: d4 lọc 2 hãng (mọi câu raw, câu extract không nêu hãng) rerank 2 hãng SONG SONG "
             "→ rerank có thể lớn hơn tổng thời gian thực; khi đó không tách được phần tìm kiếm (ghi \"song song\"). "
             "Tìm + khác = tổng − embed − rerank, chỉ tính trên câu không chạy song song.", "",
             "| Cấu hình | Chế độ | Tổng p50 | Tổng p90 | Embed p50 | Tìm + khác p50 | Rerank p50 (tổng các lần gọi) | "
             "Rerank p90 | Câu rerank song song |", "|---|---|---|---|---|---|---|---|---|"]
    for config_name in CONFIGS:
        for mode in MODES:
            rows = [row for row in results[(config_name, mode)] if row["n_tasks"]]
            total = [row["total_ms"] for row in rows]
            embed = [row["embed_ms"] for row in rows]
            rerank = [row["rerank_ms"] for row in rows]
            sequential = [row for row in rows if row["total_ms"] >= row["embed_ms"] + row["rerank_ms"]]
            search = [row["total_ms"] - row["embed_ms"] - row["rerank_ms"] for row in sequential]
            parallel = len(rows) - len(sequential)
            search_text = f"{percentile(search, .5):.0f}" if search else "song song"
            lines.append(f"| {config_name} | {mode} | {percentile(total, .5):.0f} | {percentile(total, .9):.0f} | "
                         f"{percentile(embed, .5):.0f} | {search_text} | {percentile(rerank, .5):.0f} | "
                         f"{percentile(rerank, .9):.0f} | {parallel} |")
    lines.append("")
    return lines


def extract_tables(extracted: list[dict], by_id: dict) -> list[str]:
    with_retrieval = [row for row in extracted if row["tasks"]]
    kinds = Counter(task["kind"] for row in extracted for task in row["tasks"])
    intents = Counter(intent for row in extracted for intent in row["intents"])
    latency = [row["latency_ms"] for row in extracted]
    lines = ["## 7. Pha 1 — extract (llama-server, model v3)", "",
             f"- {len(extracted)} câu; **{len(with_retrieval)} câu có tác vụ truy xuất** "
             f"(tác vụ policy {kinds['policy']}, promo {kinds['promo']}); lỗi model local "
             f"{sum(1 for row in extracted if row['error'])}.",
             f"- Intent model trả (mọi tác vụ): {', '.join(f'{name} {number}' for name, number in intents.most_common())}.",
             f"- Câu có ≥ 2 tác vụ truy xuất: {sum(1 for row in extracted if len(row['tasks']) > 1)}.",
             f"- Độ trễ extract p50 {percentile(latency, .5):.0f} ms, p90 {percentile(latency, .9):.0f} ms.", ""]
    wrong = [row for row in extracted if not row["tasks"] and by_id[row["id"]]["part"] != "D"]
    lines += [f"### Câu A / B / C extract KHÔNG ra tác vụ truy xuất ({len(wrong)}) — trượt ở chế độ extract", "",
              "| id | Câu | Intent model trả | Lỗi |", "|---|---|---|---|"]
    lines += [f"| {row['id']} | {base.cell(by_id[row['id']]['question'])} | {', '.join(row['intents']) or '–'} | "
              f"{row['error'] or ''} |" for row in wrong]
    airline_miss = [row for row in extracted if row["tasks"] and by_id[row["id"]]["part"] in "AB"
                    and by_id[row["id"]]["airlines"][0] not in row["airlines_detected"]]
    lines += ["", f"### Câu A / B mà hãng nhận diện không gồm hãng của câu ({len(airline_miss)})", "",
              "| id | Câu | Hãng đúng | Hãng nhận diện |", "|---|---|---|---|"]
    lines += [f"| {row['id']} | {base.cell(by_id[row['id']]['question'])} | {by_id[row['id']]['airlines'][0]} | "
              f"{', '.join(row['airlines_detected'])} |" for row in airline_miss]
    d_rows = [row for row in extracted if by_id[row["id"]]["part"] == "D"]
    lines += ["", "### Phần D — intent model trả", "", "| id | Intent |", "|---|---|"]
    lines += [f"| {row['id']} | {', '.join(row['intents']) or '–'} |" for row in d_rows]
    lines.append("")
    return lines


def miss_examples(rows: list[dict], by_id: dict) -> list[str]:
    missed = [row for row in rows if (row["part"] in HIT_PARTS and not row["hit@10"])
              or (row["part"] == "C" and not row["hit@10_all_airlines"])]
    rng = random.Random(SEED)
    sample = sorted(rng.sample(missed, min(MISS_EXAMPLES, len(missed))), key=lambda row: row["id"])
    texts = chunk_texts({chunk_id for row in sample for chunks in by_id[row["id"]]["relevant"].values()
                         for chunk_id in chunks[:1]} | {row["top10"][0]["chunk_id"] for row in sample if row["top10"]})
    lines = [f"## 8. {len(sample)} ví dụ trượt (d4 + extract, seed {SEED}; tổng trượt {len(missed)})", "",
             "| id | Câu hỏi | Đoạn đúng (trang › mục) | Top 1 (trang › mục) |", "|---|---|---|---|"]
    for row in sample:
        item = by_id[row["id"]]
        gold_id = next((chunks[0] for chunks in item["relevant"].values() if chunks), None)
        gold, top = texts.get(gold_id, {}), texts.get(row["top10"][0]["chunk_id"], {}) if row["top10"] else {}
        lines.append(f"| {row['id']} | {base.cell(item['question'])} | {base.cell(where(gold))} | "
                     f"{base.cell(where(top)) if top else '(không truy xuất)'} |")
    lines.append("")
    return lines


def where(chunk: dict) -> str:
    return f"{chunk.get('title') or ''} › {chunk.get('section') or ''}" if chunk else "–"


if __name__ == "__main__":
    main()
