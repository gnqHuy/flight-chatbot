# Image backend FastAPI (target "api") và worker pipeline kho tri thức (target "worker").
# Build từ docker-compose.yml ở gốc repo:  docker compose --profile app build backend
#
# - Python 3.13 + torch 2.15.0 bản CUDA 13.4 — đúng phiên bản venv đang chạy (bánh xe torch đã kèm thư viện CUDA,
#   chỉ cần driver NVIDIA của máy chủ, Docker Desktop cấp qua runtime nvidia).
# - Phiên bản các gói khác chốt bằng requirements.lock.txt (pip freeze của venv) — requirements.txt chỉ ghi ">=".
# - KHÔNG đóng model HuggingFace / GGUF vào image: compose mount HF cache (HF_HUB_OFFLINE=1) và thư mục models.
# - KHÔNG copy .env vào image (.dockerignore): compose truyền biến môi trường lúc chạy.

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/root/.cache/huggingface

WORKDIR /app

# torch cài TRƯỚC từ kho bản CUDA: requirements.txt chỉ ghi torch>=2.5, pip sẽ giữ bản này
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cu134

COPY requirements.txt requirements.lock.txt ./
RUN pip install -r requirements.txt -c requirements.lock.txt

# Chromium (Playwright — fetch trang VJ / danh sách khuyến mãi) và PyMuPDF (OCR lọc ảnh; engine Tesseract nằm trong
# PyMuPDF, dữ liệu ngôn ngữ ở {KB_DIR}/tessdata). Từ 08/12/2026 cả image API cũng cần: backend tự bật worker làm tiến
# trình con khi admin bấm "Đồng bộ khuyến mãi" (data_pipeline/worker_launcher.py).
RUN pip install pymupdf -c requirements.lock.txt \
 && playwright install --with-deps chromium

COPY app ./app
COPY run_dev.py ./


# ── API: phục vụ chatbot + trang admin ─────────────────────────────────────────────────────────────────────────
FROM base AS api
EXPOSE 8000
# run_dev.py: trên Linux chạy asyncio.run thường (nhánh SelectorEventLoop chỉ dành cho Windows)
CMD ["python", "run_dev.py"]


# ── Worker thường trực (tuỳ chọn, profile pipeline) — mặc định backend tự bật worker khi có run ──────────
FROM base AS worker
CMD ["python", "-m", "app.services.data_pipeline", "worker"]
