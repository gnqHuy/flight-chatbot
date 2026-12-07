"""
D2a — đọc chữ trong ảnh nội dung (trang IMAGE_ONLY + ảnh của trang EXTRACTED có chữ / số liệu trang không có).

Thứ tự cho 1 ảnh:
  1. alt đủ nghĩa (có số, hoặc ≥ 8 từ — giống bản chép chữ; không phải tên file / slug / "icon", "banner"…) → dùng alt,
     không gọi LLM. Alt mô tả ngắn ("Bản đồ khu vực làm thủ tục") vẫn đọc ảnh: ảnh có thể chứa bảng alt không chép;
  2. không thì VISION_MODEL (gpt-5.6-terra, effort thấp nhất) CHÉP NGUYÊN VĂN chữ trong ảnh: bảng → bảng Markdown, không sửa chữ, không
     tóm tắt, không thêm; ảnh trang trí / không chữ → "KHÔNG CÓ CHỮ" (bỏ).
Khử trùng + cache theo nội dung ảnh: file ảnh đã mang tên sha1 nội dung ({KB_DIR}/raw/images/<sha1>.<ext>, storage.py)
→ kết quả lưu {KB_DIR}/raw/images_text/<sha1>.md; ảnh trùng ở nhiều trang chỉ đọc 1 lần, chạy lại không trả tiền 2 lần.
Chèn vào bản extract ĐÚNG chỗ ảnh: extractor.html_to_lines(image_blocks=…) → "[ẢNH: <file>] … [/ẢNH]".
LLM chỉ đọc ảnh của trang tầng 1–2 và hàng đợi IMAGE_ONLY (llm_allowed); tầng 3–4 chỉ dùng alt (người dùng duyệt D2c).
Trước khi chép (mục 3b): steps/image_filter — bước 1 Tesseract (< 15 ký tự chữ / số → bỏ; ảnh hàng đợi IMAGE_ONLY bỏ qua
bước này), bước 2 model rẻ IMAGE_FILTER_MODEL (detail low) HỮU ÍCH / KHÔNG; chỉ ảnh HỮU ÍCH mới chép bằng VISION_MODEL
(detail high). Tên model đặt trong biến môi trường trên dòng lệnh (không sửa .env).
Prompt D2c: bảng — số đầy đủ trong 1 ô (chạy thử D2 tách "480 - 1,520" / ",000 VND" ra 2 hàng), mỗi hàng 1 dòng có
nhãn hàng + nhãn cột, gắn mốc thời gian / điều kiện ghi trên ảnh.
Đọc: file ảnh, cache. Ghi: cache images_text. Gọi OpenAI (chỉ ảnh chưa có cache).
"""
import base64
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from app.services.data_pipeline.config import KB_DIR

# số tiền bị tách trên ảnh VJ (số to + ",000 VND" chữ nhỏ): "480 - 1,520 ,000 VND", "200 ,000 VND" (D2e: chuẩn hoá bằng code)
MONEY_RANGE_SPLIT = re.compile(r"(\d[\d.,]*)\s*-\s*(\d[\d.,]*)\s+([.,]000)\s*(VND|VNĐ|đ)\b")
MONEY_SPLIT = re.compile(r"(\d[\d.,]*)\s+([.,]000)(?=\s*(VND|VNĐ|đ)\b)")

# chép chi tiết (detail high): gpt-5.6-terra — model chép kho v2 (D2 27/11/2026). Đặt VISION_MODEL trong .env hoặc trên
# dòng lệnh (load_dotenv không ghi đè biến đã đặt)
VISION_MODEL = os.getenv("VISION_MODEL", "gpt-5.6-terra")
LLM_MAX_TIER = 2                     # tầng 3–4: chỉ alt, không gọi LLM (D2c)
MAX_OUTPUT_TOKENS = 16000             # bảng dài (Quy tắc bảo hiểm VJ) — 4000 bị cắt ở D2e
NO_TEXT = "KHÔNG CÓ CHỮ"
ALT_MIN_WORDS = 8
GENERIC_ALT = re.compile(r"^(icon|logo|banner|image|img|ảnh|hình|picture|photo)\b", re.I)
FILE_NAME = re.compile(r"\.(jpe?g|png|gif|webp|svg|avif)$|^[\w-]+$", re.I)   # "Body-1-VIE.jpg", "qrkh-1784254705719"
MIME = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp", "gif": "gif", "avif": "avif"}

