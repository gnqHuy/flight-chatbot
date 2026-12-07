"""
Thêm bảng / cột mới cho DB đang chạy (không có Alembic; create_all KHÔNG sửa bảng đã có).

CHỈ tạo bảng chưa có + ADD COLUMN cột chưa có — không xoá / đổi kiểu cột có dữ liệu.
Gọi ở: main._init_db (server), worker (trước khi đọc bảng pipeline bằng model mới — model có cột
mà DB chưa có thì mọi SELECT đều lỗi). `missing_pipeline_columns` (server, sau ensure_pipeline_schema): cột model có
mà DB vẫn thiếu → cảnh báo kèm cách thêm cột; KHÔNG bao giờ gợi ý xoá bảng.
"""
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import SQLModel

import app.database.models  # noqa: F401  (đăng ký mọi model)

# bảng → {cột: kiểu SQL}. Thêm cột mới cho bảng đã có dữ liệu ở đây (bảng chưa tồn tại: create_all tạo đủ cột).
PIPELINE_COLUMNS = {
    "pipeline_runs": {                      # Admin đợt 1: hàng đợi chạy nền
        "requested_by": "UUID",
        "params": "JSONB",
        "cancel_requested": "BOOLEAN NOT NULL DEFAULT false",
        "progress": "JSONB",
        "queued_at": "TIMESTAMPTZ",
        "heartbeat_at": "TIMESTAMPTZ",
    },
    "crawler_staging": {                    # Admin đợt 2: text sửa tay + khoá; D1 (27/11/2026): tiêu đề của kho
        "title": "TEXT",
        "locked": "BOOLEAN NOT NULL DEFAULT false",
        "locked_by": "UUID",
        "locked_at": "TIMESTAMPTZ",
    },
    "crawler_urls": {                       # giai đoạn C (25/11/2026): danh sách URL chốt final_urls_*.jsonl
        "tier": "SMALLINT",
        "orphan": "BOOLEAN NOT NULL DEFAULT false",
        "source": "VARCHAR(20)",
    },
    "flight_promotions": {                  # Admin đợt 2: sửa tay + ẩn khuyến mãi
        "manual_overrides": "JSONB NOT NULL DEFAULT '{}'::jsonb",
        "hidden": "BOOLEAN NOT NULL DEFAULT false",
        "edited_by": "UUID",
        "edited_at": "TIMESTAMPTZ",
    },
}
NEW_TABLES = ("pipeline_runs", "pipeline_events", "pipeline_workers")
# bảng pipeline kho tri thức có dữ liệu thật (crawl / format tốn nhiều giờ) — đối chiếu cột model ↔ DB lúc khởi động
CHECKED_TABLES = ("crawler_urls", "crawler_staging", "flight_promotions")
# Kiểm cũ (đến 28/11/2026) coi "crawler_urls CÓ cột tier" là schema cũ → sau khi tier được thêm lại (giai đoạn C) cảnh
# báo nhầm mỗi lần khởi động, kèm lời khuyên chạy reset_tables (xoá bảng). Nay so đúng tập cột model đang dùng.
# lệnh backup nhắc kèm mọi gợi ý có thể đụng dữ liệu (cảnh báo schema ở đây, kế hoạch xoá của tools/reset_tables)
BACKUP_COMMAND = "docker exec flight_chatbot_v2 pg_dump -U postgres -d flight_chatbot -Fc -f <file>.dump"
MISSING_COLUMNS_HINT = ("Model có cột mà DB chưa có: {columns}. KHÔNG xoá bảng (dữ liệu thật). Cách sửa: backup trước "
                        f"({BACKUP_COMMAND}), rồi thêm cột vào schema_patches.PIPELINE_COLUMNS (ADD COLUMN) và khởi "
                        "động lại.")


def ensure_pipeline_schema(engine: Engine) -> None:
    """Tạo bảng mới (pipeline_events, pipeline_workers) + thêm cột còn thiếu ở PIPELINE_COLUMNS.

    Chỉ ALTER khi cột THẬT SỰ thiếu: ALTER TABLE luôn xin khoá độc quyền bảng, kể cả khi có IF NOT EXISTS —
    worker gọi hàm này mỗi lần khởi động, không muốn chờ khoá khi pipeline khác đang ghi."""
    SQLModel.metadata.create_all(engine, tables=[SQLModel.metadata.tables[name] for name in NEW_TABLES])
    with engine.begin() as conn:
        for table, columns in PIPELINE_COLUMNS.items():
            have = set(conn.execute(text("SELECT column_name FROM information_schema.columns "
                                         "WHERE table_name = :table"), {"table": table}).scalars())
            if not have:                    # bảng chưa có (DB mới) → create_all của server tạo đủ cột
                continue
            for column, definition in columns.items():
                if column not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_pipeline_runs_status ON pipeline_runs (status)"))


def missing_pipeline_columns(engine: Engine) -> dict[str, list[str]]:
    """{bảng: [cột model có mà DB thiếu]} của CHECKED_TABLES; bảng chưa tồn tại bỏ qua (create_all tạo đủ cột).
    Cột DB có mà model không có (cột cũ còn dữ liệu) không tính — không phải lỗi."""
    with engine.connect() as conn:
        db_columns = {table: set(conn.execute(text("SELECT column_name FROM information_schema.columns "
                                                   "WHERE table_name = :table"), {"table": table}).scalars())
                      for table in CHECKED_TABLES}
    model_columns = {table: [column.name for column in SQLModel.metadata.tables[table].columns]
                     for table in CHECKED_TABLES}
    return compare_columns(model_columns, db_columns)


def compare_columns(model_columns: dict[str, list[str]], db_columns: dict[str, set[str]]) -> dict[str, list[str]]:
    """Liệt kê cột model có mà bảng trong DB còn thiếu."""
    missing = {}
    for table, columns in model_columns.items():
        have = db_columns.get(table) or set()
        if not have:
            continue
        absent = [column for column in columns if column not in have]
        if absent:
            missing[table] = absent
    return missing


def missing_columns_message(missing: dict[str, list[str]]) -> str:
    """Câu cảnh báo liệt kê các cột còn thiếu."""
    listed = ", ".join(f"{table}.{column}" for table, columns in missing.items() for column in columns)
    return MISSING_COLUMNS_HINT.format(columns=listed)
