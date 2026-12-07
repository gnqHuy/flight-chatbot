"""
scripts/knowledge_base/08_pilot_format_pages.py — CHẠY THỬ D2a (đọc ảnh) + D2b (format kb-format-v6.1) trên 20 trang, KHÔNG ghi DB.

D2c (27/11/2026): chạy lại ĐÚNG 20 trang của lượt D2 (đọc danh sách từ d2_pilot/_pilot.json), ghi d2c_pilot/ và so cũ →
mới. Chạy với FORMAT_MODEL=<model> LANGSMITH_TRACING=false đặt trên dòng lệnh (không sửa .env).

    KB_DIR=data/kb python -m scripts.knowledge_base.08_pilot_format_pages          # gọi OpenAI (FORMAT_MODEL, mặc định gpt-5.6-luna)
    KB_DIR=data/kb python -m scripts.knowledge_base.08_pilot_format_pages report   # KHÔNG gọi LLM: đọc _pilot.json, kiểm số liệu lại, ghi lại báo cáo

Chọn trang: seed cố định, chia theo hãng × tầng, luôn gồm các trang bắt buộc (REQUIRED): 1 fare-types, 1 help-desk đã
cắt FAQ, 1 FAQ VJ, hang-pho-thong-dac-biet (bảng lồng), 2 IMAGE_ONLY (có mua-truoc-hanh-ly), điều lệ vận chuyển VJ (dài).
D2a (steps/image_reader): ảnh nội dung của trang (page_images.candidates) → alt / cache / LLM; trang IMAGE_ONLY chèn mọi ảnh
có chữ, trang EXTRACTED chỉ chèn ảnh có số / câu trang chưa có → extractor.html_to_lines(image_blocks) đúng chỗ ảnh.
D2b: steps/formatter (prompt v6, clean_doc, validate + kiểm số liệu hai chiều) gọi qua Formatter._format_page với
staging / url_row giả (không session).
Đọc: d1g_dryrun/pages (bản extract = DB sau lần chạy thật 27/11/2026), HTML gốc, ảnh. Ghi: data/kb_stats/2026-11-27/d2_pilot/,
ảnh còn thiếu của trang được chọn ({KB_DIR}/raw/images + *.images.json), cache chữ ảnh {KB_DIR}/raw/images_text/.
"""
import asyncio
import json
import os
import random
import re
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace

from scripts.paths import DATA

OUT = DATA / "kb_stats" / "2026-11-27" / os.getenv("PILOT_DIR", "d2c_pilot")
# lượt để so (bảng cũ → mới): mặc định D2 (v6); đặt OLD_STATE trên dòng lệnh để so với lượt khác
OLD_STATE = Path(os.getenv("OLD_STATE") or DATA / "kb_stats" / "2026-11-27" / "d2_pilot" / "_pilot.json")
COMPARE_PAGES = ["mua-truoc-hanh-ly-1606894306295", "thong-bao-quan-trong-danh-cho-hanh-khach", "fare-AU-pre",
                 "faqs---noi-chuyen-16798927661990"]           # nguyên văn extract + format để người dùng đọc so
STATE = OUT / "_pilot.json"           # kết quả lượt chạy (trang, ảnh, bản format, token) — bước report đọc lại
D1G_PAGES = DATA / "kb_stats" / "2026-11-26" / "d1g_dryrun" / "pages"
SEED = 20261127
PILOT_SIZE = 20
MODEL = os.getenv("FORMAT_MODEL", "gpt-5.6-luna")      # đặt trên dòng lệnh (không sửa .env)
# giá standard (USD / 1 triệu token vào, ra) — trang giá OpenAI, đọc 27/11/2026
PRICES = {"gpt-5.6-luna": (0.20, 1.20),
          "gpt-5.6-terra": (2.00, 12.00), "gpt-6-luna": (0.10, 0.50), "gpt-6.1-terra": (1.00, 5.00)}
