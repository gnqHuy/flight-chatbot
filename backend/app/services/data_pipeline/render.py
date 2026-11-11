"""
Dựng chữ để in (CLI). Không đọc DB, không gọi mạng — nhận dữ liệu đã tính sẵn (report.py, inspect/*, discovery/*).
Mỗi hàm trả 1 chuỗi (nhiều dòng); định dạng giữ đúng như các tool cũ (tools/, trước refactor).
Xếp theo thứ tự lệnh trong cli.py: report → promo → inspect page / extract / search / trace → discover.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.data_pipeline.discovery.compare import DiscoveryDiff
    from app.services.data_pipeline.inspect.extract import DebugInfo, ExtractTrial
    from app.services.data_pipeline.inspect.pages import PageReview
    from app.services.data_pipeline.inspect.promos import AirlinePromos, OfferCoverage
    from app.services.data_pipeline.inspect.search import SearchResult, TraceResult
    from app.services.data_pipeline.report import ReportData

W = 110                          # độ rộng đường kẻ ═ (report, promo, inspect page / search / trace)
EXTRACT_W = 100                  # độ rộng đường kẻ của inspect extract (giữ như tool cũ)
REPORT_MAX_REVIEW = 50           # report: in tối đa N trang NEEDS_REVIEW …
REPORT_MAX_ERRORS = 30           # … và N trang lỗi
ERROR_MESSAGE_CHARS = 120
PROMO_TEXT_CHARS = 160           # promo status: mô tả / điều kiện cắt ở N ký tự (trừ --full)
PROMO_LIST_TITLE_CHARS = 90
CARD_TITLE_CHARS = 85
SECTION_PATH_WIDTH = 70          # inspect page: cột path của section
LOST_LINES_SHOWN = 25
LOST_LINE_CHARS = 150
SEARCH_BODY_CHARS = 300          # inspect search: đoạn đầu chunk (trừ --full)
TRACE_WHERE_WIDTH = 62           # trace: cột "mục « trang"
TRACE_MATCH_CHARS = 40
TRACE_CHUNK_CHARS = 400          # trace --full: nội dung chunk được dùng
TRACE_CONTEXT_CHARS = 1500       # trace: ngữ cảnh đưa cho LLM (trừ --full)
SUMMARY_TOP1_CHARS = 55
SUMMARY_QUESTION_CHARS = 60
LOW_RERANK_SCORE = 0.3           # tóm tắt trace: top-1 dưới mức này → nhắc xem lại


class Tee:
    """Ghi đồng thời ra nhiều stream (vd stdout + file --out)."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


def short(text: str, limit: int) -> str:
    """1 dòng, tối đa limit ký tự (… nếu bị cắt)."""
    text = (text or "").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _date(value) -> str:
    return value.strftime("%d/%m/%Y") if value else "?"


# ── report ────────────────────────────────────────────────────────────────────────────────────────────────────

def run_busy_text(active_id: str, active_status: str) -> str:
    return (f"Không chạy: đang có lần chạy {active_id} ({active_status}). Mỗi lúc chỉ 1 lần chạy — "
            f"đợi xong, hoặc huỷ trên trang admin.")


def report_text(report: ReportData) -> str:
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, count in report.rows:
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {count}")
    lines.append(f"\nChunk: {report.n_chunks} (đã nạp Qdrant {report.n_indexed}) | "
                 f"Token LLM đã dùng: {report.tokens:,}")
    if report.needs_review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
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


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def promo_list_text(found: dict[str, list]) -> str:
    """Kết quả promo_lists.acollect: link trang khuyến mãi + khuyến mãi popup (dict) theo hãng."""
    out = []
    for code, items in found.items():
        pages = [item for item in items if isinstance(item, str)]
        inline = [item for item in items if isinstance(item, dict)]
        out.append(f"\n{code}: {len(pages)} trang khuyến mãi (sẽ tải)")
        out += ["  " + url for url in pages]
        out.append(f"{code}: {len(inline)} khuyến mãi không có trang riêng (lấy nội dung từ JSON trang danh sách)")
        out += [f"  {promo['title'][:PROMO_LIST_TITLE_CHARS]}  →  {promo['url']}" for promo in inline]
    return "\n".join(out)


