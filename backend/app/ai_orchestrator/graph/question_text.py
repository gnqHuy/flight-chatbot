"""
app/ai_orchestrator/graph/question_text.py — câu TÌM và dòng "CÂU HỎI:" của node policy / khuyến mãi (dùng chung 2 node).

Từ extract-v4 (model local ft-v2 trở đi, đang dùng ft-v4), khách gõ không dấu thì model viết lại query_context có dấu:
dùng thẳng để TÌM (embed, BM25, rerank không khớp được chữ bỏ dấu). Dòng "CÂU HỎI:" của context (final response đọc)
giữ CÂU GỐC khách gõ — bản viết lại có thể sai dấu / đổi từ. Cả 2 đều có topic_keyword phía trước nếu có:
"<topic_keyword>. <câu>".
Hàm thuần: đọc task + state, không ghi gì.
"""
import re
import unicodedata

from app.services.airports import fold

TOPIC_SEPARATOR = ". "          # graph/policy_by_airline tách chủ đề khỏi dòng "CÂU HỎI:" theo đúng chuỗi này


def search_query(task, state) -> str:
    """Câu để TÌM: query_context của task (đã tách khỏi câu nhiều ý, có dấu)."""
    return with_topic(task, task_text(task, state))


def question_line(task, state) -> str:
    """Câu cho dòng "CÂU HỎI:": như search_query nhưng là câu gốc khách gõ."""
    return with_topic(task, original_text(task, state))


def task_text(task, state) -> str:
    """Câu truy vấn của tác vụ, không có thì lấy tin nhắn của khách."""
    return (task.query_context if task else "") or state.get("user_message", "")


def with_topic(task, text: str) -> str:
    """Thêm từ khoá chủ đề trước câu nếu tác vụ có."""
    if task and task.entities and task.entities.topic_keyword:
        return f"{task.entities.topic_keyword}{TOPIC_SEPARATOR}{text}"
    return text


def original_text(task, state) -> str:
    """Đoạn của user_message ứng với query_context (so sau bỏ dấu, hoa thường, khoảng trắng). Không tìm thấy (model đổi từ)
    → cả tin nhắn; không có tin nhắn → query_context."""
    context = task_text(task, state)
    message = unicodedata.normalize("NFC", state.get("user_message") or "")
    if not message.strip():
        return context
    plain = _fold_each_char(message)
    words = _fold_each_char(unicodedata.normalize("NFC", context)).split()
    pattern = r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)"
    match = re.search(pattern, plain) if words else None
    original = message[match.start():match.end()] if match else message
    return " ".join(original.split())                # 1 dòng: policy_by_airline đọc context theo dòng


def _fold_each_char(text: str) -> str:
    """Bỏ dấu TỪNG ký tự (1 ký tự → 1 ký tự) để vị trí tìm được cắt thẳng trên câu gốc (airports.fold cả câu thì lệch độ
    dài: nó bỏ khoảng trắng 2 đầu)."""
    return "".join((fold(char) or char)[0] for char in text)
