"""
scripts/evaluation/cache_extract_queries.py — chạy extract THẬT (extract_intent_node, EXTRACT_PROVIDER của .env) 1 lần cho các câu
biến thể của bộ eval truy xuất, lưu câu truy vấn node policy sẽ dựng → rag_eval --use-extract-cache đo theo luồng thật.

    python -m scripts.evaluation.cache_extract_queries                  # dev, nhóm không dấu + viết tắt + sai chính tả
    python -m scripts.evaluation.cache_extract_queries --set all --groups "không dấu"

Câu truy vấn là đầu ra extract (không có bước viết lại nào khác): node policy dùng policy_retrieval_node.build_query =
"<topic_keyword>. <query_context>" (khách gõ không dấu thì model extract viết query_context có dấu — prompt extract-v4).
State mỗi câu: tin nhắn đơn, không lịch sử, không bộ lọc. Câu extract không ra task policy_question → query rỗng
(rag_eval giữ câu thô) và ghi lại intent để xem.
Đọc: data/eval/rag_eval.jsonl. GỌI LLM (llama-server nếu EXTRACT_PROVIDER=llamacpp; tắt / lỗi → OpenAI CHAT_MODEL).
Ghi: data/eval/extract_cache.jsonl. Không đụng DB / Qdrant.
EXTRACT_PROVIDER=llamacpp: kiểm llama-server /health trước khi chạy; câu nào extract_provider_used khác llamacpp (fallback
OpenAI) → DỪNG, KHÔNG ghi file (cache cũ giữ nguyên — cache lẫn kết quả OpenAI làm sai số liệu rag_eval --use-extract-cache).
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from app.ai_orchestrator.graph.nodes import extract_intent_node, policy_retrieval_node
from app.ai_orchestrator.llm import extract_health, local_extract
from app.core.enums import ChatIntent
from app.utils.helpers import intent_of
from scripts.evaluation import paths as eval_paths

DEFAULT_GROUPS = ["không dấu", "viết tắt", "sai chính tả"]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    # .env bật LangSmith cho app; script đo không cần trace (langsmith đọc biến lúc gọi LLM đầu tiên)
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    args = _parser().parse_args(argv)
    groups = [group.strip() for group in args.groups.split(",")]
    cases = [case for case in map(json.loads, Path(args.file).read_text(encoding="utf-8").splitlines())
             if case["group"] in groups and (args.set == "all" or case["split"] == args.set)]
    problem = extract_health.require_llama_health()
    if problem:
        print(f"DỪNG: {problem}")
        return 1
    rows = asyncio.run(extract_all(cases))
    fallback = extract_health.non_local_turns([row["provider"] for row in rows])
    if fallback:
        first = rows[fallback[0]]
        print(f"DỪNG: câu {first['id']} extract_provider_used = {first['provider']!r} (không phải llamacpp) — không ghi "
              f"{args.out}; kiểm llama-server rồi chạy lại")
        return 2
    out = Path(args.out)
    out.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    providers: dict[str, int] = {}
    for row in rows:
        providers[row["provider"]] = providers.get(row["provider"], 0) + 1
    print(f"{len(rows)} câu → {out}; provider: {providers}; "
          f"không ra task policy: {sum(1 for row in rows if not row['query'])}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.evaluation.cache_extract_queries",
                                     description="Chạy extract thật cho câu biến thể của bộ eval truy xuất")
    parser.add_argument("--file", default=str(eval_paths.RAG_EVAL))
    parser.add_argument("--set", default="dev", choices=["dev", "test", "all"])
    parser.add_argument("--groups", default=",".join(DEFAULT_GROUPS), help="các nhóm câu, cách nhau dấu phẩy")
    parser.add_argument("--out", default=str(eval_paths.EXTRACT_CACHE))
    return parser


async def extract_all(cases: list[dict]) -> list[dict]:
    """Tuần tự (llama-server xử lý 1 yêu cầu / lúc). startup / shutdown như main.lifespan của server."""
    await local_extract.startup()
    try:
        rows = []
        for case in cases:
            rows.append(await extract_case(case))
            if extract_health.non_local_turns([rows[-1]["provider"]]):
                break                               # fallback → main dừng, không chạy tiếp các câu còn lại
        return rows
    finally:
        await local_extract.shutdown()


async def extract_case(case: dict) -> dict:
    state = {"user_message": case["question"], "chat_history": {"messages": []}, "search_filters": {}}
    output = await extract_intent_node.extract_intent_node(state)
    tasks = output.get("tasks") or []
    task = next((t for t in tasks if intent_of(t) == ChatIntent.POLICY_QUESTION), None)
    entities = task.entities if task else None
    query = policy_retrieval_node.build_query(task, state) if task else ""
    row = {"id": case["id"], "group": case["group"], "question": case["question"],
           "provider": (output.get("_trace") or {}).get("extract_provider_used", output.get("error_msg", "?")),
           "intents": [intent_of(t).value for t in tasks],
           "topic_keyword": entities.topic_keyword if entities else None,
           "query_context": task.query_context if task else None,
           "preferred_airlines": (entities.preferred_airlines if entities else None) or [],
           "query": query}
    print(f"  {case['id']} [{row['provider']}] {row['intents']} · topic_keyword={row['topic_keyword']!r}")
    return row


if __name__ == "__main__":
    sys.exit(main())
