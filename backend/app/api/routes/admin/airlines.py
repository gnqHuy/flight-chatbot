"""
Tab 7b — Hãng bay (kéo lên giai đoạn 1). Thay cho routes/admin_airline.py cũ:
  - bản cũ nằm ở /api/v1/api/admin/airlines (thừa "api"), không có xác thực, chỉ có thêm hàng loạt.
  - bản này: /api/v1/admin/airlines, chỉ admin, đủ xem/thêm/sửa/xoá, ghi nhật ký thao tác.
"""
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.api.permissions import AdminUser
from app.database.database import get_session
from app.database.models.airline import Airline
from app.services.admin.audit import audit

router = APIRouter(prefix="/airlines")
DB = Annotated[Session, Depends(get_session)]


class AirlineIn(BaseModel):
    """Body tạo / sửa hãng bay."""
    code: str = Field(..., min_length=2, max_length=10)
    name: str = Field(..., min_length=1, max_length=100)
    website_url: str = Field(..., max_length=255)
    logo_url: Optional[str] = Field(default=None, max_length=500)
    hotline: Optional[str] = Field(default=None, max_length=50)
    description: Optional[str] = None
    pros: List[str] = []
    cons: List[str] = []
    baggage_basic_info: Optional[str] = None


class BulkIn(BaseModel):
    """Body thêm nhiều hãng một lần."""
    airlines: List[AirlineIn]


def _clean(body: AirlineIn) -> dict:
    """Chuẩn hoá dữ liệu hãng: mã viết hoa, bỏ ưu / nhược điểm rỗng."""
    data = body.model_dump()
    data["code"] = data["code"].strip().upper()
    data["pros"] = [p.strip() for p in data["pros"] if p and p.strip()]
    data["cons"] = [c.strip() for c in data["cons"] if c and c.strip()]
    return data


def _get(db: Session, airline_id: int) -> Airline:
    """Lấy hãng theo id hoặc trả 404."""
    a = db.get(Airline, airline_id)
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Airline not found")
    return a


@router.get("")
def list_airlines(db: DB):
    """Danh sách hãng theo mã."""
    return db.exec(select(Airline).order_by(Airline.code)).all()


@router.get("/{airline_id}")
def get_airline(airline_id: int, db: DB):
    """Chi tiết một hãng."""
    return _get(db, airline_id)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_airline(body: AirlineIn, me: AdminUser, db: DB):
    """Thêm hãng mới; trùng mã → 409."""
    data = _clean(body)
    if db.exec(select(Airline).where(Airline.code == data["code"])).first():
        raise HTTPException(status.HTTP_409_CONFLICT, f"Mã hãng {data['code']} đã tồn tại")
    a = Airline(**data)
    db.add(a)
    db.commit()
    db.refresh(a)
    out = a.model_dump()          # chụp trước: audit() commit → object hết hạn, trả về sẽ rỗng
    audit(db, me.id, "airline.create", a.code)
    return out


@router.put("/{airline_id}")
def update_airline(airline_id: int, body: AirlineIn, me: AdminUser, db: DB):
    """Sửa hãng và ghi nhật ký các trường đã đổi."""
    a = _get(db, airline_id)
    data = _clean(body)
    if data["code"] != a.code and db.exec(select(Airline).where(Airline.code == data["code"])).first():
        raise HTTPException(status.HTTP_409_CONFLICT, f"Mã hãng {data['code']} đã tồn tại")
    changed = [k for k, v in data.items() if getattr(a, k) != v]
    for k, v in data.items():
        setattr(a, k, v)
    db.add(a)
    db.commit()
    db.refresh(a)
    out = a.model_dump()
    if changed:
        audit(db, me.id, "airline.update", out["code"], fields=changed)
    return out


@router.delete("/{airline_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_airline(airline_id: int, me: AdminUser, db: DB):
    """Xoá hãng; hãng còn dữ liệu liên kết → 409."""
    a = _get(db, airline_id)
    code = a.code
    try:
        db.delete(a)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Hãng đang có khuyến mãi hoặc URL crawl tham chiếu tới, không xoá được")
    audit(db, me.id, "airline.delete", code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/bulk")
def add_airlines_bulk(body: BulkIn, me: AdminUser, db: DB):
    """Thêm nhiều hãng, bỏ qua mã đã tồn tại."""
    added, skipped = [], []
    for item in body.airlines:
        data = _clean(item)
        if db.exec(select(Airline).where(Airline.code == data["code"])).first():
            skipped.append(data["code"])
            continue
        db.add(Airline(**data))
        added.append(data["code"])
    db.commit()
    if added:
        audit(db, me.id, "airline.bulk_create", None, codes=added)
    return {"added": added, "skipped": skipped}
