"""
Đọc nội dung từ ẢNH (infographic bảng phí, điều kiện…) bằng LLM thị giác — cho trang chỉ có ảnh (IMAGE_ONLY).
Gọi từ bước extract (extractor._read_images) và inspect extract --vision. Không đọc / ghi DB.

    content_image_urls(html, code, base_url)  → URL các ảnh NỘI DUNG trong vùng chính của trang
    transcribe(image_urls, title)             → (văn bản chép từ ảnh, token, số ảnh đã dùng)

Ví dụ: VJ "Mua trước hành lý" — toàn bộ bảng giá nằm trong 4 ảnh infographic, HTML không có chữ.
Văn bản trả về bắt đầu bằng IMAGE_TEXT_MARKER → bước format luôn đưa trang vào NEEDS_REVIEW (không có văn bản gốc
để kiểm số liệu tự động; LLM có thể đọc nhầm số nhỏ).
"""
import asyncio
import base64
import io
import logging
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from app.services.data_pipeline.config import (
    VISION_MAX_IMAGES, VISION_MIN_SIDE, VISION_MODEL,
)
from app.services.data_pipeline.parsing import drop_shared_blocks, pick_main

logger = logging.getLogger(__name__)

IMAGE_TEXT_MARKER = "[Nội dung chép từ ảnh — cần soát lại số liệu]"
NO_INFO = "KHÔNG CÓ THÔNG TIN"
NO_INFO_CHECK_CHARS = 40             # mô hình có thể thêm vài chữ trước NO_INFO → chỉ tìm ở đầu câu trả lời
SKIP_NAME = re.compile(r"(logo|icon|avatar|sprite|arrow|flag|badge|qr|app-?store|google-?play|loading|spinner)", re.I)
SKIP_FORMAT = re.compile(r"\.(svg|gif)(\?|$)", re.I)   # icon vector / ảnh động — không chứa bảng chữ
LAZY_SRC_ATTRS = ("data-src", "data-lazy-src", "data-original", "src")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0.0.0 Safari/537.36", "Referer": ""}
DOWNLOAD_TIMEOUT_S = 30

# Cắt ảnh dài: mô hình thu ảnh về khung chuẩn → ảnh quá cao thì chữ nhỏ bị thu quá bé, đọc sai số.
MAX_IMAGE_WIDTH = 2000               # ảnh rộng hơn → thu nhỏ trước khi cắt
TALL_IMAGE_RATIO = 1.6               # cao > 1,6 × rộng → cắt thành nhiều đoạn
TILE_HEIGHT_RATIO = 1.3              # mỗi đoạn cao ~1,3 × rộng …
TILE_STEP_RATIO = 0.92               # … đoạn sau bắt đầu ở 92% đoạn trước (chồng nhau 8%, chữ ở mép không bị cắt đôi)
MIN_TAIL_RATIO = 0.2                 # mẩu thừa cuối ảnh thấp hơn 0,2 × rộng → bỏ
JPEG_QUALITY = 90

LLM_TIMEOUT_S = 180
LLM_MAX_TOKENS = 4096
LLM_MAX_RETRIES = 3
LOG_URL_TAIL_CHARS = 70

PROMPT = f"""Bạn chép lại NỘI DUNG CHỮ trong ảnh của trang web hãng hàng không (tiếng Việt), để dùng cho chatbot.
Quy tắc:
1. Chép NGUYÊN VĂN mọi chữ và số có thông tin: tiêu đề, điều kiện, ghi chú, chú thích dấu (*). Không tóm tắt,
   không suy diễn, không thêm kiến thức ngoài ảnh.
2. Bảng → mỗi hàng một dòng dạng "| ô 1 | ô 2 | ... |", dòng đầu là tiêu đề cột. Nếu bảng có tiêu đề nhóm
   (vd "Nội địa", "Quốc tế", "Mua trước qua website", "Mua tại sân bay") thì ghi rõ nhóm trước bảng bằng "## ...".
3. Giữ nguyên đơn vị và cách viết số (vd "1.510" và ghi chú "đơn vị: 1.000 VND" nếu ảnh có). Giữ "kg", "cm", "VND".
4. Chữ/số không đọc rõ → ghi [?], KHÔNG đoán.
5. Bỏ phần trang trí, khẩu hiệu quảng cáo, nút bấm ("Mua ngay"), logo.
6. Nếu ảnh chỉ là ảnh minh hoạ / quảng cáo không có thông tin cụ thể → trả về đúng chuỗi: {NO_INFO}
Ảnh dài có thể được cắt thành nhiều đoạn liên tiếp (có phần chồng lên nhau) — chép liền mạch, không lặp lại."""


