"""
Tự bật worker khi admin xếp run (đồng bộ khuyến mãi, chạy lại URL khuyến mãi, chunk lại sau khi sửa khuyến mãi).

Không có worker chạy thường trực / định kỳ (08/12/2026): route admin xếp run xong gọi ensure_worker → chưa có worker
sống thì chạy `python -m app.services.data_pipeline worker --until-empty` thành TIẾN TRÌNH CON riêng: Playwright cần
event loop khác backend, job nặng không làm chậm API chat. Worker chạy hết hàng đợi rồi thoát — log / tiến độ vẫn ghi
pipeline_events như worker bật tay. Backend tắt giữa chừng → tiến trình con chết theo → run mất heartbeat → failed
(runs.fail_stale_runs).
Đọc pipeline_workers (worker còn sống?). Không ghi DB.
"""
import logging
import os
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlmodel import Session

from app.services.data_pipeline import runs

logger = logging.getLogger(__name__)

AUTOSTART_ENV = "PIPELINE_AUTOSTART_WORKER"              # .env: 0 = quay về bật worker bằng tay
# Worker nạp model embedding RIÊNG ở bước index. Backend để embedding trên CPU (fp32 ~2,2 GB RAM) → thêm 1 bản CPU nữa
# sát trần RAM của WSL (5,8 GB, đo 08/12/2026: các container đang dùng ~3 GB). "auto" = GPU fp16 ~1,1 GB VRAM (còn
# trống ~1,4 GB), hết VRAM thì rag/embeddings tự chuyển CPU.
WORKER_EMBED_DEVICE_ENV = "PIPELINE_WORKER_EMBED_DEVICE"
DEFAULT_WORKER_EMBED_DEVICE = "auto"
BACKEND_DIR = Path(__file__).resolve().parents[3]          # thư mục chứa app/ — cwd của tiến trình con
WORKER_COMMAND = [sys.executable, "-m", "app.services.data_pipeline", "worker", "--until-empty"]

_process: subprocess.Popen | None = None                  # worker do chính backend này bật gần nhất
_lock = threading.Lock()                                  # 2 request xếp run cùng lúc → chỉ bật 1 worker


@dataclass
class LaunchResult:
    """Kết quả ensure_worker — trả kèm response xếp run để giao diện báo cho admin."""
    started: bool
    reason: str

    def as_dict(self) -> dict:
        """Dạng dict cho response JSON."""
        return asdict(self)


def autostart_enabled() -> bool:
    """Có tự bật worker không (.env PIPELINE_AUTOSTART_WORKER, mặc định bật). Đọc lúc gọi: .env nạp sau import."""
    return os.getenv(AUTOSTART_ENV, "1") != "0"


def ensure_worker(session: Session) -> LaunchResult:
    """Chưa có worker sống → bật 1 worker chạy hết hàng đợi. Lỗi khi bật KHÔNG làm hỏng request: run vẫn nằm trong
    hàng đợi, admin bật worker bằng tay được."""
    global _process
    if not autostart_enabled():
        return LaunchResult(False, f"Tự bật worker đang tắt ({AUTOSTART_ENV}=0) — bật worker bằng tay")
    with _lock:
        if _process is not None and _process.poll() is None:
            return LaunchResult(False, "Worker tự bật trước đó vẫn đang chạy — sẽ lấy run này")
        if runs.worker_alive(runs.latest_worker(session)):
            return LaunchResult(False, "Đã có worker đang chạy — sẽ lấy run này")
        try:
            _process = _spawn_worker()
        except OSError as error:
            logger.exception("Không bật được worker")
            return LaunchResult(False, f"Không bật được worker ({error}) — bật bằng tay")
    logger.info("Đã tự bật worker (pid %s) để chạy hàng đợi pipeline", _process.pid)
    return LaunchResult(True, f"Đã bật worker (pid {_process.pid})")


def worker_env() -> dict:
    """Biến môi trường của worker: như backend, riêng EMBED_DEVICE theo PIPELINE_WORKER_EMBED_DEVICE (mặc định auto)."""
    return {**os.environ, "EMBED_DEVICE": os.getenv(WORKER_EMBED_DEVICE_ENV, DEFAULT_WORKER_EMBED_DEVICE)}


def _spawn_worker() -> subprocess.Popen:
    """Chạy worker --until-empty bằng chính Python của backend; stdout / stderr chung với backend (docker logs)."""
    return subprocess.Popen(WORKER_COMMAND, cwd=BACKEND_DIR, env=worker_env())
