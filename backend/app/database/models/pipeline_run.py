import uuid
from typing import Optional
from datetime import datetime, timezone
from sqlmodel import SQLModel, Field
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import TIMESTAMP

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class PipelineRun(SQLModel, table=True):
    __tablename__ = "pipeline_runs"
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    pipeline_type: str
    status: str
    started_at: datetime = Field(
        default_factory=utc_now, 
        sa_column=Column(TIMESTAMP(timezone=True), nullable=False)
    )
    finished_at: Optional[datetime] = Field(
        default=None, 
        sa_column=Column(TIMESTAMP(timezone=True), nullable=True)
    )
    urls_discovered: int = Field(default=0)
    urls_crawled: int = Field(default=0)
    urls_ingested: int = Field(default=0)
    llm_tokens_used: int = Field(default=0)
    llm_cost_usd: float = Field(default=0.0)
    error_message: Optional[str] = Field(default=None)