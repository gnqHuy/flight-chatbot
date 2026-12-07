"""
app/services/tracing/trace_collector.py — chạy graph và thu trace của một lượt chat.

Dùng graph.astream_events (v2) thay cho ainvoke: cùng kết quả cuối, nhưng nhận được sự kiện bắt đầu /
kết thúc của từng node và mỗi lần gọi LLM. Không phải sửa node để đo thời gian hay đếm token.

Node muốn ghi thêm thông tin (vd chunk đã truy xuất) thì trả về khoá phụ "_trace" trong dict kết quả:
    return {"node_results": [...], "tasks": remaining, "_trace": {"retrieved": [...]}}
"retrieved" → trace.retrieved; khoá khác (vd "prompt_version" của extract_intent) → ghi vào span của node đó.
LangGraph bỏ qua khoá không có trong state (đã kiểm chứng), nhưng sự kiện on_chain_end vẫn chứa nó.

on_event (tuỳ chọn — /messages/stream, services/chat_stream.py): nhận MỌI sự kiện của chính vòng astream_events này
(không chạy graph lần thứ hai). Lỗi trong on_event chỉ ghi log, không làm hỏng lượt.
"""
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langgraph.errors import GraphRecursionError

from app.core import llm_models
from app.core.constants import ContextTag
from app.services.tracing import step_timer

logger = logging.getLogger(__name__)

# giá USD / 1 triệu token: core/llm_models.MODEL_PRICES (1 nguồn chung, 29/11/2026 — bảng cũ ở đây thiếu gpt-5.6 / gpt-6
# → cost_usd = 0). KIỂM TRA LẠI trên trang giá OpenAI trước khi báo cáo số liệu.


@dataclass
class TurnTrace:
    """Dữ liệu trace gom được trong một lượt chạy graph."""
    started: float = field(default_factory=time.perf_counter)
    node_spans: list[dict] = field(default_factory=list)
    retrieved: list[dict] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    filters_before: dict = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    error: str | None = None

    def ms(self) -> int:
        """Số mili giây từ đầu lượt."""
        return int((time.perf_counter() - self.started) * 1000)


def _intent_value(task: Any) -> str:
    """Tên intent của tác vụ (object hoặc dict)."""
    raw = getattr(task, "intent", None) or (task.get("intent") if isinstance(task, dict) else None)
    return getattr(raw, "value", str(raw))


def _span_extra(node_output: dict) -> dict:
    """Khoá phụ trong _trace của node (trừ "retrieved" — đã có danh sách riêng) → thêm vào span của node."""
    return {key: value for key, value in (node_output.get("_trace") or {}).items() if key != "retrieved"}


def _add_usage(trace: TurnTrace, ev: dict) -> None:
    """Cộng số token của một lần gọi LLM vào trace."""
    out = ev["data"].get("output")
    usage = getattr(out, "usage_metadata", None) or {}
    tin, tout = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    if not (tin or tout):  # dự phòng: một số bản langchain-openai chỉ để số token ở response_metadata
        tu = (getattr(out, "response_metadata", None) or {}).get("token_usage") or {}
        tin, tout = int(tu.get("prompt_tokens", 0)), int(tu.get("completion_tokens", 0))
    trace.tokens_in += tin
    trace.tokens_out += tout
    model = (ev.get("metadata") or {}).get("ls_model_name", "")
    trace.cost_usd += llm_models.cost_usd(model, tin, tout)


