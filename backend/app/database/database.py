"""Engine SQLAlchemy dùng chung và dependency mở session DB cho từng request."""
from sqlmodel import SQLModel, create_engine, Session
from app.core.config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"options": "-csearch_path=public"},
    echo=False
)

def init_db():
    """Tạo các bảng chưa có trong DB."""
    SQLModel.metadata.create_all(engine)

def get_session():
    """Dependency FastAPI: mở một session DB cho mỗi request."""
    with Session(engine) as session:
        yield session
