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
    lost: dict[str, list[tuple[str, str, str, str]]] = field(default_factory=dict)  # loại → (origin, archive, url, title)


def _load(d: str, code: str) -> dict[str, dict]:
    path = os.path.join(d, f"{code}_all.jsonl")
    if not os.path.exists(path):
        return {}
    return {categorize.rel_path(r["url"]): r for r in categorize.category_rows(code, path_jsonl=path)}


def _archive(d: str, code: str) -> set[str]:
    path = os.path.join(d, f"{code}_archive.json")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {categorize.rel_path(u) for u in json.load(f)}


def compare(old_dir: str, new_dir: str, code: str) -> DiscoveryDiff:
    old, new = _load(old_dir, code), _load(new_dir, code)
    if not old or not new:
        return DiscoveryDiff(code, missing="cũ" if not old else "mới")
    arch = _archive(old_dir, code)
    diff = DiscoveryDiff(code, n_old=len(old), n_new=len(new))
    lost: dict[str, list] = defaultdict(list)
    for category in ACTIVE:
        o = {k for k, r in old.items() if r["category"] == category}
        n = {k for k, r in new.items() if r["category"] == category}
        only_old = o - set(new)
        for k in only_old:
            lost[category].append((old[k]["origin"], "archive" if k in arch else "", old[k]["url"], old[k]["title"]))
        diff.rows.append(CategoryDiff(category, len(o), len(n), len(o & n), len(only_old),
                                      sum(1 for k in only_old if old[k]["origin"] == "opened"), len(n - set(old))))
    diff.lost = {c: sorted(rows) for c, rows in lost.items()}
    return diff


def write_lost_file(diff: DiscoveryDiff, new_dir: str) -> str:
    """Ghi {new_dir}/compare_{HÃNG}.txt: URL chỉ có ở bản cũ, theo loại. Trả đường dẫn file."""
    out = os.path.join(new_dir, f"compare_{diff.code}.txt")
    with open(out, "w", encoding="utf-8") as f:
        for category in ACTIVE:
            rows = diff.lost.get(category) or []
            if not rows:
                continue
            c = Counter(r[0] for r in rows)
            f.write(f"\n===== {category}: {len(rows)} URL chỉ có ở bản cũ {dict(c)} =====\n")
            for origin, arc, url, title in rows:
                f.write(f"{origin:9s} {arc:8s} {url}  {title[:80]}\n")
    return out
