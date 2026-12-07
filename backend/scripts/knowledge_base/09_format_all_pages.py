"""
scripts/knowledge_base/09_format_all_pages.py — D2 chạy toàn bộ (27/11/2026, người dùng duyệt): chèn chữ ảnh → format v6.2 → báo cáo + file kiểm tay.

    FORMAT_MODEL=gpt-5.6-luna IMAGE_FILTER_MODEL=gpt-6-luna VISION_MODEL=gpt-5.6-terra KB_FORMAT_CONCURRENCY=16 \
    LANGSMITH_TRACING=false KB_DIR=data/kb KB_COLLECTION=airline_kb_vi_v2 python -m scripts.knowledge_base.09_format_all_pages images|format|report

images: trang EXTRACTED / IMAGE_ONLY được đọc ảnh bằng LLM (image_reader.llm_allowed) → chữ ảnh (CHỈ cache đã có: lọc
        Tesseract / gpt-6-luna, bản chép gpt-5.6-terra — client vẫn truyền vào phòng thiếu cache) → chèn đúng chỗ ảnh
        (extractor.html_to_lines(image_blocks)) khi image_reader.should_insert → GHI crawler_staging.extracted_text
        (+ text_len, content_hash, n_images); trang IMAGE_ONLY đủ chữ → status EXTRACTED. Trang nhóm FAQ help-desk: bỏ qua
        (cần cả nhóm để cắt). Ghi d2_full/_images.json.
format: steps/formatter.Formatter (kb-format-v6.2, FORMAT_MODEL, reasoning none, KB_FORMAT_CONCURRENCY luồng; ChatOpenAI tự
        retry lỗi mạng / 429). Chỉ trang EXTRACTED (+ lỗi format) → chạy lại không làm lại trang đã FORMATTED.
        finish_reason=length → ERROR (không lưu); MissingKbTitle → dừng. Ghi d2_full/_run.json (thời gian).
report: (chỉ ĐỌC DB) d2_full/summary.md, numbers_check.md, pages/*.extract.md + *.format.md, sample_80.csv, images_check.csv.
Không chunk / index. Ghi: crawler_staging (2 bước đầu), data/kb_stats/2026-11-27/d2_full/.
"""
import asyncio
import csv
import json
import os
import random
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone

from scripts.paths import DATA

OUT = DATA / "kb_stats" / "2026-11-27" / "d2_full"
SEED = 20261128
SAMPLE_SIZE = 80
SAMPLE_MIN_IMAGE_PAGES = 5
IMAGE_SAMPLE_SHARE = 0.2            # ảnh tầng 2 có số liệu: kiểm mẫu 20%
NESTED_TAGS = {"a", "li", "h1", "h2", "h3", "h4", "h5", "h6", "button", "summary"}
CHECK_COLUMNS = ["Mục thiếu", "Số liệu sai", "Nội dung bịa", "Boilerplate sót", "Topic sai", "Ghi chú"]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb" or len(sys.argv) != 2:
        print("Dùng: KB_DIR=data/kb … python -m scripts.knowledge_base.09_format_all_pages images|format|report")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    return {"images": step_images, "format": step_format, "report": step_report}[sys.argv[1]]()


# ── 1. chèn chữ ảnh ───────────────────────────────────────────────────────────────────────────────────────────

