"""
So 2 lần tìm URL (vd bản cũ trong crawler_logs/old với bản mới trong crawler_logs/new) theo LOẠI nội dung.

    python -m app.services.data_pipeline.tools.compare_discovery crawler_logs/old crawler_logs/new [VN QH VJ]

Đọc {HÃNG}_all.jsonl ở mỗi thư mục, phân loại bằng categorize (giống bước import), so theo đường dẫn đã chuẩn hoá
(bỏ host www/newweb, tiền tố ngôn ngữ, query). In bảng theo loại và ghi {thư mục mới}/compare_{HÃNG}.txt liệt kê
URL CHỈ CÓ Ở BẢN CŨ (loại được xử lý) kèm nguồn gốc của nó trong bản cũ:
    opened   — bản cũ đã mở được trang này (trang còn sống)  → mất thật, cần xem
    unopened — bản cũ chỉ thấy link, chưa mở (thường từ Wayback/Common Crawl, có thể đã chết)
    archive  — URL nằm trong {HÃNG}_archive.json của bản cũ (kho lưu trữ web)
"""
import json
import os
import sys
from collections import Counter, defaultdict

from app.services.data_pipeline.discovery import categorize

ACTIVE = [t for t in categorize.ORDER if t not in ("exclude", "review", "route")]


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


def compare(old_dir: str, new_dir: str, code: str) -> None:
    old, new = _load(old_dir, code), _load(new_dir, code)
    if not old or not new:
        print(f"{code}: thiếu {code}_all.jsonl ở {'cũ' if not old else 'mới'} — bỏ qua")
        return
    arch = _archive(old_dir, code)
    print(f"\n{code}  (cũ {len(old)} URL, mới {len(new)} URL)")
    print(f"  {'LOẠI':14s} {'CŨ':>6s} {'MỚI':>6s} {'CHUNG':>6s} {'CHỈ CŨ':>7s} {'(đã mở)':>8s} {'CHỈ MỚI':>8s}")
    lost: dict[str, list] = defaultdict(list)
    for category in ACTIVE:
        o = {k for k, r in old.items() if r["category"] == category}
        n = {k for k, r in new.items() if r["category"] == category}
        only_old = o - set(new)                       # không có ở bản mới dưới BẤT KỲ loại nào
        opened = sum(1 for k in only_old if old[k]["origin"] == "opened")
        for k in only_old:
            lost[category].append((old[k]["origin"], "archive" if k in arch else "", old[k]["url"], old[k]["title"]))
        print(f"  {category:14s} {len(o):6d} {len(n):6d} {len(o & n):6d} {len(only_old):7d} {opened:8d} "
              f"{len(n - set(old)):8d}")
    out = os.path.join(new_dir, f"compare_{code}.txt")
    with open(out, "w", encoding="utf-8") as f:
        for category in ACTIVE:
            rows = sorted(lost[category])
            if not rows:
                continue
            c = Counter(r[0] for r in rows)
            f.write(f"\n===== {category}: {len(rows)} URL chỉ có ở bản cũ {dict(c)} =====\n")
            for origin, arc, url, title in rows:
                f.write(f"{origin:9s} {arc:8s} {url}  {title[:80]}\n")
    print(f"  → danh sách URL chỉ có ở bản cũ: {out}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    for code in sys.argv[3:] or ["VN", "QH", "VJ"]:
        compare(sys.argv[1], sys.argv[2], code)
