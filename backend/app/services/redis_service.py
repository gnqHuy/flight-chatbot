"""
app/services/redis_service.py — dọn phần sót từ MCP

Đã bỏ: parent_id ("filter_<id>_..." — id cho kết quả lọc server-side của MCP; giờ FE tự lọc qua action
apply_filters), override_key + save_raw/load_raw (chỉ phục vụ cache_manager.recover_cache — đã xoá).
Thêm: connection pool, timeout, và lỗi Redis không làm sập node (trả None như cache miss).
Vé lưu trước khi flight_parser đổi giá sang VND (còn USD) → coi như hết hạn: get trả None, exists trả False → node
tìm lại Duffel, API /flights/cache trả 404 "Phiên tìm vé đã hết hạn".
"""
import json
import logging
import os
import uuid
from typing import Any, Optional

import redis

from app.utils.flight_parser import is_current_format

logger = logging.getLogger(__name__)
FlightData = list[dict[str, Any]]


class RedisService:
    """Lưu và đọc danh sách vé theo phiên tìm kiếm trong Redis."""
    def __init__(self):
        """Kết nối Redis theo biến môi trường."""
        self.client = redis.Redis(
            host=os.getenv("REDIS_HOST", "localhost"),
            port=int(os.getenv("REDIS_PORT", "6379")),
            db=int(os.getenv("REDIS_DB", "0")),
            password=os.getenv("REDIS_PASSWORD") or None,
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
            health_check_interval=30,
        )
        self.ttl_seconds = int(os.getenv("REDIS_TTL", "3600"))

    def save_flight_offers(self, flights: FlightData) -> str:
        """Lưu danh sách vé có hạn dùng, trả mã phiên tìm kiếm."""
        search_id = f"search_{uuid.uuid4().hex[:12]}"
        self.client.set(search_id, json.dumps(flights, ensure_ascii=False), ex=self.ttl_seconds)
        logger.info("[Redis] Saved %d flights -> %s", len(flights), search_id)
        return search_id

    def get_flight_offers(self, search_id: str) -> Optional[FlightData]:
        """Danh sách vé của phiên tìm kiếm; không có, lỗi hoặc định dạng cũ → None."""
        if not search_id:
            return None
        try:
            data = self.client.get(search_id)
        except redis.RedisError:
            logger.exception("[Redis] get lỗi: %s", search_id)
            return None
        flights = json.loads(data) if data else None
        if flights and not all(is_current_format(flight) for flight in flights):
            logger.info("[Redis] %s là vé định dạng cũ (giá USD) → coi như hết hạn", search_id)
            return None
        return flights

    def exists(self, search_id: str) -> bool:
        """Còn vé dùng được (cùng điều kiện với get_flight_offers — vé định dạng cũ coi như không còn)."""
        return self.get_flight_offers(search_id) is not None


redis_service = RedisService()