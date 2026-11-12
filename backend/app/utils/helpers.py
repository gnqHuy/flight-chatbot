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
"""
import re
from datetime import date
from typing import Iterable, Optional, Union

from app.core.constants import MAX_STORED_HISTORY
from app.core.enums import ChatIntent

CLEAR = "CLEAR"
# merge_dicts: {REPLACE: giá trị} → GHI ĐÈ thay vì cộng dồn (preferred/excluded_airlines mặc định cộng dồn). Dùng khi
# panel vé gửi toàn bộ bộ lọc đang áp (chat_service, ui_context.active_filters) — panel là nguồn đúng.
REPLACE = "__replace__"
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


def normalize_date(value, today: date):
    """'15/5' / '15/5/2027' / '15-05-2027' → 'YYYY-MM-DD' (thiếu năm: năm nay, đã qua thì năm sau).
    Giá trị khác (đã là ISO, None, chuỗi lạ, ngày không tồn tại) → trả nguyên để validator báo lỗi."""
    if not isinstance(value, str):
        return value
    match = DAY_MONTH_DATE.match(value)
    if not match:
        return value
    day, month, year = int(match.group(1)), int(match.group(2)), match.group(3)
    try:
        if year:
            return date(int(year), month, day).isoformat()
        candidate = date(today.year, month, day)
        if candidate < today:
            candidate = date(today.year + 1, month, day)
        return candidate.isoformat()
    except ValueError:
        return value


def replace_value(value) -> dict:
    return {REPLACE: value}


def merge_dicts(left: dict, right: dict) -> dict:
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
    if right and right.get(CLEAR):
        return {"messages": [], "search_ids": []}
    left, right = left or {}, right or {}
    messages = (left.get("messages", []) + right.get("messages", []))[-MAX_STORED_HISTORY:]
    ids = list(dict.fromkeys(left.get("search_ids", []) + right.get("search_ids", [])))[-MAX_STORED_HISTORY:]
    return {"messages": messages, "search_ids": ids}


def _flight_key(f: dict) -> str:
    if f.get("id"):
        return str(f["id"])
    its = f.get("itineraries") or [{}]
    return str(f.get("flightNumber") or its[0].get("flightNumber") or id(f))


def merge_saved_flights(left: list, right: list) -> list:
    if right == [CLEAR]:
        return []
    combined = [f for f in (left or []) + (right or []) if isinstance(f, dict)]
    return list({_flight_key(f): f for f in combined}.values())


def merge_search_id(left: Optional[str], right: Optional[str]) -> Optional[str]:
    if right == CLEAR:
        return None
    return right if right is not None else left


def merge_node_results(left: list, right: list) -> list:
    if right == [CLEAR]:
        return []
    return (left or []) + (right or [])


def merge_ui_actions(left: list, right: list) -> list:
    """Cộng dồn action giao diện của các node trong 1 lượt (SEARCH + FILTER → cả flight_list lẫn apply_filters).
    [CLEAR] → reset (chat_service gửi ở đầu mỗi lượt)."""
    if right == [CLEAR]:
        return []
    return [a for a in (left or []) + (right or []) if a]


def overwrite_dict(left: dict, right: dict) -> dict:
    return right or {}
