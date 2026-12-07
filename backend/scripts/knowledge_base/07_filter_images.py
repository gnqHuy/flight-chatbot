"""
scripts/knowledge_base/07_filter_images.py — lọc ảnh trước khi chép chi tiết (D2a mục 3b), toàn kho, KHÔNG ghi DB.

    KB_DIR=data/kb python -m scripts.knowledge_base.07_filter_images                                  # chỉ bước 1 (Tesseract)
    IMAGE_FILTER_MODEL=<model rẻ> LANGSMITH_TRACING=false KB_DIR=data/kb python -m scripts.knowledge_base.07_filter_images   # + bước 2

Ảnh xét = ảnh nội dung (page_images.candidates, alt chưa đủ nghĩa) cần LLM theo image_reader.llm_allowed: trang
EXTRACTED tầng 1–2 + mọi trang IMAGE_ONLY (con số 613 của D2c). Ảnh chưa tải → tải (page_images, như 06_fetch_page_images).
Bước 1 (steps/image_filter.ocr_chars, song song) → bước 2 (classify, IMAGE_FILTER_MODEL đặt trên dòng lệnh). Ảnh trùng sha1
xét 1 lần. Ghi data/kb_stats/2026-11-27/d2c_pilot/image_filter/: images_filtered.csv (mỗi ảnh bị bỏ: trang, tầng, file,
bước bỏ, lý do / số ký tự Tesseract), summary.md (số ảnh qua từng bước, chi phí bước 2, ước tính chép chi tiết).
Đọc: d1g_dryrun/pages, HTML gốc. Ghi: ảnh còn thiếu + *.images.json, cache images_ocr / images_filter.
"""
import importlib
import csv
import json
import math
import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from scripts.paths import DATA

OUT = DATA / "kb_stats" / "2026-11-27" / "d2c_pilot" / "image_filter"
OCR_WORKERS = 4
API_WORKERS = 8                     # lượt gọi OpenAI song song (sàng / chép ảnh)
# giá niêm yết (USD / 1 triệu token, vào / ra) — kiểm lại trước khi chạy thật
PRICES = {"gpt-5.6-terra": (2.00, 12.00),
          "gpt-5.6-luna": (0.20, 1.20), "gpt-6-luna": (0.10, 0.50)}
DETAIL_MODEL = os.getenv("VISION_MODEL", "gpt-5.6-terra")      # chép chi tiết (detail high)
DETAIL_PROMPT_TOKENS = 450          # prompt chép ảnh (image_reader.PROMPT) ≈ 450 token
DETAIL_OUTPUT_TOKENS = 520          # trung bình bản chép đo ở D2 / D2c (8 ảnh)


