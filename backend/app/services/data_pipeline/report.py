"""
Số liệu báo cáo pipeline + dựng chữ in cho CLI (`__main__.py`). CHỈ ĐỌC DB:
crawler_urls + crawler_staging (trạng thái từng URL đang bật), kb_chunks (số chunk / đã nạp Qdrant).

    build_report       số liệu (API GET /admin/pipeline/report dùng chung) → report_text: bảng đơn giản
    promo_report_text  báo cáo luồng khuyến mãi theo hãng (sau `promo`, và `promo --dry-run` qua promo_list_text)
    trace_text         1 URL qua các bước (inspect.trace_url — cùng dữ liệu trang URL ở /admin/kb)
    extract_text       thử tải + trích 1 URL (inspect.fetch_and_extract, không ghi DB)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import func
from sqlmodel import Session, select

import app.database.models  # noqa: F401
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.kb_chunk import KbChunk

if TYPE_CHECKING:                     # chỉ để gợi ý kiểu — inspect import steps/fetcher (Playwright), nặng
    from app.services.data_pipeline.inspect import ExtractTrial, UrlTrace

W = 110                          # độ rộng đường kẻ ═
REPORT_MAX_REVIEW = 50           # report: in tối đa N trang NEEDS_REVIEW …
REPORT_MAX_ERRORS = 30           # … và N trang lỗi
ERROR_MESSAGE_CHARS = 120
PROMO_LIST_TITLE_CHARS = 90
SECTION_PATH_WIDTH = 70          # trace: cột path của section
LOST_LINES_SHOWN = 25
LOST_LINE_CHARS = 150
TRACE_EVENTS_SHOWN = 10          # trace: số log gần nhất nhắc tới URL


@dataclass
class ReportData:
    rows: list[tuple[str, str | None, str | None, int]]   # (category, status, skip_reason, số URL) — URL đang bật
    n_chunks: int
    n_indexed: int
    tokens: int
    needs_review: list[tuple[str, dict | None]]            # (url, validation)
    errors: list[tuple[str, str | None, str | None]]       # (url, error_stage, error_message)


def build_report(session: Session) -> ReportData:
    return ReportData(
        rows=_status_counts(session),
        n_chunks=session.exec(select(func.count()).select_from(KbChunk)).one(),
        n_indexed=session.exec(select(func.count()).select_from(KbChunk)
                               .where(KbChunk.indexed_at.is_not(None))).one(),
        tokens=session.exec(select(func.coalesce(func.sum(CrawlerStaging.tokens_used), 0))).one(),
        needs_review=_needs_review_pages(session),
        errors=_error_pages(session),
    )


def _status_counts(session: Session) -> list[tuple[str, str | None, str | None, int]]:
    """Số URL đang bật theo (loại, trạng thái, lý do bỏ); URL chưa có staging → status None ("chưa tải")."""
    query = (select(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason, func.count())
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id, isouter=True)
             .where(CrawlerUrl.is_active == True)  # noqa: E712
             .group_by(CrawlerUrl.category, CrawlerStaging.status, CrawlerStaging.skip_reason))
    rows = [tuple(row) for row in session.exec(query).all()]
    # str(): status / reason có thể là None → so sánh được với chuỗi
    return sorted(rows, key=lambda row: (row[0], str(row[1]), str(row[2])))


def _needs_review_pages(session: Session) -> list[tuple[str, dict | None]]:
    query = (select(CrawlerUrl.url, CrawlerStaging.validation)
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status == "NEEDS_REVIEW")
             .where(CrawlerUrl.is_active == True))  # noqa: E712
    return [tuple(row) for row in session.exec(query).all()]


def _error_pages(session: Session) -> list[tuple[str, str | None, str | None]]:
    query = (select(CrawlerUrl.url, CrawlerStaging.error_stage, CrawlerStaging.error_message)
             .join(CrawlerStaging, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.status == "ERROR"))
    return [tuple(row) for row in session.exec(query).all()]


# ── dựng chữ in (không đọc DB, không gọi mạng) ────────────────────────────────────────────────────────────────

def report_text(report: ReportData) -> str:
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, count in report.rows:
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {count}")
    lines.append(f"\nChunk: {report.n_chunks} (đã nạp Qdrant {report.n_indexed}) | "
                 f"Token LLM đã dùng: {report.tokens:,}")
    if report.needs_review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — duyệt ở /admin/kb (hàng chờ xem lại), hoặc chạy lại format:")
        for url, validation in report.needs_review[:REPORT_MAX_REVIEW]:
            validation = validation or {}
            issues = validation.get("issues") or []
            extra = [f"tỉ lệ dài {validation['length_ratio']}"] if "length_ratio" in issues else []
            lines.append(f"  {url}  {validation.get('issues')}  {' | '.join(extra)}")
    if report.errors:
        lines.append(f"\nLỖI ({len(report.errors)}):")
        lines += [f"  [{stage}] {url}  {(message or '')[:ERROR_MESSAGE_CHARS]}"
                  for url, stage, message in report.errors[:REPORT_MAX_ERRORS]]
    return "\n".join(lines)


def promo_report_text(reports: dict[str, dict], dry_run: bool = False) -> str:
    """Báo cáo luồng khuyến mãi theo hãng (dict = asdict(promo.run.AirlinePromoReport)).
    dry_run: chưa tải / format gì → không có đổi / không đổi / token / hết hạn sau chunk."""
    out = [f"\n{'═' * W}\nKHUYẾN MÃI{' — CHẠY THỬ, KHÔNG GHI DB' if dry_run else ''}"]
    for code, report in reports.items():
        excluded = ", ".join(f"{reason} {count}" for reason, count in report["excluded"].items()) or "0"
        out.append(f"\n{code}: tìm thấy {report['found']} · loại {sum(report['excluded'].values())} ({excluded}) · "
                   f"trùng URL {report['duplicates']} · đang chạy {report['live']}")
        verb = "sẽ " if dry_run else ""
        out.append(f"  mới {report['new']} · bật lại {report['reactivated']} · {verb}tắt (đã gỡ) "
                   f"{report['deactivated_gone']} · hết hạn giữ tắt {report['expired_off']} · "
                   f"giữ (sửa tay) {report['protected']}")
        if not dry_run:
            out.append(f"  nội dung đổi {report['changed']} · không đổi {report['unchanged']} · extract bỏ "
                       f"{report['skipped']} · tắt (hết hạn) {report['deactivated_expired']} · "
                       f"token format {report['tokens']:,}")
        out += [f"  ⚠ trang danh sách lỗi (không tắt bài nào): {error}" for error in report["errors"]]
    return "\n".join(out)


def promo_list_text(discoveries: dict, plans: dict, reports: dict[str, dict]) -> str:
    """`promo --dry-run`: báo cáo chạy thử + từng khuyến mãi (đang chạy / bị loại / trùng / sẽ tắt)."""
    out = [promo_report_text(reports, dry_run=True)]
    for code, discovery in discoveries.items():
        plan = plans[code]
        status = {item.url: "mới" for item in plan.new}
        status.update({item.url: "bật lại" for item, _row in plan.reactivate})
        status.update({item.url: "hết hạn, giữ tắt" for item, _row in plan.expired_off})
        out.append(f"\n{'─' * W}\n{code} — đang chạy ({len(discovery.live)}):")
        out += [f"  [{item.kind:6}] {status.get(item.url, 'có sẵn'):16} {item.title[:PROMO_LIST_TITLE_CHARS]}"
                f"\n           {item.url}" for item in discovery.live]
        if discovery.excluded:
            out.append(f"{code} — loại ({len(discovery.excluded)}):")
            out += [f"  {reason:28} {item.url}" for item, reason in discovery.excluded]
        if discovery.duplicates:
            out.append(f"{code} — trùng URL, bỏ ({len(discovery.duplicates)}):")
            out += [f"  {item.url}" for item in discovery.duplicates]
        if plan.gone:
            out.append(f"{code} — sẽ tắt vì không còn trên trang ({len(plan.gone)}):")
            out += [f"  {url_row.url}" for url_row in plan.gone]
        if plan.protected:
            out.append(f"{code} — giữ vì admin đã đụng tới ({len(plan.protected)}):")
            out += [f"  {reason:14} {url_row.url}" for url_row, reason in plan.protected]
    return "\n".join(out)


def trace_text(trace: UrlTrace) -> str:
    url_row, staging = trace.url_row, trace.staging
    out = [f"{'═' * W}\n[{url_row.id}] {url_row.url}",
           f"  {url_row.category} · {url_row.kind} · {'đang bật' if url_row.is_active else 'ĐÃ TẮT'}"]
    if staging is None:
        out.append("  chưa tải (chưa có crawler_staging)")
        return "\n".join(out)
    extra = f" ({staging.skip_reason})" if staging.skip_reason else ""
    if staging.error_stage:
        extra = f" — lỗi {staging.error_stage}: {(staging.error_message or '')[:ERROR_MESSAGE_CHARS]}"
    out.append(f"  trạng thái {staging.status}{extra}{' · text tay (khoá)' if staging.locked else ''}")
    out.append(f"  HTML {trace.raw.size:,} byte ({staging.fetch_method}) · extract {staging.text_len or 0:,} ký tự · "
               f"{staging.n_images or 0} ảnh · {len(trace.chunks)} chunk "
               f"({sum(1 for chunk in trace.chunks if chunk.indexed_at)} đã nạp Qdrant)")
    if trace.promotion:
        promo = trace.promotion
        out.append(f"  khuyến mãi: {promo.promo_name} · giảm {promo.discount_text or '?'} · "
                   f"đặt vé tới {promo.booking_end_date or '?'}{' · ĐÃ ẨN' if promo.hidden else ''}")
    if trace.review:
        out += _review_lines(trace.review)
    if trace.events:
        out.append(f"  log gần nhất ({min(len(trace.events), TRACE_EVENTS_SHOWN)}/{len(trace.events)}):")
        out += [f"    {event.ts:%d/%m %H:%M} {event.level:7} {event.message[:ERROR_MESSAGE_CHARS]}"
                for event in trace.events[:TRACE_EVENTS_SHOWN]]
    return "\n".join(out)


def _review_lines(review) -> list[str]:
    out = [f"  format: lưu {review.saved_issues} · tính lại {review.issues} · prompt {review.prompt} · "
           f"{review.src_len:,} → {review.out_len:,} ký tự (tỉ lệ {review.length_ratio}) · "
           f"is_substantive={review.is_substantive}"]
    width = SECTION_PATH_WIDTH
    out += [f"    - {' > '.join(path) or '(không tên)':{width}.{width}s} {len(text):6,}"
            for path, text in review.sections]
    if review.lost_lines:
        out.append(f"  {len(review.lost_lines)} dòng gốc có vẻ KHÔNG có trong kết quả (dưới 50% số từ xuất hiện):")
        out += [f"    · {line[:LOST_LINE_CHARS]}" for line in review.lost_lines[:LOST_LINES_SHOWN]]
    return out


def extract_text(trial: ExtractTrial) -> str:
    out = [f"{'═' * W}\n{trial.code or '?'}  {trial.url}"]
    if trial.final_url != trial.url:
        out.append(f"    → chuyển hướng: {trial.final_url}")
    if trial.error:
        out.append(f"    ✗ LỖI TẢI: {trial.error}")
        return "\n".join(out)
    info = trial.info
    verdict = f"BỎ ({info['reason']})" if info["reason"] else "GIỮ"
    out.append(f"    {verdict} · tải bằng {trial.method} · HTTP {trial.status} · {info['text_len']} ký tự · "
               f"mật độ link {info['link_density']} · {info['n_sentences']} câu · {info['n_images']} ảnh")
    out += [f"    title: {trial.title}", "─" * W, trial.text or "(rỗng)"]
    return "\n".join(out)