def content_image_urls(html: str, code: str, base_url: str) -> list[str]:
    """Ảnh nội dung trong vùng chính: bỏ ảnh nằm trong link (thẻ "dịch vụ khác", bài liên quan), icon/logo, svg/gif.
    Ảnh nhỏ (giải thưởng, huy hiệu) bị loại sau khi tải (VISION_MIN_SIDE)."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    main = pick_main(soup, code)
    drop_shared_blocks(main, code)          # header/footer dùng chung trong vùng chính (VN) — ảnh giải thưởng, menu
    urls: list[str] = []
    for img in main.find_all("img"):
        if img.find_parent("a", href=True):
            continue
        src = _best_src(img)
        if not src or SKIP_NAME.search(src) or SKIP_FORMAT.search(src) or _declared_too_small(img):
            continue
        url = urljoin(base_url, src)
        if url not in urls:
            urls.append(url)
    return urls[:VISION_MAX_IMAGES * 2]       # dư ra: một số sẽ bị loại vì nhỏ


async def transcribe(image_urls: list[str], title: str = "", referer: str = "") -> tuple[str, int, int]:
    """Chép chữ từ các ảnh (theo thứ tự trên trang) → (văn bản có IMAGE_TEXT_MARKER, token, số ảnh đã đọc).
    Văn bản rỗng nếu không ảnh nào có thông tin."""
    images = await _download_tiles(image_urls, referer)
    parts, tokens = [], 0
    for i, (url, tiles) in enumerate(images, 1):
        text, used = await _ask(tiles, title, i)
        tokens += used
        has_info = NO_INFO not in text[:NO_INFO_CHECK_CHARS]
        if text and has_info:
            parts.append(text)
        logger.info("[vision] ảnh %d/%d (%d đoạn) %s → %d ký tự", i, len(images), len(tiles),
                    url[-LOG_URL_TAIL_CHARS:], len(text) if has_info else 0)
    if not parts:
        return "", tokens, len(images)
    return IMAGE_TEXT_MARKER + "\n\n" + "\n\n".join(parts), tokens, len(images)


# ── chọn ảnh ──────────────────────────────────────────────────────────────────────────────────────────────────

def _best_src(img) -> str:
    """src thật của ảnh (ảnh tải lười dùng data-src; srcset → bản lớn nhất)."""
    srcset = img.get("srcset") or img.get("data-srcset") or ""
    if srcset:
        candidates = []
        for part in srcset.split(","):
            bits = part.strip().split()
            if bits:
                width = _srcset_width(bits[1]) if len(bits) > 1 else 0
                candidates.append((width, bits[0]))
        if candidates:
            return max(candidates)[1]
    for attr in LAZY_SRC_ATTRS:
        value = (img.get(attr) or "").strip()
        if value and not value.startswith("data:"):
            return value
    return ""


def _srcset_width(descriptor: str) -> int:
    """Số ở đầu mô tả srcset: '800w' → 800, '2x' → 2; không bắt đầu bằng số → 0."""
    match = re.match(r"(\d+)", descriptor)
    return int(match.group(1)) if match else 0


def _declared_too_small(img) -> bool:
    """width/height ghi trong HTML nhỏ hơn nửa VISION_MIN_SIDE → icon / ảnh nhỏ, khỏi tải."""
    for attr in ("width", "height"):
        value = str(img.get(attr) or "")
        if value.isdigit() and int(value) < VISION_MIN_SIDE // 2:
            return True
    return False


# ── tải + cắt ảnh ─────────────────────────────────────────────────────────────────────────────────────────────

async def _download_tiles(image_urls: list[str], referer: str) -> list[tuple[str, list[str]]]:
    """Tải lần lượt tới khi đủ VISION_MAX_IMAGES ảnh dùng được → [(url, các đoạn JPEG)]."""
    images = []
    for url in image_urls:
        data = await asyncio.to_thread(_download, url, referer)
        tiles = _tiles(data) if data else []
        if tiles:
            images.append((url, tiles))
        if len(images) >= VISION_MAX_IMAGES:
            break
    return images


def _download(url: str, referer: str) -> bytes | None:
    try:
        response = requests.get(url, headers={**HEADERS, "Referer": referer}, timeout=DOWNLOAD_TIMEOUT_S)
        return response.content if response.status_code == 200 and response.content else None
    except requests.RequestException:
        return None


def _tiles(data: bytes) -> list[str]:
    """Ảnh → các đoạn JPEG (data URL). Ảnh quá dài (cao > 1,6 × rộng) được cắt thành đoạn cao ~1,3 × rộng,
    chồng nhau 8% — để chữ nhỏ không bị thu quá bé khi mô hình thu ảnh về khung chuẩn. Ảnh nhỏ → []."""
    # import trong hàm: Pillow chỉ cần khi thật sự có trang chỉ có ảnh
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:  # noqa: BLE001
        return []
    width, height = image.size
    if min(width, height) < VISION_MIN_SIDE:
        return []
    image = image.convert("RGB")
    if width > MAX_IMAGE_WIDTH:
        image = image.resize((MAX_IMAGE_WIDTH, int(height * MAX_IMAGE_WIDTH / width)))
        width, height = image.size
    tiles = []
    for box in _tile_boxes(width, height):
        buffer = io.BytesIO()
        image.crop(box).save(buffer, "JPEG", quality=JPEG_QUALITY)
        tiles.append("data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode())
    return tiles


def _tile_boxes(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Khung cắt (trái, trên, phải, dưới). Ảnh không quá dài → 1 khung cả ảnh."""
    if not height > TALL_IMAGE_RATIO * width:
        return [(0, 0, width, height)]
    step, tile_height = int(TILE_HEIGHT_RATIO * width * TILE_STEP_RATIO), int(TILE_HEIGHT_RATIO * width)
    boxes = [(0, top, width, min(top + tile_height, height)) for top in range(0, height, step)]
    return [box for box in boxes if box[3] - box[1] > width * MIN_TAIL_RATIO]   # bỏ mẩu thừa quá ngắn ở cuối


