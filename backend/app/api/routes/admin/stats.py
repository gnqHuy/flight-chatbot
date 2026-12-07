"""Tab 1 — Tổng quan. Tham số chung: from, to (YYYY-MM-DD, giờ VN, tính cả hai đầu), airline (VN/VJ)."""
from datetime import date
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session

from app.database.database import get_session
from app.services.admin.stats_service import StatsService

router = APIRouter(prefix="/stats")
DB = Annotated[Session, Depends(get_session)]
From = Annotated[Optional[date], Query(alias="from")]
To = Annotated[Optional[date], Query(alias="to")]
Airline = Annotated[Optional[str], Query(pattern="^(VN|VJ)$")]


@router.get("/overview")
def overview(db: DB, date_from: From = None, date_to: To = None, airline: Airline = None):
    """7 thẻ KPI: value (kỳ đang chọn), previous (kỳ trước cùng độ dài), sparkline (≤ 14 ngày cuối)."""
    return StatsService(db).overview(date_from, date_to, airline)


@router.get("/timeseries")
def timeseries(db: DB, metric: Literal["turns", "latency", "cost", "error_rate", "feedback", "tokens"],
               granularity: Literal["day", "week"] = "day",
               date_from: From = None, date_to: To = None, airline: Airline = None):
    """Chuỗi số liệu theo thời gian cho biểu đồ thống kê."""
    return StatsService(db).timeseries(metric, granularity, date_from, date_to, airline)


@router.get("/breakdown")
def breakdown(db: DB, dimension: Literal["intent", "airline", "error", "node", "outcome"],
              date_from: From = None, date_to: To = None, airline: Airline = None):
    """Phân bố số lượt theo một chiều (intent, hãng, lỗi, node, kết quả)."""
    return StatsService(db).breakdown(dimension, date_from, date_to, airline)


@router.get("/intent-mix")
def intent_mix(db: DB, granularity: Literal["day", "week"] = "week",
               date_from: From = None, date_to: To = None, airline: Airline = None):
    """Tỉ lệ intent theo thời gian."""
    return StatsService(db).intent_mix(granularity, date_from, date_to, airline)


@router.get("/heatmap")
def heatmap(db: DB, date_from: From = None, date_to: To = None, airline: Airline = None):
    """168 ô (thứ 1–7 × giờ 0–23, giờ VN); ô không có lượt nào thì không trả về."""
    return StatsService(db).heatmap(date_from, date_to, airline)
