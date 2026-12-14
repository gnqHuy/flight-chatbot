"""
app/utils/helpers.py — BẢN SỬA (chỉ phần reducer/task; giữ nguyên các hàm evaluate_* cũ)

Lỗi bản cũ:
  - consume_task so sánh enum value ("search_flight") với chuỗi HOA ("SEARCH_FLIGHT") → KHÔNG BAO GIỜ
    xoá được task → node bị gọi lặp đến GraphRecursionError (đã chạy thử để xác nhận).
  - filter_sort node gọi consume_task(..., push_next="SEARCH_FLIGHT") nhưng hàm chỉ có tham số next_task
    → TypeError; và next_task phải là Task chứ không phải str (route_tasks đọc tasks[0].intent).
  - merge_saved_flights gộp theo key "flightNumber" ở cấp gốc — offer Duffel không có key này
    → mọi chuyến bay có key None → chỉ giữ được 1 chuyến.
  - merge_chat_history cộng dồn vô hạn → checkpoint phình theo số lượt chat (mỗi lượt ghi lại toàn bộ).

Graph 2 nhánh song song (14/12/2026, graph/flight_graph.py): node vé và node tri thức có thể cùng ghi "tasks" trong 1
bước. Trước đó node trả CẢ hàng đợi còn lại → 2 lần ghi cùng bước thì lần sau đè lần trước (task của nhánh kia sống lại,
node bị gọi lặp). Nay node trả task_done(intent) — reducer merge_tasks chỉ xoá đúng task đó trên hàng đợi hiện tại.
"""
import re
from datetime import date, timedelta
from typing import Iterable, Optional, Union

from app.core.constants import MAX_STORED_HISTORY
from app.core.enums import ChatIntent

CLEAR = "CLEAR"
# merge_dicts: {REPLACE: giá trị} → GHI ĐÈ thay vì cộng dồn (preferred/excluded_airlines mặc định cộng dồn). Dùng khi
# panel vé gửi toàn bộ bộ lọc đang áp (chat_service, ui_context.active_filters) — panel là nguồn đúng.
REPLACE = "__replace__"
# merge_tasks: {TASK_DONE: [intent], TASK_PUSH: Task | None} = xoá task đầu tiên khớp intent (+ chèn task mới lên đầu)
TASK_DONE = "__task_done__"
TASK_PUSH = "push"
IntentLike = Union[ChatIntent, str]


def intent_of(task) -> ChatIntent:
    """Chuẩn hoá intent của Task về ChatIntent (nhận cả enum, value thường, hay tên HOA)."""
    raw = task.intent if hasattr(task, "intent") else task
    if isinstance(raw, ChatIntent):
        return raw
    s = str(raw)
    try:
        return ChatIntent(s.lower())
    except ValueError:
        return ChatIntent[s.upper()]


def task_done(expected: Union[IntentLike, Iterable[IntentLike]], next_task=None) -> dict:
    """Cập nhật "tasks" của node: xoá task ĐẦU TIÊN khớp intent (next_task chèn lên đầu). Áp bởi merge_tasks trên hàng
    đợi LÚC GHI — không đè task mà nhánh song song khác vừa xoá (khác trả cả danh sách còn lại)."""
    if isinstance(expected, (str, ChatIntent)):
        expected = [expected]
    return {TASK_DONE: [intent_of(intent).value for intent in expected], TASK_PUSH: next_task}


def merge_tasks(left: list, right) -> list:
    """Reducer hàng đợi task: task_done(...) → xoá 1 task; danh sách → thay cả hàng đợi (extract_intent, chat_service)."""
    if isinstance(right, dict) and TASK_DONE in right:
        return consume_task(left, right[TASK_DONE], right.get(TASK_PUSH))
    return list(right or [])


def consume_task(tasks: list, expected: Union[IntentLike, Iterable[IntentLike]], next_task=None) -> list:
    """Xoá task ĐẦU TIÊN khớp intent. next_task (Task) được chèn lên đầu hàng đợi nếu có."""
    if isinstance(expected, (str, ChatIntent)):
        expected = [expected]
    wanted = {intent_of(e) for e in expected}
    remaining = list(tasks or [])
    for i, task in enumerate(remaining):
        if intent_of(task) in wanted:
            remaining.pop(i)
            break
    if next_task is not None:
        remaining.insert(0, next_task)
    return remaining


DAY_MONTH_DATE = re.compile(r"^\s*(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{4}))?\s*$")
ISO_DATE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s*$")
# "+N" = N ngày tính từ hôm nay — model chỉ cần đếm ngày ("mai" = +1, "3 hôm nữa" = +3), code tự quy ra lịch
RELATIVE_DAYS = re.compile(r"^\s*\+(\d{1,4})\s*$")


