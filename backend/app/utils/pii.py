"""
app/utils/pii.py — che dữ liệu cá nhân trong nội dung chat trước khi trả cho trang admin.

Che ở BACKEND (không phải ở giao diện) để dữ liệu gốc không rời server. Admin muốn xem bản gốc thì gọi
API với ?reveal=true — mỗi lần như vậy được ghi vào audit_logs (action "pii.reveal").
"""
import re

_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),                                   # email
    re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){8,10}(?!\d)"),                # SĐT Việt Nam
    re.compile(r"(?<!\d)\d{12}(?!\d)"),                                       # CCCD 12 số
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]\d{7,8}(?![A-Za-z0-9])"),             # số hộ chiếu (B1234567)
    re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),                           # số thẻ
]
# URL KHÔNG che: mã bài Vietjet trong đường dẫn (…/dich-vu-khac-1641433929946/…, 13 chữ số) khớp mẫu số thẻ → link
# nguồn trong tin nhắn bot bị che thành "••••946" → mở ra 404 (08/12/2026). Dừng trước ")" / "]" của link Markdown.
_URL = re.compile(r"https?://[^\s)\]>\"']+")


def _mask(m: re.Match) -> str:
    """Che phần đầu của chuỗi khớp, giữ vài ký tự cuối."""
    raw = m.group(0)
    keep = 3 if len(raw) > 6 else 1
    return "•" * max(len(raw) - keep, 3) + raw[-keep:]


def mask_pii(text: str | None) -> str | None:
    """Che email, số điện thoại, CCCD, hộ chiếu, số thẻ trong văn bản."""
    if not text:
        return text
    parts: list[str] = []
    last_end = 0
    for url in _URL.finditer(text):
        parts.append(_mask_plain(text[last_end:url.start()]))
        parts.append(url.group(0))
        last_end = url.end()
    parts.append(_mask_plain(text[last_end:]))
    return "".join(parts)


def _mask_plain(text: str) -> str:
    """Che PII trong đoạn văn bản không chứa URL."""
    for rx in _PATTERNS:
        text = rx.sub(_mask, text)
    return text
