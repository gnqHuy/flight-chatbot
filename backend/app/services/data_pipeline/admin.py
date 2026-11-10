"""
Quản trị bảng pipeline kho tri thức. GHI / XOÁ DỮ LIỆU — CLI bắt buộc --yes:

    python -m app.services.data_pipeline admin reset --yes            # xoá & tạo lại bảng Postgres
    python -m app.services.data_pipeline admin reset --qdrant --yes   # + xoá collection Qdrant

create_all() KHÔNG sửa bảng đã có → phải drop rồi tạo lại khi đổi cột.
Ghi: DROP + CREATE các bảng TABLES, seed bảng airlines; (--qdrant) xoá collection Qdrant.
"""
import logging

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

import app.database.models  # noqa: F401  (đăng ký mọi model)
from app.database.database import engine
from app.database.models.airline import Airline
from app.services.data_pipeline.config import AIRLINES

logger = logging.getLogger(__name__)
# thứ tự xoá: bảng có khoá ngoại tới crawler_urls (kb_chunks, flight_promotions, crawler_staging) trước;
# tạo lại theo thứ tự ngược (crawler_urls trước các bảng tham chiếu nó)
TABLES = ["kb_chunks", "flight_promotions", "crawler_staging", "crawler_urls", "pipeline_runs"]


def reset_tables(qdrant: bool = False) -> None:
    """DROP + tạo lại TABLES (mất toàn bộ dữ liệu kho tri thức), seed bảng airlines; qdrant=True: xoá collection."""
    with engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    tables = [SQLModel.metadata.tables[table] for table in reversed(TABLES)] + [SQLModel.metadata.tables["airlines"]]
    SQLModel.metadata.create_all(engine, tables=tables)
    with Session(engine) as session:
        seed_airlines(session)
    logger.info("Đã tạo lại bảng: %s", ", ".join(TABLES))
    if qdrant:
        _drop_qdrant_collection()


def seed_airlines(session: Session) -> None:
    """Thêm các hãng trong config.AIRLINES chưa có trong bảng airlines."""
    have = {airline.code for airline in session.exec(select(Airline)).all()}
    for code, info in AIRLINES.items():
        if code not in have:
            session.add(Airline(code=code, **info))
    session.commit()


def _drop_qdrant_collection() -> None:
    # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi có --qdrant
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
    if get_client().collection_exists(COLLECTION_NAME):
        get_client().delete_collection(COLLECTION_NAME)
    logger.info("Đã xoá collection Qdrant %s", COLLECTION_NAME)
