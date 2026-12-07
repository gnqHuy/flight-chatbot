"""
Quản trị bảng pipeline kho tri thức. GHI / XOÁ DỮ LIỆU — bắt buộc --yes:

    python -m app.services.data_pipeline.tools.reset_tables --yes            # xoá & tạo lại bảng Postgres
    python -m app.services.data_pipeline.tools.reset_tables --qdrant --yes   # + xoá collection Qdrant

AN TOÀN: DB thật (tên không chứa "test") → reset_tables từ chối (RuntimeError) trừ khi allow_non_test_db=True; main() chỉ
đặt cờ đó sau khi in cảnh báo đỏ + người dùng gõ lại đúng tên DB ở terminal tương tác (stdin là TTY).
create_all() KHÔNG sửa bảng đã có. Thêm cột cho DB đang có dữ liệu → schema_patches.PIPELINE_COLUMNS (ADD COLUMN), không
dùng công cụ này; chỉ xoá khi thật sự cần và đã backup (schema_patches.BACKUP_COMMAND).
Ghi: DROP + CREATE các bảng TABLES, seed bảng airlines; (--qdrant) xoá collection Qdrant.
"""
import argparse
import logging
import sys

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

import app.database.models  # noqa: F401  (đăng ký mọi model)
from app.database.schema_patches import BACKUP_COMMAND
from app.database.database import engine
from app.database.models.airline import Airline
from app.services.data_pipeline.config import AIRLINES

logger = logging.getLogger(__name__)
# thứ tự xoá: bảng có khoá ngoại tới crawler_urls (kb_chunks, flight_promotions, crawler_staging) trước,
# pipeline_events (khoá ngoại tới pipeline_runs) trước pipeline_runs; tạo lại theo thứ tự ngược
TABLES = ["kb_chunks", "flight_promotions", "crawler_staging", "crawler_urls", "pipeline_events", "pipeline_runs"]
TEST_DB_MARKER = "test"          # DB test phải có chữ này trong tên (vd flight_chatbot_test)
RED, RESET_COLOR = "\033[91m", "\033[0m"      # màu đỏ cho cảnh báo DB thật


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI xoá và tạo lại bảng pipeline, có bước xác nhận."""
    parser = argparse.ArgumentParser(prog="python -m app.services.data_pipeline.tools.reset_tables",
                                     description="XOÁ & tạo lại các bảng pipeline (mất toàn bộ dữ liệu kho tri thức). "
                                                 "DB thật (tên không chứa 'test') phải gõ lại tên DB để xác nhận.")
    parser.add_argument("--qdrant", action="store_true", help="xoá luôn collection Qdrant")
    parser.add_argument("--yes", action="store_true", help="xác nhận xoá; thiếu cờ này chỉ in những gì sẽ bị xoá")
    args = parser.parse_args(argv)
    # import trong hàm: qdrant_store nạp qdrant_client (~1,6 s) — `--help` không cần
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME
    name = database_name()
    is_test_db = is_test_database(name)
    _print_reset_plan(name, table_row_counts(), COLLECTION_NAME if args.qdrant else None)
    if not args.yes:
        print("Chạy lại kèm --yes để thực hiện.")
        return 1
    if not is_test_db and not _confirm_real_database(name):
        return 1
    reset_tables(qdrant=args.qdrant, allow_non_test_db=not is_test_db)
    return 0


def database_name() -> str:
    """Tên database mà app đang kết nối (theo DATABASE_URL)."""
    return engine.url.database or ""


def is_test_database(name: str) -> bool:
    """Tên DB có phải DB test không."""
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
    """Xoá collection Qdrant của kho tri thức."""
    # import trong hàm: qdrant_client nạp ~1,6 s, chỉ cần khi có --qdrant
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
    if get_client().collection_exists(COLLECTION_NAME):
        get_client().delete_collection(COLLECTION_NAME)
    logger.info("Đã xoá collection Qdrant %s", COLLECTION_NAME)


def _print_reset_plan(name: str, row_counts: dict[str, int | None], qdrant_collection: str | None) -> None:
    """In những gì sẽ bị xoá và lệnh backup cần chạy trước."""
    lines = [f"Sẽ XOÁ (rồi tạo lại rỗng) trên DB '{name}':"]
    for table, count in row_counts.items():
        lines.append(f"  - bảng {table}: {'chưa có bảng' if count is None else f'{count:,} dòng'}")
    if qdrant_collection:
        lines.append(f"  - collection Qdrant {qdrant_collection}")
    lines.append(f"Backup TRƯỚC khi xác nhận: {BACKUP_COMMAND}")
    print("\n".join(lines))


def _confirm_real_database(name: str) -> bool:
    """DB thật: cảnh báo đỏ + bắt gõ lại đúng tên DB. Không tương tác (stdin không phải TTY) hoặc gõ sai → huỷ."""
    print(f"{RED}⚠ CẢNH BÁO: '{name}' KHÔNG phải DB test — đây là DỮ LIỆU THẬT (crawl / format tốn nhiều giờ và token)."
          f"{RESET_COLOR}")
    if not sys.stdin.isatty():
        print("Không chạy ở terminal tương tác → huỷ, không xoá gì.")
        return False
    try:
        typed = input("Gõ lại đúng tên DB để xác nhận XOÁ: ")
    except EOFError:
        typed = ""
    if typed.strip() != name:
        print("Tên DB không khớp → huỷ, không xoá gì.")
        return False
    return True


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):          # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    sys.exit(main())