def promo_status_text(groups: list[AirlinePromos], full: bool = False) -> str:
    out = []
    limit = None if full else PROMO_TEXT_CHARS
    for group in groups:
        status = " (cả đã tắt)" if group.include_off else " đang bật"
        out.append(f"\n{'═' * W}\n{group.code}: {len(group.promos)} khuyến mãi{status} · "
                   f"{group.n_promotions} dòng flight_promotions")
        for row in group.promos:
            out += _promo_row_lines(row, limit)
        out.append(f"\n{group.code} — trạng thái: {group.states}")
    return "\n".join(out)


def _promo_row_lines(row, limit: int | None) -> list[str]:
    promo = row.promotion
    lines = [f"\n[{row.kind}{'' if row.is_active else ', ĐÃ TẮT'}] {row.url}\n"
             f"  {row.state} · {row.n_chunks} chunk · "
             f"{'flight_promotions ✓' if promo else 'KHÔNG có dòng flight_promotions'}"]
    if not promo:
        if row.title:
            lines.append(f"  tiêu đề: {row.title}")
        return lines
    lines.append(f"  tên      : {promo['promo_name']}")
    lines.append(f"  mã       : {promo['promo_code'] or '(không cần mã)'} · giảm: {promo['discount_text'] or '?'} · "
                 f"phạm vi: {promo['scope']}")
    lines.append(f"  đặt vé   : {_date(promo['booking_start_date'])} → {_date(promo['booking_end_date'])} · "
                 f"bay: {_date(promo['travel_start_date'])} → {_date(promo['travel_end_date'])}")
    if promo["routes"] or promo["markets"] or promo["fare_classes"]:
        routes = ", ".join(f"{route.get('from') or '*'}-{route.get('to') or '*'}" for route in promo["routes"])
        lines.append(f"  chặng    : {routes or '-'} · thị trường: {', '.join(promo['markets']) or '-'} · "
                     f"hạng: {', '.join(promo['fare_classes']) or '-'}")
    if promo["description"]:
        lines.append(f"  mô tả    : {promo['description'][:limit]}")
    if promo["conditions"]:
        lines.append(f"  điều kiện: {promo['conditions'][:limit]}")
    return lines


def vn_offers_text(coverage: OfferCoverage, db: dict[str, str], with_db: bool = False, show: bool = False) -> str:
    # import trong hàm: inspect.promos nạp model DB (cần .env); cli import render ở đầu file nên render phải nhẹ
    from app.services.data_pipeline.inspect.promos import verdict_url
    n_cards = len(coverage.cards)
    out = [f"{'═' * W}\nTRANG {coverage.page}\n{n_cards} thẻ trên trang · JSON có {coverage.n_json_items} khuyến mãi "
           f"(gồm cả hết hạn) · code lấy được {len(coverage.pages)} TRANG + {len(coverage.inline)} POPUP\n{'═' * W}"]
    section = None
    n_ok = 0
    for verdict in coverage.cards:
        card = verdict.card
        if card.section != section:
            section = card.section
            out.append(f"\n■ {section}")
        n_ok += verdict.ok
        out.append(f"  {'✓' if verdict.ok else '✗'} {card.title[:CARD_TITLE_CHARS]}"
                   + (f"   [{card.dates}]" if card.dates else ""))
        for line in verdict.lines:
            url = verdict_url(line)
            out.append(f"      {line}")
            if url and url in db:
                out.append(f"      {db[url]}")
            elif url and with_db:
                out.append("      DB: CHƯA CÓ")
            if show and url in coverage.inline:
                out += [f"        │ {text}" for text in coverage.popup_lines.get(url, [])]
    if coverage.extra:
        out.append(f"\n■ Lấy được nhưng KHÔNG ứng với thẻ nào đang hiển thị ({len(coverage.extra)}) — vd JSON có, "
                   f"giao diện ẩn")
        out += [f"    {url}" + (f"   {db[url]}" if url in db else "") for url in coverage.extra]
    out.append(f"\n{'═' * W}\nKẾT QUẢ: {n_ok}/{n_cards} thẻ trên trang được lấy · "
               f"{n_cards - n_ok} bỏ (lý do ở trên) · tổng {len(coverage.pages)} URL để fetch + "
               f"{len(coverage.inline)} popup")
    return "\n".join(out)


# ── inspect page ──────────────────────────────────────────────────────────────────────────────────────────────

