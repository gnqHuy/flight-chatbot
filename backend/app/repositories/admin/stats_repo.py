"""
app/repositories/admin/stats_repo.py — các câu SQL thống kê trên chat_turn_logs (tab Tổng quan).

Mọi mốc ngày/giờ tính theo giờ Việt Nam. Khoảng thời gian [start, end) là timestamptz (UTC) do service tính.
Bộ lọc hãng: một lượt thuộc hãng X nếu cột JSONB `airlines` chứa X.
"""
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

TZ = "Asia/Ho_Chi_Minh"
_WHERE = ("created_at >= :start AND created_at < :end "
          "AND (CAST(:airline AS text) IS NULL OR jsonb_exists(airlines, CAST(:airline AS text)))")


class StatsRepository:
    """Truy vấn SQL tổng hợp số liệu cho trang thống kê admin."""
    def __init__(self, session: Session):
        """Giữ session DB dùng cho các truy vấn."""
        self.session = session

    def _rows(self, sql: str, **params) -> list[dict]:
        """Chạy câu SQL và trả kết quả dạng danh sách dict."""
        return [dict(r._mapping) for r in self.session.execute(text(sql), params)]

    def kpis(self, start: datetime, end: datetime, airline: str | None) -> dict:
        """Các chỉ số tổng: số lượt, hội thoại, người dùng, tỉ lệ trả lời, độ trễ p95, chi phí."""
        row = self._rows(f"""
            SELECT count(*)                                              AS turns,
                   count(DISTINCT conversation_id)                       AS conversations,
                   count(DISTINCT user_id)                               AS active_users,
                   coalesce(avg((outcome = 'ok')::int), 0)               AS answered_rate,
                   coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
                   coalesce(sum(cost_usd), 0)                            AS cost_usd
            FROM chat_turn_logs WHERE {_WHERE}""", start=start, end=end, airline=airline)[0]
        fb = self._rows(f"""
            SELECT coalesce(sum((f.rating > 0)::int), 0) AS up, coalesce(sum((f.rating < 0)::int), 0) AS down
            FROM message_feedback f JOIN chat_turn_logs t ON t.message_id = f.message_id
            WHERE {_WHERE.replace('created_at', 't.created_at').replace('airlines', 't.airlines')}""",
                        start=start, end=end, airline=airline)[0]
        rated = fb["up"] + fb["down"]
        row["satisfaction"] = (fb["up"] / rated) if rated else None
        return {k: (float(v) if v is not None else None) for k, v in row.items()}

    def daily(self, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Một dòng mỗi ngày (giờ VN) — dùng cho sparkline của thẻ KPI."""
        return self._rows(f"""
            SELECT date_trunc('day', created_at AT TIME ZONE '{TZ}')::date AS day,
                   count(*) AS turns, count(DISTINCT conversation_id) AS conversations,
                   count(DISTINCT user_id) AS active_users, avg((outcome = 'ok')::int) AS answered_rate,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms,
                   sum(cost_usd) AS cost_usd
            FROM chat_turn_logs WHERE {_WHERE} GROUP BY 1 ORDER BY 1""", start=start, end=end, airline=airline)

    def timeseries(self, metric: str, unit: str, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Chuỗi giá trị theo thời gian của một chỉ số."""
        bucket = f"date_trunc('{unit}', created_at AT TIME ZONE '{TZ}')::date"
        select = {
            "turns": "count(*) AS value",
            "latency": "percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50, "
                       "percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95",
            "cost": "sum(cost_usd) AS value",
            "error_rate": "avg((outcome = 'error')::int) AS value",
            "tokens": "sum(tokens_in) AS tokens_in, sum(tokens_out) AS tokens_out",
        }[metric]
        return self._rows(f"SELECT {bucket} AS bucket, {select} FROM chat_turn_logs WHERE {_WHERE} "
                          f"GROUP BY 1 ORDER BY 1", start=start, end=end, airline=airline)

    def feedback_series(self, unit: str, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Số đánh giá tốt / xấu / chưa đánh giá theo thời gian."""
        w = _WHERE.replace("created_at", "t.created_at").replace("airlines", "t.airlines")
        return self._rows(f"""
            SELECT date_trunc('{unit}', t.created_at AT TIME ZONE '{TZ}')::date AS bucket,
                   count(*) FILTER (WHERE f.rating > 0) AS up, count(*) FILTER (WHERE f.rating < 0) AS down,
                   count(*) FILTER (WHERE f.id IS NULL)  AS none
            FROM chat_turn_logs t LEFT JOIN message_feedback f ON f.message_id = t.message_id
            WHERE {w} GROUP BY 1 ORDER BY 1""", start=start, end=end, airline=airline)

    def breakdown(self, dimension: str, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Phân bố số lượt theo intent, hãng hoặc loại lỗi."""
        sql = {
            "intent": f"SELECT i AS key, count(*) AS value FROM chat_turn_logs, jsonb_array_elements_text(intents) i "
                      f"WHERE {_WHERE} GROUP BY 1 ORDER BY 2 DESC",
            "airline": f"SELECT a AS key, count(*) AS value FROM chat_turn_logs, jsonb_array_elements_text(airlines) a "
                       f"WHERE {_WHERE} GROUP BY 1 ORDER BY 2 DESC",
            "error": f"SELECT coalesce(nullif(split_part(error, ':', 1), ''), 'Không rõ') AS key, count(*) AS value "
                     f"FROM chat_turn_logs WHERE {_WHERE} AND outcome = 'error' GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
            "node": f"SELECT s->>'node' AS key, avg((s->>'end_ms')::int - (s->>'start_ms')::int) AS value, "
                    f"count(*) AS calls FROM chat_turn_logs, jsonb_array_elements(node_spans) s "
                    f"WHERE {_WHERE} GROUP BY 1 ORDER BY 2 DESC",
            "outcome": f"SELECT outcome AS key, count(*) AS value FROM chat_turn_logs WHERE {_WHERE} "
                       f"GROUP BY 1 ORDER BY 2 DESC",
        }[dimension]
        rows = self._rows(sql, start=start, end=end, airline=airline)
        return [{**r, "value": float(r["value"])} for r in rows]

    def intent_mix(self, unit: str, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Tỉ lệ từng intent trong mỗi khoảng thời gian."""
        return self._rows(f"""
            WITH x AS (
              SELECT date_trunc('{unit}', created_at AT TIME ZONE '{TZ}')::date AS bucket, i AS intent
              FROM chat_turn_logs, jsonb_array_elements_text(intents) i WHERE {_WHERE})
            SELECT bucket, intent, count(*)::float / sum(count(*)) OVER (PARTITION BY bucket) AS share
            FROM x GROUP BY 1, 2 ORDER BY 1, 2""", start=start, end=end, airline=airline)

    def heatmap(self, start: datetime, end: datetime, airline: str | None) -> list[dict]:
        """Số lượt theo thứ trong tuần và giờ trong ngày."""
        return self._rows(f"""
            SELECT extract(isodow FROM created_at AT TIME ZONE '{TZ}')::int AS dow,
                   extract(hour FROM created_at AT TIME ZONE '{TZ}')::int AS hour, count(*) AS value
            FROM chat_turn_logs WHERE {_WHERE} GROUP BY 1, 2""", start=start, end=end, airline=airline)
