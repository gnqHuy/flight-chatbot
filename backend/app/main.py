"""
app/main.py — BẢN SỬA

Lỗi bản cũ:
  - create_all (sync, blocking) trong lifespan async; production nên dùng Alembic migration.
  - CORS hard-code IP máy cá nhân.
  - routes/flights.py đọc os.getenv("FLIGHT_MCP_URL").replace(...) lúc import → thiếu biến là app không khởi động.
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import SQLModel, text

from app.ai_orchestrator.graph.flight_graph import build_flight_graph
from app.ai_orchestrator.llm import extract_health, local_extract
from app.ai_orchestrator.rag import embeddings
from app.api.api import api_router
from app.database import models, schema_patches  # noqa: F401 — đăng ký toàn bộ model với SQLModel.metadata
from app.database.checkpointer import checkpointer_lifespan
from app.database.database import engine

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("app")


def _init_db() -> None:
    """Tạo bảng mới, thêm cột còn thiếu và cảnh báo nếu DB vẫn thiếu cột so với model."""
    SQLModel.metadata.create_all(engine)  # tạo các bảng MỚI; TODO giai đoạn 2: chuyển sang Alembic
    schema_patches.ensure_pipeline_schema(engine)  # cột mới của bảng pipeline (admin: hàng đợi, khoá text, sửa khuyến mãi)
    # sau khi đã thêm cột: model còn cột DB thiếu → cảnh báo (gợi ý backup + ADD COLUMN, không bao giờ xoá bảng)
    missing = schema_patches.missing_pipeline_columns(engine)
    if missing:
        logger.warning(schema_patches.missing_columns_message(missing))
    with engine.begin() as conn:
        # create_all không thêm cột vào bảng đã có → thêm tay cột role cho database đang chạy
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'user'"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_role ON users (role)"))
        conn.execute(text("ALTER TABLE messages ADD COLUMN IF NOT EXISTS ui_actions JSONB"))
        # ADMIN_EMAILS=a@x.com,b@y.com trong .env → các tài khoản này được nâng lên admin mỗi lần khởi động
        emails = [e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()]
        if emails:
            n = conn.execute(text("UPDATE users SET role = 'admin' WHERE lower(email) = ANY(:emails) AND role <> 'admin'"),
                             {"emails": emails}).rowcount
            if n:
                logger.info("Đã nâng %d tài khoản lên admin (ADMIN_EMAILS)", n)


def _warm_up_rag_models() -> None:
    """Nạp sẵn model embedding và rerank lúc khởi động server."""
    # nạp sẵn model embed + rerank để câu hỏi đầu tiên không phải chờ nạp; lỗi (vd chưa tải được model) không chặn
    # server khởi động — model sẽ được nạp lại ở truy vấn đầu tiên
    try:
        embeddings.warm_up()
    except Exception:  # noqa: BLE001
        logger.exception("Không nạp sẵn được model RAG — sẽ nạp ở truy vấn đầu tiên")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Vòng đời server: khởi tạo DB, model extract local, model RAG và checkpointer của LangGraph."""
    await run_in_threadpool(_init_db)
    # EXTRACT_PROVIDER=llamacpp: client dùng chung + /health + warm-up; server chưa chạy chỉ cảnh báo (fallback từng lượt)
    await local_extract.startup()
    try:
        # /health lỗi → log ERROR nổi bật; EXTRACT_REQUIRE_LOCAL=1 → raise TRƯỚC khi nạp model RAG (khỏi chờ 1–2 phút)
        await extract_health.startup_check()
        await run_in_threadpool(_warm_up_rag_models)
        extract_health.start_monitor()              # kiểm /health mỗi 30 s, log khi llama-server tắt / bật lại
        async with checkpointer_lifespan() as saver:
            app.state.flight_graph = build_flight_graph(saver)
            logger.info("Server sẵn sàng")
            yield
    finally:
        await extract_health.stop_monitor()
        await local_extract.shutdown()
    engine.dispose()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router, prefix="/api/v1")