async def run_with_trace(graph, inputs: dict, config: dict,
                         on_event: Callable[[dict], None] | None = None) -> tuple[dict, TurnTrace]:
    """Trả về (final_state, trace). Không ném lỗi: graph lỗi → final_state có error_msg, trace có error
    (lượt lỗi vẫn được ghi log — cần cho biểu đồ tỷ lệ lỗi). on_event: xem docstring đầu file."""
    trace = TurnTrace()
    steps = step_timer.start_turn()
    try:
        snapshot = await graph.aget_state(config)
        trace.filters_before = dict((snapshot.values or {}).get("search_filters") or {})
    except Exception:  # noqa: BLE001 — thiếu state cũ không phải lỗi
        pass

    starts: dict[str, tuple[str, int]] = {}   # run_id → (node, start_ms)
    final_state: dict = {}
    try:
        async for ev in graph.astream_events(inputs, config=config, version="v2"):
            kind, name = ev["event"], ev.get("name")
            node = (ev.get("metadata") or {}).get("langgraph_node")
            if on_event:
                _notify(on_event, ev)
            if kind == "on_chat_model_end":
                _add_usage(trace, ev)
            elif node and name == node and kind == "on_chain_start":
                starts[ev["run_id"]] = (node, trace.ms())
            elif node and name == node and kind == "on_chain_end":
                out = ev["data"].get("output") or {}
                span = {"node": node, "start_ms": starts.pop(ev["run_id"], (node, 0))[1], "end_ms": trace.ms()}
                trace.node_spans.append(span)
                if isinstance(out, dict):
                    span.update(_span_extra(out))
                    if node == "extract_intent":
                        trace.intents = [_intent_value(t) for t in out.get("tasks") or []]
                        # task ngoài phạm vi bị node bỏ khỏi hàng đợi, chỉ còn dấu vết trong node_results
                        if any(ContextTag.OUT_OF_SCOPE in str(r) for r in out.get("node_results") or []):
                            trace.intents.append("out_of_scope")
                    for item in (out.get("_trace") or {}).get("retrieved", []):
                        trace.retrieved.append({"node": node, **item})
            elif kind == "on_chain_end" and not ev.get("parent_ids"):
                final_state = ev["data"].get("output") or {}
    except Exception as e:
        trace.error = f"{type(e).__name__}: {str(e)[:500]}"
        for node, start in starts.values():   # node đang chạy dở khi lỗi
            trace.node_spans.append({"node": node, "start_ms": start, "end_ms": trace.ms(), "error": trace.error})
        trace.latency_ms = trace.ms()
        logger.exception("Graph lỗi")
        _log_timings(config, steps, trace)
        return {"error_msg": "loop" if isinstance(e, GraphRecursionError) else "internal"}, trace
    trace.latency_ms = trace.ms()
    _log_timings(config, steps, trace)
    return final_state, trace


def _notify(on_event: Callable[[dict], None], ev: dict) -> None:
    """Chuyển sự kiện cho streaming; lỗi ở đó không làm hỏng lượt."""
    try:
        on_event(ev)
    except Exception:  # noqa: BLE001 — streaming hỏng không được làm hỏng lượt (vẫn lưu tin nhắn / log)
        logger.exception("on_event lỗi (sự kiện %s)", ev.get("event"))


def _log_timings(config: dict, steps: dict, trace: TurnTrace) -> None:
    """1 dòng / lượt: thời gian extract, search (Duffel), embed, rerank, generate — tìm chỗ chậm."""
    thread_id = str((config.get("configurable") or {}).get("thread_id", ""))[:8]
    extract_span = next((span for span in trace.node_spans if span.get("node") == "extract_intent"), {})
    final_span = next((span for span in trace.node_spans if span.get("node") == "final_response"), {})
    # lượt trả lời bằng câu mẫu không gọi LLM → "generate - (template)"; lượt LLM → module prompt đã ghép (final-v2)
    if final_span.get("response_mode") == "template":
        generate_note = "template"
    else:
        generate_note = "+".join(name.lower() for name in final_span.get("modules") or [])
    if final_span.get("per_airline"):        # chính sách sinh riêng từng hãng, gọi song song
        generate_note += f" ×{final_span.get('llm_calls')} hãng"
    notes = {"extract": extract_span.get("extract_provider_used", ""), "generate": generate_note}
    logger.info("Thời gian lượt %s: %s", thread_id, step_timer.timing_line(steps, trace.latency_ms, notes))


def outcome_of(final_state: dict, trace: TurnTrace) -> str:
    """Kết quả của lượt: ok, not_found hoặc error."""
    if trace.error or final_state.get("error_msg"):
        return "error"
    results = " ".join(final_state.get("node_results") or [])
    if ContextTag.SYS_ERROR in results:
        return "error"
    if ContextTag.SYS_NOT_FOUND in results:
        return "not_found"
    return "ok"