def step_images() -> int:
    from bs4 import BeautifulSoup
    from openai import OpenAI
    from sqlmodel import Session

    from app.core import config
    from app.database.database import engine
    from app.services.data_pipeline.airlines.registry import get_adapter
    from app.services.data_pipeline.steps import extractor, image_reader, page_images
    from app.services.data_pipeline.storage import images_path, read_raw

    client = OpenAI(api_key=config.OPENAI_API_KEY, timeout=180, max_retries=3)
    report = []
    with Session(engine) as session:
        for staging, url_row in _rows(session):
            code, tier = url_row.airline.code, url_row.tier
            image_only = staging.status == "SKIPPED" and staging.skip_reason == "IMAGE_ONLY"
            if not image_reader.llm_allowed(tier, staging.skip_reason if image_only else None):
                continue
            adapter = get_adapter(code)
            if adapter.faq_group(url_row.url):
                continue
            html = read_raw(staging.html_path).decode("utf-8", "ignore")
            base_url = staging.final_url or url_row.url
            wanted = page_images.candidates(extractor.content_images(html, adapter, base_url))
            saved = _saved(images_path(code, url_row.url))
            blocks, nested = {}, False
            page_text = staging.extracted_text or ""
            for image in wanted:
                entry = saved.get(image.src)
                if entry is None:
                    continue
                result = image_reader.read_image(entry["file"], image.alt, client, True, image_only)
                insert, _ = image_reader.should_insert(page_text, result.text, image_only)
                if insert:
                    blocks[image.src] = (os.path.basename(entry["file"]), result.text)
            if not blocks:
                continue
            main_tag, images = extractor._prepare(BeautifulSoup(html, "lxml"), adapter, base_url)  # noqa: SLF001
            for mark in main_tag.find_all(extractor.IMAGE_MARK):
                if images[int(mark["data-i"])].src in blocks and any(parent.name in NESTED_TAGS for parent in mark.parents):
                    nested = True
            lines, unread, _ = extractor.html_to_lines(html, adapter, base_url, blocks)
            text, info = extractor.clean_and_measure(lines, unread, adapter.image_only_exempt(base_url), False)
            entry = {"url": url_row.url, "code": code, "tier": tier, "image_only": image_only, "images": len(blocks),
                     "nested": nested, "reason_after": info["reason"], "chars_before": len(page_text),
                     "chars_after": len(text)}
            report.append(entry)
            if info["reason"] is None and text != page_text:
                staging.extracted_text, staging.text_len = text, info["text_len"]
                staging.content_hash, staging.n_images = extractor.content_hash(text), unread
                if image_only:
                    staging.status, staging.skip_reason = "EXTRACTED", None
                staging.updated_at = datetime.now(timezone.utc)
                session.add(staging)
        session.commit()
    (OUT / "_images.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    changed = [entry for entry in report if entry["reason_after"] is None]
    print(f"chèn chữ ảnh: {len(changed)} trang ({sum(entry['image_only'] for entry in changed)} IMAGE_ONLY → có nội dung; "
          f"{sum(entry['nested'] for entry in changed)} trang có ảnh trong <a>/<li>/tiêu đề)")
    return 0


# ── 2. format ─────────────────────────────────────────────────────────────────────────────────────────────────

def step_format() -> int:
    import logging

    from sqlmodel import Session

    from app.database.database import engine
    from app.services.data_pipeline import runs
    from app.services.data_pipeline.config import FORMAT_CONCURRENCY, FORMAT_MODEL
    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps.formatter import Formatter
    from app.services.data_pipeline.steps.prompts import PROMPT_VERSION

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    print(f"format {PROMPT_VERSION}, model {FORMAT_MODEL}, {FORMAT_CONCURRENCY} luồng", flush=True)
    started = time.monotonic()
    with Session(engine) as session:
        if runs.active_run(session) is not None:
            print("Không chạy: đang có run khác")
            return 1
        stats = asyncio.run(Formatter(session, PipelineOptions(airlines=["VN", "VJ"])).run())
    seconds = time.monotonic() - started
    previous = json.loads((OUT / "_run.json").read_text(encoding="utf-8")) if (OUT / "_run.json").exists() else []
    previous.append({"at": datetime.now(timezone.utc).isoformat(), "seconds": round(seconds), "stats": stats,
                     "model": FORMAT_MODEL, "prompt": PROMPT_VERSION, "workers": FORMAT_CONCURRENCY})
    (OUT / "_run.json").write_text(json.dumps(previous, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"xong {seconds / 60:.1f} phút: {stats}")
    return 0


# ── 3. báo cáo ────────────────────────────────────────────────────────────────────────────────────────────────

def step_report() -> int:
    from sqlalchemy import text
    from sqlmodel import Session

    from app.database.database import engine
    from app.services.data_pipeline.config import SECTION_TOPICS
    from app.services.data_pipeline.steps.prompts import PROMPT_VERSION

    with Session(engine) as session:
        session.exec(text("SET TRANSACTION READ ONLY"))
        rows = [(staging, url_row) for staging, url_row in _rows(session, every_status=True)]
        pages = [_page(staging, url_row) for staging, url_row in rows]
    image_report = json.loads((OUT / "_images.json").read_text(encoding="utf-8")) if (OUT / "_images.json").exists() else []
    image_urls = {entry["url"] for entry in image_report if entry["reason_after"] is None}
    files = write_page_files([page for page in pages if page["formatted"]])
    status = Counter((page["code"], page["tier"], page["status"]) for page in pages)
    statuses = sorted({key[2] for key in status})
    keys = sorted({(code, tier) for code, tier, _ in status})
    table = ["| Hãng | Tầng | " + " | ".join(statuses) + " |", "|---|---|" + "---|" * len(statuses)]
    table += [f"| {code} | {tier} | " + " | ".join(str(status[(code, tier, name)]) for name in statuses) + " |"
              for code, tier in keys]
    done = [page for page in pages if page["formatted"] and page["prompt"] == PROMPT_VERSION]
    usage = [page["usage"] for page in done if page["usage"]]
    topics = Counter(section.get("topic") for page in done for section in page["formatted"].get("sections") or [])
    runs = json.loads((OUT / "_run.json").read_text(encoding="utf-8")) if (OUT / "_run.json").exists() else []
    lines = [
        f"# D2 chạy toàn bộ — format {PROMPT_VERSION} (27/11/2026)", "",
        "## Trạng thái crawler_staging theo hãng × tầng (trang active)", "", *table, "",
        f"- Trang IMAGE_ONLY → có nội dung nhờ chữ ảnh: "
        f"{sum(1 for entry in image_report if entry['image_only'] and entry['reason_after'] is None)}",
        f"- Trang được chèn chữ ảnh: {len(image_urls)}; trong đó có ảnh nằm trong <a> / <li> / tiêu đề (bản sửa D2e): "
        f"{sum(1 for entry in image_report if entry['nested'] and entry['reason_after'] is None)}",
        f"- Format {PROMPT_VERSION}: {len(done)} trang; FORMATTED {sum(page['status'] == 'FORMATTED' for page in done)}, "
        f"NEEDS_REVIEW {sum(page['status'] == 'NEEDS_REVIEW' for page in done)}; gọi lại vì thiếu số "
        f"{sum(1 for page in done if page['formatted'].get('missing_retry'))} trang",
        f"- Token: {sum(entry['in'] for entry in usage):,} vào / {sum(entry['out'] for entry in usage):,} ra "
        f"(suy luận {sum(entry['reasoning'] for entry in usage):,}), {sum(entry['calls'] for entry in usage)} lượt gọi; "
        f"chi phí thật **{sum(entry['cost_usd'] for entry in usage):.2f} USD**",
        "- Thời gian: " + "; ".join(f"{run['at'][:16]} {run['seconds'] / 60:.1f} phút ({run['workers']} luồng, {run['stats']})"
                                    for run in runs),
        "", "## Topic theo section", "", "| Topic | Section |", "|---|---|",
        *[f"| {code} ({label}) | {topics.get(code, 0)} |" for code, label in SECTION_TOPICS.items()],
    ]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_numbers_check([page for page in done if page["status"] == "NEEDS_REVIEW"])
    write_sample(done, files, image_urls)
    counts = write_images_check(pages)
    print("\n".join(lines[:4 + len(table) + 6]))
    print("ảnh theo mức kiểm:", counts)
    return 0


def _page(staging, url_row) -> dict:
    validation = staging.validation or {}
    status = staging.status if staging.status != "SKIPPED" else f"SKIPPED:{staging.skip_reason}"
    return {"id": url_row.id, "url": url_row.url, "code": url_row.airline.code, "tier": url_row.tier,
            "category": url_row.category, "title": staging.title or "", "status": status,
            "extract": staging.extracted_text or "", "formatted": staging.formatted,
            "prompt": validation.get("prompt"), "usage": validation.get("usage"),
            "numbers_extra": validation.get("numbers_extra") or {}, "numbers_missing": validation.get("numbers_missing") or {}}


def write_page_files(pages: list[dict]) -> dict[int, tuple[str, str]]:
    files = {}
    for page in pages:
        folder = OUT / "pages" / page["code"]
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{page['id']}_{re.sub(r'[^a-zA-Z0-9-]+', '_', page['url'].rstrip('/').rsplit('/', 1)[-1])[:50]}"
        extract, formatted = folder / f"{stem}.extract.md", folder / f"{stem}.format.md"
        extract.write_text(f"<!-- {page['url']} -->\n# {page['title']}\n\n{page['extract']}\n", encoding="utf-8")
        formatted.write_text(_readable(page), encoding="utf-8")
        files[page["id"]] = (str(extract.relative_to(OUT.parents[3])), str(formatted.relative_to(OUT.parents[3])))
    return files


def _readable(page: dict) -> str:
    doc = page["formatted"]
    lines = [f"<!-- {page['url']} | {page['status']} | page_type {doc.get('page_type')} -->", f"# {doc.get('title')}", "",
             f"summary: {doc.get('summary')}", ""]
    for index, section in enumerate(doc.get("sections") or [], start=1):
        lines += [f"## {index}. {' > '.join(section.get('path') or []) or '(đầu trang)'}",
                  f"[{section.get('topic')} | {section.get('source')}]", section.get("text", ""), ""]
    return "\n".join(lines)


def write_numbers_check(pages: list[dict]) -> None:
    rows = ["| Trang | Thừa (số → section) | Thiếu (số → dòng extract) | Section |", "|---|---|---|---|"]
    for page in pages:
        extra = "; ".join(f"{value} → {', '.join(paths)[:60]}" for value, paths in page["numbers_extra"].items()) or "-"
        missing = "; ".join(f"{value} → «{line[:60]}»" for value, line in page["numbers_missing"].items()) or "-"
        rows.append(f"| {page['url']} | {_cell(extra)} | {_cell(missing)} | {len(page['formatted'].get('sections') or [])} |")
    (OUT / "numbers_check.md").write_text(f"# NEEDS_REVIEW ({len(pages)} trang)\n\n" + "\n".join(rows) + "\n",
                                          encoding="utf-8")


def write_sample(pages: list[dict], files: dict, image_urls: set[str]) -> None:
    """80 trang FORMATTED, chia theo hãng × page_type (tỉ lệ), ≥ 5 trang có chữ ảnh; seed cố định."""
    rng = random.Random(SEED)
    formatted = sorted((page for page in pages if page["status"] == "FORMATTED"), key=lambda page: page["id"])
    with_images = [page for page in formatted if page["url"] in image_urls]
    chosen = rng.sample(with_images, min(SAMPLE_MIN_IMAGE_PAGES, len(with_images)))
    strata: dict[tuple, list] = {}
    for page in formatted:
        if page not in chosen:
            strata.setdefault((page["code"], page["formatted"].get("page_type")), []).append(page)
    remaining = SAMPLE_SIZE - len(chosen)
    total = sum(len(group) for group in strata.values())
    quotas = {key: max(1, round(remaining * len(group) / total)) for key, group in strata.items()}
    while sum(quotas.values()) > remaining:
        quotas[max(quotas, key=lambda key: (quotas[key], str(key)))] -= 1
    for key in sorted(strata, key=str):
        chosen += rng.sample(strata[key], min(quotas[key], len(strata[key])))
    with open(OUT / "sample_80.csv", "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["URL", "Hãng", "page_type", "Có chữ ảnh", "Tiêu đề", "File extract", "File format", *CHECK_COLUMNS])
        for page in chosen:
            extract, formatted = files[page["id"]]
            writer.writerow([page["url"], page["code"], page["formatted"].get("page_type"),
                             "có" if page["url"] in image_urls else "", page["title"], extract, formatted,
                             *[""] * len(CHECK_COLUMNS)])


def write_images_check(pages: list[dict]) -> Counter:
    """187 ảnh HỮU ÍCH; mức kiểm: 100% (tầng 1 hoặc IMAGE_ONLY, có số liệu) / mẫu 20% (tầng 2 có số liệu) / không."""
    from app.services.data_pipeline.steps import image_filter, image_reader, number_check
    from app.services.data_pipeline.storage import images_path
    image_only_urls = {entry["url"] for entry in json.loads((OUT / "_images.json").read_text(encoding="utf-8"))
                       if entry["image_only"]} if (OUT / "_images.json").exists() else set()
    filter_dir = os.path.join(os.environ["KB_DIR"], "raw", "images_filter")
    useful = {name.split(".")[0] for name in os.listdir(filter_dir)
              if json.load(open(os.path.join(filter_dir, name), encoding="utf-8"))["label"] == image_filter.USEFUL}
    uses: dict[str, list] = {}
    by_url = {page["url"]: page for page in pages}
    for page in pages:
        listed = images_path(page["code"], page["url"])
        if not os.path.exists(listed):
            continue
        for entry in json.load(open(listed, encoding="utf-8")):
            stem = os.path.splitext(os.path.basename(entry.get("file", "")))[0]
            if stem in useful:
                uses.setdefault(stem, []).append(page["url"])
    rows, levels = [], Counter()
    tier2_numbered = []
    for stem, urls in sorted(uses.items()):
        tier = min(by_url[url]["tier"] for url in urls)
        image_only = any(url in image_only_urls for url in urls)
        cached = image_reader.cache_path(f"{stem}.png")              # cache theo sha1 (đuôi file không quan trọng)
        transcript = cached.read_text(encoding="utf-8") if cached.exists() else ""
        has_numbers = bool(number_check.numbers(transcript))
        if has_numbers and (tier == 1 or image_only):
            level = "100%"
        elif has_numbers and tier == 2:
            level = "mẫu 20%"
            tier2_numbered.append(stem)
        else:
            level = "không kiểm"
        rows.append([stem, urls, tier, image_only, transcript, has_numbers, level])
    rng = random.Random(SEED)
    picked = set(rng.sample(sorted(tier2_numbered), round(IMAGE_SAMPLE_SHARE * len(tier2_numbered))))
    image_files = {os.path.splitext(name)[0]: os.path.join("data", "kb", "raw", "images", name)
                   for name in os.listdir(os.path.join(os.environ["KB_DIR"], "raw", "images"))}
    with open(OUT / "images_check.csv", "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Trang", "Tầng", "IMAGE_ONLY", "File ảnh", "File chữ chép", "Có số liệu", "Mức kiểm",
                         "Đúng/Sai", "Lỗi", "Ghi chú"])
        for stem, urls, tier, image_only, _, has_numbers, level in rows:
            if level == "mẫu 20%" and stem not in picked:
                level = "không kiểm (ngoài mẫu)"
            levels[level] += 1
            writer.writerow([" | ".join(urls), tier, "có" if image_only else "", image_files.get(stem, ""),
                             os.path.join("data", "kb", "raw", "images_text", f"{stem}.md"),
                             "có" if has_numbers else "không", level, "", "", ""])
    return levels


def _rows(session, every_status: bool = False):
    from sqlmodel import select

    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl
    query = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerUrl.is_active == True).order_by(CrawlerUrl.id))  # noqa: E712
    for staging, url_row in session.exec(query).all():
        if not staging.html_path or staging.locked:
            continue
        if every_status or staging.status == "EXTRACTED" or (staging.status == "SKIPPED"
                                                               and staging.skip_reason == "IMAGE_ONLY"):
            yield staging, url_row


def _saved(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as file:
        return {entry["src"]: entry for entry in json.load(file) if entry.get("type") != "pdf"}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


if __name__ == "__main__":
    sys.exit(main())
