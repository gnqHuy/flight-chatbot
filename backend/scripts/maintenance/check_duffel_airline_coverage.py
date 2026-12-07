"""
Kiểm tra hãng bay nào thực sự có chuyến trên Duffel — để chọn hãng thay Bamboo Airways (QH).

Tìm chuyến (1 người lớn, hạng phổ thông, 1 chiều) trên vài chặng phổ biến × các ngày đông khách (thứ 7, chủ nhật,
Giáng sinh, Tết dương lịch, cao điểm Tết Nguyên đán, 30/4), rồi đếm theo hãng:
  - số lần tìm có chuyến của hãng / tổng số lần tìm
  - tổng số offer, số offer bay thẳng, giá thấp nhất
Đếm theo HÃNG BÁN VÉ (offer.owner) và HÃNG CÓ MÃ CHUYẾN (marketing carrier trên từng chặng) — vd vé Qatar nối chuyến
có thể có chặng do hãng khác khai thác.

Chạy trong thư mục backend (đọc DUFFEL_ACCESS_TOKEN trong .env):
    python scripts/maintenance/check_duffel_airline_coverage.py                          # chặng + ngày mặc định
    python scripts/maintenance/check_duffel_airline_coverage.py --routes SGN-DOH HAN-DOH SGN-PQC --dates 2026-12-24 2027-02-03
    python scripts/maintenance/check_duffel_airline_coverage.py --direct-only            # chỉ tìm chuyến bay thẳng

Ghi chi tiết ra duffel_coverage.csv (mỗi dòng: chặng, ngày, hãng, số offer, số bay thẳng, giá thấp nhất).

LƯU Ý: token test (bắt đầu bằng duffel_test_) chỉ trả hãng giả "Duffel Airways" (ZZ) → kết quả KHÔNG phản ánh hãng
thật. Cần token live (duffel_live_...) mới biết hãng nào bán được qua Duffel.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx
from dotenv import load_dotenv

DUFFEL_URL = "https://api.duffel.com/air/offer_requests"
DUFFEL_VERSION = "v2"
SUPPLIER_TIMEOUT_MS = 20_000          # Duffel chờ các hãng tối đa 20 s (mặc định của Duffel)
HTTP_TIMEOUT_S = 45                   # phải lớn hơn supplier_timeout, nếu không mất cả kết quả đã có
CONCURRENCY = 3                       # số lần tìm song song — Duffel giới hạn số request mỗi phút
RETRIES_ON_429 = 3

# Hãng đang cân nhắc thay QH + hãng đang dùng (để đối chiếu)
CANDIDATES = {"QR": "Qatar Airways", "9G": "Sun PhuQuoc Airways", "VU": "Vietravel Airlines"}
CURRENT = {"VN": "Vietnam Airlines", "VJ": "Vietjet", "QH": "Bamboo Airways"}

# Chặng phổ biến: 3 nội địa (VN, VJ, VU, 9G cùng bay) + 2 quốc tế (Qatar chỉ bay Việt Nam – Doha)
DEFAULT_ROUTES = ["SGN-HAN", "HAN-PQC", "SGN-DAD", "SGN-DOH", "HAN-DOH"]

# Ngày lễ / cao điểm (ngày đi). Tết Nguyên đán 2027: mùng 1 = 06/02/2027 → cao điểm đi ~03/02, về ~10/02.
HOLIDAYS = {
    date(2026, 12, 24): "Giáng sinh",
    date(2026, 12, 31): "Tết dương lịch",
    date(2027, 2, 3): "cao điểm trước Tết",
    date(2027, 2, 10): "cao điểm sau Tết",
    date(2027, 4, 29): "lễ 30/4",
}


@dataclass
class AirlineStat:
    name: str = ""
    searches_with_offers: int = 0
    offers: int = 0
    direct_offers: int = 0
    min_price: float | None = None
    currency: str = ""


@dataclass
class SearchResult:
    route: str
    day: date
    error: str = ""
    total_offers: int = 0
    by_owner: dict[str, AirlineStat] = field(default_factory=dict)
    by_marketing: dict[str, AirlineStat] = field(default_factory=dict)


# ── chương trình chính ────────────────────────────────────────────────────────────────────────────────────────

def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")         # console Windows mặc định cp1252 → lỗi khi in tiếng Việt
    args = parse_args()
    load_dotenv()
    token = os.getenv("DUFFEL_ACCESS_TOKEN", "")
    if not token:
        print("Thiếu DUFFEL_ACCESS_TOKEN trong .env")
        return 1
    if token.startswith("duffel_test_"):
        print("⚠ Đang dùng token TEST: Duffel chỉ trả hãng giả 'Duffel Airways' (ZZ) → kết quả không dùng để chọn "
              "hãng được. Cần token live (duffel_live_...).\n")

    days = parse_days(args.dates) if args.dates else default_days()
    searches = [(route, day) for route in args.routes for day in days]
    print(f"Tìm {len(searches)} lần: {len(args.routes)} chặng × {len(days)} ngày "
          f"({', '.join(describe_day(d) for d in days)})\n")

    results = asyncio.run(run_searches(token, searches, direct_only=args.direct_only))
    print_report(results, args.routes)
    write_csv(args.out, results)
    print(f"\nChi tiết: {args.out}")
    return 0


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Đếm hãng bay có chuyến trên Duffel theo chặng × ngày",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--routes", nargs="+", default=DEFAULT_ROUTES, help="vd SGN-HAN SGN-DOH")
    ap.add_argument("--dates", nargs="+", help="YYYY-MM-DD; mặc định: 2 cuối tuần tới + các ngày lễ")
    ap.add_argument("--direct-only", action="store_true", help="chỉ tìm chuyến bay thẳng")
    ap.add_argument("--out", default="duffel_coverage.csv")
    return ap.parse_args()


def default_days(today: date | None = None) -> list[date]:
    """Thứ 7 + chủ nhật của tuần sau và 3 tuần sau, cộng các ngày lễ chưa qua."""
    today = today or date.today()
    next_saturday = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
    weekends = [next_saturday, next_saturday + timedelta(days=1),
                next_saturday + timedelta(weeks=2), next_saturday + timedelta(weeks=2, days=1)]
    holidays = [d for d in HOLIDAYS if d > today]
    return sorted(set(weekends + holidays))


def parse_days(values: list[str]) -> list[date]:
    return [date.fromisoformat(v) for v in values]


def describe_day(day: date) -> str:
    label = HOLIDAYS.get(day) or ["T2", "T3", "T4", "T5", "T6", "T7", "CN"][day.weekday()]
    return f"{day:%d/%m} {label}"


# ── gọi Duffel ────────────────────────────────────────────────────────────────────────────────────────────────

async def run_searches(token: str, searches: list[tuple[str, date]], direct_only: bool) -> list[SearchResult]:
    headers = {"Authorization": f"Bearer {token}", "Duffel-Version": DUFFEL_VERSION,
               "Accept": "application/json", "Accept-Encoding": "gzip", "Content-Type": "application/json"}
    semaphore = asyncio.Semaphore(CONCURRENCY)
    done = 0

    async with httpx.AsyncClient(headers=headers, timeout=HTTP_TIMEOUT_S) as client:
        async def run_one(route: str, day: date) -> SearchResult:
            nonlocal done
            async with semaphore:
                result = await search(client, route, day, direct_only)
            done += 1
            status = f"lỗi: {result.error}" if result.error else f"{result.total_offers} offer"
            print(f"  [{done}/{len(searches)}] {route} {describe_day(day)}: {status}", flush=True)
            return result

        return await asyncio.gather(*(run_one(route, day) for route, day in searches))


async def search(client: httpx.AsyncClient, route: str, day: date, direct_only: bool) -> SearchResult:
    origin, destination = route.upper().split("-")
    body = {"data": {
        "slices": [{"origin": origin, "destination": destination, "departure_date": day.isoformat()}],
        "passengers": [{"type": "adult"}],
        "cabin_class": "economy",
        **({"max_connections": 0} if direct_only else {}),
    }}
    params = {"return_offers": "true", "supplier_timeout": SUPPLIER_TIMEOUT_MS}
    for attempt in range(RETRIES_ON_429 + 1):
        try:
            response = await client.post(DUFFEL_URL, params=params, json=body)
        except httpx.HTTPError as e:
            return SearchResult(route, day, error=f"{e.__class__.__name__}: {e}"[:120])
        if response.status_code == 429 and attempt < RETRIES_ON_429:
            await asyncio.sleep(int(response.headers.get("retry-after", 10)))   # vượt giới hạn request → chờ
            continue
        if response.status_code >= 400:
            return SearchResult(route, day, error=f"HTTP {response.status_code}: {error_message(response)}")
        return summarize(route, day, response.json()["data"].get("offers") or [])
    return SearchResult(route, day, error="HTTP 429 (quá giới hạn request)")


def error_message(response: httpx.Response) -> str:
    try:
        errors = response.json().get("errors") or []
        return "; ".join(e.get("message", "") for e in errors)[:150]
    except ValueError:
        return response.text[:150]


def summarize(route: str, day: date, offers: list[dict]) -> SearchResult:
    """Gom offer của 1 lần tìm theo hãng bán vé và theo hãng có mã chuyến."""
    result = SearchResult(route, day, total_offers=len(offers))
    for offer in offers:
        is_direct = all(len(s.get("segments") or []) == 1 for s in offer.get("slices") or [])
        price, currency = float(offer["total_amount"]), offer["total_currency"]
        owner = offer.get("owner") or {}
        add_offer(result.by_owner, owner.get("iata_code") or "?", owner.get("name", ""), is_direct, price, currency)
        carriers = {(seg["marketing_carrier"].get("iata_code") or "?", seg["marketing_carrier"].get("name", ""))
                    for s in offer.get("slices") or [] for seg in s.get("segments") or []}
        for code, name in carriers:
            add_offer(result.by_marketing, code, name, is_direct, price, currency)
    for stats in (result.by_owner, result.by_marketing):
        for stat in stats.values():
            stat.searches_with_offers = 1
    return result


def add_offer(stats: dict[str, AirlineStat], code: str, name: str, is_direct: bool, price: float,
              currency: str) -> None:
    stat = stats.setdefault(code, AirlineStat(name=name, currency=currency))
    stat.offers += 1
    stat.direct_offers += is_direct
    if stat.min_price is None or price < stat.min_price:
        stat.min_price, stat.currency = price, currency


# ── báo cáo ───────────────────────────────────────────────────────────────────────────────────────────────────

def print_report(results: list[SearchResult], routes: list[str]) -> None:
    failed = [r for r in results if r.error]
    if failed:
        print(f"\n⚠ {len(failed)} lần tìm bị lỗi (không tính vào bảng):")
        for r in failed[:10]:
            print(f"   {r.route} {r.day}: {r.error}")

    for route in routes:
        route_results = [r for r in results if r.route == route and not r.error]
        totals = merge(r.by_owner for r in route_results)
        print(f"\n■ {route} — {len(route_results)} lần tìm thành công, "
              f"{sum(r.total_offers for r in route_results)} offer")
        if not totals:
            print("    (không có offer nào)")
            continue
        print(f"    {'HÃNG BÁN VÉ':<34} {'CÓ CHUYẾN':>10} {'OFFER':>7} {'BAY THẲNG':>10} {'GIÁ THẤP NHẤT':>16}")
        for code, stat in sorted(totals.items(), key=lambda kv: -kv[1].offers):
            mark = " ★" if code in CANDIDATES else ""
            price = f"{stat.min_price:,.0f} {stat.currency}" if stat.min_price is not None else "-"
            print(f"    {code} {stat.name[:28]:<31}{mark:2} {stat.searches_with_offers:>4}/{len(route_results):<5}"
                  f" {stat.offers:>7} {stat.direct_offers:>10} {price:>16}")

    ok = [r for r in results if not r.error]
    by_owner, by_marketing = merge(r.by_owner for r in ok), merge(r.by_marketing for r in ok)
    print(f"\n{'═' * 90}\nKẾT LUẬN — hãng có trên Duffel không? ({len(ok)} lần tìm thành công)")
    for code, name in {**CANDIDATES, **CURRENT}.items():
        sold = by_owner.get(code)
        flown = by_marketing.get(code)
        if sold:
            verdict = f"✓ CÓ — bán vé trong {sold.searches_with_offers} lần tìm, {sold.offers} offer"
        elif flown:
            verdict = (f"~ chỉ xuất hiện như chặng nối của hãng khác ({flown.offers} offer) — "
                       f"không đặt vé trực tiếp được")
        else:
            verdict = "✗ KHÔNG thấy"
        print(f"  {code} {name:<22} {verdict}")


def merge(groups) -> dict[str, AirlineStat]:
    total: dict[str, AirlineStat] = defaultdict(AirlineStat)
    for group in groups:
        for code, stat in group.items():
            merged = total[code]
            merged.name = merged.name or stat.name
            merged.searches_with_offers += stat.searches_with_offers
            merged.offers += stat.offers
            merged.direct_offers += stat.direct_offers
            if stat.min_price is not None and (merged.min_price is None or stat.min_price < merged.min_price):
                merged.min_price, merged.currency = stat.min_price, stat.currency
    return dict(total)


def write_csv(path: str, results: list[SearchResult]) -> None:
    # utf-8-sig: Excel trên Windows mới đọc đúng tiếng Việt
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["route", "date", "ngay", "role", "airline_code", "airline_name", "offers",
                         "direct_offers", "min_price", "currency", "error"])
        for r in results:
            if r.error:
                writer.writerow([r.route, r.day, describe_day(r.day), "", "", "", 0, 0, "", "", r.error])
                continue
            for role, stats in (("owner", r.by_owner), ("marketing", r.by_marketing)):
                for code, s in sorted(stats.items()):
                    writer.writerow([r.route, r.day, describe_day(r.day), role, code, s.name, s.offers,
                                     s.direct_offers, s.min_price, s.currency, ""])


if __name__ == "__main__":
    sys.exit(main())
