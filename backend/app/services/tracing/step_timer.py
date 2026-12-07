"""
app/services/tracing/step_timer.py — cộng dồn thời gian từng bước của 1 lượt chat để log 1 dòng (tìm chỗ chậm).

run_with_trace gọi start_turn() trước khi chạy graph; các chỗ đo bọc `with timed("embed"): …`. Dùng ContextVar giữ
dict của lượt: task node do LangGraph tạo sao chép context → cùng tham chiếu dict, nên cộng dồn được từ mọi node.
Ngoài lượt chat (playground, script, test) không có dict → timed() không làm gì. Không ghi DB / file.
"""
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

# thứ tự in trong dòng log — mỗi bước luôn có mặt (chưa chạy → "-") để các dòng log dễ so cột
STEPS = ("extract", "search", "embed", "rerank", "generate")
# bước có đếm số phần tử đã xử lý (timed(step, items=…)) → in kèm đơn vị: thời gian rerank tỉ lệ với số cặp
ITEM_UNITS = {"rerank": "cặp"}


@dataclass
class StepTotal:
    """Tổng thời gian, số lần gọi và số phần tử của một bước trong lượt."""
    ms: int = 0
    calls: int = 0
    items: int = 0              # tổng phần tử đã xử lý (rerank: số cặp câu hỏi–đoạn)


_steps: ContextVar[dict[str, StepTotal] | None] = ContextVar("turn_steps", default=None)


def start_turn() -> dict[str, StepTotal]:
    """Bắt đầu đếm thời gian các bước cho lượt mới."""
    steps: dict[str, StepTotal] = {}
    _steps.set(steps)
    return steps


@contextmanager
def timed(step: str, items: int = 0) -> Iterator[None]:
    """Đo thời gian khối lệnh và cộng vào bước."""
    started = time.perf_counter()
    try:
        yield
    finally:
        record(step, int((time.perf_counter() - started) * 1000), items)


def record(step: str, ms: int, items: int = 0) -> None:
    """Cộng thời gian và số phần tử vào bước của lượt hiện tại."""
    steps = _steps.get()
    if steps is None:
        return
    total = steps.setdefault(step, StepTotal())
    total.ms += ms
    total.calls += 1
    total.items += items


def timing_line(steps: dict[str, StepTotal], total_ms: int, notes: dict[str, str] | None = None) -> str:
    """'tổng 5820 ms | extract 850 ms (llamacpp) | search 2310 ms | embed 61 ms | rerank 2× 50 cặp 1810 ms |
    generate 1490 ms'. Bước gọi nhiều lần (vd truy xuất 2 hãng) in tổng thời gian kèm số lần; bước có ITEM_UNITS in
    tổng số phần tử (rerank: tổng số cặp của mọi lần gọi). Các bước có thể chạy song song → tổng các bước có thể lớn
    hơn tổng lượt."""
    notes = notes or {}
    parts = [f"tổng {total_ms} ms"]
    for step in STEPS:
        total = steps.get(step)
        note = f" ({notes[step]})" if notes.get(step) else ""
        if total is None:                       # không chạy — vẫn in ghi chú (vd "generate - (template)")
            parts.append(f"{step} -{note}")
            continue
        count = f"{total.calls}× " if total.calls > 1 else ""
        unit = ITEM_UNITS.get(step)
        items = f"{total.items} {unit} " if unit else ""
        parts.append(f"{step} {count}{items}{total.ms} ms{note}")
    return " | ".join(parts)
