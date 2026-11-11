"""
app/core/config.py
"""
import os

from dotenv import load_dotenv

load_dotenv()


def get_env(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.getenv(name)
    if value not in (None, ""):
        return value
    if required:
        raise ValueError(f"Thiếu biến môi trường bắt buộc '{name}' trong .env")
    return default


OPENAI_API_KEY = get_env("OPENAI_API_KEY", required=True)
CHAT_MODEL = get_env("CHAT_MODEL", default="gpt-4o-mini")
JUDGE_MODEL = get_env("JUDGE_MODEL", default="gpt-4o")
DUFFEL_ACCESS_TOKEN = get_env("DUFFEL_ACCESS_TOKEN", required=True)
SECRET_KEY = get_env("SECRET_KEY", required=True)

DATABASE_URL = get_env("DATABASE_URL") or get_env("BACKEND_DATABASE_URL", required=True)
# Checkpoint LangGraph dùng chung DB với app (giống bản cũ). Muốn tách DB riêng thì đặt CHECKPOINT_DATABASE_URL.
# (Không đọc BACKEND_CHECKPOINT_DATABASE_URL: biến này trong .env đang trỏ host Docker "backend_db".)
CHECKPOINT_DATABASE_URL = get_env("CHECKPOINT_DATABASE_URL", default=DATABASE_URL)

ALGORITHM = get_env("ALGORITHM", default="HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(get_env("ACCESS_TOKEN_EXPIRE_MINUTES", default="60"))
