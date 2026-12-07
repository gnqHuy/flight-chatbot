"""
Ảnh nội dung của 1 trang (bước 2 fetch): trang ít chữ thì nội dung thường nằm trong ảnh → giữ ảnh lại để xử lý sau.

Chỉ ảnh trong vùng nội dung chính (extractor.content_images — đúng vùng mà bước extract lấy chữ), bỏ logo / icon / banner
và ảnh nhỏ hơn MIN_SIDE_PX mỗi chiều (đo trên file tải về, không tin thuộc tính width / height của thẻ).
Đọc: mạng. Ghi: {KB_DIR}/raw/images/<sha1 nội dung>.<ext> (ảnh trùng chỉ lưu 1 lần) và danh sách ảnh của trang
{KB_DIR}/raw/{HÃNG}/<mã trang>.images.json = [{src, file, alt, width, height}] (storage.py).
Không đọc chữ trong ảnh.
"""
import io
import logging
import re
from dataclasses import asdict, dataclass

import requests
from PIL import Image

from app.services.data_pipeline import storage
from app.services.data_pipeline.config import FETCH_TIMEOUT_S, HEADERS
from app.services.data_pipeline.steps.extractor import ContentImage

logger = logging.getLogger(__name__)

IMAGE_TEXT_LIMIT = 600               # vùng chính ít chữ hơn → tải ảnh (cùng mức STATIC_MIN_TEXT: "trang ít chữ")
MIN_SIDE_PX = 200
MAX_IMAGES_PER_PAGE = 60             # văn bản quét thành ảnh (Quy tắc bảo hiểm VJ) có 38 trang
MAX_IMAGE_BYTES = 10_000_000
DECORATIVE = re.compile(r"logo|icon|banner|avatar|sprite|arrow", re.I)
EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "AVIF": "avif"}


class ImageBlocked(RuntimeError):
    """Máy chủ ảnh trả 403 / 429."""

    def __init__(self, src: str, status: int):
        """Giữ URL ảnh bị chặn."""
        super().__init__(f"HTTP {status} khi tải ảnh {src}")
        self.src = src


@dataclass
class SavedImage:
    """Ảnh nội dung đã lưu của trang."""
    src: str
    file: str                        # đường dẫn tương đối như html_path
    alt: str
    width: int
    height: int


def wants_images(text_len: int, previous_skip_reason: str | None) -> bool:
    """Có cần tải ảnh của trang (trang ít chữ hoặc trước đó là IMAGE_ONLY) không."""
    return text_len < IMAGE_TEXT_LIMIT or previous_skip_reason == "IMAGE_ONLY"


def candidates(images: list[ContentImage]) -> list[ContentImage]:
    """Bỏ ảnh trang trí, ảnh nhúng data:, ảnh trùng địa chỉ; giữ thứ tự trên trang."""
    kept: dict[str, ContentImage] = {}
    for image in images:
        if not image.src.startswith("http") or DECORATIVE.search(f"{image.src} {image.css_class} {image.alt}"):
            continue
        kept.setdefault(image.src, image)
    return list(kept.values())[:MAX_IMAGES_PER_PAGE]


def download_image(image: ContentImage) -> SavedImage | None:
    """Tải 1 ảnh, kiểm kích thước, ghi file. Ảnh nhỏ / không phải ảnh / lỗi tải → None; 403 / 429 → ImageBlocked."""
    try:
        response = requests.get(image.src, headers=HEADERS, timeout=FETCH_TIMEOUT_S)
    except requests.RequestException as error:
        logger.warning("[fetch] ảnh %s ✗ %s", image.src, type(error).__name__)
        return None
    if response.status_code in (403, 429):
        raise ImageBlocked(image.src, response.status_code)
    if response.status_code != 200 or len(response.content) > MAX_IMAGE_BYTES:
        return None
    return save_image(image, response.content)


def save_image(image: ContentImage, data: bytes) -> SavedImage | None:
    """Lưu ảnh nếu mở được và đủ lớn, tên file là hash nội dung."""
    try:
        with Image.open(io.BytesIO(data)) as opened:
            width, height, extension = opened.width, opened.height, EXTENSIONS.get(opened.format)
    except Exception:  # noqa: BLE001 — SVG / file hỏng: PIL không mở được → không phải ảnh nội dung dùng được
        return None
    if extension is None or width < MIN_SIDE_PX or height < MIN_SIDE_PX:
        return None
    return SavedImage(image.src, storage.write_image(data, extension), image.alt, width, height)


def as_dicts(images: list[SavedImage]) -> list[dict]:
    """Danh sách ảnh dạng dict để ghi file JSON."""
    return [asdict(image) for image in images]