PRICE_IN, PRICE_OUT = PRICES.get(MODEL, PRICES["gpt-5.6-luna"])
REUSE_STATE = os.getenv("REUSE_STATE", "")     # dùng lại bản extract + chữ ảnh của 1 lượt trước (chỉ đổi model format)
CONCURRENCY = 4
IMAGE_NEW_SHARE = 0.5               # trang EXTRACTED: chèn chữ ảnh khi ≥ 1/2 dòng của nó trang chưa có (hoặc có số mới)
FARE = "/fare-types/fare-"
HELP_DESK = "/help-desk/common-topics/"
REQUIRED = [
    ("fare-types", lambda page: FARE in page.url and page.reason is None),
    ("help-desk đã cắt", lambda page: HELP_DESK in page.url.lower() and "new-hand-baggage" not in page.url.lower()
     and page.url.lower().count("/") >= 8 and page.reason is None),
    ("FAQ VJ", lambda page: page.code == "VJ" and "/faq/" in page.url.lower() and page.reason is None),
    ("bảng lồng", lambda page: page.url.endswith("hang-pho-thong-dac-biet-noi-dia-vietnam-airlines")),
    ("IMAGE_ONLY", lambda page: page.url.endswith("mua-truoc-hanh-ly-1606894306295")),
    ("IMAGE_ONLY", lambda page: page.reason == "IMAGE_ONLY" and "mua-truoc-hanh-ly" not in page.url),
    ("điều lệ vận chuyển (dài)", lambda page: page.url.endswith("dieu-le-van-chuyen-vietjet-1618221808366")),
]


@dataclass
class Page:
    code: str
    url: str
    tier: int
    category: str
    reason: str | None
    title: str
    text: str


@dataclass
class ImageUse:
    src: str
    file: str
    alt: str
    source: str = ""                 # alt | llm | cache | "" (không tải được)
    text: str = ""
    inserted: bool = False
    note: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    known_in: int = 0                # token của lần đọc bằng LLM (cả ảnh lấy từ cache) — để ước tính
    known_out: int = 0


@dataclass
class Pilot:
    page: Page
    why: str
    images: list[ImageUse] = field(default_factory=list)
    source_text: str = ""
    new_reason: str | None = None
    doc: dict | None = None
    validation: dict = field(default_factory=dict)
    status: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    error: str = ""
    finish_reasons: list = field(default_factory=list)   # mỗi lượt gọi format
    retry_in: int = 0                                     # token của lượt gọi lại vì thiếu số
    retry_out: int = 0
    reasoning_tokens: int = 0                             # token suy luận (đã gồm trong tokens_out)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb (HTML lượt crawl mới)")
        return 1
    # import trong hàm: nạp .env (OPENAI_API_KEY) + thư viện nặng chỉ khi chạy thật
    from openai import OpenAI

    from app.core import config
    from app.services.data_pipeline.config import SECTION_TOPICS

    print("Topic theo section (kb-format-v6.1):")
    for code, label in SECTION_TOPICS.items():
        print(f"  {code:18} {label}")
    pages = load_pages()
    if sys.argv[1:] == ["report"]:
        pilots = load_state()
        for pilot in pilots:
            if pilot.doc is not None:
                pilot.validation = formatter_validate(pilot)
                pilot.status = _status(pilot)
        write_outputs(pilots, pages)
        return 0
    if REUSE_STATE:
        pilots = [Pilot(old.page, old.why, old.images, old.source_text, old.new_reason)
                  for old in load_state(Path(REUSE_STATE))]
        print(f"\nFORMAT_MODEL={MODEL}; dùng lại bản extract + chữ ảnh của {REUSE_STATE}")
        asyncio.run(format_all(pilots))
        OUT.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps([asdict(pilot) for pilot in pilots], ensure_ascii=False), encoding="utf-8")
        write_outputs(pilots, pages)
        return 0
    picked = [key.strip() for key in os.getenv("PILOT_PAGES", "").split(",") if key.strip()]
    pilots = ([Pilot(next(page for page in pages if page.url.endswith(key)), "chọn tay") for key in picked]
              if picked else same_pages_as_d2(pages))
    print(f"\n{len(pilots)} trang chạy thử:")
    for pilot in pilots:
        print(f"  {pilot.page.code} tầng {pilot.page.tier} | {pilot.why:24} | {pilot.page.url}")
    client = OpenAI(api_key=config.OPENAI_API_KEY, timeout=120, max_retries=2)
    for pilot in pilots:
        read_images(pilot, client)
        build_source(pilot)
    asyncio.run(format_all(pilots))
    OUT.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps([asdict(pilot) for pilot in pilots], ensure_ascii=False), encoding="utf-8")
    write_outputs(pilots, pages)
    return 0


