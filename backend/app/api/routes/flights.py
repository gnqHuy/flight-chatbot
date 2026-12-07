"""
app/api/routes/flights.py
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import Session

from app.api.deps import get_current_user, get_optional_user
from app.database.database import get_session
from app.database.models.user import User
from app.repositories.conversation_repo import ConversationRepository
from app.services.redis_service import redis_service

router = APIRouter(prefix="/flights", tags=["Flights"])

CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
DB = Annotated[Session, Depends(get_session)]


def _graph(request: Request):
    """Graph của server, chưa khởi tạo xong → 503."""
    graph = getattr(request.app.state, "flight_graph", None)
    if graph is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Graph chưa sẵn sàng.")
    return graph


def _check_owner(thread_id: str, user: User | None, db: Session) -> dict:
    """Kiểm tra quyền truy cập hội thoại và trả config của thread LangGraph."""
    try:
        convo = ConversationRepository(db).get_by_id(UUID(thread_id))
    except ValueError:
        convo = None
    if convo is None or not convo.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    if convo.user_id is not None and (user is None or convo.user_id != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return {"configurable": {"thread_id": thread_id}}


def _load_flights(search_id: str) -> list[dict]:
    """Danh sách vé của phiên tìm trong Redis, hết hạn → 404."""
    flights = redis_service.get_flight_offers(search_id)
    if not flights:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Phiên tìm vé đã hết hạn, vui lòng tìm lại.")
    return flights if isinstance(flights, list) else [flights]


def _match(flight: dict, key: str) -> bool:
    """Vé có khớp id hoặc số hiệu chuyến bay không."""
    if flight.get("id") == key:
        return True
    its = flight.get("itineraries") or []
    return bool(its) and str(its[0].get("flightNumber", "")).upper() == key.upper()


@router.get("/cache/{search_id}")
def get_cached_flights(search_id: str, user: OptionalUser):
    """Danh sách vé của một phiên tìm kiếm."""
    return {"search_id": search_id, "flights": _load_flights(search_id)}


@router.post("/save")
async def save_flight_to_cart(request: Request, thread_id: str, search_id: str, flight_number: str,
                              user: OptionalUser, db: DB):
    """flight_number: mã chuyến (VD VN213) hoặc id offer Duffel."""
    config = _check_owner(thread_id, user, db)
    selected = next((f for f in _load_flights(search_id) if _match(f, flight_number)), None)
    if selected is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Không tìm thấy chuyến bay {flight_number} trong danh sách.")
    await _graph(request).aupdate_state(config, {"saved_flights": [selected]})
    return {"msg": f"Đã lưu chuyến {flight_number} vào giỏ hàng.", "flight_id": selected.get("id")}


@router.get("/saved/{thread_id}")
async def get_saved_flights(request: Request, thread_id: str, user: OptionalUser, db: DB):
    """Các chuyến bay khách đã lưu trong hội thoại."""
    config = _check_owner(thread_id, user, db)
    snapshot = await _graph(request).aget_state(config)
    return {"flights": (snapshot.values or {}).get("saved_flights") or []}


@router.delete("/saved/{thread_id}")
async def clear_saved_flights(request: Request, thread_id: str, user: OptionalUser, db: DB):
    """Xoá các chuyến bay đã lưu của hội thoại."""
    config = _check_owner(thread_id, user, db)
    await _graph(request).aupdate_state(config, {"saved_flights": ["CLEAR"]})
    return {"msg": "Đã xoá giỏ hàng."}
