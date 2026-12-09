"""
Tab Khuyến mãi — xem / sửa tay / ẩn khuyến mãi. Prefix /api/v1/admin/promotions.

Sửa tay ghi vào manual_overrides → chạy promo / chunk sau đó KHÔNG ghi đè. Sửa xong: Qdrant cập nhật hạn ngay,
và xếp chunk + index cho URL (đang có run khác → không xếp được, báo trong `rerun`, admin chạy lại sau).
Quyền admin gắn ở router gốc; thao tác ghi gọi audit().
Đọc / ghi: flight_promotions, crawler_staging, kb_chunks (meta), pipeline_runs, audit_logs + Qdrant payload.
"""
import re
from datetime import date
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlmodel import Session

from app.api.permissions import AdminUser
from app.core.constants import now
from app.database.database import get_session
from app.database.models.airline import Airline
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.services.admin import promotions as promo_service
from app.services.admin.audit import audit
from app.services.data_pipeline import runs, worker_launcher
from app.services.data_pipeline.storage import rerun_params

router = APIRouter(prefix="/promotions")
DB = Annotated[Session, Depends(get_session)]

AIRPORT_CODE = re.compile(r"^[A-Z]{3}$")
PROMO_CODE_MAX_CHARS = 50              # = độ dài cột flight_promotions.promo_code


class RouteItem(BaseModel):
    """Một chặng áp dụng khuyến mãi."""
    from_: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None

    @field_validator("from_", "to")
    @classmethod
    def _airport_code(cls, code: Optional[str]) -> Optional[str]:
        """Chuẩn hoá mã sân bay thành 3 chữ cái viết hoa."""
        if code is None:
            return None
        code = code.strip().upper()
        if not AIRPORT_CODE.match(code):
            raise ValueError("mã sân bay phải là 3 chữ cái, vd HAN")
        return code


class PromotionPatch(BaseModel):
    """Chỉ gửi trường muốn sửa. Gửi null = xoá giá trị (trừ promo_name)."""
    promo_name: Optional[str] = Field(default=None, min_length=1)
    promo_code: Optional[str] = Field(default=None, max_length=PROMO_CODE_MAX_CHARS)
    discount_text: Optional[str] = None
    booking_start_date: Optional[date] = None
    booking_end_date: Optional[date] = None
    travel_start_date: Optional[date] = None
    travel_end_date: Optional[date] = None
    routes: Optional[list[RouteItem]] = None
    scope: Optional[Literal["domestic", "international", "both", "unknown"]] = None
    conditions: Optional[str] = None

    @model_validator(mode="after")
    def _check(self):
        """Kiểm tra tên không rỗng và ngày bắt đầu không sau ngày kết thúc."""
        sent = self.model_fields_set
        if "promo_name" in sent and not self.promo_name:
            raise ValueError("promo_name không được để trống")
        _check_range(self.booking_start_date, self.booking_end_date, "booking")
        _check_range(self.travel_start_date, self.travel_end_date, "travel")
        return self

    def changes(self) -> dict:
        """Trường admin gửi lên → giá trị lưu được (routes → [{"from","to"}]; cột NOT NULL: null → mặc định)."""
        changes = {}
        for field in self.model_fields_set:
            value = getattr(self, field)
            if field == "routes":
                value = [{"from": route.from_, "to": route.to} for route in value or []]
            elif field == "conditions" and value is None:
                value = ""
            elif field == "scope" and value is None:
                value = "unknown"
            changes[field] = value
        return changes


def _check_range(start: Optional[date], end: Optional[date], label: str) -> None:
    """Báo lỗi nếu ngày bắt đầu sau ngày kết thúc."""
    if start and end and start > end:
        raise ValueError(f"{label}_start_date phải trước {label}_end_date")