def same_pages_as_d2(pages: list[Page]) -> list[Pilot]:
    """Đúng 20 trang (cùng thứ tự, cùng lý do chọn) của lượt D2; bản extract lấy lại từ d1g."""
    by_url = {page.url: page for page in pages}
    return [Pilot(by_url[old.page.url], old.why) for old in load_state(OLD_STATE)]


def load_state(path=STATE) -> list[Pilot]:
    pilots = []
    for raw in json.loads(path.read_text(encoding="utf-8")):
        page = Page(**raw.pop("page"))
        images = [ImageUse(**image) for image in raw.pop("images")]
        known = {name: value for name, value in raw.items() if name in Pilot.__dataclass_fields__}
        pilots.append(Pilot(page=page, images=images, **known))
    return pilots


def formatter_validate(pilot: "Pilot") -> dict:
    """Bước report: áp lại phần hậu xử lý bằng code (enforce_faq — thêm sau lượt chạy) rồi kiểm lại."""
    from app.services.data_pipeline.steps import formatter
    pilot.doc = formatter.enforce_faq(pilot.doc, pilot.source_text)
    return formatter.validate(pilot.source_text, pilot.doc)


# ── chọn trang ────────────────────────────────────────────────────────────────────────────────────────────────

def load_pages() -> list[Page]:
    """Bản extract d1g (= crawler_staging sau lần chạy thật 27/11/2026, đã đối chiếu 749/749)."""
    pages = []
    for path in sorted(D1G_PAGES.glob("*/*.md")):
        head, title, _, text = path.read_text(encoding="utf-8").split("\n", 3)
        match = re.search(r"url: (\S+) \| tầng (\d+) \| (\S+) \| lý do bỏ: (\S+)", head)
        url, tier, category, reason = match.groups()
        pages.append(Page(path.parent.name, url, int(tier), category, None if reason == "-" else reason, title[2:],
                          text.rstrip("\n")))
    return pages


def select_pages(pages: list[Page]) -> list[Pilot]:
    rng = random.Random(SEED)
    chosen: list[Pilot] = []
    used: set[str] = set()
    for why, wanted in REQUIRED:
        options = sorted((page for page in pages if wanted(page) and page.url not in used), key=lambda page: page.url)
        page = rng.choice(options)
        chosen.append(Pilot(page, why))
        used.add(page.url)
    strata: dict[tuple[str, int], list[Page]] = {}
    for page in pages:
        if page.reason is None and page.url not in used:
            strata.setdefault((page.code, page.tier), []).append(page)
    remaining = PILOT_SIZE - len(chosen)
    total = sum(len(group) for group in strata.values())
    quotas = {key: max(1, round(remaining * len(group) / total)) for key, group in strata.items()}
    while sum(quotas.values()) > remaining:                   # làm tròn dư → bớt ở nhóm lớn nhất
        quotas[max(quotas, key=lambda key: (quotas[key], key))] -= 1
    for key in sorted(strata):
        for page in rng.sample(sorted(strata[key], key=lambda page: page.url), quotas[key]):
            chosen.append(Pilot(page, f"ngẫu nhiên {key[0]} tầng {key[1]}"))
    return chosen


# ── D2a: ảnh ──────────────────────────────────────────────────────────────────────────────────────────────────

def read_images(pilot: Pilot, client) -> None:
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor, image_reader, page_images
    from app.services.data_pipeline.storage import images_path, raw_path, read_raw, write_image_list

    page = pilot.page
    html = read_raw(raw_path(page.code, page.url, "html")).decode("utf-8", "ignore")
    wanted = page_images.candidates(extractor.content_images(html, get_adapter(page.code), page.url))
    allow_llm = image_reader.llm_allowed(page.tier, page.reason)      # tầng 3–4: chỉ alt
    saved = _saved(images_path(page.code, page.url))
    missing = [image for image in wanted if image.src not in saved]
    if missing:                                          # trang EXTRACTED: bước fetch chưa tải ảnh
        new = [result for result in map(page_images.download_image, missing) if result]
        write_image_list(page.code, page.url, list(saved.values()) + page_images.as_dicts(new))
        saved = _saved(images_path(page.code, page.url))
    for image in wanted:
        entry = saved.get(image.src)
        use = ImageUse(image.src, entry["file"] if entry else "", image.alt)
        if entry is None:
            use.note = "không tải được / ảnh < 200 px"
        else:
            result = image_reader.read_image(entry["file"], image.alt, client, allow_llm, page.reason == "IMAGE_ONLY")
            use.source, use.text, use.tokens_in, use.tokens_out = result.source, result.text, result.tokens_in, \
                result.tokens_out
            use.known_in, use.known_out = result.known_in, result.known_out
            use.inserted, use.note = _should_insert(page, result.text)
        pilot.images.append(use)


