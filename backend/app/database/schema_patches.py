"""
Thêm bảng / cột mới cho DB đang chạy (không có Alembic; create_all KHÔNG sửa bảng đã có).

CHỈ tạo bảng chưa có + ADD COLUMN cột chưa có — không xoá / đổi kiểu cột có dữ liệu.
Gọi ở: main._init_db (server), worker (trước khi đọc bảng pipeline bằng model mới — model có cột
mà DB chưa có thì mọi SELECT đều lỗi).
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
