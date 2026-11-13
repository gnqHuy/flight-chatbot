"""
Điều phối pipeline kho tri thức: chạy 1 bước / cả luồng / luồng khuyến mãi, ghi 1 dòng pipeline_runs mỗi lần chạy.

    from app.services.data_pipeline.pipeline import PipelineOptions, run_stages, run_promo
    with Session(engine) as session:
        result = run_stages(session, "all", PipelineOptions(sample=9, until="extract"))
        result = run_promo(session, PipelineOptions(airlines=["VN"], pages=[...]))
        result = run_stage_list(session, ["chunk", "index"], opts, run_id=run.id)   # worker: run đã xếp hàng

Không in gì (chỉ log) — trả RunResult; CLI (__main__.py) lo in báo cáo (report.py).
Không truyền run_id (CLI) → tự tạo run RUNNING, từ chối (runs.RunBusyError) nếu đang có run khác.
Trong lúc chạy: log → pipeline_events, heartbeat, progress, huỷ giữa chừng — xem runs.py.
Mỗi bước chỉ xử lý URL đang ở trạng thái phù hợp → bị ngắt giữa chừng chạy lại đúng lệnh là đi tiếp.
Đọc / ghi: crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_runs (Postgres) + Qdrant.
"""
import asyncio
import logging
import random
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.pipeline_run import PipelineRun, RunStatus
from app.services.data_pipeline import runs
from app.services.data_pipeline.config import PIPELINE_CATEGORIES
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.promo import run as promo_flow   # gọi qua module: test thay promo_flow.prepare
from app.services.data_pipeline.runs import RunCancelled

logger = logging.getLogger("kb")

STAGES = ["import", "fetch", "extract", "format", "chunk", "index"]
PROMO_STAGES = STAGES[1:]          # run promo: tìm khuyến mãi (thay cho import) → fetch → … → index (promo/run.py)

# Ước tính chi phí ghi vào pipeline_runs: gpt-4o-mini ~0.15–0.6 USD/1M token (vào/ra) → lấy 0.3
LLM_USD_PER_MILLION_TOKENS = 0.3

__all__ = ["STAGES", "PROMO_STAGES", "PipelineOptions", "RunResult", "run_stages", "run_stage_list", "run_promo",
           "pick_sample"]


@dataclass
class RunResult:
    run_id: str
    status: str            # RunStatus: completed | failed | cancelled | interrupted
    stats: dict            # bước → thống kê của bước (+ "promo" khi chạy luồng khuyến mãi)


def run_stages(session: Session, stage: str, opts: PipelineOptions, run_id: str | None = None) -> RunResult:
    """stage: 1 bước trong STAGES (bỏ qua opts.until) hoặc "all" (import → … → opts.until)."""
    if stage == "all":
        return _execute(session, _stages_until(opts.until), opts, promo=False, run_id=run_id)
    return run_stage_list(session, [stage], opts, run_id=run_id)


def run_stage_list(session: Session, stages: list[str], opts: PipelineOptions, run_id: str | None = None) -> RunResult:
    """Chạy các bước được chọn (vd admin chọn chunk + index), luôn theo thứ tự STAGES dù truyền lộn xộn."""
    unknown = [stage for stage in stages if stage not in STAGES]
    if unknown or not stages:
        raise ValueError(f"bước không hợp lệ: {unknown or stages}")
    ordered = [stage for stage in STAGES if stage in stages]
    return _execute(session, ordered, opts, promo=False, run_id=run_id)


def run_promo(session: Session, opts: PipelineOptions, run_id: str | None = None) -> RunResult:
    """Luồng khuyến mãi (promo/run.py): đọc trang danh sách → thêm/tắt URL → tải lại → extract so hash → format …
    index chỉ bài mới / đổi → tắt bài hết hạn. Chỉ category promotion."""
    stages = [stage for stage in _stages_until(opts.until) if stage in PROMO_STAGES]
    return _execute(session, stages, replace(opts, categories={"promotion"}), promo=True, run_id=run_id)


def pick_sample(session: Session, opts: PipelineOptions) -> set[int]:
    """Chọn opts.sample URL chưa tải để chạy thử.

    1. Lấy URL đang bật (is_active), thuộc loại được xử lý (PIPELINE_CATEGORIES, hoặc chỉ opts.categories nếu có),
       chưa có HTML.
    2. Chia nhóm theo (hãng, loại); trong mỗi nhóm XÁO NGẪU NHIÊN (seed cố định → chạy lại ra cùng mẫu).
       Không lấy theo thứ tự id: URL đầu tiên của mỗi nhóm thường là trang mục lục (/diem-den, /destinations).
    3. Xoay vòng HÃNG trước, trong mỗi hãng xoay vòng LOẠI → mẫu nhỏ vẫn có đủ hãng và nhiều loại.
    """
    groups = _unfetched_urls_by_group(session, opts)
    _shuffle_each_group(groups, opts.seed)
    picked = _pick_round_robin(_groups_by_airline(groups), opts.airlines, opts.sample)
    for url_row in picked:
        logger.info("  [sample] %s %-13s %s", url_row.airline.code, url_row.category, url_row.url)
    return {url_row.id for url_row in picked}


# ── chạy các bước ─────────────────────────────────────────────────────────────────────────────────────────────

