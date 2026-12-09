"""
app/ai_orchestrator/rag/embeddings.py — model embed (dense) + rerank cho RAG, mỗi model nạp 1 lần / tiến trình.

Dùng ở: kb_search (embed câu hỏi), retrieval (rerank), steps/indexer (embed chunk khi nạp Qdrant), main.py (warm-up).
Không đọc / ghi DB.

Thiết bị: EMBED_DEVICE / RERANK_DEVICE trong .env = auto | cuda | cpu (mặc định auto = cuda nếu torch thấy GPU).
Tách 2 biến để sau này embed câu hỏi ở CPU, nhường VRAM cho rerank + model extract local (llama-server).
GPU nạp fp16 (nửa VRAM, nhanh hơn; điểm lệch fp32 rất nhỏ), CPU giữ fp32.
Nạp lên GPU bị hết VRAM (vd server + worker cùng chạy = 2 bản model ≈ 4,6 GB > 4 GB của RTX 3050 Ti) → cảnh báo
và lùi về CPU fp32, không làm sập server / worker.

torch, sentence_transformers nặng (vài giây) → import trong hàm: module này bị import theo kb_search / indexer kể cả
khi không cần model (CLI, test mock).
"""
import asyncio
import contextlib
import ctypes
import gc
import logging
import os
import threading
import time

from app.core import config
from app.services.tracing import step_timer

logger = logging.getLogger(__name__)

EMBED_MODEL_NAME = os.getenv("EMBED_MODEL", "AITeamVN/Vietnamese_Embedding")
RERANK_MODEL_NAME = os.getenv("RERANK_MODEL", "AITeamVN/Vietnamese_Reranker")
EMBED_DIM = 1024
MAX_TOKENS = 1024                    # độ dài tối đa (token) của embed; rerank: config.RAG_RERANK_MAX_LEN
DEVICE_CHOICES = ("auto", "cuda", "cpu")
BYTES_PER_MB = 1024 * 1024

# câu chạy thử lúc khởi động: lần gọi đầu trên GPU còn khởi tạo kernel CUDA → làm trước, request đầu khỏi chậm
WARMUP_QUERY = "Hành lý xách tay được mang bao nhiêu kg?"
WARMUP_DOC = "Hành khách được mang 1 kiện hành lý xách tay tối đa 7 kg."

_models: dict[str, object] = {}
_load_lock = threading.Lock()        # 2 request đầu cùng lúc (2 thread) → vẫn chỉ nạp 1 lần
# mỗi lúc chỉ 1 lời gọi model chạy trên GPU. Vì sao (09/12/2026): embed + rerank + llama-server dùng chung RTX 3050 Ti
# 4 GB, lúc rảnh đã 3,73 GB; 2 lượt hỏi cùng lúc (2 hãng → 3 lô rerank song song) làm rerank 1,8 → 7,2 s và driver tràn
# sang RAM dùng chung. Chạy lần lượt: VRAM đỉnh = 1 lô, tổng thời gian gần như không đổi (GPU vốn xử lý lần lượt).
# Model ở CPU không cần khoá (nhiều thread chạy song song thật).
_gpu_lock = threading.Lock()


def get_embedder():
    """Model embedding, nạp lần đầu khi cần."""
    return _get_model("embed", _build_embedder, "EMBED_DEVICE")


def get_reranker():
    """Model rerank, nạp lần đầu khi cần."""
    return _get_model("rerank", _build_reranker, "RERANK_DEVICE")


def embed_documents(texts: list[str], batch_size: int = 16) -> list[list[float]]:
    """Vector đã chuẩn hoá của danh sách văn bản."""
    vecs = get_embedder().encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                 show_progress_bar=len(texts) > 200)
    return vecs.tolist()


async def aembed_query(text: str) -> list[float]:
    """Encode trong thread pool để không chặn event loop (kể cả lần đầu phải nạp model)."""
    with step_timer.timed("embed"):
        vec = await asyncio.to_thread(_encode_query, text)
    return vec.tolist()


async def arerank(query: str, docs: list[str], top_k: int) -> list[tuple[int, float]]:
    """Trả về [(index_trong_docs, score)] đã sắp xếp giảm dần."""
    if not docs:
        return []
    with step_timer.timed("rerank", items=len(docs)):
        scores = await asyncio.to_thread(_predict_scores, query, docs)
    ranked = sorted(enumerate(scores), key=lambda x: float(x[1]), reverse=True)
    return [(i, float(s)) for i, s in ranked[:top_k]]


def warm_up() -> None:
    """Nạp 2 model + chạy thử 1 câu embed và 1 cặp rerank, log thiết bị / thời gian / VRAM."""
    started = time.perf_counter()
    _encode_query(WARMUP_QUERY)
    _predict_scores(WARMUP_QUERY, [WARMUP_DOC])
    seconds = time.perf_counter() - started
    logger.info("RAG models ready: embed on %s (%s), rerank on %s (%s) in %.1f s, VRAM %d MB",
                get_embedder().device.type, _model_dtype(get_embedder()), get_reranker().device.type,
                _model_dtype(get_reranker()), seconds, vram_mb())
    _release_host_memory()


def resolve_device(env_name: str) -> str:
    """Giá trị biến .env (auto | cuda | cpu) → "cuda" / "cpu"."""
    import torch  # nặng — xem docstring đầu file

    choice = (os.getenv(env_name) or "auto").strip().lower()
    if choice not in DEVICE_CHOICES:
        logger.warning("%s=%s không hợp lệ (auto | cuda | cpu) → dùng auto", env_name, choice)
        choice = "auto"
    if choice == "cpu":
        return "cpu"
    if torch.cuda.is_available():
        return "cuda"
    if choice == "cuda":
        logger.warning("%s=cuda nhưng torch không thấy GPU (cài nhầm bản torch CPU?) → dùng CPU", env_name)
    return "cpu"


