"""
app/database/checkpointer.py
"""
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import CHECKPOINT_DATABASE_URL


def _psycopg_uri(uri: str) -> str:
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://"):
        uri = uri.replace(prefix, "postgresql://")
    return uri


@asynccontextmanager
async def checkpointer_lifespan(max_size: int = 20):
    pool = AsyncConnectionPool(
        conninfo=_psycopg_uri(CHECKPOINT_DATABASE_URL),
        max_size=max_size,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True)
    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver
    finally:
        await pool.close()
