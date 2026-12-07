"""
reply_cleanup — dọn phần LLM viết (final-v2) trước khi gắn link nguồn: bỏ đoạn kết là câu hỏi / lời mời chung chung.

Gọi từ final_response_node.compose_reply (chỉ final-v2) và services/admin/playground (cùng hậu xử lý). Không đọc / ghi
state hay DB. Base prompt đã cấm câu kết chung chung nhưng LLM vẫn viết ở ~3/8 câu trả lời chính sách
(eval 23/11/2026: "Bạn bay hãng nào … mình sẽ tư vấn cụ thể hơn nhé!") → code bỏ, nhưng CHẶT: chỉ đoạn cuối, chỉ khi
là câu hỏi / lời mời, không có số / mã đoạn / link, không phải tiêu đề / gạch đầu dòng (mục "### Lưu ý" giữ nguyên).
"""
import re

# đoạn LLM hay viết cuối bài: hỏi lại / mời hỏi tiếp — so trên chữ thường. "nếu cần" phải đi kèm từ mời (thêm / hỗ trợ…):
# "Nếu bạn cần mang thiết bị y tế, hãy đăng ký trước" là nội dung thật
GENERIC_CLOSING = re.compile(
    r"nếu (bạn )?cần (thêm|hỗ trợ|tư vấn|giúp|biết thêm|mình)|bạn cần .*không|cứ (hỏi|nhắn|liên hệ)( với)? mình|"
    r"đừng ngần ngại|mình (sẽ )?(tư vấn|hỗ trợ) (cụ thể|thêm|chi tiết)"
)
HAS_FACT = re.compile(r"\d|\[|\]\(|https?://")     # số, mã đoạn "[VN-1]", link → đoạn có nội dung, không bỏ
STRUCTURED_START = ("#", "-", "*", "|", ">")      # tiêu đề / gạch đầu dòng / bảng / trích dẫn
CLOSING_MAX_CHARS = 200          # đoạn kết chung chung chỉ 1–2 câu; đoạn dài hơn coi là nội dung
# chào hỏi / ngoài phạm vi: câu hỏi lại ("Bạn cần tìm vé hay hỏi quy định?") CHÍNH là nội dung → không dọn
KEEP_CLOSING_MODULES = frozenset({"GREETING", "OUT_OF_SCOPE"})


def drop_generic_closing(text: str, modules: list[str] | None = None) -> str:
    """Bỏ đoạn cuối (tách bằng dòng trống) nếu là câu hỏi / lời mời chung chung; luôn giữ ít nhất 1 đoạn."""
    if KEEP_CLOSING_MODULES & set(modules or []):
        return text
    paragraphs = text.rstrip().split("\n\n")
    if len(paragraphs) < 2 or not is_generic_closing(paragraphs[-1]):
        return text
    return "\n\n".join(paragraphs[:-1]).rstrip()


def is_generic_closing(paragraph: str) -> bool:
    """Đoạn có phải câu kết chung chung (câu hỏi / lời mời không chứa thông tin) không."""
    plain = paragraph.strip()
    if not plain or len(plain) > CLOSING_MAX_CHARS or plain.startswith(STRUCTURED_START) or HAS_FACT.search(plain):
        return False
    return plain.endswith("?") or bool(GENERIC_CLOSING.search(plain.lower()))
