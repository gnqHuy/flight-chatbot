"""
app/database/checkpointer.py
"""
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import CHECKPOINT_DATABASE_URL


def _psycopg_uri(uri: str) -> str:
    """Đổi URI kiểu SQLAlchemy sang dạng psycopg hiểu được."""
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://"):
        uri = uri.replace(prefix, "postgresql://")
    return uri


@asynccontextmanager
async def checkpointer_lifespan(max_size: int = 20):
    """Mở pool kết nối Postgres cho checkpointer LangGraph trong suốt vòng đời server."""
    pool = AsyncConnectionPool(
        conninfo=_psycopg_uri(CHECKPOINT_DATABASE_URL),
        max_size=max_size,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    try:
        await pool.open(wait=True, timeout=15)
    except Exception as e:  # noqa: BLE001
        await pool.close()
        host = urlparse(_psycopg_uri(CHECKPOINT_DATABASE_URL)).hostname
        raise RuntimeError(
            f"Không kết nối được Postgres cho checkpoint (host='{host}'). Kiểm tra CHECKPOINT_DATABASE_URL/"
            f"DATABASE_URL trong .env: chạy ngoài Docker thì host phải là localhost, không phải tên service Docker."
        ) from e
    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver
    finally:
        await pool.close()
