"""
Chạy pipeline xây kho tri thức.

    python -m app.services.data_pipeline.kb.run all                  # import → fetch → extract → format → chunk → index
    (url_discovery đã tự lưu URL vào DB khi crawl xong; bước import chỉ cần khi đổi luật phân tầng)
    python -m app.services.data_pipeline.kb.run fetch --airline VJ   # chạy 1 bước, 1 hãng
    python -m app.services.data_pipeline.kb.run extract --force      # trích lại từ HTML đã lưu (không tải lại)
    python -m app.services.data_pipeline.kb.run format --limit 20    # thử LLM trên 20 trang
    python -m app.services.data_pipeline.kb.run report               # thống kê trạng thái, trang cần xem tay
    python -m app.services.data_pipeline.kb.run all --sample 10      # chạy thử đủ luồng trên 10 URL rải đều các tầng

Mỗi lần chạy ghi kết quả từng bước ra crawler_logs/kb_runs/<thời điểm>_<run id>/ (xem stage_log.py);
tắt bằng --no-stage-log.

Mỗi bước chỉ xử lý URL đang ở trạng thái phù hợp → bị ngắt giữa chừng chạy lại đúng lệnh là đi tiếp.
--force: làm lại cả những URL đã qua bước đó.  --retry-errors: (fetch) thử lại URL lỗi.
--include-review: (chunk) nạp cả trang NEEDS_REVIEW sau khi bạn đã soát.
"""
import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone

from sqlalchemy import func
from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.database import engine
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.kb_chunk import KbChunk
from app.database.models.pipeline_run import PipelineRun

logger = logging.getLogger("kb")
STAGES = ["import", "fetch", "extract", "format", "chunk", "index"]


def _run_stage(stage: str, s: Session, codes: list[str], a: argparse.Namespace, run_id: str) -> dict:
    if stage == "import":
        from app.services.data_pipeline.kb.importer import import_tiers
        csv_paths = {c: f"{a.from_csv}/{c}_tiers.csv" for c in codes} if a.from_csv else None
        return import_tiers(s, codes, csv_paths)
    if stage == "fetch":
        from app.services.data_pipeline.kb.fetcher import Fetcher
        return asyncio.run(Fetcher(s, run_id, a.force, a.retry_errors, a.limit, a.sample_ids).run(codes))
    if stage == "extract":
        from app.services.data_pipeline.kb.extractor import Extractor
        return Extractor(s, run_id, a.force).run(codes)
    if stage == "format":
        from app.services.data_pipeline.kb.formatter import Formatter
        return asyncio.run(Formatter(s, run_id, a.force, a.limit).run(codes))
    if stage == "chunk":
        from app.services.data_pipeline.kb.chunker import Chunker
        return Chunker(s, run_id, a.force, a.include_review).run(codes)
    if stage == "index":
        from app.services.data_pipeline.kb.indexer import Indexer
        return Indexer(s, run_id, a.force).run(codes)
    raise ValueError(stage)


def pick_sample(s: Session, codes: list[str], n: int, seed: int = 42) -> tuple[set[int], list[dict]]:
    """Chọn n URL chưa tải để chạy thử.

    1. Lấy URL đang bật (is_active), thuộc tầng được xử lý (PIPELINE_TIERS), chưa có HTML.
    2. Chia nhóm theo (hãng, tầng); trong mỗi nhóm XÁO NGẪU NHIÊN (seed cố định → chạy lại ra cùng mẫu).
       Không lấy theo thứ tự id: URL đầu tiên của mỗi nhóm thường là trang mục lục (/diem-den, /destinations).
    3. Xoay vòng HÃNG trước, trong mỗi hãng xoay vòng TẦNG → mẫu nhỏ vẫn có đủ hãng và nhiều tầng.
    """
    import random
    from app.services.data_pipeline.kb.config import PIPELINE_TIERS
    rnd = random.Random(seed)
    groups: dict[tuple, list[CrawlerUrl]] = {}
    for u in s.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)  # noqa: E712
                    .where(CrawlerUrl.tier.in_(PIPELINE_TIERS)).order_by(CrawlerUrl.id)).all():
        if u.airline.code in codes and not (u.staging and u.staging.html_path):
            groups.setdefault((u.airline.code, u.tier), []).append(u)
    sizes = {k: len(v) for k, v in groups.items()}
    for v in groups.values():
        rnd.shuffle(v)
    by_airline: dict[str, list[list[CrawlerUrl]]] = {}
    for (code, _tier), us in sorted(groups.items()):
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
    info = []
    for i, u in enumerate(picked, 1):
        k = (u.airline.code, u.tier)
        logger.info("  [sample] %s %-13s %s", u.airline.code, u.tier, u.url)
        info.append({"order": i, "url_id": u.id, "airline": u.airline.code, "tier": u.tier, "tier_rule": u.tier_rule,
                     "title": u.title, "url": u.url, "group_size": sizes[k],
                     "why": f"lượt {i}: xoay vòng tới hãng {u.airline.code}, tầng {u.tier} "
                            f"(ngẫu nhiên 1 trong {sizes[k]} URL chưa tải của nhóm này)"})
    return {u.id for u in picked}, info


