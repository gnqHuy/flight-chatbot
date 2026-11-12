"""
Quản trị bảng pipeline kho tri thức. GHI / XOÁ DỮ LIỆU — CLI bắt buộc --yes:

    python -m app.services.data_pipeline admin reset --yes            # xoá & tạo lại bảng Postgres
    python -m app.services.data_pipeline admin reset --qdrant --yes   # + xoá collection Qdrant

AN TOÀN: DB thật (tên không chứa "test") → reset_tables từ chối (RuntimeError) trừ khi allow_non_test_db=True; CLI chỉ
đặt cờ đó sau khi in cảnh báo đỏ + người dùng gõ lại đúng tên DB ở terminal tương tác (stdin là TTY).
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
# thứ tự xoá: bảng có khoá ngoại tới crawler_urls (kb_chunks, flight_promotions, crawler_staging) trước,
# pipeline_events (khoá ngoại tới pipeline_runs) trước pipeline_runs; tạo lại theo thứ tự ngược
TABLES = ["kb_chunks", "flight_promotions", "crawler_staging", "crawler_urls", "pipeline_events", "pipeline_runs"]
TEST_DB_MARKER = "test"          # DB test phải có chữ này trong tên (vd flight_chatbot_test)


def database_name() -> str:
    """Tên database mà app đang kết nối (theo DATABASE_URL)."""
    return engine.url.database or ""


def is_test_database(name: str) -> bool:
    return TEST_DB_MARKER in (name or "").lower()


def table_row_counts() -> dict[str, int | None]:
    """Số dòng hiện có của từng bảng trong TABLES (chỉ đọc); bảng chưa tồn tại → None."""
    counts: dict[str, int | None] = {}
    with engine.connect() as conn:
        for table in TABLES:
            exists = conn.execute(text("SELECT to_regclass(:name)"), {"name": table}).scalar()
            counts[table] = conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar() if exists else None
    return counts


def reset_tables(qdrant: bool = False, allow_non_test_db: bool = False) -> None:
    """DROP + tạo lại TABLES (mất toàn bộ dữ liệu kho tri thức), seed bảng airlines; qdrant=True: xoá collection.
    DB không phải DB test → RuntimeError, trừ khi allow_non_test_db=True (CLI chỉ đặt sau khi người dùng xác nhận)."""
    name = database_name()
    if not is_test_database(name) and not allow_non_test_db:
        raise RuntimeError(f"Từ chối reset: DB '{name}' không phải DB test (tên phải chứa '{TEST_DB_MARKER}').")
    with engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    tables = [SQLModel.metadata.tables[table] for table in reversed(TABLES)] + [SQLModel.metadata.tables["airlines"]]
    SQLModel.metadata.create_all(engine, tables=tables)
    with Session(engine) as session:
        seed_airlines(session)
    logger.info("Đã tạo lại bảng: %s (DB %s)", ", ".join(TABLES), name)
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
