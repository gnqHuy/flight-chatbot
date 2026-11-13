"""
Luồng khuyến mãi (`run promo`) — pipeline._execute gọi theo thứ tự:

  prepare      tìm khuyến mãi (promo/discover.py) → đối chiếu + ghi DB (promo/sync.py) → id bài đang chạy
  options_for  tham số từng bước: fetch tải lại mọi bài đang chạy (refresh: trang đã xử lý giữ trạng thái);
               extract --force trên các bài đó → so content_hash: không đổi → giữ trạng thái (khỏi format lại),
               đổi / mới → EXTRACTED → format (PromoPageDoc) → chunk → index như thường
  after_stage  sau extract: đếm mới / đổi / không đổi theo hãng
  finish       tắt bài hết hạn (sau chunk: ngày mới nhất), cộng token format

dry_run: `promo --dry-run` — tìm + đối chiếu DB, CHỈ ĐỌC, cùng báo cáo trừ phần ghi.
Báo cáo theo hãng (AirlinePromoReport) ghi vào pipeline_runs.stage_stats["promo"].
"""
import asyncio
import logging
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.services.data_pipeline.options import PipelineOptions
from app.services.data_pipeline.promo import discover as promo_discover   # gọi qua module: test thay discover
from app.services.data_pipeline.promo.discover import AirlineDiscovery
from app.services.data_pipeline.promo.sync import SyncPlan, apply_sync, deactivate, is_expired, plan_sync, \
    protect_reason

logger = logging.getLogger(__name__)

UNCHANGED_STATES = ("FORMATTED", "NEEDS_REVIEW", "CHUNKED", "INDEXED")   # extract giữ trạng thái = chữ không đổi


@dataclass
class AirlinePromoReport:
    code: str
    found: int = 0                                     # thẻ / bài trên trang danh sách (trước khi lọc)
    excluded: dict[str, int] = field(default_factory=dict)   # lý do → số bài
    duplicates: int = 0                                # trùng URL (cùng 1 mục xuất hiện nhiều lần)
    live: int = 0                                      # khuyến mãi đang chạy sau lọc
    new: int = 0
    reactivated: int = 0
    changed: int = 0                                   # nội dung đổi → format lại
    unchanged: int = 0                                 # nội dung không đổi → bỏ qua format / chunk / index
    skipped: int = 0                                   # extract bỏ (EMPTY, HUB, IMAGE_ONLY, DUPLICATE…)
    deactivated_gone: int = 0                          # không còn trên trang danh sách
    deactivated_expired: int = 0
    expired_off: int = 0                               # còn trên trang nhưng đã hết hạn → để tắt
    protected: int = 0                                 # lẽ ra tắt nhưng admin đã sửa / ẩn / text tay → giữ
    tokens: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class PromoRun:
    started_at: datetime
    reports: dict[str, AirlinePromoReport]
    live_ids: dict[str, set[int]]                      # hãng → id URL khuyến mãi đang chạy
    new_ids: set[int]

    @property
    def all_live_ids(self) -> set[int]:
        return set().union(*self.live_ids.values()) if self.live_ids else set()

    def stats(self) -> dict:
        return {code: asdict(report) for code, report in self.reports.items()}


def prepare(session: Session, opts: PipelineOptions) -> PromoRun:
    now = datetime.now(timezone.utc)
    discoveries = asyncio.run(promo_discover.discover(opts.airlines, pages=opts.pages))
    run = PromoRun(started_at=now, reports={}, live_ids={}, new_ids=set())
    for code, discovery in discoveries.items():
        # opts.pages: chỉ đọc vài trang danh sách → không biết bài nào đã gỡ ở trang khác → không tắt gì
        plan = plan_sync(session, discovery, now.date(), deactivate=not opts.pages)
        report = report_from(discovery, plan)
        before = set(_ids_by_url(session, plan))
        run.live_ids[code] = apply_sync(session, plan, now)
        run.new_ids |= run.live_ids[code] - before
        run.reports[code] = report
        logger.info("[promo] %s: %d bài đang chạy (mới %d, bật lại %d) — tắt %d bài đã gỡ, giữ %d bài sửa tay",
                    code, report.live, report.new, report.reactivated, report.deactivated_gone, report.protected)
    return run


