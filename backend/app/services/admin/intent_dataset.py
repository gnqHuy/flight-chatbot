"""
Case intent tạo từ feedback 👎 → app/scripts/datasets/golden_feedback.json, CÙNG định dạng golden_dataset_100.json:

    {"id": "FEEDBACK_001", "difficulty": "feedback", "user_query": "...",
     "expected_output": {"tasks": [{"intent": "POLICY_QUESTION", "query_context": "...", "entities": {...}}]},
     "source_feedback_id": "<message_feedback.id>", "created_at": "..."}

File riêng (không nối vào golden_dataset_100.json): bộ 100 câu chuẩn giữ nguyên để so sánh qua các lần chạy;
muốn đưa vào train thì chạy app/scripts/test_script/prepare_data.py với file này.
Intent ghi theo TÊN enum viết hoa (POLICY_QUESTION) như golden — ChatIntent trong code dùng giá trị viết thường.
Ghi: file JSON trên (ghi nguyên tử: file tạm + os.replace, khoá trong tiến trình).
"""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.core.enums import ChatIntent

DATASET_PATH = Path(__file__).resolve().parents[2] / "scripts" / "datasets" / "golden_feedback.json"
ID_PREFIX = "FEEDBACK_"
DIFFICULTY = "feedback"
INTENT_NAMES = {intent.name for intent in ChatIntent}
_write_lock = threading.Lock()          # 2 request cùng ghi trong 1 server → lần lượt (đọc – thêm – ghi)


class InvalidExtraction(ValueError):
    pass


class AlreadyConverted(ValueError):
    pass


def normalize_extraction(expected: dict) -> dict:
    """Kiểm tra {"tasks": [{"intent": ...}, ...]}; intent nhận cả "policy_question" lẫn "POLICY_QUESTION"
    → ghi tên viết hoa như golden. Sai → InvalidExtraction (API trả 422)."""
    tasks = expected.get("tasks") if isinstance(expected, dict) else None
    if not isinstance(tasks, list) or not tasks:
        raise InvalidExtraction('expected_extraction phải có dạng {"tasks": [ ... ]} với ít nhất 1 task')
    normalized = []
    for number, task in enumerate(tasks, 1):
        if not isinstance(task, dict):
            raise InvalidExtraction(f"task {number} phải là object")
        intent = str(task.get("intent") or "").upper()
        if intent not in INTENT_NAMES:
            raise InvalidExtraction(f"task {number}: intent '{task.get('intent')}' không hợp lệ (có: {sorted(INTENT_NAMES)})")
        if "entities" in task and not isinstance(task["entities"], dict):
            raise InvalidExtraction(f"task {number}: entities phải là object")
        normalized.append({**task, "intent": intent})
    return {**expected, "tasks": normalized}


def converted_feedback_ids() -> set[str]:
    return {case.get("source_feedback_id") for case in _read(DATASET_PATH) if case.get("source_feedback_id")}


def append_case(question: str, expected: dict, feedback_id: str) -> dict:
    """Thêm 1 case (id kế tiếp). Feedback đã có case → AlreadyConverted. Trả case vừa ghi.
    Đọc DATASET_PATH lúc gọi (không làm tham số mặc định — giá trị mặc định bị chốt lúc định nghĩa hàm)."""
    expected = normalize_extraction(expected)
    path = DATASET_PATH
    with _write_lock:
        cases = _read(path)
        if any(case.get("source_feedback_id") == feedback_id for case in cases):
            raise AlreadyConverted("Feedback này đã được chuyển thành case intent")
        case = {"id": f"{ID_PREFIX}{_next_number(cases):03d}", "difficulty": DIFFICULTY, "user_query": question,
                "expected_output": expected, "source_feedback_id": feedback_id,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write_atomic(path, [*cases, case])
    return case


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def _next_number(cases: list[dict]) -> int:
    numbers = [int(case["id"][len(ID_PREFIX):]) for case in cases
               if str(case.get("id", "")).startswith(ID_PREFIX) and case["id"][len(ID_PREFIX):].isdigit()]
    return max(numbers, default=0) + 1


def _write_atomic(path: Path, cases: list[dict]) -> None:
    """Ghi file tạm cùng thư mục rồi os.replace → server chết giữa chừng không để lại file JSON hỏng."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(cases, file, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    except BaseException:
        os.unlink(temp_path)
        raise
