"""
D2a — lọc ảnh TRƯỚC khi chép chi tiết (người dùng duyệt 27/11/2026, mục 3b). Chỉ 2 bước, không dùng luật tên file / kích thước:
  1. Tesseract cục bộ (engine trong PyMuPDF, vie+eng, dữ liệu {KB_DIR}/tessdata): < MIN_OCR_CHARS ký tự chữ / số → bỏ.
     Ảnh của trang trong hàng đợi IMAGE_ONLY KHÔNG qua bước này (nội dung trang chỉ có trong ảnh) → thẳng bước 2.
  2. Model đọc ảnh rẻ (tên model trong biến môi trường IMAGE_FILTER_MODEL, đặt trên dòng lệnh), detail "low",
     temperature 0: "HỮU ÍCH" (bảng, giá, phí, quy định, hướng dẫn, thông tin dịch vụ) / "KHÔNG" (logo, khẩu hiệu quảng cáo,
     ảnh minh hoạ, trang trí, không chữ). Trả lời khác / không chắc → HỮU ÍCH (thà chép thừa còn hơn mất nội dung).
Chỉ ảnh HỮU ÍCH mới chép chi tiết (image_reader, VISION_MODEL, detail "high").
Ảnh trùng nội dung (cùng sha1 = cùng tên file) chỉ xét 1 lần: kết quả cache {KB_DIR}/raw/images_ocr/<sha1>.json và
{KB_DIR}/raw/images_filter/<sha1>.<model>.json.
Đọc: file ảnh. Ghi: 2 cache trên. Bước 2 gọi OpenAI.
"""
import base64
import io
import json
import os
from dataclasses import dataclass
from pathlib import Path

# is_reasoning_model ở core (dùng chung với llm_setup, 29/11/2026); giữ tên ở đây vì formatter, scripts/knowledge_base/13_add_chunk_context,
# judge_retrieval_with_llm import từ module này
from app.core.llm_models import is_reasoning_model
from app.services.data_pipeline.config import KB_DIR

MIN_OCR_CHARS = 15                   # người dùng chọn: dưới ngần này ký tự chữ / số Tesseract đọc được → ảnh không có chữ
OCR_LANGUAGE = "vie+eng"
OCR_MAX_SIDE = 1600                  # cạnh dài tối đa khi OCR (chữ trên ảnh web vẫn đủ nét)
USEFUL, NOT_USEFUL = "HỮU ÍCH", "KHÔNG"
FILTER_MAX_TOKENS = 5
REASONING_MAX_TOKENS = 1000          # model suy luận: token suy nghĩ + câu trả lời
REASONING_EFFORT = os.getenv("REASONING_EFFORT", "none")      # mức thấp nhất các model gpt-5.6 / gpt-6 nhận
FILTER_PROMPT = """Ảnh này nằm trên trang web của hãng hàng không. Ảnh có chứa THÔNG TIN HỮU ÍCH cho hành khách không?
HỮU ÍCH: bảng, giá, phí, quy định, điều kiện, hướng dẫn từng bước, thông tin dịch vụ, giờ, địa chỉ, số liệu.
KHÔNG: logo, khẩu hiệu quảng cáo, ảnh minh hoạ / phong cảnh / con người, ảnh trang trí, ảnh không có chữ.
Không chắc → HỮU ÍCH. Chỉ trả lời đúng một trong hai: HỮU ÍCH hoặc KHÔNG"""


@dataclass
class FilterResult:
    """Kết quả lọc một ảnh: hữu ích hay không, kèm token."""
    label: str                       # HỮU ÍCH | KHÔNG
    tokens_in: int = 0               # 0 khi lấy cache
    tokens_out: int = 0
    raw: str = ""


def ocr_chars(file: str) -> tuple[int, str]:
    """(số ký tự chữ / số Tesseract đọc được, chữ đọc được) — cache theo sha1 ảnh."""
    cached = _cache(file, "images_ocr", "json")
    if cached.exists():
        data = json.loads(cached.read_text(encoding="utf-8"))
        return data["chars"], data["text"]
    text = _tesseract(file)
    chars = sum(1 for char in text if char.isalnum())
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps({"chars": chars, "text": text}, ensure_ascii=False), encoding="utf-8")
    return chars, text


def classify(file: str, client, model: str) -> FilterResult:
    """Bước 2 — HỮU ÍCH / KHÔNG bằng model rẻ, detail low (cache theo sha1 + tên model)."""
    cached = _cache(file, "images_filter", f"{model}.json")
    if cached.exists():
        data = json.loads(cached.read_text(encoding="utf-8"))
        return FilterResult(data["label"], 0, 0, data.get("raw", ""))
    image = base64.b64encode(Path(file).read_bytes()).decode()
    extension = Path(file).suffix.lstrip(".").lower().replace("jpg", "jpeg")
    response = client.chat.completions.create(
        **request_options(model),
        messages=[{"role": "user", "content": [
            {"type": "text", "text": FILTER_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/{extension};base64,{image}", "detail": "low"}}]}])
    raw = (response.choices[0].message.content or "").strip()
    label = NOT_USEFUL if raw.upper().startswith("KHÔNG") else USEFUL
    result = FilterResult(label, response.usage.prompt_tokens, response.usage.completion_tokens, raw)
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps({"label": label, "raw": raw, "in": result.tokens_in, "out": result.tokens_out},
                                 ensure_ascii=False), encoding="utf-8")
    return result


def request_options(model: str, max_tokens: int = FILTER_MAX_TOKENS) -> dict:
    """Tham số gọi theo dòng model: suy luận → reasoning_effort thấp nhất + max_completion_tokens (gồm token suy luận,
    để dư), không gửi temperature (lọc ảnh D2 chạy như vậy — giữ nguyên; effort "none" + temperature 0 API cũng nhận,
    effort khác "none" + temperature 0 → 400 — đo 29/11/2026, core/llm_models); còn lại → temperature 0 + max_tokens."""
    if is_reasoning_model(model):
        return {"model": model, "reasoning_effort": REASONING_EFFORT,
                "max_completion_tokens": max(max_tokens, REASONING_MAX_TOKENS)}
    return {"model": model, "temperature": 0, "max_tokens": max_tokens}


def _tesseract(file: str) -> str:
    """Chữ đọc được từ ảnh bằng Tesseract."""
    # import trong hàm: PyMuPDF / PIL chỉ cần khi OCR
    import pymupdf
    from PIL import Image
    with Image.open(file) as opened:                 # webp / avif / ảnh có kênh alpha → PNG RGB (engine C đọc chắc)
        image = opened.convert("RGB")
    image.thumbnail((OCR_MAX_SIDE, OCR_MAX_SIDE))      # chỉ để OCR nhanh (~8 s → ~2 s / ảnh 2000 px), không phải luật lọc
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    pixmap = pymupdf.Pixmap(buffer.getvalue())
    if pixmap.alpha:                                 # PNG gốc có alpha vẫn có thể giữ kênh này → PDFOCR báo lỗi
        pixmap = pymupdf.Pixmap(pixmap, 0)
    # đường dẫn tương đối: engine C không mở được thư mục có dấu ("Khóa luận…") — chạy từ backend/
    tessdata = os.path.relpath(Path(KB_DIR) / "tessdata")
    pdf = pixmap.pdfocr_tobytes(language=OCR_LANGUAGE, tessdata=tessdata)
    return pymupdf.open("pdf", pdf)[0].get_text()


def _cache(file: str, folder: str, suffix: str) -> Path:
    """Đường dẫn file cache kết quả của ảnh."""
    return Path(KB_DIR) / "raw" / folder / f"{Path(file).stem}.{suffix}"
