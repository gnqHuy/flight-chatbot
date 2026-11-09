from typing import List, Optional

from pydantic import BaseModel, Field

from app.core.enums import UrlTier


class BulkUrlCreateRequest(BaseModel):
    airline_code: str
    tier: UrlTier = UrlTier.POLICY
    category: Optional[str] = None
    urls: List[str] = Field(min_length=1)
