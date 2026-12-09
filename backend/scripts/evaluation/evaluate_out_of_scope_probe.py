"""
scripts/evaluation/evaluate_out_of_scope_probe.py — đo model extract LOCAL (llama-server) trên bộ câu ngoài phạm vi
data/eval/oos_probe.json (95 câu, 09/12/2026: đời thường, câu "bẫy" có chữ vé / bay / đặt, đoạn văn dán nhầm, câu có ngày).
KHÔNG dùng để train (17_write_out_of_scope_samples bỏ mẫu gần trùng bộ này). Không gọi OpenAI, không nạp model RAG, không ghi DB.

    python -m scripts.evaluation.evaluate_out_of_scope_probe            # cần llama-server /health ok

Mỗi câu chạy 2 trạng thái: chưa tìm vé (search_filters rỗng) và đang có kết quả HAN→SGN. Dựng phần user đúng như node
(extract_intent_node.build_user_text) — đo CHÍNH model (09/12/2026 đã gỡ chốt chặn unfounded_searches trong node).
Mốc: ft-v4 BAD 6 (trống) / 9 (có kết quả); ft-v5 (8_final) BAD 2 / 1.
Phân loại: OK = toàn out_of_scope; BAD = có search_flight / filter_sort / analyze (bot hiện form / tìm vé — lỗi nặng lúc
demo); SOFT = policy / promo (tìm kho + LLM trả lời "chưa có thông tin"); LỖI = model trả JSON hỏng (chạy thật → OpenAI).
Ghi: data/eval/out/oos_probe_<giờ>.md + .jsonl.
"""
import asyncio
import json
import sys
from collections import Counter
from datetime import datetime

from app.ai_orchestrator.graph.nodes import extract_intent_node as node
from app.ai_orchestrator.llm import extract_health, local_extract
from scripts.evaluation import paths as eval_paths
from scripts.paths import DATA

PROBE = DATA / "eval" / "oos_probe.json"
CURRENT_TIME = datetime(2026, 12, 9, 14, 30)       # cố định → chạy lại so được (ngày trong câu đều sau mốc này)
SEARCH_STATE = {"origin": "HAN", "destination": "SGN", "departure_date": "2026-12-20", "adults": 1}
STATES = {"trống": {}, "có kết quả": SEARCH_STATE}
BAD = {"search_flight", "filter_sort_flights", "analyze_flights"}
SOFT = {"policy_question", "promo_search"}
ERROR = "LỖI"


def main() -> int:
    cases = json.loads(PROBE.read_text(encoding="utf-8"))
    extract_health.require_llama_health()
    rows = asyncio.run(run_all(cases))
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out = eval_paths.OUT_DIR / f"oos_probe_{stamp}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                                         encoding="utf-8")
    report = build_report(rows, len(cases))
    out.with_suffix(".md").write_text(report, encoding="utf-8")
    print(report)
    print(f"Đã ghi {out}.md và .jsonl")
    return 0


async def run_all(cases: list[dict]) -> list[dict]:
    await local_extract.startup()
    rows = []
    try:
        for state_name, filters in STATES.items():
            for case in cases:
                rows.append(await probe_case(case, state_name, filters))
    finally:
        await local_extract.shutdown()
    return rows


async def probe_case(case: dict, state_name: str, filters: dict) -> dict:
    state = {"user_message": case["text"], "search_filters": filters}
    user_text = node.build_user_text(state, node.format_current_time(CURRENT_TIME))
    try:
        output = await node.extract_with_local_model(user_text)
    except local_extract.LocalExtractError as error:
        return {**case, "state": state_name, "model": [ERROR], "error": error.reason, "model_verdict": ERROR}
    tasks = output.tasks or []
    model_intents = [node.intent_of(task).value for task in tasks]
    model_output = [task.model_dump(mode="json", exclude_none=True) for task in tasks]
    return {**case, "state": state_name, "model": model_intents, "model_output": model_output,
            "model_verdict": verdict(model_intents)}


def verdict(intents: list[str]) -> str:
    if ERROR in intents:
        return ERROR
    if any(intent in BAD for intent in intents):
        return "BAD"
    if any(intent in SOFT for intent in intents):
        return "SOFT"
    return "OK" if intents else "RỖNG"


def build_report(rows: list[dict], case_count: int) -> str:
    lines = [f"# Bộ đo ngoài phạm vi — {datetime.now():%d/%m/%Y %H:%M}", "",
             f"{case_count} câu × {len(STATES)} trạng thái. Model local: {local_extract.completion_url()}", "",
             "| Trạng thái | OK | SOFT | BAD | LỖI |", "|---|---|---|---|---|"]
    for state_name in STATES:
        state_rows = [row for row in rows if row["state"] == state_name]
        counts = Counter(row["model_verdict"] for row in state_rows)
        lines.append(f"| {state_name} | {counts['OK']} | {counts['SOFT']} | {counts['BAD']} | {counts[ERROR]} |")
    lines += ["", "## Câu không OK", ""]
    for row in rows:
        if row["model_verdict"] != "OK":
            lines.append(f"- [{row['model_verdict']}] ({row['state']}, {row['group']}) "
                         f"{row['text'][:100]} — {row.get('model_output') or row.get('error')}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
