"""
Worker chạy nền pipeline do admin xếp hàng — tiến trình RIÊNG, không chạy trong FastAPI:

    python -m app.services.data_pipeline worker            # chạy mãi, Ctrl+C để dừng
    python -m app.services.data_pipeline worker --once     # lấy tối đa 1 run rồi thoát

Vòng lặp: run QUEUED cũ nhất → RUNNING → pipeline.run_stage_list / run_promo (CÙNG hàm CLI `run` dùng, chỉ
dựng PipelineOptions từ pipeline_runs.params) → completed | failed | cancelled. Không có việc → ngủ vài giây.
Khởi động (và mỗi lần rảnh): run RUNNING mất heartbeat > 2 phút → FAILED ("worker bị dừng").
Nhịp sống của worker ghi ở pipeline_workers mỗi 10 s (trang admin: worker còn chạy không, đang chạy run nào).
Đọc / ghi: pipeline_runs, pipeline_workers (+ mọi bảng pipeline mà các bước ghi).
"""
import logging
import os
import socket
import time

from sqlalchemy import update
from sqlmodel import Session

from app.database.database import engine
from app.database.schema_patches import ensure_pipeline_schema
from app.database.models.pipeline_run import PipelineRun, PipelineWorker, RunStatus, utc_now
from app.services.data_pipeline import pipeline, run_control, run_queue

logger = logging.getLogger("kb.worker")

POLL_SECONDS = 5                 # hàng đợi trống → ngủ bấy nhiêu giây rồi hỏi lại


class Worker:
    def __init__(self, poll_seconds: float = POLL_SECONDS):
        self.poll_seconds = poll_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"
        self.current_run_id: str | None = None
        self._heartbeat = run_control.Heartbeat(self._beat)

    def run_forever(self, once: bool = False) -> int:
        """Vòng lặp chính. once=True: lấy tối đa 1 run (không có thì thoát ngay). Trả mã thoát."""
        ensure_pipeline_schema(engine)
        self._fail_stale_runs()
        self._register()
        self._heartbeat.start()
        logger.info("Worker %s sẵn sàng — chờ run trong hàng đợi (Ctrl+C để dừng)", self.worker_id)
        try:
            while True:
                status = self._run_next()
                if status == RunStatus.INTERRUPTED:          # Ctrl+C giữa lúc chạy: pipeline đã ghi trạng thái
                    break
                if once:
                    break
                if status is None:
                    self._fail_stale_runs()
                    time.sleep(self.poll_seconds)            # time.sleep: Ctrl+C trên Windows ngắt được ngay
        except KeyboardInterrupt:
            logger.info("Dừng worker (Ctrl+C)")
        finally:
            self._heartbeat.stop()
            self._unregister()
        return 0

    def _run_next(self) -> str | None:
        """Lấy và chạy 1 run. Hàng đợi trống → None; ngược lại trạng thái cuối của run."""
        with Session(engine) as session:
            run = run_queue.claim_next_run(session)
            if run is None:
                return None
            run_id, params = run.id, run.params or {}
            self.current_run_id = run_id
            logger.info("Bắt đầu run %s: %s", run_id, params)
            try:
                return self._execute(session, run_id, params)
            except Exception as e:  # noqa: BLE001 — lỗi trước khi pipeline nhận run (vd params hỏng)
                logger.exception("Run %s lỗi trước khi chạy", run_id)
                run_queue.mark_failed(session, run_id, run_control.short_traceback(e))
                return RunStatus.FAILED
            finally:
                self.current_run_id = None

    @staticmethod
    def _execute(session: Session, run_id: str, params: dict) -> str:
        opts = run_queue.options_from_params(params)
        if params.get("kind") == "promo":
            result = pipeline.run_promo(session, opts, run_id=run_id)
        else:
            result = pipeline.run_stage_list(session, params.get("stages") or [], opts, run_id=run_id)
        logger.info("Xong run %s: %s", run_id, result.status)
        return result.status

    def _fail_stale_runs(self) -> None:
        with Session(engine) as session:
            stale = run_queue.fail_stale_runs(session)
        if stale:
            logger.warning("Đánh dấu FAILED %d run mất heartbeat (worker bị dừng): %s", len(stale), ", ".join(stale))

    # ── nhịp sống worker (pipeline_workers) ──────────────────────────────────────────────────────────────────

    def _register(self) -> None:
        with Session(engine) as session:
            session.merge(PipelineWorker(id=self.worker_id))
            session.commit()

    def _beat(self) -> None:
        with engine.begin() as conn:
            conn.execute(update(PipelineWorker).where(PipelineWorker.id == self.worker_id)
                         .values(heartbeat_at=utc_now(), current_run_id=self.current_run_id))
            # run do worker chạy cũng được heartbeat bởi run_control.monitor_run; ghi thêm ở đây cho khoảng
            # trống giữa lúc lấy run khỏi hàng đợi và lúc pipeline bắt đầu monitor
            if self.current_run_id:
                conn.execute(update(PipelineRun).where(PipelineRun.id == self.current_run_id)
                             .values(heartbeat_at=utc_now()))

    def _unregister(self) -> None:
        try:
            with engine.begin() as conn:
                conn.execute(update(PipelineWorker).where(PipelineWorker.id == self.worker_id)
                             .values(stopped_at=utc_now(), current_run_id=None))
        except Exception as e:  # noqa: BLE001 — đang thoát, mất kết nối DB thì thôi
            logger.warning("Không ghi được trạng thái dừng của worker: %s", e)
