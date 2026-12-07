"""
scripts/maintenance/probe_stream_events.py — kiểm chứng trước khi làm streaming (Bước 0): KHÔNG gọi OpenAI, KHÔNG đọc / ghi DB.

Câu hỏi cần trả lời:
  1. Node gọi LLM bằng `ainvoke` khi graph chạy `astream_events(version="v2")` → có sự kiện `on_chat_model_stream` không?
     (LangChain chỉ đi đường stream khi model có `_astream` VÀ có handler stream của astream_events — kiểm bằng cách thay
     `ChatOpenAI._astream` bằng hàm giả và cho `_agenerate` ném lỗi: chạy được = ainvoke đã đi đường stream.)
  2. Token có gắn `metadata.langgraph_node` để lọc riêng node final_response không?
  3. Token của extract dự phòng (cùng lớp ChatOpenAI, node extract_intent) có lẫn vào không — lọc theo node có tách được?
  4. 2 lần gọi song song (sinh theo hãng) → phân biệt được từng lần gọi (run_id / tags)?
  5. Node phát sự kiện tuỳ chỉnh (`adispatch_custom_event`) trước khi gọi LLM → nhận được `on_custom_event`?
Dùng ĐÚNG đường gọi thật của final_response (`final_response_node.generate_reply` → PromptRunner → chat_model).

Chạy từ backend/:  venv/Scripts/python.exe -m scripts.maintenance.probe_stream_events
"""
import asyncio
from collections import defaultdict
from typing import TypedDict

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.ai_orchestrator.graph.nodes import final_response_node
from app.core import llm_setup

FAKE_TOKENS = {           # chọn câu trả lời giả theo chữ có trong prompt
    "EXTRACT": ['{"tasks"', ': []}'],
    "Vietjet": ["Vietjet ", "cho mang ", "7 kg ", "[VJ-1]."],
    "DEFAULT": ["Hành lý ", "xách tay ", "10 kg ", "[VN-", "2]."],
}


def fake_tokens_for(messages) -> list[str]:
    text = " ".join(str(message.content) for message in messages)
    if "EXTRACT_PROBE" in text:
        return FAKE_TOKENS["EXTRACT"]
    if "phần của Vietjet" in text:
        return FAKE_TOKENS["Vietjet"]
    return FAKE_TOKENS["DEFAULT"]


async def fake_astream(self, messages, stop=None, run_manager=None, **kwargs):
    for token in fake_tokens_for(messages):
        await asyncio.sleep(0.01)
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=token))
        if run_manager:
            await run_manager.on_llm_new_token(token, chunk=chunk)
        yield chunk


async def fake_agenerate(self, *args, **kwargs):
    raise RuntimeError("ainvoke đi đường KHÔNG stream (_agenerate) — sẽ không có token")


class ProbeState(TypedDict, total=False):
    question: str
    answer: str


async def extract_node(state: ProbeState) -> dict:
    # giả đường dự phòng OpenAI của extract_intent: cùng client extract_llm (lớp ChatOpenAI)
    await llm_setup.extract_llm.ainvoke("EXTRACT_PROBE: tách ý câu hỏi")
    return {}


async def final_node(state: ProbeState) -> dict:
    await adispatch_custom_event("final_prewritten", {"prewritten": "Dạ, mình tìm được 12 chuyến."})
    single = await final_response_node.generate_reply("[KIẾN THỨC NGHIỆP VỤ CHÍNH SÁCH]\nVN-2: …", state["question"])
    vn, vj = await asyncio.gather(
        final_response_node.generate_reply("ctx VN", state["question"], system_template="phần của Vietnam Airlines"),
        llm_setup.chat_model(final_response_node.config.FINAL_MODEL).ainvoke(
            "phần của Vietjet", config={"tags": ["airline:VJ"]}),
    )
    return {"answer": "\n".join([single.content, vn.content, vj.content])}


def build_probe_graph():
    graph = StateGraph(ProbeState)
    graph.add_node("extract_intent", extract_node)
    graph.add_node("final_response", final_node)
    graph.add_edge(START, "extract_intent")
    graph.add_edge("extract_intent", "final_response")
    graph.add_edge("final_response", END)
    return graph.compile(checkpointer=MemorySaver())


async def main() -> None:
    ChatOpenAI._astream = fake_astream
    ChatOpenAI._agenerate = fake_agenerate
    graph = build_probe_graph()
    tokens_by_node: dict[str, list[str]] = defaultdict(list)
    tokens_by_run: dict[str, list[str]] = defaultdict(list)
    tags_by_run: dict[str, list[str]] = {}
    custom_events, final_output = [], None
    config = {"configurable": {"thread_id": "probe"}}
    async for event in graph.astream_events({"question": "hành lý xách tay"}, config=config, version="v2"):
        kind = event["event"]
        node = (event.get("metadata") or {}).get("langgraph_node")
        if kind == "on_chat_model_stream":
            token = event["data"]["chunk"].content
            tokens_by_node[node].append(token)
            tokens_by_run[event["run_id"]].append(token)
            tags_by_run[event["run_id"]] = [tag for tag in event.get("tags") or [] if not tag.startswith("graph:")]
        elif kind == "on_custom_event":
            custom_events.append((event["name"], node, event["data"]))
        elif kind == "on_chain_end" and not event.get("parent_ids"):
            final_output = event["data"].get("output")

    print("1+2. token theo node (langgraph_node):")
    for node, tokens in tokens_by_node.items():
        print(f"   {node}: {len(tokens)} token → {''.join(tokens)!r}")
    print("3. token extract lẫn vào final_response:", any("tasks" in token for token in tokens_by_node["final_response"]))
    print("4. các lần gọi LLM trong final_response (run_id → tags, nội dung):")
    for run_id, tokens in tokens_by_run.items():
        print(f"   {run_id} tags={tags_by_run[run_id]} → {''.join(tokens)!r}")
    print("5. sự kiện tuỳ chỉnh:", custom_events)
    print("   output cuối graph:", final_output)


if __name__ == "__main__":
    asyncio.run(main())
