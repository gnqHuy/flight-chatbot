"""
app/utils/helpers.py
"""
from typing import Iterable, Optional, Union

from app.core.constants import MAX_STORED_HISTORY
from app.core.enums import ChatIntent

CLEAR = "CLEAR"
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


def merge_dicts(left: dict, right: dict) -> dict:
    merged = dict(left or {})
    for k, v in (right or {}).items():
        if v == CLEAR or v == [CLEAR]:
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


def overwrite_dict(left: dict, right: dict) -> dict:
    return right or {}