def normalize_date(value, today: date) -> Optional[str]:
    """'+N' / '15/5' / '15/5/2027' / '15-05-2027' / '2027-05-15' → 'YYYY-MM-DD' (dd/mm thiếu năm: năm nay, đã qua
    thì năm sau). Ngày không tồn tại, đã qua, chuỗi lạ, không phải chuỗi → None (node xoá trường → hỏi lại ngày)."""
    if not isinstance(value, str):
        return None
    try:
        parsed = _parse_date(value, today)
    except (ValueError, OverflowError):        # 31/02, +9999 vượt lịch
        return None
    if parsed is None or parsed < today:
        return None
    return parsed.isoformat()


def _parse_date(value: str, today: date) -> Optional[date]:
    """Đọc ngày dạng "+N", YYYY-MM-DD hoặc dd/mm[/yyyy]."""
    relative = RELATIVE_DAYS.match(value)
    if relative:
        return today + timedelta(days=int(relative.group(1)))
    iso = ISO_DATE.match(value)
    if iso:
        return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    day_month = DAY_MONTH_DATE.match(value)
    if not day_month:
        return None
    day, month, year = int(day_month.group(1)), int(day_month.group(2)), day_month.group(3)
    if year:
        return date(int(year), month, day)
    candidate = date(today.year, month, day)
    if candidate < today:
        candidate = date(today.year + 1, month, day)
    return candidate


def replace_value(value) -> dict:
    """Đánh dấu giá trị cần thay thế hẳn (không gộp) khi cập nhật trạng thái."""
    return {REPLACE: value}


def merge_dicts(left: dict, right: dict) -> dict:
    """Reducer trạng thái: gộp dict, xử lý dấu CLEAR và thay thế hẳn."""
    merged = dict(left or {})
    for k, v in (right or {}).items():
        if isinstance(v, dict) and REPLACE in v:
            merged[k] = v[REPLACE]
        elif v == CLEAR or v == [CLEAR]:
            merged.pop(k, None)
        elif v is not None:
            if isinstance(v, list) and k in ("preferred_airlines", "excluded_airlines"):
                merged[k] = list(dict.fromkeys(merged.get(k, []) + v))
            else:
                merged[k] = v
    if "preferred_airlines" in merged and "excluded_airlines" in merged:
        merged["preferred_airlines"] = [a for a in merged["preferred_airlines"]
                                        if a not in merged["excluded_airlines"]]
        if not merged["preferred_airlines"]:
            merged.pop("preferred_airlines")
    return merged


def merge_chat_history(left: dict, right: dict) -> dict:
    """Reducer lịch sử chat: nối và giữ số tin nhắn gần nhất, CLEAR thì xoá."""
    if right and right.get(CLEAR):
        return {"messages": [], "search_ids": []}
    left, right = left or {}, right or {}
    messages = (left.get("messages", []) + right.get("messages", []))[-MAX_STORED_HISTORY:]
    ids = list(dict.fromkeys(left.get("search_ids", []) + right.get("search_ids", [])))[-MAX_STORED_HISTORY:]
    return {"messages": messages, "search_ids": ids}


def _flight_key(f: dict) -> str:
    """Khoá nhận diện vé để bỏ trùng."""
    if f.get("id"):
        return str(f["id"])
    its = f.get("itineraries") or [{}]
    return str(f.get("flightNumber") or its[0].get("flightNumber") or id(f))


def merge_saved_flights(left: list, right: list) -> list:
    """Reducer chuyến bay đã lưu: gộp, bỏ trùng, CLEAR thì xoá."""
    if right == [CLEAR]:
        return []
    combined = [f for f in (left or []) + (right or []) if isinstance(f, dict)]
    return list({_flight_key(f): f for f in combined}.values())


def merge_search_id(left: Optional[str], right: Optional[str]) -> Optional[str]:
    """Reducer mã phiên tìm kiếm: giá trị mới thay giá trị cũ, CLEAR thì xoá."""
    if right == CLEAR:
        return None
    return right if right is not None else left


def merge_node_results(left: list, right: list) -> list:
    """Reducer kết quả node: nối thêm, CLEAR thì xoá, {REPLACE: danh sách} thì thay hẳn (final_response ghi lại bản đã
    sắp thứ tự + phần chuyến khách hỏi — graph/turn_join.py — để log final_context đủ như context LLM đọc)."""
    if right == [CLEAR]:
        return []
    if isinstance(right, dict) and REPLACE in right:
        return list(right[REPLACE] or [])
    return (left or []) + (right or [])


def merge_ui_actions(left: list, right: list) -> list:
    """Cộng dồn action giao diện của các node trong 1 lượt (SEARCH + FILTER → cả flight_list lẫn apply_filters).
    [CLEAR] → reset (chat_service gửi ở đầu mỗi lượt)."""
    if right == [CLEAR]:
        return []
    return [a for a in (left or []) + (right or []) if a]


def overwrite_dict(left: dict, right: dict) -> dict:
    """Reducer ghi đè: luôn lấy giá trị mới."""
    return right or {}
