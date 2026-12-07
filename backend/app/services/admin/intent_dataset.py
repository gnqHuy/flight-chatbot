"""
Case intent tạo từ feedback 👎 → data/eval/golden_feedback.json, CÙNG định dạng golden_dataset_100.json:

    {"id": "FEEDBACK_001", "difficulty": "feedback", "user_query": "...",
     "expected_output": {"tasks": [{"intent": "policy_question", "query_context": "...", "entities": {...}}]},
     "source_feedback_id": "<message_feedback.id>", "created_at": "..."}

File riêng (không nối vào golden_dataset_100.json): bộ 100 câu chuẩn giữ nguyên để so sánh qua các lần chạy;
muốn đưa vào train thì gộp vào dữ liệu finetune (scripts/extract_model/, xem README ở đó).
Intent viết thường = đúng giá trị ChatIntent (policy_question), như golden và schema extract — không chuẩn hoá.
Ghi: file JSON trên (ghi nguyên tử: file tạm + os.replace, khoá trong tiến trình).
"""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.core.enums import ChatIntent

# backend/data/eval/ (cùng chỗ scripts/evaluation/paths.GOLDEN_FEEDBACK) — app không import scripts/; trước 23/11/2026 ở
# app/scripts/datasets/. parents: admin → services → app → backend
DATASET_PATH = Path(__file__).resolve().parents[3] / "data" / "eval" / "golden_feedback.json"
ID_PREFIX = "FEEDBACK_"
DIFFICULTY = "feedback"
INTENT_VALUES = {intent.value for intent in ChatIntent}
_write_lock = threading.Lock()          # 2 request cùng ghi trong 1 server → lần lượt (đọc – thêm – ghi)


class InvalidExtraction(ValueError):
    """Nhãn tác vụ admin nhập không đúng schema."""
    pass


class AlreadyConverted(ValueError):
    """Đánh giá này đã được chuyển thành case trước đó."""
    pass


def validate_extraction(expected: dict) -> dict:
    """Kiểm tra {"tasks": [{"intent": ...}, ...]}; intent phải đúng giá trị ChatIntent viết thường ("policy_question").
    Sai → InvalidExtraction (API trả 422)."""
    tasks = expected.get("tasks") if isinstance(expected, dict) else None
    if not isinstance(tasks, list) or not tasks:
        raise InvalidExtraction('expected_extraction phải có dạng {"tasks": [ ... ]} với ít nhất 1 task')
    for number, task in enumerate(tasks, 1):
        if not isinstance(task, dict):
            raise InvalidExtraction(f"task {number} phải là object")
        if task.get("intent") not in INTENT_VALUES:
            raise InvalidExtraction(f"task {number}: intent '{task.get('intent')}' không hợp lệ (có: {sorted(INTENT_VALUES)})")
        if "entities" in task and not isinstance(task["entities"], dict):
            raise InvalidExtraction(f"task {number}: entities phải là object")
    return expected


def converted_feedback_ids() -> set[str]:
    """Id các đánh giá đã chuyển thành case."""
    return {case.get("source_feedback_id") for case in _read(DATASET_PATH) if case.get("source_feedback_id")}


def append_case(question: str, expected: dict, feedback_id: str) -> dict:
    """Thêm 1 case (id kế tiếp). Feedback đã có case → AlreadyConverted. Trả case vừa ghi.
    Đọc DATASET_PATH lúc gọi (không làm tham số mặc định — giá trị mặc định bị chốt lúc định nghĩa hàm)."""
    expected = validate_extraction(expected)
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
    """Đọc danh sách case từ file JSON; chưa có file thì trả rỗng."""
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def _next_number(cases: list[dict]) -> int:
    """Số thứ tự tiếp theo cho id case mới."""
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
