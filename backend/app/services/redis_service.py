import os
import json
import uuid
import logging
from typing import List, Dict, Any, Optional, Union
import redis

logger = logging.getLogger(__name__)

class RedisService:
    def __init__(self):
        self.client = redis.Redis(
            host=os.getenv("REDIS_HOST", "localhost"),
            port=int(os.getenv("REDIS_PORT", 6379)),
            db=0,
            decode_responses=True
        )
        self.ttl_seconds = int(os.getenv("REDIS_TTL", 3600))

    def save_flight_offers(
        self, 
        flight_data: Union[List[Dict[str, Any]], Dict[str, Any]], 
        parent_id: Optional[str] = None,
        override_key: Optional[str] = None
    ) -> str:
        """
        Lưu danh sách chuyến bay. Kết hợp cơ chế gen ID từ code hiện tại 
        và tính năng override_key từ code MCP cũ.
        """
        if override_key:
            search_id = override_key
        elif parent_id:
            search_id = f"filter_{parent_id}_{uuid.uuid4().hex[:6]}"
        else:
            search_id = f"search_{uuid.uuid4().hex[:8]}"

        self.client.setex(
            name=search_id,
            time=self.ttl_seconds,
            value=json.dumps(flight_data, ensure_ascii=False)
        )
        
        count = len(flight_data) if isinstance(flight_data, list) else 1
        logger.info(f"[Redis] Saved {count} flights -> {search_id}")
        
        return search_id

    def get_flight_offers(self, search_id: str) -> Optional[Union[List[Dict[str, Any]], Dict[str, Any]]]:
        """Tải dữ liệu JSON vé máy bay."""
        data = self.client.get(search_id)
        if data:
            return json.loads(data)
        return None

    def exists(self, search_id: str) -> bool:
        """Kế thừa từ MCP: Kiểm tra key có tồn tại trong cache hay không."""
        return bool(self.client.exists(search_id))

    def save_raw(self, key: str, value: str, ttl: Optional[int] = None) -> None:
        """Kế thừa từ MCP: Lưu chuỗi thô (dùng để lưu trạng thái, meta params của User)."""
        self.client.setex(
            name=key,
            time=ttl or self.ttl_seconds,
            value=value
        )
        logger.debug(f"[Redis] Saved raw state/meta -> {key}")

    def load_raw(self, key: str) -> Optional[str]:
        """Kế thừa từ MCP: Đọc chuỗi thô."""
        return self.client.get(key)

redis_service = RedisService()