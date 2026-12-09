"""
Điều phối pipeline kho tri thức: chạy các bước / luồng khuyến mãi của 1 run admin đã xếp hàng, ghi kết quả vào
dòng pipeline_runs. Chỉ worker gọi (runs.Worker):

    result = run_stage_list(session, ["chunk", "index"], opts, run_id=run.id)
    result = run_promo(session, opts, run_id=run.id)

Không in gì (chỉ log → pipeline_events, xem trên trang admin) — trả RunResult.
Trong lúc chạy: log → pipeline_events, heartbeat, progress, huỷ giữa chừng — xem runs.py.
Mỗi bước chỉ xử lý URL đang ở trạng thái phù hợp → bị ngắt giữa chừng chạy lại đúng tham số là đi tiếp.
Đọc / ghi: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_runs (Postgres) + Qdrant.
"""
import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlmodel import Session

import app.database.models  # noqa: F401
from app.database.models.pipeline_run import PipelineRun, RunStatus
from app.services.data_pipeline import runs
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.promo import run as promo_flow   # gọi qua module: test thay promo_flow.prepare
from app.services.data_pipeline.runs import RunCancelled

logger = logging.getLogger("kb")

STAGES = ["import", "fetch", "extract", "format", "chunk", "index"]
PROMO_STAGES = STAGES[1:]          # run promo: tìm khuyến mãi (thay cho import) → fetch → … → index (promo/run.py)
# chốt kho v2 (refuse_v2_page_chunking): tên collection kho v2 (alias airline_kb_vi_v2 → airline_kb_vi_v2_b) và các bước
# của worker còn ghi định dạng v1
V2_COLLECTION_PREFIX = "airline_kb_vi_v2"
GUARDED_STAGES = {"chunk", "index"}
PROMO_CATEGORY = "promotion"

# Ước tính chi phí ghi vào pipeline_runs (chỉ có TỔNG token): gpt-5.6-luna 0,20 / 1,20 USD/1M token (vào/ra), format
# ~77 % token là đầu vào (d2_full 27/11/2026: 5,71 M vào / 7,43 M tổng) → 0,20 × 0,77 + 1,20 × 0,23 ≈ 0,43
# (đợt đó: 7,43 M × 0,43 ≈ 3,19 USD, chi phí thật 3,20 USD)
LLM_USD_PER_MILLION_TOKENS = 0.43

__all__ = ["STAGES", "PROMO_STAGES", "PipelineOptions", "RunResult", "run_stage_list", "run_promo"]


@dataclass
class RunResult:
    """Kết quả một lần chạy: trạng thái và thống kê từng bước."""
    run_id: str
    status: str            # RunStatus: completed | failed | cancelled | interrupted
    stats: dict            # bước → thống kê của bước (+ "promo" khi chạy luồng khuyến mãi)


def run_stage_list(session: Session, stages: list[str], opts: PipelineOptions, run_id: str) -> RunResult:
    """Chạy các bước được chọn (vd admin chọn chunk + index), luôn theo thứ tự STAGES dù truyền lộn xộn."""
    unknown = [stage for stage in stages if stage not in STAGES]
    if unknown or not stages:
        raise ValueError(f"bước không hợp lệ: {unknown or stages}")
    ordered = [stage for stage in STAGES if stage in stages]
    return _execute(session, ordered, opts, promo=False, run_id=run_id)


def run_promo(session: Session, opts: PipelineOptions, run_id: str) -> RunResult:
    """Luồng khuyến mãi (promo/run.py): đọc trang danh sách → thêm/tắt URL → tải lại → extract so hash → format …
    index chỉ bài mới / đổi → tắt bài hết hạn. Chỉ category promotion."""
    return _execute(session, PROMO_STAGES, replace(opts, categories={"promotion"}), promo=True, run_id=run_id)


# ── chạy các bước ─────────────────────────────────────────────────────────────────────────────────────────────