# ── gọi mô hình ───────────────────────────────────────────────────────────────────────────────────────────────

async def _ask(tiles: list[str], title: str, index: int) -> tuple[str, int]:
    # import trong hàm: LangChain / OpenAI nặng, chỉ cần khi có ảnh để đọc
    import httpx
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    caption = f"Trang: {title}\nẢnh số {index}" + (f", {len(tiles)} đoạn" if len(tiles) > 1 else "")
    content = [{"type": "text", "text": caption}]
    content += [{"type": "image_url", "image_url": {"url": tile, "detail": "high"}} for tile in tiles]
    # client httpx riêng cho mỗi lần gọi: client mặc định của langchain_openai gắn với event loop đầu tiên → lần
    # asyncio.run sau (hãng tiếp theo) báo "Event loop is closed"
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_S) as client:
        llm = ChatOpenAI(model=VISION_MODEL, temperature=0, max_tokens=LLM_MAX_TOKENS, max_retries=LLM_MAX_RETRIES,
                         timeout=LLM_TIMEOUT_S, http_async_client=client)
        response = await llm.ainvoke([SystemMessage(PROMPT), HumanMessage(content=content)])
    usage = getattr(response, "usage_metadata", None) or {}
    return (response.content or "").strip(), int(usage.get("total_tokens", 0))
