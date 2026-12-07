"""Schema body của API thêm URL thủ công vào crawler_urls."""
from typing import List

from pydantic import BaseModel, Field

from app.core.enums import UrlCategory


class BulkUrlCreateRequest(BaseModel):
    """Danh sách URL thêm cho một hãng."""
    airline_code: str
    tier: UrlCategory = UrlCategory.POLICY
    urls: List[str] = Field(min_length=1)