def vram_mb() -> int:
    """VRAM tiến trình đang giữ (bộ nhớ đệm của torch, gần với số nvidia-smi); chưa dùng GPU → 0."""
    import torch  # nặng — xem docstring đầu file

    if not torch.cuda.is_available() or not torch.cuda.is_initialized():
        return 0
    return round(torch.cuda.memory_reserved() / BYTES_PER_MB)


def _encode_query(text: str):
    """Vector đã chuẩn hoá của câu truy vấn."""
    embedder = get_embedder()
    with _gpu_turn(embedder):
        return embedder.encode(text, normalize_embeddings=True)


def _predict_scores(query: str, docs: list[str]):
    """Điểm rerank của từng cặp câu hỏi – đoạn văn."""
    reranker = get_reranker()
    pairs = [(query, doc) for doc in docs]
    with _gpu_turn(reranker):
        return reranker.predict(pairs, batch_size=config.RAG_RERANK_BATCH)


def _gpu_turn(model):
    """Khoá _gpu_lock nếu model ở GPU, model CPU → không khoá (xem lý do ở _gpu_lock)."""
    if model.device.type == "cuda":
        return _gpu_lock
    return contextlib.nullcontext()


def _get_model(kind: str, build, device_env: str):
    """Lấy model đã nạp hoặc nạp mới (một lần, có khoá)."""
    model = _models.get(kind)
    if model is not None:
        return model
    with _load_lock:
        if kind not in _models:
            _models[kind] = _load(kind, build, resolve_device(device_env))
        return _models[kind]


def _load(kind: str, build, device: str):
    """GPU fp16; hết VRAM khi nạp → dọn phần đã cấp phát, nạp lại CPU fp32."""
    import torch  # nặng — xem docstring đầu file

    if device == "cuda":
        try:
            return build("cuda", torch.float16)
        except RuntimeError as error:          # torch.cuda.OutOfMemoryError là RuntimeError
            if not _is_out_of_memory(error):
                raise
            logger.warning("Hết VRAM khi nạp model %s lên GPU (tiến trình khác — server / worker / Ollama — đang "
                           "giữ GPU?) → dùng CPU fp32, chậm hơn", kind)
            gc.collect()
            torch.cuda.empty_cache()
    return build("cpu", torch.float32)


def _release_host_memory() -> None:
    """Trả RAM đã giải phóng về hệ điều hành sau khi nạp model (chỉ Linux / glibc — container Docker).

    Vì sao (09/12/2026): thư viện đọc trọng số fp16 vào RAM rồi mới chuyển lên GPU; phần RAM đó Python đã giải phóng
    nhưng glibc vẫn giữ trong heap (tensor nhỏ hơn ngưỡng mmap) → tiến trình backend giữ ~2,5 GB "anon" dù cả 2 model
    đã ở GPU, chiếm RAM 6 GB của WSL và bị đẩy ra swap. malloc_trim(0) trả phần heap trống đó lại.
    """
    try:
        libc = ctypes.CDLL("libc.so.6")
    except OSError:                    # Windows / không phải glibc → không có gì để trả
        return
    before_mb = _rss_mb()
    gc.collect()
    libc.malloc_trim(0)
    logger.info("Trả RAM sau khi nạp model: RSS %d → %d MB", before_mb, _rss_mb())


def _rss_mb() -> int:
    """RAM thật (VmRSS) của tiến trình, đọc /proc (Linux); không đọc được → 0."""
    try:
        with open("/proc/self/status", encoding="ascii") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def _model_dtype(model) -> str:
    """dtype tham số của model đã nạp ('float16' trên GPU, 'float32' trên CPU) — log để xác nhận fp16 thật sự áp
    dụng (model_kwargs dtype bị thư viện bỏ qua thì không báo lỗi)."""
    try:
        return str(next(model.parameters()).dtype).removeprefix("torch.")
    except (AttributeError, StopIteration, TypeError):
        return "?"


def _is_out_of_memory(error: RuntimeError) -> bool:
    """Lỗi có phải do hết bộ nhớ GPU không."""
    import torch  # nặng — xem docstring đầu file

    return isinstance(error, torch.cuda.OutOfMemoryError) or "out of memory" in str(error).lower()


def _build_embedder(device: str, dtype):
    """Nạp model embedding lên thiết bị chỉ định."""
    from sentence_transformers import SentenceTransformer
    logger.info("Loading embedding model %s on %s ...", EMBED_MODEL_NAME, device)
    model = SentenceTransformer(EMBED_MODEL_NAME, device=device, model_kwargs={"dtype": dtype})
    model.max_seq_length = MAX_TOKENS
    return model


def _build_reranker(device: str, dtype):
    """Nạp model rerank lên thiết bị chỉ định."""
    import torch  # nặng — xem docstring đầu file
    from sentence_transformers import CrossEncoder
    if device == "cuda" and not config.RAG_RERANK_FP16:     # RAG_RERANK_FP16=0 → GPU chạy fp32
        dtype = torch.float32
    logger.info("Loading reranker %s on %s (%s, max_length %d) ...", RERANK_MODEL_NAME, device, dtype,
                config.RAG_RERANK_MAX_LEN)
    return CrossEncoder(RERANK_MODEL_NAME, max_length=config.RAG_RERANK_MAX_LEN, device=device,
                        model_kwargs={"dtype": dtype})