def dry_run(session: Session, codes: list[str], pages: list[str] | None = None,
            html_prefix: str | None = None) -> tuple[dict[str, AirlineDiscovery], dict[str, SyncPlan],
                                                     dict[str, AirlinePromoReport]]:
    """`promo --dry-run`: tìm + đối chiếu DB, KHÔNG ghi gì."""
    now = datetime.now(timezone.utc)
    discoveries = asyncio.run(promo_discover.discover(codes, pages=pages, html_prefix=html_prefix))
    plans = {code: plan_sync(session, discovery, now.date(), deactivate=not pages)
             for code, discovery in discoveries.items()}
    reports = {code: report_from(discoveries[code], plans[code]) for code in discoveries}
    return discoveries, plans, reports


def report_from(discovery: AirlineDiscovery, plan: SyncPlan) -> AirlinePromoReport:
    excluded: dict[str, int] = {}
    for _item, reason in discovery.excluded:
        excluded[reason] = excluded.get(reason, 0) + 1
    return AirlinePromoReport(
        code=discovery.code, found=discovery.found, excluded=excluded, duplicates=len(discovery.duplicates),
        live=len(discovery.live) - len(plan.expired_off), new=len(plan.new), reactivated=len(plan.reactivate),
        deactivated_gone=len(plan.gone), expired_off=len(plan.expired_off), protected=len(plan.protected),
        errors=list(discovery.errors))


def options_for(stage: str, opts: PipelineOptions, run: PromoRun) -> PipelineOptions:
    live = run.all_live_ids
    if stage == "fetch":
        return replace(opts, only_ids=live, refresh=True)
    if stage == "extract":
        return replace(opts, force=True, url_ids=live)
    return opts


def after_stage(stage: str, session: Session, run: PromoRun) -> None:
    if stage != "extract":
        return
    for code, live in run.live_ids.items():
        report = run.reports[code]
        report.changed = report.unchanged = report.skipped = 0
        for staging in _stagings(session, live - run.new_ids):
            if staging.status == "EXTRACTED":
                report.changed += 1
            elif staging.status in UNCHANGED_STATES:
                report.unchanged += 1
            elif staging.status == "SKIPPED":
                report.skipped += 1


def finish(session: Session, run: PromoRun) -> dict:
    """Tắt bài hết hạn (ngày đã cập nhật ở bước chunk), cộng token format của bài mới / đổi."""
    now = datetime.now(timezone.utc)
    for code, live in run.live_ids.items():
        report = run.reports[code]
        expired = []
        for url_row in session.exec(select(CrawlerUrl).where(CrawlerUrl.id.in_(live))).all():
            if not url_row.is_active or not is_expired(session, url_row, now.date()):
                continue
            if protect_reason(session, url_row):
                report.protected += 1
            else:
                expired.append(url_row)
        deactivate(session, expired, now)
        report.deactivated_expired = len(expired)
        report.tokens = sum(staging.tokens_used or 0 for staging in _stagings(session, live)
                            if staging.formatted_at and staging.formatted_at >= run.started_at)
    session.commit()
    return run.stats()


def _stagings(session: Session, url_ids: set[int]) -> list[CrawlerStaging]:
    if not url_ids:
        return []
    return list(session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id.in_(url_ids))).all())


def _ids_by_url(session: Session, plan: SyncPlan) -> list[int]:
    """id các URL đã có trong DB trước khi ghi (bài mới = id xuất hiện sau apply_sync)."""
    return [url_row.id for _item, url_row in [*plan.current, *plan.reactivate]]