def page_review_text(review: PageReview, show: bool = False) -> str:
    out = [f"\n{'═' * W}\n{review.url}\n  trạng thái {review.status} · lưu: {review.saved_issues} · "
           f"tính lại: {review.issues} · prompt {review.prompt}",
           f"  extract {review.src_len:,} ký tự → format {review.out_len:,} ký tự (tỉ lệ {review.length_ratio}) · "
           f"{len(review.sections)} section · is_substantive={review.is_substantive}"]
    width = SECTION_PATH_WIDTH
    out += [f"    - {' > '.join(path) or '(không tên)':{width}.{width}s} {len(text):6,}"
            for path, text in review.sections]
    if review.lost_lines:
        out.append(f"  {len(review.lost_lines)} dòng gốc có vẻ KHÔNG có trong kết quả (dưới 50% số từ xuất hiện):")
        out += [f"    · {line[:LOST_LINE_CHARS]}" for line in review.lost_lines[:LOST_LINES_SHOWN]]
    if show:
        out += [f"\n  ## {' > '.join(path)}\n    " + text.replace("\n", "\n    ") for path, text in review.sections]
    return "\n".join(out)


# ── inspect extract ───────────────────────────────────────────────────────────────────────────────────────────

def extract_trial_text(trial: ExtractTrial) -> str:
    out = ["\n" + "═" * EXTRACT_W, f"[{trial.index}] {trial.code or '?'}  {trial.url}"]
    if trial.final_url != trial.url:
        out.append(f"    → chuyển hướng: {trial.final_url}")
    if trial.error:
        out.append(f"    ✗ LỖI TẢI: {trial.error}")
        return "\n".join(out)
    info = trial.info
    verdict = f"BỎ ({info['reason']})" if info["reason"] else "GIỮ"
    out.append(f"    {verdict} · tải bằng {trial.method} · HTTP {trial.status} · {info['text_len']} ký tự · "
               f"mật độ link {info['link_density']} · {info['n_sentences']} câu · {info['n_images']} ảnh")
    out += [f"    title: {trial.title}", "─" * EXTRACT_W, trial.text or "(rỗng)"]
    return "\n".join(out)


def extract_debug_text(trial: ExtractTrial, debug: DebugInfo) -> str:
    out = ["\n" + "▓" * EXTRACT_W, f"[{trial.index}] DEBUG {trial.code} {trial.url}",
           f"    HTML {debug.html_bytes:,} byte · chữ trong body {debug.body_chars:,} ký tự · title: {debug.title}",
           f"    vùng tab đã gom (data-kb-tabs): {debug.n_tab_boxes}"]
    out += [f"    {selector:22s} {count:3d} phần tử · lớn nhất {size:7,} ký tự  <{ident}>"
            for selector, count, size, ident in debug.candidates]
    out.append("    thẻ con lớn nhất của body: "
               + ", ".join(f"<{ident}> {size:,}" for ident, size in debug.body_children))
    out.append("    400 ký tự đầu của body: " + debug.body_head)
    out.append(f"    vùng chính được chọn: <{debug.main_ident}> {debug.main_chars:,} ký tự")
    out.append(f"    khối dùng chung bị bỏ (header/footer/form...): {len(debug.shared_dropped)}"
               + ("" if debug.shared_dropped else " (không bỏ gì)"))
    out += [f"      - <{block}> {size:,} ký tự: {head}" for block, size, head in debug.shared_dropped]
    out.append(f"    khối toàn link bị bỏ trong vùng chính: {len(debug.link_blocks)}"
               + ("" if debug.link_blocks else " (không bỏ gì)"))
    out += [f"      - <{block}> {size:,} ký tự: {head}" for block, size, head in debug.link_blocks]
    out.append("    cây phần tử trong vùng chính (≥ 80 ký tự, sâu tối đa 6 tầng) — để tìm selector của phần nội dung:")
    out += [f"      {'  ' * depth}<{ident}> {size:,}  │ {head}" for depth, ident, size, head in debug.tree]
    return "\n".join(out)