PROMPT = """Đây là một ảnh trên trang web của hãng hàng không. Chép NGUYÊN VĂN mọi chữ và số có trong ảnh, đúng thứ tự
đọc (trên xuống dưới, trái sang phải).
- Không sửa chính tả, không dịch, không tóm tắt, không giải thích, không thêm chữ nào không có trong ảnh.
- Bảng → mỗi HÀNG của bảng là MỘT dòng, dạng: | <nhãn hàng> | <nhãn cột 1>: <giá trị> | <nhãn cột 2>: <giá trị> |
  + Mỗi ô ghi SỐ ĐẦY ĐỦ như người đọc thấy trên ảnh ("1.520.000 VND", "480.000 VND - 1.520.000 VND"): KHÔNG tách một
    số ra hai hàng, không tách phần ",000 VND" xuống dòng dưới.
  + Giữ đủ hàng, đủ cột, giá trị đúng ô; ô trống ghi "-". Không gộp các tiêu đề cột thành một.
  + Ảnh ghi mốc thời gian mua / điều kiện áp dụng cho bảng ("Mua trước 24h", "Mua tại sân bay", "Chuyến bay thẳng")
    → dòng ngay trên bảng ghi điều kiện đó, hoặc đưa vào nhãn hàng / nhãn cột — mỗi giá trị phải đi kèm đúng điều kiện.
- Danh sách / các bước → mỗi mục một dòng, giữ số thứ tự như trong ảnh.
- Chữ trên nút bấm, logo, chữ trang trí rời rạc không mang thông tin → bỏ.
- Ảnh không có chữ mang thông tin (ảnh minh hoạ, ảnh trang trí, chỉ có logo) → trả đúng một dòng: KHÔNG CÓ CHỮ
Chỉ trả về phần chữ đã chép."""


@dataclass
class ImageText:
    """Chữ đọc được từ một ảnh, nguồn và token đã dùng."""
    file: str                        # đường dẫn file ảnh
    source: str                      # alt | llm | cache | none (tầng 3–4, alt chưa đủ nghĩa) | ocr | filter (bị lọc)
    text: str                        # "" = không có chữ
    tokens_in: int = 0               # token đã trả ở LẦN NÀY (0 khi lấy cache / alt)
    tokens_out: int = 0
    known_in: int = 0                # token của lần đọc bằng LLM (cả khi lấy cache — file .usage.json) → ước tính chi phí
    known_out: int = 0

    @property
    def has_text(self) -> bool:
        """Ảnh có chữ không."""
        return bool(self.text.strip())


def alt_is_meaningful(alt: str) -> bool:
    """Alt có đủ nghĩa (có số hoặc đủ dài, không phải tên file) để thay cho đọc ảnh."""
    alt = (alt or "").strip()
    if not alt or GENERIC_ALT.match(alt) or FILE_NAME.search(alt):
        return False
    return bool(re.search(r"\d", alt)) or len(alt.split()) >= ALT_MIN_WORDS


def llm_allowed(tier: int | None, skip_reason: str | None) -> bool:
    """Đọc ảnh bằng LLM: trang tầng 1–2, hoặc trang IMAGE_ONLY (nội dung chỉ có trong ảnh) ở mọi tầng."""
    return skip_reason == "IMAGE_ONLY" or (tier is not None and tier <= LLM_MAX_TIER)


def normalize_money(text: str) -> str:
    """"480 - 1,520 ,000 VND" → "480,000 VND - 1,520,000 VND"; "200 ,000 VND" → "200,000 VND" (giữ dấu phân cách gốc)."""
    text = MONEY_RANGE_SPLIT.sub(lambda match: f"{match[1]}{match[3]} {match[4]} - {match[2]}{match[3]} {match[4]}", text)
    return MONEY_SPLIT.sub(lambda match: f"{match[1]}{match[2]}", text)


def read_image(file: str, alt: str, client, allow_llm: bool = True, queue: bool = False) -> ImageText:
    """1 ảnh → chữ (alt / lọc / cache / LLM). client: openai.OpenAI (None → chỉ dùng alt + cache, không gọi LLM).
    allow_llm = False (trang tầng 3–4): chỉ alt — không cả cache, để kết quả không phụ thuộc lần chạy trước.
    queue: ảnh của trang IMAGE_ONLY → không qua bước Tesseract."""
    # import trong hàm: image_filter nạp PyMuPDF / PIL — chỉ cần khi thật sự đọc ảnh
    from app.services.data_pipeline.steps import image_filter
    if alt_is_meaningful(alt):
        return ImageText(file, "alt", alt.strip())
    if not allow_llm:
        return ImageText(file, "none", "")
    if not queue and image_filter.ocr_chars(file)[0] < image_filter.MIN_OCR_CHARS:
        return ImageText(file, "ocr", "")
    filter_model = os.getenv("IMAGE_FILTER_MODEL", "")
    if filter_model and client is not None:
        verdict = image_filter.classify(file, client, filter_model)
        if verdict.label == image_filter.NOT_USEFUL:
            return ImageText(file, "filter", "", verdict.tokens_in, verdict.tokens_out)
    cached = cache_path(file)
    if cached.exists():
        known_in, known_out = _usage(cached)
        return ImageText(file, "cache", normalize_money(_clean(cached.read_text(encoding="utf-8"))), 0, 0, known_in,
                         known_out)
    if client is None:
        raise RuntimeError(f"chưa có chữ ảnh trong cache và không được gọi LLM: {file}")
    raw, tokens_in, tokens_out = _transcribe(client, file)
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(raw.strip() + "\n", encoding="utf-8")
    write_usage(cached, tokens_in, tokens_out, VISION_MODEL)
    return ImageText(file, "llm", normalize_money(_clean(raw)), tokens_in, tokens_out, tokens_in, tokens_out)


