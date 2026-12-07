"""
scripts/knowledge_base/16_copy_promotion_points.py — chép point khuyến mãi từ airline_kb_vi_v2_b sang airline_kb_vi_v2_d (29/11/2026, người
dùng duyệt). Vì sao: khuyến mãi kho v2 do worker nạp (luồng promo, ghi qua alias airline_kb_vi_v2 — lúc đó → v2_b), KHÔNG
qua E1–E4; v2_d dựng bằng E1–E4 nên chỉ có 5 point khuyến mãi (1 trang) → chuyển alias sang v2_d làm mất 176 point / 27
trang khuyến mãi.

    venv/Scripts/python.exe -m scripts.knowledge_base.16_copy_promotion_points            # CHẠY THỬ: chỉ đọc, in số liệu
    venv/Scripts/python.exe -m scripts.knowledge_base.16_copy_promotion_points --apply    # ghi vào v2_d

Đọc v2_b (category=promotion, kèm vector dense + sparse + payload). Dừng, KHÔNG ghi gì nếu: số point khác 176; url_id nào
đã có trong v2_d; id point nào đã có trong v2_d. --apply: upsert theo lô vào ĐÚNG tên collection v2_d (không qua alias),
giữ nguyên id / vector / payload. Không xoá point nào, không đụng v2_b. Backup v2_d trước khi chạy: scripts/maintenance/export_qdrant_collection.
"""
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

from qdrant_client import models

from app.ai_orchestrator.rag.qdrant_store import get_client

SOURCE = "airline_kb_vi_v2_b"
TARGET = "airline_kb_vi_v2_d"
PROMO_CATEGORY = "promotion"
EXPECTED_POINTS = 176         # đếm 29/11/2026 trên v2_b (VN 125, VJ 51, 27 url_id) — khác → dừng, không ghi
SCROLL_PAGE = 256
UPSERT_BATCH = 64


@dataclass
class Check:
    ok: bool
    message: str


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    apply = "--apply" in argv
    client = get_client()
    points = read_promo_points(client, SOURCE)
    print_summary(points)
    check = check_target(client, points)
    print(check.message)
    if not check.ok:
        print("DỪNG — không ghi gì.")
        return 2
    if not apply:
        print(f"CHẠY THỬ — chưa ghi. Chạy lại với --apply để upsert {len(points)} point vào {TARGET}.")
        return 0
    write_points(client, points)
    print(f"Đã upsert {len(points)} point vào {TARGET}.")
    return 0


def read_promo_points(client, collection: str) -> list:
    promo_filter = models.Filter(must=[models.FieldCondition(key="category",
                                                             match=models.MatchValue(value=PROMO_CATEGORY))])
    points, offset = [], None
    while True:
        page, offset = client.scroll(collection, scroll_filter=promo_filter, limit=SCROLL_PAGE, offset=offset,
                                     with_payload=True, with_vectors=True)
        points += page
        if offset is None:
            return points


def print_summary(points: list) -> None:
    by_airline: dict[str, set] = defaultdict(set)
    for point in points:
        by_airline[point.payload.get("airline")].add(point.payload.get("url_id"))
    print(f"{SOURCE}: {len(points)} point category={PROMO_CATEGORY}; theo hãng: "
          f"{dict(Counter(point.payload.get('airline') for point in points))}")
    for airline, url_ids in sorted(by_airline.items()):
        print(f"  {airline}: {len(url_ids)} url_id — {sorted(url_ids, key=lambda value: (value is None, value))}")
    vector_names = Counter(tuple(sorted(point.vector)) for point in points)
    print(f"  vector có trong point: {dict(vector_names)}")


def check_target(client, points: list) -> Check:
    if len(points) != EXPECTED_POINTS:
        return Check(False, f"(c) số point đọc được {len(points)} ≠ {EXPECTED_POINTS}")
    missing_vectors = [point.id for point in points if set(point.vector) != {"dense", "sparse"}]
    if missing_vectors:
        return Check(False, f"point thiếu vector dense / sparse: {missing_vectors[:5]}")
    url_ids = sorted({point.payload.get("url_id") for point in points if point.payload.get("url_id") is not None})
    url_filter = models.Filter(must=[models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids))])
    clashing_urls = client.count(TARGET, count_filter=url_filter).count
    if clashing_urls:
        return Check(False, f"(a) {clashing_urls} point trong {TARGET} đã có url_id thuộc 176 point khuyến mãi")
    existing = client.retrieve(TARGET, ids=[point.id for point in points], with_payload=False, with_vectors=False)
    if existing:
        return Check(False, f"(b) {len(existing)} id point đã tồn tại trong {TARGET}: {[p.id for p in existing][:5]}")
    return Check(True, f"Kiểm {TARGET}: không url_id nào trùng, không id point nào trùng — {len(points)} point sẵn sàng.")


def write_points(client, points: list) -> None:
    for start in range(0, len(points), UPSERT_BATCH):
        batch = [models.PointStruct(id=point.id, vector=point.vector, payload=point.payload)
                 for point in points[start:start + UPSERT_BATCH]]
        client.upsert(TARGET, points=batch, wait=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