# ── endpoint ──────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("")
def list_promotions(db: DB, airline: Optional[str] = None,
                    state: Annotated[Optional[Literal["active", "upcoming", "expired", "no_date"]], Query()] = None,
                    q: Optional[str] = None):
    """Danh sách khuyến mãi, lọc theo hãng, tình trạng hiệu lực, từ khoá."""
    items = promo_service.list_promotions(db, now().date(), airline=airline, state=state, q=q)
    return {"items": items, "total": len(items)}


@router.get("/{promo_id}")
def get_promotion(promo_id: int, db: DB):
    """Chi tiết một khuyến mãi."""
    promo = _get_or_404(db, promo_id)
    return promo_service.promotion_json(promo, _airline_code(db, promo), now().date())


@router.patch("/{promo_id}")
def patch_promotion(promo_id: int, body: PromotionPatch, db: DB, user: AdminUser):
    """Sửa tay khuyến mãi và ghi nhật ký."""
    promo = _get_or_404(db, promo_id)
    changes = body.changes()
    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Không có trường nào để sửa")
    before = {field: getattr(promo, field) for field in changes}
    result = promo_service.update_promotion(db, promo, changes, user.id)
    audit(db, user.id, "promotion.update", target=str(promo_id), fields=result.changed,
          before={field: str(value) for field, value in before.items()})
    return {**promo_service.promotion_json(promo, _airline_code(db, promo), now().date()),
            "qdrant_synced": result.qdrant_synced, "rerun": _queue_rechunk(db, user, promo)}


@router.post("/{promo_id}/hide")
def hide_promotion(promo_id: int, db: DB, user: AdminUser):
    """Ẩn khuyến mãi khỏi chatbot."""
    return _set_hidden(db, user, promo_id, hidden=True)


@router.post("/{promo_id}/unhide")
def unhide_promotion(promo_id: int, db: DB, user: AdminUser):
    """Hiện lại khuyến mãi đã ẩn."""
    return _set_hidden(db, user, promo_id, hidden=False)


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _set_hidden(db: Session, user, promo_id: int, hidden: bool) -> dict:
    """Đổi trạng thái ẩn, đồng bộ Qdrant và ghi nhật ký."""
    promo = _get_or_404(db, promo_id)
    qdrant_synced = promo_service.set_hidden(db, promo, hidden, user.id)
    audit(db, user.id, "promotion.hide" if hidden else "promotion.unhide", target=str(promo_id))
    return {"id": promo_id, "hidden": promo.hidden, "qdrant_synced": qdrant_synced}


def _queue_rechunk(db: Session, user, promo: FlightPromotion) -> dict:
    """Xếp chunk + index cho URL của khuyến mãi (thẻ "Thông tin chương trình" trong chunk lấy nội dung mới).
    Đang có run khác → KHÔNG báo lỗi (chỗ sửa đã lưu), trả lý do để admin chạy lại từ chunk sau."""
    url_row = db.get(CrawlerUrl, promo.url_id)
    if url_row is None:
        return {"queued": False, "reason": "Không tìm thấy URL của khuyến mãi"}
    try:
        run = runs.enqueue_run(db, rerun_params(url_row, "chunk"), user.id)
    except runs.RunBlockedError as blocked:       # URL của khuyến mãi không thuộc category promotion
        return {"queued": False, "reason": str(blocked)}
    except runs.RunBusyError as busy:
        return {"queued": False, "reason": f"Đang có lần chạy {busy.active_id} — chạy lại từ chunk sau",
                "active_run_id": busy.active_id}
    audit(db, user.id, "pipeline.run", target=run.id, **run.params)
    return {"queued": True, "run_id": run.id, "worker": worker_launcher.ensure_worker(db).as_dict()}


def _get_or_404(db: Session, promo_id: int) -> FlightPromotion:
    """Lấy khuyến mãi theo id hoặc trả 404."""
    promo = db.get(FlightPromotion, promo_id)
    if promo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có khuyến mãi này")
    return promo


def _airline_code(db: Session, promo: FlightPromotion) -> str | None:
    """Mã hãng của khuyến mãi."""
    airline = db.get(Airline, promo.airline_id)
    return airline.code if airline else None
