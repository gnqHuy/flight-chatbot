"""
app/services/admin/stats_service.py — ghép số liệu cho tab Tổng quan: kỳ hiện tại vs kỳ trước, sparkline, cache.

Khoảng thời gian: ngày theo giờ VN, `date_from`..`date_to` tính cả hai đầu. Kỳ trước = cùng độ dài, ngay trước đó.
Cache Redis 60 giây cho mỗi bộ tham số (dashboard tự làm mới mỗi 60 giây).
"""
import json
import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlmodel import Session

from app.repositories.admin.stats_repo import StatsRepository
from app.services.redis_service import redis_service

logger = logging.getLogger(__name__)
VN = ZoneInfo("Asia/Ho_Chi_Minh")
CACHE_TTL = 60
KPI_KEYS = ("turns", "conversations", "active_users", "answered_rate", "p95_latency_ms", "cost_usd", "satisfaction")


def resolve_period(date_from: date | None, date_to: date | None, default_days: int = 7) -> tuple[date, date]:
    """Khoảng ngày mặc định / đã đảo cho đúng thứ tự."""
    today = datetime.now(VN).date()
    date_to = date_to or today
    date_from = date_from or (date_to - timedelta(days=default_days - 1))
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    return date_from, date_to


def to_utc_range(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Đổi khoảng ngày giờ Việt Nam thành mốc thời gian để lọc DB."""
    return (datetime.combine(date_from, time.min, VN), datetime.combine(date_to + timedelta(days=1), time.min, VN))


def _cached(key: str, build):
    """Đọc kết quả từ Redis, chưa có thì tính và lưu lại."""
    try:
        hit = redis_service.client.get(key)
        if hit:
            return json.loads(hit)
    except Exception:  # noqa: BLE001 — Redis lỗi thì tính trực tiếp
        hit = None
    value = build()
    try:
        redis_service.client.set(key, json.dumps(value, default=str), ex=CACHE_TTL)
    except Exception:  # noqa: BLE001
        pass
    return value


def _jsonable(rows: list[dict]) -> list[dict]:
    """Đổi ngày giờ / Decimal trong các dòng sang kiểu JSON được."""
    return [{k: (v.isoformat() if isinstance(v, (date, datetime)) else float(v) if hasattr(v, "__float__") and not isinstance(v, (int, bool)) else v)
             for k, v in r.items()} for r in rows]


class StatsService:
    """Số liệu cho trang thống kê admin, có cache Redis."""
    def __init__(self, session: Session):
        """Tạo repository truy vấn số liệu."""
        self.repo = StatsRepository(session)

    def overview(self, date_from: date | None, date_to: date | None, airline: str | None) -> dict:
        """Các chỉ số tổng của kỳ, so với kỳ trước, kèm sparkline theo ngày."""
        f, t = resolve_period(date_from, date_to)

        def build():
            """Tính số liệu tổng quan khi cache chưa có."""
            start, end = to_utc_range(f, t)
            days = (t - f).days + 1
            prev_start, prev_end = to_utc_range(f - timedelta(days=days), f - timedelta(days=1))
            cur = self.repo.kpis(start, end, airline)
            prev = self.repo.kpis(prev_start, prev_end, airline)
            spark_from = max(f, t - timedelta(days=13))
            daily = {r["day"]: r for r in self.repo.daily(*to_utc_range(spark_from, t), airline)}
            span = [spark_from + timedelta(days=i) for i in range((t - spark_from).days + 1)]
            kpis = {}
            for k in KPI_KEYS:
                spark = None if k == "satisfaction" else [
                    float(daily[d][k]) if d in daily and daily[d][k] is not None else 0.0 for d in span]
                kpis[k] = {"value": cur[k], "previous": prev[k], "sparkline": spark}
            return {"period": {"from": f.isoformat(), "to": t.isoformat(), "days": days}, "kpis": kpis}

        return _cached(f"admin:overview:{f}:{t}:{airline}", build)

    def timeseries(self, metric: str, granularity: str, date_from, date_to, airline) -> dict:
        """Chuỗi số liệu theo ngày / tuần cho biểu đồ."""
        unit = "week" if granularity == "week" else "day"
        # Cùng mặc định 7 ngày với overview; biểu đồ theo tuần cần ~8 tuần mới có ý nghĩa
        f, t = resolve_period(date_from, date_to, 56 if unit == "week" else 7)

        def build():
            """Tính chuỗi số liệu khi cache chưa có."""
            start, end = to_utc_range(f, t)
            if metric == "feedback":
                return {"points": _jsonable(self.repo.feedback_series(unit, start, end, airline))}
            points = _jsonable(self.repo.timeseries(metric, unit, start, end, airline))
            out = {"points": points}
            if metric == "cost":
                total = 0.0
                for p in points:
                    total += p["value"] or 0
                    p["cumulative"] = round(total, 6)
            if metric == "turns":   # kỳ trước, căn theo thứ tự bucket để vẽ đường nét đứt
                days = (t - f).days + 1
                prev = _jsonable(self.repo.timeseries(metric, unit, *to_utc_range(
                    f - timedelta(days=days), f - timedelta(days=1)), airline))
                out["previous"] = prev
            return out

        return _cached(f"admin:ts:{metric}:{unit}:{f}:{t}:{airline}", build)

    def breakdown(self, dimension: str, date_from, date_to, airline) -> dict:
        """Phân bố số lượt theo một chiều."""
        f, t = resolve_period(date_from, date_to)
        return _cached(f"admin:bd:{dimension}:{f}:{t}:{airline}",
                       lambda: {"items": _jsonable(self.repo.breakdown(dimension, *to_utc_range(f, t), airline))})

    def intent_mix(self, granularity: str, date_from, date_to, airline) -> dict:
        """Tỉ lệ intent theo ngày / tuần."""
        f, t = resolve_period(date_from, date_to, 56)
        unit = "day" if granularity == "day" else "week"
        return _cached(f"admin:mix:{unit}:{f}:{t}:{airline}",
                       lambda: {"points": _jsonable(self.repo.intent_mix(unit, *to_utc_range(f, t), airline))})

    def heatmap(self, date_from, date_to, airline) -> dict:
        """Số lượt theo thứ và giờ."""
        f, t = resolve_period(date_from, date_to)
        return _cached(f"admin:heat:{f}:{t}:{airline}",
                       lambda: {"cells": _jsonable(self.repo.heatmap(*to_utc_range(f, t), airline))})