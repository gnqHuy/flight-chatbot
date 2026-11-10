"""
app/services/redis_service.py — dọn phần sót từ MCP

Đã bỏ: parent_id ("filter_<id>_..." — id cho kết quả lọc server-side của MCP; giờ FE tự lọc qua action
apply_filters), override_key + save_raw/load_raw (chỉ phục vụ cache_manager.recover_cache — đã xoá).
Thêm: connection pool, timeout, và lỗi Redis không làm sập node (trả None như cache miss).
"""
import json
import logging
import os
import uuid
from typing import Any, Optional

import redis

logger = logging.getLogger(__name__)
FlightData = list[dict[str, Any]]


class RedisService:
    def __init__(self):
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
        search_id = f"search_{uuid.uuid4().hex[:12]}"
        self.client.set(search_id, json.dumps(flights, ensure_ascii=False), ex=self.ttl_seconds)
        logger.info("[Redis] Saved %d flights -> %s", len(flights), search_id)
        return search_id

    def get_flight_offers(self, search_id: str) -> Optional[FlightData]:
        if not search_id:
            return None
        try:
            data = self.client.get(search_id)
        except redis.RedisError:
            logger.exception("[Redis] get lỗi: %s", search_id)
            return None
        return json.loads(data) if data else None

    def exists(self, search_id: str) -> bool:
        try:
            return bool(search_id) and bool(self.client.exists(search_id))
        except redis.RedisError:
            logger.exception("[Redis] exists lỗi: %s", search_id)
            return False


redis_service = RedisService()