"""
So 2 lần tìm URL (vd bản cũ trong crawler_logs/old với bản mới trong crawler_logs/new) theo LOẠI nội dung.

Đọc {HÃNG}_all.jsonl ở mỗi thư mục, phân loại bằng categorize (giống bước import), so theo đường dẫn đã chuẩn hoá
(bỏ host www/newweb, tiền tố ngôn ngữ, query). write_lost_file ghi {thư mục mới}/compare_{HÃNG}.txt liệt kê
URL CHỈ CÓ Ở BẢN CŨ (loại được xử lý) kèm nguồn gốc của nó trong bản cũ:
    opened   — bản cũ đã mở được trang này (trang còn sống)  → mất thật, cần xem
    unopened — bản cũ chỉ thấy link, chưa mở (thường từ Wayback/Common Crawl, có thể đã chết)
    archive  — URL nằm trong {HÃNG}_archive.json của bản cũ (kho lưu trữ web)
"""
import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from app.services.data_pipeline.discovery import categorize

ACTIVE = [t for t in categorize.ORDER if t not in ("exclude", "review", "route")]


@dataclass
class CategoryDiff:
    category: str
    n_old: int
    n_new: int
    common: int
    only_old: int            # không có ở bản mới dưới BẤT KỲ loại nào
    only_old_opened: int     # … trong đó bản cũ đã mở được
    only_new: int


@dataclass
class DiscoveryDiff:
    code: str
    missing: str | None = None       # "cũ" / "mới": thiếu {HÃNG}_all.jsonl → không so
    n_old: int = 0
    n_new: int = 0
    rows: list[CategoryDiff] = field(default_factory=list)
    # loại → [(origin, 'archive' hoặc '', url, title)] của URL chỉ có ở bản cũ
    lost: dict[str, list[tuple[str, str, str, str]]] = field(default_factory=dict)


def _load(log_dir: str, code: str) -> dict[str, dict]:
    """rel_path → dòng đã phân loại ({url, category, title, origin}) của 1 lần tìm URL; thiếu file → {}."""
    path = os.path.join(log_dir, f"{code}_all.jsonl")
    if not os.path.exists(path):
        return {}
    return {categorize.rel_path(row["url"]): row for row in categorize.category_rows(code, path_jsonl=path)}


def _archive(log_dir: str, code: str) -> set[str]:
    path = os.path.join(log_dir, f"{code}_archive.json")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as file:
        return {categorize.rel_path(url) for url in json.load(file)}


def compare(old_dir: str, new_dir: str, code: str) -> DiscoveryDiff:
    old, new = _load(old_dir, code), _load(new_dir, code)
    if not old or not new:
        return DiscoveryDiff(code, missing="cũ" if not old else "mới")
    archived = _archive(old_dir, code)
    diff = DiscoveryDiff(code, n_old=len(old), n_new=len(new))
    lost: dict[str, list] = defaultdict(list)
    for category in ACTIVE:
        old_keys = {key for key, row in old.items() if row["category"] == category}
        new_keys = {key for key, row in new.items() if row["category"] == category}
        only_old = old_keys - set(new)
        for key in only_old:
            row = old[key]
            lost[category].append((row["origin"], "archive" if key in archived else "", row["url"], row["title"]))
        n_opened = sum(1 for key in only_old if old[key]["origin"] == "opened")
        diff.rows.append(CategoryDiff(category, len(old_keys), len(new_keys), len(old_keys & new_keys),
                                      len(only_old), n_opened, len(new_keys - set(old))))
    diff.lost = {category: sorted(rows) for category, rows in lost.items()}
    return diff


def write_lost_file(diff: DiscoveryDiff, new_dir: str) -> str:
    """Ghi {new_dir}/compare_{HÃNG}.txt: URL chỉ có ở bản cũ, theo loại. Trả đường dẫn file."""
    out = os.path.join(new_dir, f"compare_{diff.code}.txt")
    with open(out, "w", encoding="utf-8") as file:
        for category in ACTIVE:
            rows = diff.lost.get(category) or []
            if not rows:
                continue
            by_origin = Counter(row[0] for row in rows)
            file.write(f"\n===== {category}: {len(rows)} URL chỉ có ở bản cũ {dict(by_origin)} =====\n")
            for origin, archive, url, title in rows:
                file.write(f"{origin:9s} {archive:8s} {url}  {title[:80]}\n")
    return out
