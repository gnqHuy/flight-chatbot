from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import SQLModel, text

from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.user import User
from app.database.models.conversation import Conversation
from app.database.models.message import Message
from app.database.models.pipeline_run import PipelineRun
from app.ai_orchestrator.graph.state import ChatState
from app.api.api import api_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("⏳ Đang kiểm tra Database và Vector Extension...")
    
    SQLModel.metadata.create_all(engine)
    
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
        conn.commit()
        
    print("✅ Server đã khởi động thành công và sẵn sàng nhận request.")
    # ----------------------------------------
    
    yield
    
    print("🛑 Server đang tắt...")

app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3001",
        "http://localhost:3000",
        "http://192.168.174.1:3000"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")