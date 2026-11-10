"""
Điều phối pipeline kho tri thức: chạy 1 bước / cả luồng / luồng khuyến mãi, ghi pipeline_runs.

    from app.services.data_pipeline.pipeline import PipelineOptions, run_stages, run_promo
    with Session(engine) as s:
        res = run_stages(s, "all", PipelineOptions(sample=9, until="extract"))
        res = run_promo(s, PipelineOptions(airlines=["VN"], pages=[...]))

Không in gì (chỉ log) — trả RunResult; CLI (cli.py) lo in báo cáo.
Mỗi bước chỉ xử lý URL đang ở trạng thái phù hợp → bị ngắt giữa chừng chạy lại đúng lệnh là đi tiếp.
Kết quả mỗi bước nằm trong DB (crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_runs) + Qdrant.
"""
import asyncio
import logging
import random
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.pipeline_run import PipelineRun
from app.services.data_pipeline.config import PIPELINE_CATEGORIES
from app.services.data_pipeline.options import PipelineOptions

logger = logging.getLogger("kb")
STAGES = ["import", "fetch", "extract", "format", "chunk", "index"]
PROMO_STAGES = STAGES[1:]          # run promo: tìm link khuyến mãi (thay cho import) → fetch → … → index

__all__ = ["STAGES", "PROMO_STAGES", "PipelineOptions", "RunResult", "run_stages", "run_promo", "pick_sample"]


@dataclass
class RunResult:
    run_id: str
    status: str            # completed | failed | interrupted
    stats: dict


def _run_one(stage: str, s: Session, opts: PipelineOptions, run_id: str) -> dict:
    # import trong hàm: chạy 1 bước không phải nạp thư viện của bước khác (LLM, Qdrant, Playwright…)
    if stage == "import":
        from app.services.data_pipeline.steps.importer import import_categories
        return import_categories(s, opts)
    if stage == "fetch":
        from app.services.data_pipeline.steps.fetcher import Fetcher
        return asyncio.run(Fetcher(s, opts, run_id).run())
    if stage == "extract":
        from app.services.data_pipeline.steps.extractor import Extractor
        return Extractor(s, opts, run_id).run()
    if stage == "format":
        from app.services.data_pipeline.steps.formatter import Formatter
        return asyncio.run(Formatter(s, opts, run_id).run())
    if stage == "chunk":
        from app.services.data_pipeline.steps.chunker import Chunker
        return Chunker(s, opts, run_id).run()
    if stage == "index":
        from app.services.data_pipeline.steps.indexer import Indexer
        return Indexer(s, opts, run_id).run()
    raise ValueError(stage)


def pick_sample(s: Session, opts: PipelineOptions) -> set[int]:
    """Chọn opts.sample URL chưa tải để chạy thử.

    1. Lấy URL đang bật (is_active), thuộc loại được xử lý (PIPELINE_CATEGORIES, hoặc chỉ opts.categories nếu có),
       chưa có HTML.
    2. Chia nhóm theo (hãng, loại); trong mỗi nhóm XÁO NGẪU NHIÊN (seed cố định → chạy lại ra cùng mẫu).
       Không lấy theo thứ tự id: URL đầu tiên của mỗi nhóm thường là trang mục lục (/diem-den, /destinations).
    3. Xoay vòng HÃNG trước, trong mỗi hãng xoay vòng LOẠI → mẫu nhỏ vẫn có đủ hãng và nhiều loại.
    """
    codes, n = opts.airlines, opts.sample
    rnd = random.Random(opts.seed)
    groups: dict[tuple, list[CrawlerUrl]] = {}
    for u in s.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)  # noqa: E712
                    .where(CrawlerUrl.category.in_(opts.categories or PIPELINE_CATEGORIES))
                    .order_by(CrawlerUrl.id)).all():
        if u.airline.code in codes and not (u.staging and u.staging.html_path):
            groups.setdefault((u.airline.code, u.category), []).append(u)
    for v in groups.values():
        rnd.shuffle(v)
    by_airline: dict[str, list[list[CrawlerUrl]]] = {}
    for (code, _category), us in sorted(groups.items()):
        by_airline.setdefault(code, []).append(us)
    cursor = {code: 0 for code in by_airline}
    picked: list[CrawlerUrl] = []
    while len(picked) < n and any(any(g) for gs in by_airline.values() for g in gs):
        for code in [c for c in codes if c in by_airline]:
            gs = [g for g in by_airline[code] if g]
            if not gs or len(picked) >= n:
                continue
            g = gs[cursor[code] % len(gs)]
            cursor[code] += 1
            picked.append(g.pop(0))
    for u in picked:
        logger.info("  [sample] %s %-13s %s", u.airline.code, u.category, u.url)
    return {u.id for u in picked}


