"""
Quản trị bảng pipeline kho tri thức. GHI / XOÁ DỮ LIỆU — CLI bắt buộc --yes:

    python -m app.services.data_pipeline admin reset --yes            # xoá & tạo lại bảng Postgres
    python -m app.services.data_pipeline admin reset --qdrant --yes   # + xoá collection Qdrant

create_all() KHÔNG sửa bảng đã có → phải drop rồi tạo lại khi đổi cột.
"""
import logging

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

import app.database.models  # noqa: F401  (đăng ký mọi model)
from app.database.database import engine
from app.database.models.airline import Airline
from app.services.data_pipeline.config import AIRLINES

logger = logging.getLogger(__name__)
TABLES = ["kb_chunks", "flight_promotions", "crawler_staging", "crawler_urls", "pipeline_runs"]


def seed_airlines(session: Session) -> None:
    have = {a.code for a in session.exec(select(Airline)).all()}
    for code, info in AIRLINES.items():
        if code not in have:
            session.add(Airline(code=code, **info))
    session.commit()


def reset_tables(qdrant: bool = False) -> None:
    """DROP + tạo lại TABLES (mất toàn bộ dữ liệu kho tri thức), seed bảng airlines; qdrant=True: xoá collection."""
    with engine.begin() as conn:
        for t in TABLES:
            conn.execute(text(f'DROP TABLE IF EXISTS "{t}" CASCADE'))
    SQLModel.metadata.create_all(engine, tables=[SQLModel.metadata.tables[t] for t in reversed(TABLES)]
                                 + [SQLModel.metadata.tables["airlines"]])
    with Session(engine) as s:
        seed_airlines(s)
    logger.info("Đã tạo lại bảng: %s", ", ".join(TABLES))
    if qdrant:
        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
        if get_client().collection_exists(COLLECTION_NAME):
            get_client().delete_collection(COLLECTION_NAME)
        logger.info("Đã xoá collection Qdrant %s", COLLECTION_NAME)
