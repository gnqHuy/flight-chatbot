import os
import logging
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams
from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

# Cấu hình URL của Qdrant
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
COLLECTION_NAME = "flight_policies_vi"

# Khởi tạo Qdrant Client
qdrant_client = QdrantClient(url=QDRANT_URL)

# Khởi tạo mô hình Embedding tiếng Việt (BGE-M3 finetuned)
# Lần đầu tiên chạy, hệ thống sẽ tự động tải mô hình (~2GB) từ HuggingFace về cache.
try:
    logger.info("Đang tải mô hình AITeamVN/Vietnamese_Embedding...")
    embedding_model = SentenceTransformer("AITeamVN/Vietnamese_Embedding")
    embedding_model.max_seq_length = 2048 # Tối ưu cho văn bản dài
    logger.info("Tải mô hình Embedding thành công!")
except Exception as e:
    logger.error(f"Lỗi khởi tạo Embedding Model: {e}")
    embedding_model = None

def init_qdrant_collection():
    """Tạo Collection nếu chưa tồn tại"""
    if not qdrant_client.collection_exists(COLLECTION_NAME):
        qdrant_client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=1024, # Output Dimensionality của model AITeamVN/Vietnamese_Embedding
                distance=Distance.DOT # Model card recommend Dot Product
            )
        )
        logger.info(f"Đã tạo Qdrant collection: {COLLECTION_NAME}")

# Gọi hàm khởi tạo khi module được import
init_qdrant_collection()