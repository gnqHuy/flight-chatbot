"""
Chạy pipeline xây kho tri thức.

    python -m app.services.data_pipeline.run all                  # import → fetch → extract → format → chunk → index
    (discovery/discover.py đã tự lưu URL vào DB khi crawl xong; bước import chỉ cần khi đổi luật phân loại)
    python -m app.services.data_pipeline.run fetch --airline VJ   # chạy 1 bước, 1 hãng
    python -m app.services.data_pipeline.run extract --force      # trích lại từ HTML đã lưu (không tải lại)
    python -m app.services.data_pipeline.run format --limit 20    # thử LLM trên 20 trang
    python -m app.services.data_pipeline.run report               # thống kê trạng thái, trang cần xem tay
    python -m app.services.data_pipeline.run all --sample 10      # chạy thử đủ luồng trên 10 URL rải đều các loại
    python -m app.services.data_pipeline.run all --sample 9 --until extract   # 3 URL/hãng, chỉ tải + trích (không LLM)
    python -m app.services.data_pipeline.run all --sample 30 --category policy  # 10 URL policy/hãng, đủ luồng

    python -m app.services.data_pipeline.run promo                # LUỒNG KHUYẾN MÃI: đọc trang danh sách khuyến mãi
                                                                   # → thêm/tắt URL → fetch … index (chỉ khuyến mãi)
    python -m app.services.data_pipeline.run promo --until extract # tìm + tải + trích, chưa gọi LLM
    python -m app.services.data_pipeline.run promo --airline VN --page https://www.vietnamairlines.com/vn/vi/monthly-offers
                                                                  # chạy thử 1 trang danh sách (không tắt bài nào)

Kết quả mỗi bước nằm trong DB (crawler_urls, crawler_staging, kb_chunks, flight_promotions, pipeline_runs) + Qdrant.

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
PROMO_STAGES = STAGES[1:]          # run promo: tìm link khuyến mãi (thay cho import) → fetch → … → index


def _run_stage(stage: str, s: Session, codes: list[str], a: argparse.Namespace, run_id: str) -> dict:
    if stage == "import":
        from app.services.data_pipeline.steps.importer import import_categories
        csv_paths = {c: f"{a.from_csv}/{c}_categories.csv" for c in codes} if a.from_csv else None
        return import_categories(s, codes, csv_paths, a.verified_only)
    if stage == "fetch":
        from app.services.data_pipeline.steps.fetcher import Fetcher
        return asyncio.run(Fetcher(s, run_id, a.force, a.retry_errors, a.limit, a.sample_ids, a.categories).run(codes))
    if stage == "extract":
        from app.services.data_pipeline.steps.extractor import Extractor
        return Extractor(s, run_id, a.force, a.categories).run(codes)
    if stage == "format":
        from app.services.data_pipeline.steps.formatter import Formatter
        return asyncio.run(Formatter(s, run_id, a.force, a.limit, categories=a.categories).run(codes))
    if stage == "chunk":
        from app.services.data_pipeline.steps.chunker import Chunker
        return Chunker(s, run_id, a.force, a.include_review, a.categories).run(codes)
    if stage == "index":
        from app.services.data_pipeline.steps.indexer import Indexer
        return Indexer(s, run_id, a.force, a.categories).run(codes)
    raise ValueError(stage)


def pick_sample(s: Session, codes: list[str], n: int, seed: int = 42,
                categories: list[str] | None = None) -> set[int]:
    """Chọn n URL chưa tải để chạy thử.

    1. Lấy URL đang bật (is_active), thuộc loại được xử lý (PIPELINE_CATEGORIES, hoặc chỉ `categories` nếu có),
       chưa có HTML.
    2. Chia nhóm theo (hãng, loại); trong mỗi nhóm XÁO NGẪU NHIÊN (seed cố định → chạy lại ra cùng mẫu).
       Không lấy theo thứ tự id: URL đầu tiên của mỗi nhóm thường là trang mục lục (/diem-den, /destinations).
    3. Xoay vòng HÃNG trước, trong mỗi hãng xoay vòng LOẠI → mẫu nhỏ vẫn có đủ hãng và nhiều loại.
    """
    import random
    from app.services.data_pipeline.config import PIPELINE_CATEGORIES
    rnd = random.Random(seed)
    groups: dict[tuple, list[CrawlerUrl]] = {}
    for u in s.exec(select(CrawlerUrl).where(CrawlerUrl.is_active == True)  # noqa: E712
                    .where(CrawlerUrl.category.in_(categories or PIPELINE_CATEGORIES)).order_by(CrawlerUrl.id)).all():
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


def report(s: Session) -> str:
    rows = s.exec(select(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason, func.count())
                  .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id, isouter=True)
                  .where(CrawlerUrl.is_active == True)  # noqa: E712
                  .group_by(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason)).all()
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, n in sorted(rows, key=lambda r: (r[0], str(r[1]), str(r[2]))):
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {n}")
    n_chunks = s.exec(select(func.count()).select_from(KbChunk)).one()
    n_idx = s.exec(select(func.count()).select_from(KbChunk).where(KbChunk.indexed_at.is_not(None))).one()
    tokens = s.exec(select(func.coalesce(func.sum(CrawlerStaging.tokens_used), 0))).one()
    lines.append(f"\nChunk: {n_chunks} (đã nạp Qdrant {n_idx}) | Token LLM đã dùng: {tokens:,}")
    review = s.exec(select(CrawlerUrl.url, CrawlerStaging.validation).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "NEEDS_REVIEW")
        .where(CrawlerUrl.is_active == True)).all()  # noqa: E712
    if review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
        for u, v in review[:50]:
            v = v or {}
            extra = [f"tỉ lệ dài {v['length_ratio']}"] if "length_ratio" in (v.get("issues") or []) else []
            lines.append(f"  {u}  {v.get('issues')}  {' | '.join(extra)}")
    errors = s.exec(select(CrawlerUrl.url, CrawlerStaging.error_stage, CrawlerStaging.error_message).join(
        CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id).where(CrawlerStaging.status == "ERROR")).all()
    if errors:
        lines.append(f"\nLỖI ({len(errors)}):")
        lines += [f"  [{st}] {u}  {(m or '')[:120]}" for u, st, m in errors[:30]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pipeline xây kho tri thức hãng bay")
    ap.add_argument("stage", choices=STAGES + ["all", "promo", "report"])
    ap.add_argument("--airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--include-review", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sample", type=int, metavar="N", help="chỉ tải N URL rải đều các loại (chạy thử)")
    ap.add_argument("--verified-only", action="store_true",
                    help="(import) chỉ nạp trang discovery/discover.py đã mở được, bỏ link chưa mở (vd từ Wayback)")
    ap.add_argument("--until", choices=STAGES, help="(all) dừng sau bước này, vd --until extract: không gọi LLM")
    ap.add_argument("--seed", type=int, default=42, help="(--sample) đổi seed để lấy mẫu khác")
    ap.add_argument("--category", nargs="+", metavar="CAT",
                    help="chỉ xử lý URL thuộc các category này ở mọi bước, vd --category policy service")
    ap.add_argument("--page", nargs="+", metavar="URL",
                    help="(promo) chỉ đọc các trang danh sách khuyến mãi này; không tắt khuyến mãi ở trang khác")
    ap.add_argument("--from-csv", metavar="DIR", help="(import) nạp {DIR}/{HÃNG}_categories.csv đã sửa tay thay vì "
                                                     "tự phân loại từ crawler_logs")
    a = ap.parse_args(argv)
    codes = [c.upper() for c in a.airline]
    a.sample_ids = None
    a.categories = set(a.category) if a.category else None
    if a.stage == "promo":
        a.categories = {"promotion"}

    with Session(engine) as s:
        if a.stage == "report":
            print(report(s))
            return 0
        run = PipelineRun(pipeline_type="kb_build", status="running")
        s.add(run)
        s.commit()
        stats: dict = {}
        try:
            stages = STAGES[: STAGES.index(a.until) + 1] if a.until else STAGES
            if a.stage == "promo":
                logger.info("━━━ PROMO: TÌM LINK TỪ TRANG DANH SÁCH KHUYẾN MÃI ━━━")
                from app.services.data_pipeline.discovery.promo_lists import acollect, sync_to_db
                a.sample_ids, stats["promo"] = sync_to_db(s, asyncio.run(acollect(codes, pages=a.page)),
                                                          deactivate=not a.page)
                run.pipeline_type = "promo"
            for stage in ([x for x in stages if x in PROMO_STAGES] if a.stage == "promo"
                          else stages if a.stage == "all" else [a.stage]):
                logger.info("━━━ %s ━━━", stage.upper())
                if stage == "fetch" and a.stage == "promo":
                    pass                                   # sample_ids = các bài khuyến mãi đang chạy
                elif stage == "fetch" and a.sample:
                    a.sample_ids = pick_sample(s, codes, a.sample, a.seed, a.category)
                stats[stage] = _run_stage(stage, s, codes, a, run.id)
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
            st = stats
            run.urls_crawled = (st.get("fetch") or {}).get("static", 0) + (st.get("fetch") or {}).get("browser", 0) \
                + (st.get("fetch") or {}).get("pdf", 0)
            run.urls_ingested = (st.get("index") or {}).get("pages", 0)
            run.llm_tokens_used = (st.get("format") or {}).get("tokens", 0)
            run.llm_cost_usd = round(run.llm_tokens_used * 0.3 / 1e6, 4)   # gpt-4o-mini ~0.15–0.6 USD/1M token
            s.add(run)
            s.commit()
        print(report(s))
        return 0 if run.status == "completed" else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(main())