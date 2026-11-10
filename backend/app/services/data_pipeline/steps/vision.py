"""
Đọc nội dung từ ẢNH (infographic bảng phí, điều kiện…) bằng LLM thị giác — cho trang chỉ có ảnh (IMAGE_ONLY).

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

logger = logging.getLogger(__name__)

IMAGE_TEXT_MARKER = "[Nội dung chép từ ảnh — cần soát lại số liệu]"
NO_INFO = "KHÔNG CÓ THÔNG TIN"
SKIP_NAME = re.compile(r"(logo|icon|avatar|sprite|arrow|flag|badge|qr|app-?store|google-?play|loading|spinner)", re.I)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0.0.0 Safari/537.36", "Referer": ""}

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


# ── chọn ảnh ─────────────────────────────────────────────────────────────────
def _best_src(img) -> str:
    """src thật của ảnh (ảnh tải lười dùng data-src; srcset → bản lớn nhất)."""
    srcset = img.get("srcset") or img.get("data-srcset") or ""
    if srcset:
        cands = []
        for part in srcset.split(","):
            bits = part.strip().split()
            if bits:
                w = re.match(r"(\d+)", bits[1]).group(1) if len(bits) > 1 and re.match(r"\d+", bits[1]) else "0"
                cands.append((int(w), bits[0]))
        if cands:
            return max(cands)[1]
    for attr in ("data-src", "data-lazy-src", "data-original", "src"):
        v = (img.get(attr) or "").strip()
        if v and not v.startswith("data:"):
            return v
    return ""


def content_image_urls(html: str, code: str, base_url: str) -> list[str]:
    """Ảnh nội dung trong vùng chính: bỏ ảnh nằm trong link (thẻ "dịch vụ khác", bài liên quan), icon/logo, svg/gif.
    Ảnh nhỏ (giải thưởng, huy hiệu) bị loại sau khi tải (VISION_MIN_SIDE)."""
    from app.services.data_pipeline.steps.extractor import _drop_shared_blocks, _pick_main

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        t.decompose()
    main = _pick_main(soup, code)
    _drop_shared_blocks(main, code)          # header/footer dùng chung trong vùng chính (VN) — ảnh giải thưởng, menu
    out: list[str] = []
    for img in main.find_all("img"):
        if img.find_parent("a", href=True):
            continue
        src = _best_src(img)
        if not src or SKIP_NAME.search(src) or re.search(r"\.(svg|gif)(\?|$)", src, re.I):
            continue
        for attr in ("width", "height"):
            v = str(img.get(attr) or "")
            if v.isdigit() and int(v) < VISION_MIN_SIDE // 2:
                break
        else:
            url = urljoin(base_url, src)
            if url not in out:
                out.append(url)
    return out[:VISION_MAX_IMAGES * 2]       # dư ra: một số sẽ bị loại vì nhỏ


# ── tải + cắt ảnh ────────────────────────────────────────────────────────────
def _download(url: str, referer: str) -> bytes | None:
    try:
        r = requests.get(url, headers={**HEADERS, "Referer": referer}, timeout=30)
        return r.content if r.status_code == 200 and r.content else None
    except requests.RequestException:
        return None


def _tiles(data: bytes) -> list[str]:
    """Ảnh → các đoạn JPEG (data URL). Ảnh quá dài (cao > 1,6 × rộng) được cắt thành đoạn cao ~1,3 × rộng,
    chồng nhau 8% — để chữ nhỏ không bị thu quá bé khi mô hình thu ảnh về khung chuẩn. Ảnh nhỏ → []."""
    from PIL import Image

    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        return []
    w, h = im.size
    if min(w, h) < VISION_MIN_SIDE:
        return []
    im = im.convert("RGB")
    if w > 2000:
        im = im.resize((2000, int(h * 2000 / w)))
        w, h = im.size
    boxes = [(0, 0, w, h)]
    if h > 1.6 * w:
        step, tile = int(1.3 * w * 0.92), int(1.3 * w)
        boxes = [(0, y, w, min(y + tile, h)) for y in range(0, h, step)]
        boxes = [b for b in boxes if b[3] - b[1] > w * 0.2]          # bỏ mẩu thừa quá ngắn ở cuối
    out = []
    for b in boxes:
        buf = io.BytesIO()
        im.crop(b).save(buf, "JPEG", quality=90)
        out.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    return out


# ── gọi mô hình ──────────────────────────────────────────────────────────────
async def _ask(tiles: list[str], title: str, idx: int) -> tuple[str, int]:
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    import httpx
    content = [{"type": "text", "text": f"Trang: {title}\nẢnh số {idx}" + (f", {len(tiles)} đoạn" if len(tiles) > 1 else "")}]
    content += [{"type": "image_url", "image_url": {"url": t, "detail": "high"}} for t in tiles]
    # client httpx riêng cho mỗi lần gọi: client mặc định của langchain_openai gắn với event loop đầu tiên → lần
    # asyncio.run sau (hãng tiếp theo) báo "Event loop is closed"
    async with httpx.AsyncClient(timeout=180) as client:
        llm = ChatOpenAI(model=VISION_MODEL, temperature=0, max_tokens=4096, max_retries=3, timeout=180,
                         http_async_client=client)
        res = await llm.ainvoke([SystemMessage(PROMPT), HumanMessage(content=content)])
    usage = getattr(res, "usage_metadata", None) or {}
    return (res.content or "").strip(), int(usage.get("total_tokens", 0))


async def transcribe(image_urls: list[str], title: str = "", referer: str = "") -> tuple[str, int, int]:
    """Chép chữ từ các ảnh (theo thứ tự trên trang) → (văn bản có IMAGE_TEXT_MARKER, token, số ảnh đã đọc).
    Văn bản rỗng nếu không ảnh nào có thông tin."""
    tiles_per_image = []
    for url in image_urls:
        data = await asyncio.to_thread(_download, url, referer)
        tiles = _tiles(data) if data else []
        if tiles:
            tiles_per_image.append((url, tiles))
        if len(tiles_per_image) >= VISION_MAX_IMAGES:
            break
    parts, tokens = [], 0
    for i, (url, tiles) in enumerate(tiles_per_image, 1):
        text, used = await _ask(tiles, title, i)
        tokens += used
        if text and NO_INFO not in text[:40]:
            parts.append(text)
        logger.info("[vision] ảnh %d/%d (%d đoạn) %s → %d ký tự", i, len(tiles_per_image), len(tiles), url[-70:],
                    0 if NO_INFO in text[:40] else len(text))
    if not parts:
        return "", tokens, len(tiles_per_image)
    return IMAGE_TEXT_MARKER + "\n\n" + "\n\n".join(parts), tokens, len(tiles_per_image)