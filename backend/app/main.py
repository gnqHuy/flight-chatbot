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
from app.ai_orchestrator.llm import local_extract
from app.ai_orchestrator.rag import embeddings
from app.api.api import api_router
from app.database import models  # noqa: F401 — đăng ký toàn bộ model với SQLModel.metadata
from app.database.checkpointer import checkpointer_lifespan
from app.database.database import engine
from app.database.schema_patches import ensure_pipeline_schema

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("app")


def _init_db() -> None:
    with engine.begin() as conn:
        # Bảng pipeline kho tri thức đổi schema (đợt kb) — create_all KHÔNG sửa bảng đã có
        old_schema = conn.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_name='crawler_urls' AND column_name='tier' "
            "UNION SELECT 1 FROM information_schema.tables WHERE table_name='crawler_urls' AND NOT EXISTS ("
            "SELECT 1 FROM information_schema.columns WHERE table_name='crawler_urls' AND column_name='kind')"
        )).first()
    if old_schema:
        logger.warning("Bảng crawler_urls/crawler_staging/flight_promotions đang là schema CŨ. Chạy: "
                       "python -m app.services.data_pipeline.tools.reset_tables --yes  (xoá & tạo lại các bảng pipeline)")
    SQLModel.metadata.create_all(engine)  # tạo các bảng MỚI; TODO giai đoạn 2: chuyển sang Alembic
    ensure_pipeline_schema(engine)        # cột mới của bảng pipeline (admin: hàng đợi, khoá text, sửa khuyến mãi)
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
    # nạp sẵn model embed + rerank để câu hỏi đầu tiên không phải chờ nạp; lỗi (vd chưa tải được model) không chặn
    # server khởi động — model sẽ được nạp lại ở truy vấn đầu tiên
    try:
        embeddings.warm_up()
    except Exception:  # noqa: BLE001
        logger.exception("Không nạp sẵn được model RAG — sẽ nạp ở truy vấn đầu tiên")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(_init_db)
    await run_in_threadpool(_warm_up_rag_models)
    # EXTRACT_PROVIDER=llamacpp: client dùng chung + /health + warm-up; server chưa chạy chỉ cảnh báo (fallback từng lượt)
    await local_extract.startup()
    try:
        async with checkpointer_lifespan() as saver:
            app.state.flight_graph = build_flight_graph(saver)
            logger.info("Server sẵn sàng")
            yield
    finally:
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