def _stages_until(until: str | None) -> list[str]:
    return STAGES[: STAGES.index(until) + 1] if until else STAGES


def _execute(s: Session, stages: list[str], opts: PipelineOptions, promo: bool) -> RunResult:
    """Tạo dòng pipeline_runs, chạy lần lượt các bước, ghi stage_stats sau mỗi bước; Ctrl+C / lỗi → ghi trạng thái."""
    opts = replace(opts)                       # pipeline tự điền only_ids → không sửa object của người gọi
    run = PipelineRun(pipeline_type="kb_build", status="running")
    s.add(run)
    s.commit()
    stats: dict = {}
    try:
        if promo:
            logger.info("━━━ PROMO: TÌM LINK TỪ TRANG DANH SÁCH KHUYẾN MÃI ━━━")
            from app.services.data_pipeline.discovery import promo_lists   # gọi qua module: test thay acollect
            opts.only_ids, stats["promo"] = promo_lists.sync_to_db(
                s, asyncio.run(promo_lists.acollect(opts.airlines, pages=opts.pages)), deactivate=not opts.pages)
            run.pipeline_type = "promo"
        for stage in stages:
            logger.info("━━━ %s ━━━", stage.upper())
            if stage == "fetch" and not promo and opts.sample:
                opts.only_ids = pick_sample(s, opts)      # promo: only_ids = các bài khuyến mãi đang chạy
            stats[stage] = _run_one(stage, s, opts, run.id)
            run.stage_stats = dict(stats)
            s.add(run)
            s.commit()
        run.status = "completed"
    except KeyboardInterrupt:
        run.status, run.error_message = "interrupted", "Ctrl+C"
        logger.warning("Đã dừng — chạy lại đúng lệnh để đi tiếp")
    except Exception as e:  # noqa: BLE001
        s.rollback()
        run.status, run.error_message = "failed", f"{e.__class__.__name__}: {e}"
        logger.exception("Pipeline lỗi")
    finally:
        run.finished_at = datetime.now(timezone.utc)
        fetch = stats.get("fetch") or {}
        run.urls_crawled = fetch.get("static", 0) + fetch.get("browser", 0) + fetch.get("pdf", 0)
        run.urls_ingested = (stats.get("index") or {}).get("pages", 0)
        run.llm_tokens_used = (stats.get("format") or {}).get("tokens", 0)
        run.llm_cost_usd = round(run.llm_tokens_used * 0.3 / 1e6, 4)   # gpt-4o-mini ~0.15–0.6 USD/1M token
        s.add(run)
        s.commit()
    return RunResult(run_id=str(run.id), status=run.status, stats=stats)


def run_stages(s: Session, stage: str, opts: PipelineOptions) -> RunResult:
    """stage: 1 bước trong STAGES (bỏ qua opts.until) hoặc "all" (import → … → opts.until)."""
    if stage == "all":
        return _execute(s, _stages_until(opts.until), opts, promo=False)
    if stage not in STAGES:
        raise ValueError(f"bước không hợp lệ: {stage}")
    return _execute(s, [stage], opts, promo=False)


def run_promo(s: Session, opts: PipelineOptions) -> RunResult:
    """Luồng khuyến mãi: đọc trang danh sách → thêm/tắt URL (sync_to_db) → fetch … index, chỉ category promotion."""
    stages = [x for x in _stages_until(opts.until) if x in PROMO_STAGES]
    return _execute(s, stages, replace(opts, categories={"promotion"}), promo=True)