def _stages_until(until: str | None) -> list[str]:
    if not until:
        return STAGES
    return STAGES[: STAGES.index(until) + 1]


def _execute(session: Session, stages: list[str], opts: PipelineOptions, promo: bool,
             run_id: str | None = None) -> RunResult:
    """Nhận / tạo dòng pipeline_runs, chạy lần lượt các bước, ghi stage_stats sau mỗi bước;
    Ctrl+C / huỷ / lỗi → ghi trạng thái. Cả lần chạy nằm trong runs.monitor_run (event, heartbeat)."""
    opts = replace(opts)                       # pipeline tự điền only_ids → không sửa object của người gọi
    run = _start_run(session, stages, opts, promo, run_id)
    stats: dict = {}
    promo_run = None
    with runs.monitor_run(run.id):
        try:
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
                if stage == "fetch" and not promo and opts.sample:
                    opts.only_ids = pick_sample(session, opts)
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
            logger.warning("Đã dừng — chạy lại đúng lệnh để đi tiếp")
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


def _start_run(session: Session, stages: list[str], opts: PipelineOptions, promo: bool,
               run_id: str | None) -> PipelineRun:
    """Worker truyền run_id (đã chuyển RUNNING lúc lấy khỏi hàng đợi); CLI không truyền → tạo run mới,
    đang có run khác → runs.RunBusyError (CLI in thông báo, không chạy)."""
    if run_id is not None:
        run = session.get(PipelineRun, run_id)
        if run is None:
            raise ValueError(f"không có pipeline_runs.id = {run_id}")
        return run
    params = runs.params_from_options(stages, opts, promo, source="cli")
    return runs.start_direct_run(session, params)


def _prepare_promotions(session: Session, opts: PipelineOptions) -> "promo_flow.PromoRun":
    logger.info("━━━ PROMO: TÌM KHUYẾN MÃI TRÊN TRANG DANH SÁCH ━━━")
    return promo_flow.prepare(session, opts)


def _run_stage(stage: str, session: Session, opts: PipelineOptions, run_id: str) -> dict:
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
    run.finished_at = datetime.now(timezone.utc)
    fetch_stats = stats.get("fetch") or {}
    run.urls_crawled = fetch_stats.get("static", 0) + fetch_stats.get("browser", 0) + fetch_stats.get("pdf", 0)
    run.urls_ingested = (stats.get("index") or {}).get("pages", 0)
    run.llm_tokens_used = (stats.get("format") or {}).get("tokens", 0)
    run.llm_cost_usd = round(run.llm_tokens_used * LLM_USD_PER_MILLION_TOKENS / 1e6, 4)
    session.add(run)
    session.commit()


# ── chọn mẫu (pick_sample) ────────────────────────────────────────────────────────────────────────────────────

def _unfetched_urls_by_group(session: Session, opts: PipelineOptions) -> dict[tuple[str, str], list[CrawlerUrl]]:
    """(hãng, loại) → URL đang bật, đúng loại, chưa có HTML — theo thứ tự id."""
    query = (select(CrawlerUrl)
             .where(CrawlerUrl.is_active == True)  # noqa: E712
             .where(CrawlerUrl.category.in_(opts.categories or PIPELINE_CATEGORIES))
             .order_by(CrawlerUrl.id))
    groups: dict[tuple[str, str], list[CrawlerUrl]] = {}
    for url_row in session.exec(query).all():
        code = url_row.airline.code
        already_fetched = url_row.staging and url_row.staging.html_path
        if code in opts.airlines and not already_fetched:
            groups.setdefault((code, url_row.category), []).append(url_row)
    return groups


def _shuffle_each_group(groups: dict[tuple[str, str], list[CrawlerUrl]], seed: int) -> None:
    rnd = random.Random(seed)
    for url_rows in groups.values():
        rnd.shuffle(url_rows)


def _groups_by_airline(groups: dict[tuple[str, str], list[CrawlerUrl]]) -> dict[str, list[list[CrawlerUrl]]]:
    """hãng → danh sách nhóm (mỗi loại 1 nhóm), loại theo thứ tự chữ cái."""
    by_airline: dict[str, list[list[CrawlerUrl]]] = {}
    for (code, _category), url_rows in sorted(groups.items()):
        by_airline.setdefault(code, []).append(url_rows)
    return by_airline


def _pick_round_robin(by_airline: dict[str, list[list[CrawlerUrl]]], airlines: list[str],
                      n: int) -> list[CrawlerUrl]:
    """Mỗi vòng: lần lượt từng hãng (theo thứ tự airlines) lấy 1 URL từ loại kế tiếp của hãng đó."""
    picked: list[CrawlerUrl] = []
    turn = {code: 0 for code in by_airline}            # hãng → đã lấy bao nhiêu lượt (để xoay vòng loại)
    airlines_with_urls = [code for code in airlines if code in by_airline]
    while len(picked) < n and _any_left(by_airline):
        for code in airlines_with_urls:
            non_empty = [url_rows for url_rows in by_airline[code] if url_rows]
            if not non_empty or len(picked) >= n:
                continue
            group = non_empty[turn[code] % len(non_empty)]
            turn[code] += 1
            picked.append(group.pop(0))
    return picked


def _any_left(by_airline: dict[str, list[list[CrawlerUrl]]]) -> bool:
    return any(url_rows for groups in by_airline.values() for url_rows in groups)