def extract_table_text(trials: list[ExtractTrial], saved: dict[int, int | None], save: bool) -> str:
    out = ["\n" + "═" * EXTRACT_W,
           f"{'#':>2}  {'HÃNG':4} {'KẾT QUẢ':16} {'CÁCH TẢI':8} {'HTTP':>4} {'KÝ TỰ':>6} {'LINK%':>5} {'CÂU':>4}  URL"]
    for trial in trials:
        info = trial.info
        if trial.error:
            verdict = "LỖI TẢI"
        else:
            verdict = f"BỎ {info['reason']}" if info["reason"] else "GIỮ"
        if saved.get(trial.index):
            db_note = f"   → url_id {saved[trial.index]}"
        else:
            db_note = "   (không có trong DB)" if save else ""
        out.append(f"{trial.index:>2}  {trial.code or '?':4} {verdict:16} {trial.method or '-':8} "
                   f"{str(trial.status or '-'):>4} {info.get('text_len', 0):>6} {info.get('link_density', '-')!s:>5} "
                   f"{info.get('n_sentences', 0):>4}  {trial.url}" + db_note)
    if saved:
        ids = ", ".join(str(url_id) for url_id in saved.values() if url_id)
        out.append(f"\nXem trong DB:  SELECT url_id, status, skip_reason, text_len, extracted_text "
                   f"FROM crawler_staging WHERE url_id IN ({ids});")
    return "\n".join(out)


# ── inspect search / trace ────────────────────────────────────────────────────────────────────────────────────

def search_text(result: SearchResult, full: bool = False) -> str:
    out = [f"\n{'═' * W}\nHỎI: {result.q}   (phạm vi: {result.scope or 'không lọc'}, {result.n_candidates} ứng viên)"]
    if not result.hits:
        out.append("  (không có kết quả)")
    for hit in result.hits:
        payload = hit.payload
        where = " > ".join(x for x in [payload.get("title"), payload.get("section")] if x)
        out.append(f"\n  #{hit.rank}  rerank {hit.score:.3f} · hybrid #{hit.hybrid_rank}  [{payload.get('airline')} · "
                   f"{payload.get('category')} · {payload.get('scope')}]  {where}\n      {payload.get('source_url')}")
        if full:
            body = hit.text
        else:
            body = hit.text[:SEARCH_BODY_CHARS].replace("\n", " ") + ("…" if len(hit.text) > SEARCH_BODY_CHARS else "")
        out.append("      " + body.replace("\n", "\n      "))
    return "\n".join(out)


def trace_text(result: TraceResult, full: bool = False) -> str:
    seconds = result.seconds
    out = [f"\n{'═' * W}\nHỎI: {result.q}" + (f"   [hãng {result.airline}]" if result.airline else "   [mọi hãng]"),
           f"\n[1] Chuẩn bị\n    phạm vi: {result.scope or 'không lọc'} · hãng: {result.airlines or 'tất cả'} · "
           f"loại: {', '.join(result.categories)} · còn hạn (valid_until_int ≥ hôm nay)",
           f"\n[2] Từ khoá sparse (BM25) — {len(result.tokens)} token, mỗi token trọng số 1 (IDF do Qdrant tính):\n    "
           + ", ".join(result.tokens),
           f"\n[3] Embed dense: {_ms(seconds['embed'])} ms · {result.dim} chiều · "
           f"đầu vector [{', '.join(f'{x:.3f}' for x in result.vec_head)}, …]",
           f"\n[4] Chỉ dense (ngữ nghĩa, cosine) — {_ms(seconds['dense'])} ms"]
    out += [_row(rank, row.score, row.payload) for rank, row in enumerate(result.dense, 1)]
    out.append(f"\n[5] Chỉ sparse (từ khoá, BM25) — {_ms(seconds['sparse'])} ms")
    out += [_row(rank, row.score, row.payload, f"  khớp: {short(', '.join(row.matched or []), TRACE_MATCH_CHARS)}")
            for rank, row in enumerate(result.sparse, 1)]
    out.append(f"\n[6] Hybrid RRF (hybrid_search, {result.n_hybrid} ứng viên, gồm cả embed lại) — "
               f"{_ms(seconds['hybrid'])} ms"
               f"\n    điểm RRF do Qdrant tính chỉ từ THỨ HẠNG ở 2 danh sách (chunk đứng cao ở cả hai → điểm cao nhất)"
               f"\n    cột phải: hạng ở dense / sparse (– = ngoài top {result.top} đã in ở bước 4–5)")
    for rank, row in enumerate(result.hybrid, 1):
        dense_rank = "–" if row.dense_rank is None else row.dense_rank
        sparse_rank = "–" if row.sparse_rank is None else row.sparse_rank
        out.append(_row(rank, row.score, row.payload, f"  D{dense_rank} / S{sparse_rank}"))
    out.append(f"\n[7] Rerank cross-encoder — {result.n_unique} chunk (sau bỏ trùng), {_ms(seconds['rerank'])} ms · "
               f"giữ TOP_K={result.top_k}, điểm ≥ {result.min_score}")
    for rank, row in enumerate(result.rerank, 1):
        mark = "✔ dùng" if row.used else ""
        out.append(_row(rank, row.score, row.payload, f"  (hybrid #{row.hybrid_index + 1}) {mark}"))
        if full and row.used:
            out.append("         " + short(row.payload.get("text", ""), TRACE_CHUNK_CHARS))
    context = result.context
    out.append(f"\n[8] policy_retrieval_node — {_ms(seconds['node'])} ms · "
               f"ngữ cảnh đưa cho LLM: {len(context):,} ký tự")
    if full or len(context) <= TRACE_CONTEXT_CHARS:
        shown = context
    else:
        shown = context[:TRACE_CONTEXT_CHARS] + "\n… (thêm --full để in hết)"
    out.append("    " + shown.replace("\n", "\n    "))
    return "\n".join(out)