def _execute(session: Session, stages: list[str], opts: PipelineOptions, promo: bool, run_id: str) -> RunResult:
    """Nhận dòng pipeline_runs (worker đã chuyển RUNNING), chạy lần lượt các bước, ghi stage_stats sau mỗi bước;
    Ctrl+C / huỷ / lỗi → ghi trạng thái. Cả lần chạy nằm trong runs.monitor_run (event, heartbeat)."""
    run = _get_run(session, run_id)
    stats: dict = {}
    promo_run = None
    with runs.monitor_run(run.id):
        try:
            refuse_v2_page_chunking(stages, opts)
            if promo:
                runs.enter_stage(run.id, "promo")
                promo_run = _prepare_promotions(session, opts)
                stats["promo"] = promo_run.stats()
                run.pipeline_type = "promo"
                # commit NGAY: để dở, lần đọc run.id kế tiếp tự flush UPDATE pipeline_runs → session giữ khoá dòng
                # run, rồi enter_stage (kết nối riêng) ghi progress vào đúng dòng đó → chờ nhau mãi (treo 11/2026)
                _save_progress(session, run, stats)
            for stage in stages:
                runs.raise_if_cancelled(run.id)
                logger.info("━━━ %s ━━━", stage.upper())
                runs.enter_stage(run.id, stage)
                stage_opts = promo_flow.options_for(stage, opts, promo_run) if promo_run else opts
                stats[stage] = _run_stage(stage, session, stage_opts, run.id)
                if promo_run:
                    promo_flow.after_stage(stage, session, promo_run)
                    stats["promo"] = promo_run.stats()
                _save_progress(session, run, stats)
            if promo_run:
                stats["promo"] = promo_flow.finish(session, promo_run)
            run.status = RunStatus.DONE
        except KeyboardInterrupt:
            run.status, run.error_message = RunStatus.INTERRUPTED, "Ctrl+C"
            logger.warning("Worker bị dừng (Ctrl+C) — xếp hàng lại trên trang admin để đi tiếp")
        except RunCancelled as e:
            # các bước chỉ dừng ở ranh giới lô (đã commit) → rollback chỉ bỏ phần dở dang, nếu có
            session.rollback()
            run.status, run.error_message = RunStatus.CANCELLED, str(e)
            logger.warning("Đã huỷ theo yêu cầu — phần đã xong được giữ, chạy lại để đi tiếp")
        except Exception as e:  # noqa: BLE001
            session.rollback()
            run.status, run.error_message = RunStatus.FAILED, runs.short_traceback(e)
            logger.exception("Pipeline lỗi")
        finally:
            _finish_run(session, run, stats)
            logger.info("Kết thúc lần chạy %s: %s", run.id, run.status)
    return RunResult(run_id=str(run.id), status=run.status, stats=stats)


class V2KbGuardError(RuntimeError):
    """Run chunk / index trang không phải khuyến mãi khi chatbot trỏ kho v2."""


def refuse_v2_page_chunking(stages: list[str], opts: PipelineOptions) -> None:
    """Kho v2 (KB_COLLECTION bắt đầu bằng V2_COLLECTION_PREFIX) chỉ dựng bằng chunk_v6 / E2 / E4 (scripts/knowledge_base/12…15):
    chunker / indexer của worker vẫn là định dạng v1 (kb_chunks, payload cũ) → chunk / index trang chính sách sẽ trộn
    point v1 vào v2. Từ chối trước khi chạy bước nào. Run chỉ khuyến mãi (categories == {"promotion"}) vẫn chạy —
    luồng khuyến mãi chưa có bản v2, point khuyến mãi định dạng v1 là đúng ý (duyệt 28/11/2026)."""
    # import trong hàm: qdrant_store đọc KB_COLLECTION lúc import — giữ pipeline import nhẹ như trước
    from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME

    touches_index = any(stage in GUARDED_STAGES for stage in stages)
    promo_only = opts.categories is not None and set(opts.categories) == {PROMO_CATEGORY}
    if COLLECTION_NAME.startswith(V2_COLLECTION_PREFIX) and touches_index and not promo_only:
        raise V2KbGuardError(
            f"Kho v2 chỉ dựng bằng chunk_v6 / E2 / E4 (KB_COLLECTION={COLLECTION_NAME}): worker không chạy bước "
            f"chunk / index cho trang không phải khuyến mãi. Chạy lại với chỉ category promotion, hoặc dùng "
            f"scripts/knowledge_base/12_chunk_documents → 13_add_chunk_context → 14_deduplicate_chunks "
            f"→ 15_index_qdrant.")