def cache_path(file: str) -> Path:
    """Đường dẫn file cache chữ của ảnh."""
    return Path(KB_DIR) / "raw" / "images_text" / f"{Path(file).stem}.md"


def usage_path(cached: Path) -> Path:
    """Đường dẫn file ghi số token của lần đọc ảnh."""
    return cached.with_suffix(".usage.json")


def write_usage(cached: Path, tokens_in: int, tokens_out: int, model: str = "") -> None:
    """Ghi số token và model của lần đọc ảnh."""
    usage_path(cached).write_text(json.dumps({"in": tokens_in, "out": tokens_out, "model": model}), encoding="utf-8")


def cached_model(file: str) -> str:
    """Model đã chép bản cache ("" = bản cũ chưa ghi model)."""
    path = usage_path(cache_path(file))
    return json.loads(path.read_text(encoding="utf-8")).get("model", "") if path.exists() else ""


def _usage(cached: Path) -> tuple[int, int]:
    """Số token đã ghi của lần đọc ảnh."""
    path = usage_path(cached)
    if not path.exists():
        return 0, 0
    usage = json.loads(path.read_text(encoding="utf-8"))
    return int(usage.get("in", 0)), int(usage.get("out", 0))


def _clean(raw: str) -> str:
    """Chữ model trả, rỗng nếu model báo ảnh không có chữ."""
    return "" if raw.strip().upper().startswith(NO_TEXT) else raw.strip()


def _transcribe(client, file: str, model: str = "") -> tuple[str, int, int]:
    """Gửi ảnh cho model vision để chép nguyên văn chữ."""
    # import trong hàm: image_filter nạp PyMuPDF / PIL
    from app.services.data_pipeline.steps.image_filter import request_options
    extension = Path(file).suffix.lstrip(".").lower()
    image = base64.b64encode(Path(file).read_bytes()).decode()
    response = client.chat.completions.create(
        **request_options(model or VISION_MODEL, MAX_OUTPUT_TOKENS),
        messages=[{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/{MIME.get(extension, 'png')};base64,{image}",
                                                "detail": "high"}}]}])
    choice = response.choices[0]
    if choice.finish_reason != "stop":
        raise RuntimeError(f"{os.path.basename(file)}: bản chép bị cắt ({choice.finish_reason})")
    return choice.message.content or "", response.usage.prompt_tokens, response.usage.completion_tokens


IMAGE_NEW_SHARE = 0.5                # trang EXTRACTED: chèn chữ ảnh khi ≥ 1/2 dòng của nó trang chưa có (hoặc có số mới)
INSERT_LINE_MIN_WORDS = 3


def should_insert(page_text: str, image_text: str, image_only: bool) -> tuple[bool, str]:
    """Có chèn chữ ảnh vào bản extract không (+ lý do). Trang IMAGE_ONLY: mọi ảnh có chữ. Trang EXTRACTED: chỉ khi ảnh
    có số trang chưa có, hoặc ≥ IMAGE_NEW_SHARE dòng (≥ 3 từ) trang chưa có — ảnh lặp lại chữ trang thì bỏ."""
    # import trong hàm: number_check độc lập, tránh nạp khi chỉ đọc ảnh
    from app.services.data_pipeline.steps import number_check
    if not image_text:
        return False, "không có chữ"
    if image_only:
        return True, "trang IMAGE_ONLY"
    new_numbers = number_check.numbers(image_text) - number_check.numbers(page_text)
    if new_numbers:
        return True, f"số trang chưa có: {', '.join(sorted(new_numbers)[:6])}"
    plain_page = _plain(page_text)
    lines = [_plain(line) for line in image_text.splitlines() if len(line.split()) >= INSERT_LINE_MIN_WORDS]
    new_lines = [line for line in lines if line not in plain_page]
    if lines and len(new_lines) >= IMAGE_NEW_SHARE * len(lines):
        return True, f"{len(new_lines)}/{len(lines)} dòng trang chưa có"
    return False, "trùng chữ trang"


def _plain(text: str) -> str:
    """Chữ chỉ còn từ, viết thường, để so trùng."""
    return re.sub(r"\s+", " ", re.sub(r"[|#*\-]", " ", text)).strip().lower()
