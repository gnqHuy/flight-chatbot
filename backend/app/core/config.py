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
DUFFEL_ACCESS_TOKEN = get_env("DUFFEL_ACCESS_TOKEN", required=True)
SECRET_KEY = get_env("SECRET_KEY", required=True)

DATABASE_URL = get_env("DATABASE_URL") or get_env("DATABASE_URL", required=True)
CHECKPOINT_DATABASE_URL = get_env("DATABASE_URLL", default=DATABASE_URL)

ALGORITHM = get_env("ALGORITHM", default="HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(get_env("ACCESS_TOKEN_EXPIRE_MINUTES", default="60"))