def trace_summary_text(results: list[TraceResult]) -> str:
    out = [f"\n{'═' * W}\nTÓM TẮT ({len(results)} câu)\n"
           f"  {'HÃNG':4} {'RERANK':>7} {'DÙNG':>4} {'EMBED':>6} {'HYBRID':>7} {'RERANK':>7} {'NODE':>6}  "
           f"TOP-1 / CÂU HỎI"]
    for result in results:
        airline = result.airline or "*"
        seconds = result.seconds
        warn = "  ⚠ hãng khác" if airline != "*" and result.top1.get("airline") != airline else ""
        score = "None" if result.top1_score is None else round(result.top1_score, 3)
        out.append(f"  {airline:4} {score:>7} {result.n_used:>4} {_ms(seconds['embed']):>6} "
                   f"{_ms(seconds['hybrid']):>7} "
                   f"{_ms(seconds['rerank']):>7} {_ms(seconds['node']):>6}  "
                   f"{short(_where(result.top1), SUMMARY_TOP1_CHARS)}{warn}\n"
                   f"{'':45}↳ {short(result.q, SUMMARY_QUESTION_CHARS)}")
    low = [result for result in results if result.top1_score is not None and result.top1_score < LOW_RERANK_SCORE]
    if low:
        out.append(f"\n  {len(low)} câu có điểm rerank top-1 < 0.3 (có thể chưa có trang trả lời, hoặc tìm sai) "
                   "— xem chi tiết ở trên.")
    return "\n".join(out)


def _where(payload: dict) -> str:
    """Mục trước, trang sau (tiêu đề trang thường dài và giống nhau)."""
    title = (payload.get("title") or "").split("|")[-1].strip()
    return f"{payload.get('section')} « {title}" if payload.get("section") else title


def _row(rank: int, score: float, payload: dict, extra: str = "") -> str:
    width = TRACE_WHERE_WIDTH
    return (f"    #{rank:<2} {score:8.4f}  {payload.get('airline', '?'):2} {payload.get('category', ''):9.9} "
            f"{short(_where(payload), width):{width}}{extra}")


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.0f}"


# ── discover ──────────────────────────────────────────────────────────────────────────────────────────────────

def discovery_diff_text(diff: DiscoveryDiff, lost_file: str | None = None) -> str:
    if diff.missing:
        return f"{diff.code}: thiếu {diff.code}_all.jsonl ở {diff.missing} — bỏ qua"
    out = [f"\n{diff.code}  (cũ {diff.n_old} URL, mới {diff.n_new} URL)",
           f"  {'LOẠI':14s} {'CŨ':>6s} {'MỚI':>6s} {'CHUNG':>6s} {'CHỈ CŨ':>7s} {'(đã mở)':>8s} {'CHỈ MỚI':>8s}"]
    out += [f"  {row.category:14s} {row.n_old:6d} {row.n_new:6d} {row.common:6d} {row.only_old:7d} "
            f"{row.only_old_opened:8d} {row.only_new:8d}" for row in diff.rows]
    if lost_file:
        out.append(f"  → danh sách URL chỉ có ở bản cũ: {lost_file}")
    return "\n".join(out)