def _should_insert(page: Page, text: str) -> tuple[bool, str]:
    from app.services.data_pipeline.steps import number_check
    if not text:
        return False, "không có chữ"
    if page.reason == "IMAGE_ONLY":
        return True, "trang IMAGE_ONLY"
    new_numbers = number_check.numbers(text) - number_check.numbers(page.text)
    plain_page = _plain(page.text)
    lines = [_plain(line) for line in text.splitlines() if len(line.split()) >= 3]
    new_lines = [line for line in lines if line not in plain_page]
    if new_numbers:
        return True, f"số trang chưa có: {', '.join(sorted(new_numbers)[:6])}"
    if lines and len(new_lines) >= IMAGE_NEW_SHARE * len(lines):
        return True, f"{len(new_lines)}/{len(lines)} dòng trang chưa có"
    return False, "trùng chữ trang"


def build_source(pilot: Pilot) -> None:
    """Bản extract để format: chèn chữ ảnh đúng chỗ (html_to_lines + clean_and_measure như Extractor)."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor
    from app.services.data_pipeline.storage import raw_path, read_raw

    page = pilot.page
    blocks = {use.src: (os.path.basename(use.file), use.text) for use in pilot.images if use.inserted}
    adapter = get_adapter(page.code)
    if not blocks:
        pilot.source_text, pilot.new_reason = page.text, page.reason
        return
    if adapter.faq_group(page.url):              # nhóm FAQ cần cả nhóm để cắt — chạy thử chưa chèn ảnh ở đây
        for use in pilot.images:
            use.inserted, use.note = False, "trang nhóm FAQ: chạy thử chưa chèn"
        pilot.source_text, pilot.new_reason = page.text, page.reason
        return
    html = read_raw(raw_path(page.code, page.url, "html")).decode("utf-8", "ignore")
    lines, unread, _ = extractor.html_to_lines(html, adapter, page.url, blocks)
    text, info = extractor.clean_and_measure(lines, unread, adapter.image_only_exempt(page.url), False)
    pilot.source_text, pilot.new_reason = text, info["reason"]


# ── D2b: format v6 ────────────────────────────────────────────────────────────────────────────────────────────

async def format_all(pilots: list[Pilot]) -> None:
    limit = asyncio.Semaphore(CONCURRENCY)

    async def one(pilot: Pilot):
        async with limit:
            await format_page(pilot)
    await asyncio.gather(*(one(pilot) for pilot in pilots))


async def format_page(pilot: Pilot) -> None:
    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps import formatter

    page = pilot.page
    if pilot.new_reason:
        pilot.status = f"SKIPPED:{pilot.new_reason} (không format)"
        return
    usage: list[tuple] = []
    step = formatter.Formatter(None, PipelineOptions(), llm_call=formatter.openai_call(MODEL, usage))
    staging = SimpleNamespace(title=page.title, extracted_text=pilot.source_text)
    url_row = SimpleNamespace(url=page.url, category=page.category, airline=SimpleNamespace(code=page.code))
    started = time.monotonic()
    try:
        pilot.doc, _ = await step._format_page(staging, url_row)
    except Exception as error:  # noqa: BLE001 — 1 trang lỗi không dừng cả lượt chạy thử
        pilot.error, pilot.status = f"{error.__class__.__name__}: {error}", "ERROR"
        return
    finally:
        pilot.seconds = time.monotonic() - started
        pilot.tokens_in, pilot.tokens_out = sum(used[0] for used in usage), sum(used[1] for used in usage)
        pilot.finish_reasons = [used[2] for used in usage]
        pilot.reasoning_tokens = sum(used[3] for used in usage if len(used) > 3)
        retry_calls = ((pilot.doc or {}).get("missing_retry") or {}).get("calls", 0)
        if retry_calls:                                   # lượt gọi lại chạy SAU CÙNG trong _format_page
            pilot.retry_in = sum(used[0] for used in usage[-retry_calls:])
            pilot.retry_out = sum(used[1] for used in usage[-retry_calls:])
    pilot.validation = formatter.validate(pilot.source_text, pilot.doc)
    pilot.status = _status(pilot)
    print(f"  {pilot.status:13} {len(pilot.doc.get('sections') or []):3} section | {page.url}", flush=True)


def _status(pilot: Pilot) -> str:
    """= Formatter._save_doc."""
    from app.services.data_pipeline.steps.formatter import LLM_EMPTY_MAX_CHARS
    doc, issues = pilot.doc, pilot.validation["issues"]
    if not doc.get("is_substantive", True) or not doc.get("sections"):
        return "NEEDS_REVIEW" if len(pilot.source_text) >= LLM_EMPTY_MAX_CHARS else "SKIPPED:LLM_EMPTY"
    return "NEEDS_REVIEW" if issues else "FORMATTED"


# ── xuất ──────────────────────────────────────────────────────────────────────────────────────────────────────

def write_outputs(pilots: list[Pilot], pages: list[Page]) -> None:
    folder = OUT / "pages"
    folder.mkdir(parents=True, exist_ok=True)
    for number, pilot in enumerate(pilots, start=1):
        stem = f"{number:02d}_{pilot.page.code}_{_slug(pilot.page.url)}"
        (folder / f"{stem}.extract.md").write_text(f"<!-- {pilot.page.url} -->\n# {pilot.page.title}\n\n"
                                                   f"{pilot.source_text}\n", encoding="utf-8")
        if pilot.doc is not None:
            (folder / f"{stem}.format.json").write_text(json.dumps(pilot.doc, ensure_ascii=False, indent=1),
                                                        encoding="utf-8")
            (folder / f"{stem}.format.md").write_text(readable(pilot), encoding="utf-8")
    (OUT / "images_review.md").write_text(images_review(pilots), encoding="utf-8")
    (OUT / "numbers_check.md").write_text(numbers_table(pilots), encoding="utf-8")
    (OUT / "summary.md").write_text(summary(pilots, pages), encoding="utf-8")
    (OUT / "compare_4_pages.md").write_text(compare_pages(pilots), encoding="utf-8")
    print(f"→ {OUT}")


def readable(pilot: Pilot) -> str:
    doc = pilot.doc
    lines = [f"<!-- {pilot.page.url} | {pilot.status} | page_type {doc.get('page_type')} -->", f"# {doc.get('title')}", "",
             f"summary: {doc.get('summary')}", f"scope: {doc.get('scope')} | hiệu lực: {doc.get('effective_date')} → "
             f"{doc.get('valid_until')} | cleanup: {doc.get('cleanup')}", ""]
    if doc.get("promo"):
        lines += [f"promo: {json.dumps(doc['promo'], ensure_ascii=False)}", ""]
    for index, section in enumerate(doc.get("sections") or [], start=1):
        lines += [f"## {index}. {' > '.join(section.get('path') or []) or '(đầu trang)'}",
                  f"[{section.get('topic')} | {section.get('source')}]", section.get("text", ""), ""]
    return "\n".join(lines)


def images_review(pilots: list[Pilot]) -> str:
    from app.services.data_pipeline.steps import number_check
    blocks = []
    for pilot in pilots:
        for use in pilot.images:
            if use.text and number_check.numbers(use.text):
                blocks.append(f"## {pilot.page.url}\n\n- file: `{use.file}`\n- nguồn: {use.source}; chèn: "
                              f"{'có' if use.inserted else 'không'} ({use.note})\n- địa chỉ ảnh: {use.src}\n\n"
                              f"```\n{use.text}\n```\n")
    return (f"# Ảnh CÓ SỐ LIỆU — kiểm tay 100% ({len(blocks)} ảnh)\n\nMở file ảnh, so với bản chép bên dưới.\n\n"
            + "\n".join(blocks))


def numbers_table(pilots: list[Pilot]) -> str:
    rows = ["| # | Trang | Trạng thái | Thừa (số → section) | Thiếu (số → dòng extract) |", "|---|---|---|---|---|"]
    for number, pilot in enumerate(pilots, start=1):
        extra = pilot.validation.get("numbers_extra") or {}
        missing = pilot.validation.get("numbers_missing") or {}
        extra_text = "; ".join(f"{value} → {', '.join(paths)[:80]}" for value, paths in extra.items()) or "-"
        missing_text = "; ".join(f"{value} → «{line[:70]}»" for value, line in missing.items()) or "-"
        rows.append(f"| {number} | {_cell(pilot.page.url.split('/vi/')[-1][:70])} | {pilot.status} | "
                    f"{_cell(extra_text)} | {_cell(missing_text)} |")
    return "# Kiểm số liệu hai chiều (extract + chữ ảnh ↔ bản format v6)\n\n" + "\n".join(rows) + "\n"


def summary(pilots: list[Pilot], pages: list[Page]) -> str:
    from app.services.data_pipeline.config import SECTION_TOPICS
    from app.services.data_pipeline.steps.prompts import PROMPT_VERSION
    statuses = Counter(pilot.status.split(" ")[0] for pilot in pilots)
    categories = Counter(section.get("topic") for pilot in pilots if pilot.doc
                         for section in pilot.doc.get("sections") or [])
    image_sections = sum(1 for pilot in pilots if pilot.doc for section in pilot.doc.get("sections") or []
                         if section.get("source") == "image")
    rows = ["| # | Hãng | Tầng | Loại trang | Vì sao chọn | Ký tự extract | Ảnh (chèn / có chữ / tổng) | Trạng thái cũ → mới "
            "| Section | Vấn đề | Token vào / ra | Giây |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for number, pilot in enumerate(pilots, start=1):
        page = pilot.page
        with_text = sum(1 for use in pilot.images if use.text)
        inserted = sum(1 for use in pilot.images if use.inserted)
        n_sections = len(pilot.doc.get("sections") or []) if pilot.doc else 0
        issues = ", ".join(pilot.validation.get("issues") or []) or pilot.error[:60] or "-"
        old = page.reason or "EXTRACTED"
        rows.append(f"| {number} | {page.code} | {page.tier} | {page.category} | {pilot.why} | {len(pilot.source_text)} | "
                    f"{inserted} / {with_text} / {len(pilot.images)} | {old} → {pilot.status} | {n_sections} | {issues} | "
                    f"{pilot.tokens_in} / {pilot.tokens_out} | {pilot.seconds:.0f} |")
    category_rows = [f"| {code} | {SECTION_TOPICS[code]} | {categories.get(code, 0)} |" for code in SECTION_TOPICS]
    return (f"# Chạy thử D2c (đọc ảnh + format {PROMPT_VERSION}, {MODEL}) — 27/11/2026, KHÔNG ghi DB\n\n"
            f"Trạng thái: {dict(statuses)}\n\n" + compare_section(pilots) + "\n\n" + "\n".join(rows) +
            "\n\n" + retry_section(pilots) + "\n\n" + long_page_section(pilots) +
            f"\n\n## Topic theo section ({sum(categories.values())} section; nguồn ảnh: {image_sections})\n\n"
            "| Mã | Nhãn | Số section |\n|---|---|---|\n" + "\n".join(category_rows) +
            "\n\n## Ảnh\n\n" + image_stats(pilots) + "\n\n## Chi phí\n\n" + cost_section(pilots, pages) + "\n")


def image_stats(pilots: list[Pilot]) -> str:
    uses = [use for pilot in pilots for use in pilot.images]
    sources = Counter(use.source or "không tải" for use in uses)
    notes = Counter(use.note.split(":")[0] for use in uses)
    return (f"- {len(uses)} ảnh nội dung ở {sum(1 for pilot in pilots if pilot.images)} trang; nguồn chữ: {dict(sources)}\n"
            f"- có chữ: {sum(1 for use in uses if use.text)}; chèn vào extract: {sum(1 for use in uses if use.inserted)}\n"
            f"- lý do: {dict(notes)}")


def cost_section(pilots: list[Pilot], pages: list[Page]) -> str:
    """Chi phí thật của lượt thử + ước tính toàn kho: format theo token / ký tự extract của lượt thử × tổng ký tự trang
    EXTRACTED; ảnh theo token trung bình / ảnh đọc bằng LLM × số ảnh cần đọc (hàng đợi + ảnh trang EXTRACTED)."""
    format_in = sum(pilot.tokens_in for pilot in pilots)
    format_out = sum(pilot.tokens_out for pilot in pilots)
    llm_images = [use for pilot in pilots for use in pilot.images if use.source == "llm"]
    image_in, image_out = sum(use.tokens_in for use in llm_images), sum(use.tokens_out for use in llm_images)
    actual = _usd(format_in + image_in, format_out + image_out)
    retry_cost = _usd(sum(pilot.retry_in for pilot in pilots), sum(pilot.retry_out for pilot in pilots))
    formatted_chars = sum(len(pilot.source_text) for pilot in pilots if pilot.doc is not None) or 1
    total_chars = sum(len(page.text) for page in pages if page.reason is None)
    scale = total_chars / formatted_chars
    images_needed = count_images_to_read(pages)
    measured = [use for pilot in pilots for use in pilot.images if use.known_in]    # đọc lần này hoặc lấy cache có token
    per_image_in = sum(use.known_in for use in measured) / len(measured) if measured else 0
    per_image_out = sum(use.known_out for use in measured) / len(measured) if measured else 0
    estimate_format = _usd(format_in * scale, format_out * scale)
    estimate_images = _usd(per_image_in * images_needed, per_image_out * images_needed)
    return (f"Giá dùng: {MODEL} {PRICE_IN} USD / 1M token vào, {PRICE_OUT} USD / 1M token ra (niêm yết — kiểm lại).\n\n"
            f"- Lượt thử: format {format_in:,} / {format_out:,} token; đọc ảnh bằng LLM {len(llm_images)} ảnh, "
            f"{image_in:,} / {image_out:,} token → **{actual:.3f} USD** (trong đó gọi lại vì thiếu số "
            f"{retry_cost:.3f} USD)\n"
            f"- Ước tính toàn kho: format {total_chars:,} ký tự trang EXTRACTED (× {scale:.1f} lượt thử) ≈ "
            f"{estimate_format:.2f} USD; đọc ảnh ≈ {images_needed} ảnh × {per_image_in:.0f} / {per_image_out:.0f} token "
            f"≈ {estimate_images:.2f} USD (trung bình {len(measured)} ảnh đã đọc bằng LLM) → **≈ "
            f"{estimate_format + estimate_images:.2f} USD** (gồm cả gọi lại vì thiếu số / format lại phần ngắn theo tỉ lệ "
            "lượt thử)")


def count_images_to_read(pages: list[Page]) -> int:
    """Ảnh nội dung (page_images.candidates, alt chưa đủ nghĩa) cần LLM: trang EXTRACTED tầng 1–2 + mọi trang
    IMAGE_ONLY (image_reader.llm_allowed), khử trùng theo địa chỉ ảnh (file trùng nội dung chỉ biết sau khi tải)."""
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor, image_reader, page_images
    from app.services.data_pipeline.storage import raw_path, read_raw
    sources = set()
    for page in pages:
        if page.reason not in (None, "IMAGE_ONLY") or not image_reader.llm_allowed(page.tier, page.reason):
            continue
        html = read_raw(raw_path(page.code, page.url, "html")).decode("utf-8", "ignore")
        for image in page_images.candidates(extractor.content_images(html, get_adapter(page.code), page.url)):
            if not image_reader.alt_is_meaningful(image.alt):
                sources.add(image.src)
    return len(sources)


def compare_section(pilots: list[Pilot]) -> str:
    """20 trang: lượt D2 (v6, kiểm số liệu bằng code hiện tại) → lượt này."""
    from app.services.data_pipeline.steps import formatter
    old_by_url = {old.page.url: old for old in load_state(OLD_STATE)}
    rows = ["| # | Trang | D2: trạng thái, thừa / thiếu, section | D2c: trạng thái, thừa / thiếu, section | Gọi lại vì thiếu |",
            "|---|---|---|---|---|"]
    for number, pilot in enumerate(pilots, start=1):
        old = old_by_url.get(pilot.page.url)
        old_cell = "-"
        if old is not None and old.doc:
            old_doc = formatter.enforce_faq(old.doc, old.source_text)
            old_validation = formatter.validate(old.source_text, old_doc)
            old_cell = (f"{_status_of(old_doc, old_validation, old.source_text)}, {len(old_validation['numbers_extra'])} / "
                        f"{len(old_validation['numbers_missing'])}, {len(old_doc['sections'])}")
        new_cell, retry = "-", "-"
        if pilot.doc:
            new_cell = (f"{pilot.status}, {len(pilot.validation.get('numbers_extra') or {})} / "
                        f"{len(pilot.validation.get('numbers_missing') or {})}, {len(pilot.doc.get('sections') or [])}")
            info = pilot.doc.get("missing_retry")
            if info:
                retry = f"{info['before']} → {info['after']} ({'dùng bản mới' if info['used'] else 'giữ bản đầu'})"
        elif pilot.status:
            new_cell = pilot.status
        rows.append(f"| {number} | {_cell(pilot.page.url.split('/vi/')[-1][:60])} | {old_cell} | {new_cell} | {retry} |")
    return "## So với lượt D2 (cùng 20 trang)\n\n" + "\n".join(rows)


def _status_of(doc: dict, validation: dict, source: str) -> str:
    from app.services.data_pipeline.steps.formatter import LLM_EMPTY_MAX_CHARS
    if not doc.get("is_substantive", True) or not doc.get("sections"):
        return "NEEDS_REVIEW" if len(source) >= LLM_EMPTY_MAX_CHARS else "SKIPPED:LLM_EMPTY"
    return "NEEDS_REVIEW" if validation["issues"] else "FORMATTED"


def retry_section(pilots: list[Pilot]) -> str:
    retried = [pilot for pilot in pilots if pilot.doc and pilot.doc.get("missing_retry")]
    lines = [f"- {pilot.page.url.split('/vi/')[-1][:70]}: thiếu {pilot.doc['missing_retry']['before']} → "
             f"{pilot.doc['missing_retry']['after']}, {pilot.doc['missing_retry']['calls']} lượt gọi, "
             f"{pilot.retry_in:,} / {pilot.retry_out:,} token, "
             f"{'dùng bản mới' if pilot.doc['missing_retry']['used'] else 'giữ bản đầu'}" for pilot in retried]
    cost = _usd(sum(pilot.retry_in for pilot in retried), sum(pilot.retry_out for pilot in retried))
    return (f"## Gọi lại vì thiếu số: {len(retried)} / {sum(1 for pilot in pilots if pilot.doc)} trang, thêm {cost:.3f} USD"
            "\n\n" + ("\n".join(lines) or "(không trang nào)"))


def long_page_section(pilots: list[Pilot]) -> str:
    from app.services.data_pipeline.steps.formatter import LONG_PAGE_CHARS
    lines = []
    for pilot in pilots:
        if len(pilot.source_text) > LONG_PAGE_CHARS:
            reasons = Counter(pilot.finish_reasons)
            lines.append(f"- {pilot.page.url.split('/vi/')[-1]}: {len(pilot.source_text):,} ký tự, "
                         f"{(pilot.doc or {}).get('n_parts')} phần (lượt đầu), {len(pilot.finish_reasons)} lượt gọi; "
                         f"finish_reason {dict(reasons)}; chạm giới hạn: {'CÓ' if reasons.get('length') else 'không'}"
                         + (f"; LỖI: {pilot.error}" if pilot.error else ""))
    return f"## Trang > {LONG_PAGE_CHARS:,} ký tự\n\n" + ("\n".join(lines) or "(không có)")


def compare_pages(pilots: list[Pilot]) -> str:
    """Nguyên văn extract (+ chữ ảnh) và bản format của các trang người dùng muốn đọc so."""
    blocks = []
    for key in COMPARE_PAGES:
        pilot = next((pilot for pilot in pilots if key in pilot.page.url), None)
        if pilot is None:
            continue
        formatted = readable(pilot) if pilot.doc else f"(không format: {pilot.status})"
        blocks.append(f"# {pilot.page.url}\n\n## EXTRACT ({len(pilot.source_text):,} ký tự)\n\n```\n{pilot.source_text}\n```\n\n"
                      f"## FORMAT v6.1 ({pilot.status})\n\n```\n{formatted}\n```\n")
    return "\n\n".join(blocks)


def _usd(tokens_in: float, tokens_out: float) -> float:
    return tokens_in / 1e6 * PRICE_IN + tokens_out / 1e6 * PRICE_OUT


def _saved(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as file:
        return {entry["src"]: entry for entry in json.load(file) if entry.get("type") != "pdf"}


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[|#*\-]", " ", text)).strip().lower()


def _slug(url: str) -> str:
    return re.sub(r"[^a-zA-Z0-9-]+", "_", url.rstrip("/").rsplit("/", 1)[-1])[:60]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


if __name__ == "__main__":
    sys.exit(main())