@dataclass
class ImageItem:
    file: str
    queue: bool = False                          # thuộc trang IMAGE_ONLY → bỏ qua bước 1
    uses: list = field(default_factory=list)     # (url, tầng)
    width: int = 0
    height: int = 0
    ocr_chars: int | None = None
    label: str = ""                              # HỮU ÍCH | KHÔNG | "" (chưa chạy bước 2)
    tokens_in: int = 0
    tokens_out: int = 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb (HTML lượt crawl mới)")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    sources, failed, items = collect_images()
    print(f"ảnh cần LLM: {len(sources)} địa chỉ; không tải được {len(failed)}; {len(items)} file khác nhau (sha1)",
          flush=True)
    run_ocr([item for item in items.values() if not item.queue])
    model = os.environ.get("IMAGE_FILTER_MODEL", "")
    step2_error = run_classifier(items, model) if model else "chưa chạy (không đặt IMAGE_FILTER_MODEL)"
    write_csv(items, failed)
    report = summary(sources, failed, items, model, step2_error)
    if os.environ.get("TRANSCRIBE") and not step2_error:
        report += transcribe_useful(items)
    (OUT / "summary.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


def collect_images() -> tuple[set[str], list[tuple], dict[str, ImageItem]]:
    """→ (địa chỉ ảnh cần xét, [(url, tầng, địa chỉ ảnh, lý do)] không tải được, sha1 → ImageItem)."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor, image_reader, page_images
    from app.services.data_pipeline.storage import images_path, raw_path, read_raw, write_image_list
    load_pages = importlib.import_module("scripts.knowledge_base.08_pilot_format_pages").load_pages

    sources: set[str] = set()
    failed: list[tuple] = []
    items: dict[str, ImageItem] = {}
    for page in load_pages():
        if page.reason not in (None, "IMAGE_ONLY") or not image_reader.llm_allowed(page.tier, page.reason):
            continue
        html = read_raw(raw_path(page.code, page.url, "html")).decode("utf-8", "ignore")
        wanted = [image for image in page_images.candidates(extractor.content_images(html, get_adapter(page.code),
                                                                                       page.url))
                  if not image_reader.alt_is_meaningful(image.alt)]
        if not wanted:
            continue
        sources |= {image.src for image in wanted}
        saved = _saved(images_path(page.code, page.url))
        missing = [image for image in wanted if image.src not in saved]
        if missing:
            new = [result for result in map(page_images.download_image, missing) if result]
            write_image_list(page.code, page.url, list(saved.values()) + page_images.as_dicts(new))
            saved = _saved(images_path(page.code, page.url))
        for image in wanted:
            entry = saved.get(image.src)
            if entry is None:
                failed.append((page.url, page.tier, image.src, "không tải được / ảnh < 200 px"))
                continue
            stem = os.path.splitext(os.path.basename(entry["file"]))[0]
            item = items.setdefault(stem, ImageItem(entry["file"], width=entry.get("width", 0),
                                                    height=entry.get("height", 0)))
            item.queue = item.queue or page.reason == "IMAGE_ONLY"
            item.uses.append((page.url, page.tier))
    return sources, failed, items


def run_ocr(items: list[ImageItem]) -> None:
    with ProcessPoolExecutor(OCR_WORKERS) as pool:
        for item, (chars, text) in zip(items, pool.map(_ocr_one, [item.file for item in items])):
            item.ocr_chars = chars
            if chars < 0:
                print(f"  {text}: {item.file}", flush=True)
    print(f"bước 1 xong: {len(items)} ảnh", flush=True)


def _ocr_one(file: str) -> tuple[int, str]:
    # tiến trình con: import lại (Windows spawn). Lỗi OCR (ảnh hỏng, định dạng lạ) → -1 + mô tả: đối tượng lỗi của
    # PyMuPDF không pickle được về tiến trình cha (làm hỏng cả pool)
    from app.services.data_pipeline.steps import image_filter
    try:
        return image_filter.ocr_chars(file)
    except Exception as error:  # noqa: BLE001
        return -1, f"lỗi OCR {error.__class__.__name__}: {str(error)[:120]}"


def run_classifier(items: dict[str, ImageItem], model: str) -> str:
    """Bước 2 cho ảnh qua bước 1 + ảnh hàng đợi; lỗi (hết credit…) → dừng bước 2, trả mô tả lỗi."""
    from openai import OpenAI

    from app.core import config
    from app.services.data_pipeline.steps import image_filter
    client = OpenAI(api_key=config.OPENAI_API_KEY, timeout=60, max_retries=3)
    todo = [item for item in items.values() if _passes_step1(item)]
    with ThreadPoolExecutor(API_WORKERS) as pool:
        futures = {pool.submit(image_filter.classify, item.file, client, model): item for item in todo}
        for future in as_completed(futures):
            item = futures[future]
            try:
                result = future.result()
            except Exception as error:  # noqa: BLE001 — hết credit / model không có: báo, giữ phần đã chạy
                return f"dừng giữa chừng: {error.__class__.__name__}: {str(error)[:160]}"
            item.label, item.tokens_in, item.tokens_out = result.label, result.tokens_in, result.tokens_out
    print(f"bước 2 xong: {len(todo)} ảnh", flush=True)
    return ""


def transcribe_useful(items: dict[str, ImageItem]) -> str:
    """Ảnh HỮU ÍCH → chép bằng VISION_MODEL (bản cache của model khác bị xoá, chép lại); ghi log chuẩn hoá số tiền."""
    from openai import OpenAI

    from app.core import config
    from app.services.data_pipeline.steps import image_filter, image_reader
    client = OpenAI(api_key=config.OPENAI_API_KEY, timeout=180, max_retries=3)
    useful = [item for item in items.values() if item.label == image_filter.USEFUL]
    for item in useful:
        if image_reader.cached_model(item.file) != image_reader.VISION_MODEL:
            for path in (image_reader.cache_path(item.file), image_reader.usage_path(image_reader.cache_path(item.file))):
                path.unlink(missing_ok=True)
    results = {}
    with ThreadPoolExecutor(API_WORKERS) as pool:
        futures = {pool.submit(image_reader.read_image, item.file, "", client, True, item.queue): item for item in useful}
        for future in as_completed(futures):
            results[futures[future].file] = future.result()
    spent_in = sum(result.tokens_in for result in results.values())
    spent_out = sum(result.tokens_out for result in results.values())
    price = PRICES.get(image_reader.VISION_MODEL, (0, 0))
    log = ["# Chuẩn hoá số tiền trong chữ ảnh (trước → sau)", ""]
    for file, result in sorted(results.items()):
        raw = image_reader.cache_path(file).read_text(encoding="utf-8") if image_reader.cache_path(file).exists() else ""
        changed = [(before, after) for before, after in zip(raw.splitlines(), image_reader.normalize_money(raw).splitlines())
                   if before != after]
        if changed:
            log.append(f"## `{file}`")
            log += [f"- `{before}` → `{after}`" for before, after in changed]
            log.append("")
    (OUT / "images_money_normalized.md").write_text("\n".join(log) + "\n", encoding="utf-8")
    by_tier = Counter(min(tier for _, tier in item.uses) for item in useful)
    return (f"\n## Chép chi tiết ({image_reader.VISION_MODEL})\n\n- {len(results)} ảnh HỮU ÍCH, theo tầng "
            f"{dict(sorted(by_tier.items()))}; chép mới {sum(1 for r in results.values() if r.source == 'llm')} ảnh: "
            f"{spent_in:,} / {spent_out:,} token ≈ **{spent_in / 1e6 * price[0] + spent_out / 1e6 * price[1]:.2f} USD**\n"
            f"- Chuẩn hoá số tiền: images_money_normalized.md\n")


def _passes_step1(item: ImageItem) -> bool:
    from app.services.data_pipeline.steps.image_filter import MIN_OCR_CHARS
    return item.queue or (item.ocr_chars or 0) >= MIN_OCR_CHARS


def write_csv(items: dict[str, ImageItem], failed: list[tuple]) -> None:
    from app.services.data_pipeline.steps.image_filter import MIN_OCR_CHARS, NOT_USEFUL
    with open(OUT / "images_filtered.csv", "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["trang", "tầng", "file", "bước bỏ", "lý do / số ký tự Tesseract"])
        for url, tier, src, reason in failed:
            writer.writerow([url, tier, src, "tải", reason])
        for item in items.values():
            if not item.queue and item.ocr_chars is not None and item.ocr_chars < 0:
                step, reason = "1 Tesseract", "lỗi OCR (ảnh hỏng / định dạng lạ)"
            elif not item.queue and (item.ocr_chars or 0) < MIN_OCR_CHARS:
                step, reason = "1 Tesseract", f"{item.ocr_chars} ký tự chữ/số (< {MIN_OCR_CHARS})"
            elif item.label == NOT_USEFUL:
                step, reason = "2 phân loại", f"KHÔNG (Tesseract {item.ocr_chars if item.ocr_chars is not None else '-'} ký tự)"
            else:
                continue
            for url, tier in item.uses:
                writer.writerow([url, tier, item.file, step, reason])


def summary(sources: set[str], failed: list[tuple], items: dict[str, ImageItem], model: str, step2_error: str) -> str:
    from app.services.data_pipeline.steps.image_filter import USEFUL
    queue = [item for item in items.values() if item.queue]
    step1 = [item for item in items.values() if _passes_step1(item)]
    classified = [item for item in step1 if item.label]
    useful = [item for item in classified if item.label == USEFUL]
    remaining = step1 if not classified else useful + [item for item in step1 if not item.label]
    step2_in, step2_out = sum(item.tokens_in for item in classified), sum(item.tokens_out for item in classified)
    price_in, price_out = PRICES.get(model, (0, 0))
    detail_in = sum(DETAIL_PROMPT_TOKENS + image_tokens_high(item.width, item.height) for item in remaining)
    detail_out = DETAIL_OUTPUT_TOKENS * len(remaining)
    detail_price = PRICES[DETAIL_MODEL]
    by_tier = Counter(min(tier for _, tier in item.uses) for item in remaining)
    lines = [
        "# Lọc ảnh trước khi chép chi tiết (D2a mục 3b) — 27/11/2026",
        "",
        f"- Ảnh cần LLM (tầng 1–2 + hàng đợi IMAGE_ONLY, alt chưa đủ nghĩa): **{len(sources)}** địa chỉ",
        f"- Không tải được / < 200 px: {len(failed)} → còn {len(items)} file khác nhau (khử trùng sha1)",
        f"- Bước 1 Tesseract ({len(items) - len(queue)} ảnh xét, {len(queue)} ảnh hàng đợi IMAGE_ONLY đi thẳng): "
        f"bỏ {len(items) - len(step1)} → còn **{len(step1)}**",
        f"- Bước 2 phân loại ({model or '—'}): " + (step2_error or f"{len(classified)} ảnh, HỮU ÍCH {len(useful)}, "
                                                                     f"KHÔNG {len(classified) - len(useful)}")
        + f" → còn **{len(remaining)}** ảnh chép chi tiết",
        f"- Chi phí bước 2: {step2_in:,} / {step2_out:,} token"
        + (f" ≈ {step2_in / 1e6 * price_in + step2_out / 1e6 * price_out:.4f} USD" if price_in else ""),
        f"- Ước tính chép chi tiết {len(remaining)} ảnh bằng {DETAIL_MODEL} (detail high, token ảnh theo ô 512 px; "
        f"ra ≈ {DETAIL_OUTPUT_TOKENS} token/ảnh): {detail_in:,} / {detail_out:,} token ≈ "
        f"**{detail_in / 1e6 * detail_price[0] + detail_out / 1e6 * detail_price[1]:.2f} USD**",
        f"- Ảnh còn lại theo tầng (tầng nhỏ nhất của trang dùng ảnh): {dict(sorted(by_tier.items()))}",
        "",
        "Danh sách ảnh bị bỏ: images_filtered.csv",
    ]
    return "\n".join(lines) + "\n"


def image_tokens_high(width: int, height: int) -> int:
    """Token ảnh detail "high" (cách tính theo ô của OpenAI): thu vào 2048×2048, cạnh ngắn về 768, đếm ô 512 px: 85 + 170 / ô."""
    if not width or not height:
        return 765                                  # ảnh không rõ kích thước: 1 ảnh vuông 768 px (4 ô)
    scale = min(1.0, 2048 / max(width, height))
    width, height = width * scale, height * scale
    scale = min(1.0, 768 / min(width, height))
    width, height = width * scale, height * scale
    return 85 + 170 * math.ceil(width / 512) * math.ceil(height / 512)


def _saved(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as file:
        return {entry["src"]: entry for entry in json.load(file) if entry.get("type") != "pdf"}


if __name__ == "__main__":
    sys.exit(main())
