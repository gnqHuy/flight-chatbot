"""
Luật nhận trang hỏng / trang chặn bot — hàm thuần, dùng chung cho bước fetch (steps/fetcher) và tìm URL
(scripts/knowledge_base/url_discovery_rules). Đọc / ghi: không.

Vì sao cần: VJ trả HTTP 200 cho MỌI đường dẫn rồi JavaScript mới chuyển về /vi/404 (hoặc vẽ khung trang 404). Trước
11/2026 fetch chỉ xem mã HTTP → 14 trang chính sách VJ lưu khung trang 1.611 ký tự, extract đánh DUPLICATE → mất khỏi kho.
"""
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.services.data_pipeline.config import MIN_TEXT_CHARS

ERROR_PATH = re.compile(r"/(404|error|errors|not-?found|page-?not-?found|khong-tim-thay)(/|\.|$)", re.I)
# "404" chỉ tin khi đứng riêng ở tiêu đề / H1 (giá 404.000 đồng không tính)
NOT_FOUND_TITLE = re.compile(r"(?<![\d.,])404(?![\d.,])|không tìm thấy (trang|nội dung)|page not found|"
                             r"trang không tồn tại", re.I)
HOME_PATHS = {"", "/vi", "/vn/vi", "/vn/vi/home", "/en", "/vn/en"}
# Chữ của trang chặn bot — chỉ xét khi trang ngắn (bài dài có thể nhắc tới chữ "captcha")
BLOCK_TEXT = re.compile(r"captcha|are you (a )?(robot|human)|access denied|request rejected|unusual traffic|"
                        r"verify you are human|attention required", re.I)
BLOCK_MAX_CHARS = 1500
BLOCK_STATUS = (403, 429)


@dataclass
class PageStatus:
    """Kết quả kiểm tra trang tải về: ok, soft404, rỗng hoặc lỗi."""
    status: str                     # ok | soft404 | empty | error
    reason: str = ""


def is_blocked(http_status: int, title: str, text: str) -> bool:
    """Trang có bị website chặn (mã chặn hoặc trang chặn ngắn) không."""
    if http_status in BLOCK_STATUS:
        return True
    return len(text) < BLOCK_MAX_CHARS and bool(BLOCK_TEXT.search(f"{title}\n{text}"))


def page_status(url: str, http_status: int, final_url: str, title: str, h1: str, text_len: int) -> PageStatus:
    """Thứ tự xét = độ chắc chắn giảm dần; final_url xét trước chữ trên trang (xem đầu file). text_len = vùng nội dung chính."""
    if http_status >= 400 or http_status == 0:
        return PageStatus("error", f"HTTP {http_status}")
    path, final_path = urlsplit(url).path.rstrip("/"), urlsplit(final_url).path.rstrip("/")
    if ERROR_PATH.search(final_path) and not ERROR_PATH.search(path):
        return PageStatus("soft404", f"chuyển hướng tới {final_path}")
    if final_path.lower() in HOME_PATHS and path.lower() not in HOME_PATHS:
        return PageStatus("soft404", "chuyển hướng về trang chủ")
    if NOT_FOUND_TITLE.search(title) or NOT_FOUND_TITLE.search(h1):
        return PageStatus("soft404", "tiêu đề báo không tìm thấy")
    if text_len < MIN_TEXT_CHARS:
        return PageStatus("empty", f"vùng chính {text_len} ký tự")
    return PageStatus("ok")