def report(s: Session) -> str:
    rows = s.exec(select(CrawlerUrl.tier, CrawlerStaging.status, CrawlerStaging.skip_reason, func.count())
                  .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id, isouter=True)
                  .where(CrawlerUrl.is_active == True)  # noqa: E712
                  .group_by(CrawlerUrl.tier, CrawlerStaging.status, CrawlerStaging.skip_reason)).all()
    lines = ["TẦNG            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for tier, status, reason, n in sorted(rows, key=lambda r: (r[0], str(r[1]), str(r[2]))):
        lines.append(f"{tier:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {n}")
    n_chunks = s.exec(select(func.count()).select_from(KbChunk)).one()
    n_idx = s.exec(select(func.count()).select_from(KbChunk).where(KbChunk.indexed_at.is_not(None))).one()
    tokens = s.exec(select(func.coalesce(func.sum(CrawlerStaging.tokens_used), 0))).one()
    lines.append(f"\nChunk: {n_chunks} (đã nạp Qdrant {n_idx}) | Token LLM đã dùng: {tokens:,}")
    review = s.exec(select(CrawlerUrl.url, CrawlerStaging.validation).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "NEEDS_REVIEW")).all()
    if review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
        lines += [f"  {u}  {(v or {}).get('issues')} {(v or {}).get('missing_numbers', [])[:5]}" for u, v in review[:50]]
    errors = s.exec(select(CrawlerUrl.url, CrawlerStaging.error_stage, CrawlerStaging.error_message).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "ERROR")).all()
    if errors:
        lines.append(f"\nLỖI ({len(errors)}):")
        lines += [f"  [{st}] {u}  {(m or '')[:120]}" for u, st, m in errors[:30]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pipeline xây kho tri thức hãng bay")
    ap.add_argument("stage", choices=STAGES + ["all", "report"])
    ap.add_argument("--airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--include-review", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sample", type=int, metavar="N", help="chỉ tải N URL rải đều các tầng (chạy thử)")
    ap.add_argument("--seed", type=int, default=42, help="(--sample) đổi seed để lấy mẫu khác")
    ap.add_argument("--no-stage-log", action="store_true", help="không ghi log từng bước ra crawler_logs/kb_runs")
    ap.add_argument("--from-csv", metavar="DIR", help="(import) nạp {DIR}/{HÃNG}_tiers.csv đã sửa tay thay vì "
                                                     "tự phân tầng từ crawler_logs")
    a = ap.parse_args(argv)
    codes = [c.upper() for c in a.airline]
    a.sample_ids = None

    with Session(engine) as s:
        if a.stage == "report":
            print(report(s))
            return 0
        run = PipelineRun(pipeline_type="kb_build", status="running")
        s.add(run)
        s.commit()
        stats: dict = {}
        slog = None
        if not a.no_stage_log:
            from app.services.data_pipeline.kb.stage_log import StageLogger
            slog = StageLogger(run.id, codes)
        try:
            for stage in (STAGES if a.stage == "all" else [a.stage]):
                logger.info("━━━ %s ━━━", stage.upper())
                if stage == "fetch" and a.sample:
                    a.sample_ids, info = pick_sample(s, codes, a.sample, a.seed)
                    if slog:
                        slog.sample(info, a.sample, a.seed)
                if slog:
                    slog.before(stage)
                stats[stage] = _run_stage(stage, s, codes, a, run.id)
                run.stage_stats = dict(stats)
                s.add(run)
                s.commit()
                if slog:
                    slog.after(stage, s, stats[stage])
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
            st = stats
            run.urls_crawled = (st.get("fetch") or {}).get("static", 0) + (st.get("fetch") or {}).get("browser", 0) \
                + (st.get("fetch") or {}).get("pdf", 0)
            run.urls_ingested = (st.get("index") or {}).get("pages", 0)
            run.llm_tokens_used = (st.get("format") or {}).get("tokens", 0)
            run.llm_cost_usd = round(run.llm_tokens_used * 0.3 / 1e6, 4)   # gpt-4o-mini ~0.15–0.6 USD/1M token
            s.add(run)
            s.commit()
        rep = report(s)
        print(rep)
        if slog:
            slog.close(s, rep)
        return 0 if run.status == "completed" else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(main())