def _get_run(session: Session, run_id: str) -> PipelineRun:
    """Lấy lần chạy theo id hoặc báo lỗi."""
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise ValueError(f"không có pipeline_runs.id = {run_id}")
    return run


def _prepare_promotions(session: Session, opts: PipelineOptions) -> "promo_flow.PromoRun":
    """Tìm khuyến mãi trên trang danh sách và đồng bộ URL trước các bước."""
    logger.info("━━━ PROMO: TÌM KHUYẾN MÃI TRÊN TRANG DANH SÁCH ━━━")
    return promo_flow.prepare(session, opts)


def _run_stage(stage: str, session: Session, opts: PipelineOptions, run_id: str) -> dict:
    """Chạy một bước pipeline và trả thống kê của bước."""
    # import trong hàm: chạy 1 bước không phải nạp thư viện của bước khác (LLM, Qdrant, Playwright…)
    if stage == "import":
        from app.services.data_pipeline.steps.importer import import_categories
        return import_categories(session, opts)
    if stage == "fetch":
        from app.services.data_pipeline.steps.fetcher import Fetcher
        return asyncio.run(Fetcher(session, opts, run_id).run())
    if stage == "extract":
        from app.services.data_pipeline.steps.extractor import Extractor
        return Extractor(session, opts, run_id).run()
    if stage == "format":
        from app.services.data_pipeline.steps.formatter import Formatter
        return asyncio.run(Formatter(session, opts, run_id).run())
    if stage == "chunk":
        from app.services.data_pipeline.steps.chunker import Chunker
        return Chunker(session, opts, run_id).run()
    if stage == "index":
        from app.services.data_pipeline.steps.indexer import Indexer
        return Indexer(session, opts, run_id).run()
    raise ValueError(stage)


def _save_progress(session: Session, run: PipelineRun, stats: dict) -> None:
    """Ghi thống kê sau MỖI bước → bị ngắt giữa chừng vẫn thấy các bước đã xong trong pipeline_runs."""
    run.stage_stats = dict(stats)
    session.add(run)
    session.commit()


def _finish_run(session: Session, run: PipelineRun, stats: dict) -> None:
    """Giờ kết thúc + tổng số URL tải / trang nạp / token LLM / chi phí ước tính."""
    # ghi lại stage_stats: promo_flow.finish (tắt bài hết hạn, cộng token) chạy SAU lần _save_progress cuối → trước
    # 08/12/2026 báo cáo luôn ghi "Tắt (hết hạn): 0", "Token format: 0" dù đã tắt / đã format
    run.stage_stats = dict(stats)
    run.finished_at = datetime.now(timezone.utc)
    fetch_stats = stats.get("fetch") or {}
    run.urls_crawled = fetch_stats.get("static", 0) + fetch_stats.get("browser", 0) + fetch_stats.get("pdf", 0)
    run.urls_ingested = (stats.get("index") or {}).get("pages", 0)
    run.llm_tokens_used = (stats.get("format") or {}).get("tokens", 0)
    run.llm_cost_usd = round(run.llm_tokens_used * LLM_USD_PER_MILLION_TOKENS / 1e6, 4)
    session.add(run)
    session.commit()
