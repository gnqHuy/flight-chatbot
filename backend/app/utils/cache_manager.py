import json
import logging
from app.services.redis_service import redis_service

# Import Flight Service mới mà chúng ta vừa viết lại ở bước trước
from app.services.flight_service import flight_service

logger = logging.getLogger(__name__)

# Các tham số lõi (thay đổi những cái này = phải gọi lại API)
_CORE_PARAM_KEYS = ["origin", "destination", "departure_date", "return_date", "round_trip", "adults", "children", "infants"]
_META_TTL = 86400  # Lưu Meta 24 tiếng để tiện khôi phục

def _normalize(val) -> str:
    """Chuẩn hóa dữ liệu để so sánh an toàn"""
    if val is None or val == "" or val is False:
        return ""
    if val is True:
        return "TRUE"
    s = str(val).strip().upper()
    if s in ("TRUE", "FALSE"):
        return s if s == "TRUE" else ""
    return s

def same_core_params(params: dict, meta: dict) -> bool:
    """So sánh xem khách hàng có đổi ý định cốt lõi không"""
    logger.debug("[CacheManager] So sánh Core Params:")
    all_same = True
    for key in _CORE_PARAM_KEYS:
        p_val = _normalize(params.get(key))
        m_val = _normalize(meta.get(key))
        if p_val != m_val:
            logger.debug(f"  [DIFF] {key}: '{m_val}' -> '{p_val}'")
            all_same = False
        else:
            logger.debug(f"  [SAME] {key}: '{p_val}'")
    return all_same

async def recover_cache(search_id: str) -> list | None:
    """
    Hồi sinh danh sách vé ngầm (Silent Recovery) khi Redis TTL hết hạn
    """
    logger.info(f"[CacheManager] Bắt đầu recover cho search_id={search_id}")
    
    # 1. Lục tìm Meta
    meta_raw = redis_service.load_raw(f"{search_id}:meta")
    if not meta_raw:
        logger.warning(f"[CacheManager] FAIL — không có meta data để khôi phục")
        return None

    try:
        meta = json.loads(meta_raw)
    except Exception as e:
        logger.error(f"[CacheManager] FAIL — Lỗi parse meta: {e}")
        return None

    logger.info(f"[CacheManager] Meta OK — Chuẩn bị kéo lại vé {meta.get('origin')}→{meta.get('destination')} ngầm...")

    try:
        # 2. Gọi lại Duffel ngầm bằng FlightService MỚI
        flights = await flight_service.search_flights(
            origin=meta.get("origin"),
            destination=meta.get("destination"),
            departure_date=meta.get("departure_date"),
            return_date=meta.get("return_date"),
            round_trip=meta.get("round_trip", False),
            adults=int(meta.get("adults", 1)),
            children=int(meta.get("children", 0)),
            infants=int(meta.get("infants", 0)),
            max_offers=200
        )
        
        if flights:
            # 3. Ghi đè vào Redis bằng ĐÚNG CÁI ID CŨ
            redis_service.save_flight_offers(flight_data=flights, override_key=search_id)
            # Reset thời gian sống của cục Meta
            redis_service.save_raw(f"{search_id}:meta", meta_raw, ttl=_META_TTL)
            logger.info(f"[CacheManager] RECOVER THÀNH CÔNG — Đã hồi sinh {len(flights)} vé!")
            return flights
        else:
            logger.warning("[CacheManager] Hãng hàng không đã hết vé cho chuyến này.")
            return None
            
    except Exception as e:
        logger.error(f"[CacheManager] Lỗi Duffel khi recover: {e}")
        return None