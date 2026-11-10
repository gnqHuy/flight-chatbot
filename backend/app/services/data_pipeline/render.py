"""
Dựng chữ để in (CLI). Không đọc DB, không gọi mạng — nhận dữ liệu đã tính sẵn (report.py, inspect/*, discovery/*).
Mỗi hàm trả 1 chuỗi (nhiều dòng); định dạng giữ đúng như các tool cũ (tools/, trước refactor).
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

W = 110          # độ rộng đường kẻ ═


class Tee:
    """Ghi đồng thời ra nhiều stream (vd stdout + file --out)."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def short(s: str, n: int) -> str:
    """1 dòng, tối đa n ký tự (… nếu bị cắt)."""
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _date(x) -> str:
    return x.strftime("%d/%m/%Y") if x else "?"


# ── report ────────────────────────────────────────────────────────────────────────────────────────────────────

def report_text(r: ReportData) -> str:
    lines = ["LOẠI            TRẠNG THÁI       LÝ DO           SỐ URL"]
    for category, status, reason, n in r.rows:
        lines.append(f"{category:15s} {str(status or 'chưa tải'):16s} {str(reason or ''):15s} {n}")
    lines.append(f"\nChunk: {r.n_chunks} (đã nạp Qdrant {r.n_indexed}) | Token LLM đã dùng: {r.tokens:,}")
    if r.needs_review:
        lines.append("\nCẦN XEM TAY (NEEDS_REVIEW) — sửa rồi chạy chunk --include-review, hoặc format --force:")
        for u, v in r.needs_review[:50]:
            v = v or {}
            extra = [f"tỉ lệ dài {v['length_ratio']}"] if "length_ratio" in (v.get("issues") or []) else []
            lines.append(f"  {u}  {v.get('issues')}  {' | '.join(extra)}")
    if r.errors:
        lines.append(f"\nLỖI ({len(r.errors)}):")
        lines += [f"  [{st}] {u}  {(m or '')[:120]}" for u, st, m in r.errors[:30]]
    return "\n".join(lines)


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def promo_list_text(found: dict[str, list]) -> str:
    """Kết quả promo_lists.acollect: link trang khuyến mãi + khuyến mãi popup (dict) theo hãng."""
    out = []
    for code, items in found.items():
        pages = [p for p in items if isinstance(p, str)]
        inline = [p for p in items if isinstance(p, dict)]
        out.append(f"\n{code}: {len(pages)} trang khuyến mãi (sẽ tải)")
        out += ["  " + u for u in pages]
        out.append(f"{code}: {len(inline)} khuyến mãi không có trang riêng (lấy nội dung từ JSON trang danh sách)")
        out += [f"  {p['title'][:90]}  →  {p['url']}" for p in inline]
    return "\n".join(out)


def promo_status_text(groups: list[AirlinePromos], full: bool = False) -> str:
    out = []
    lim = None if full else 160
    for g in groups:
        out.append(f"\n{'═' * W}\n{g.code}: {len(g.promos)} khuyến mãi{' (cả đã tắt)' if g.include_off else ' đang bật'} · "
                   f"{g.n_promotions} dòng flight_promotions")
        for r in g.promos:
            p = r.promotion
            out.append(f"\n[{r.kind}{'' if r.is_active else ', ĐÃ TẮT'}] {r.url}\n"
                       f"  {r.state} · {r.n_chunks} chunk · "
                       f"{'flight_promotions ✓' if p else 'KHÔNG có dòng flight_promotions'}")
            if not p:
                if r.title:
                    out.append(f"  tiêu đề: {r.title}")
                continue
            out.append(f"  tên      : {p['promo_name']}")
            out.append(f"  mã       : {p['promo_code'] or '(không cần mã)'} · giảm: {p['discount_text'] or '?'} · "
                       f"phạm vi: {p['scope']}")
            out.append(f"  đặt vé   : {_date(p['booking_start_date'])} → {_date(p['booking_end_date'])} · "
                       f"bay: {_date(p['travel_start_date'])} → {_date(p['travel_end_date'])}")
            if p["routes"] or p["markets"] or p["fare_classes"]:
                routes = ", ".join(f"{x.get('from') or '*'}-{x.get('to') or '*'}" for x in p["routes"])
                out.append(f"  chặng    : {routes or '-'} · thị trường: {', '.join(p['markets']) or '-'} · "
                           f"hạng: {', '.join(p['fare_classes']) or '-'}")
            if p["description"]:
                out.append(f"  mô tả    : {p['description'][:lim]}")
            if p["conditions"]:
                out.append(f"  điều kiện: {p['conditions'][:lim]}")
        out.append(f"\n{g.code} — trạng thái: {g.states}")
    return "\n".join(out)


def vn_offers_text(cov: OfferCoverage, db: dict[str, str], with_db: bool = False, show: bool = False) -> str:
    from app.services.data_pipeline.inspect.promos import verdict_url
    n_cards = len(cov.cards)
    out = [f"{'═' * W}\nTRANG {cov.page}\n{n_cards} thẻ trên trang · JSON có {cov.n_json_items} khuyến mãi "
           f"(gồm cả hết hạn) · code lấy được {len(cov.pages)} TRANG + {len(cov.inline)} POPUP\n{'═' * W}"]
    sec = None
    n_ok = 0
    for v in cov.cards:
        c = v.card
        if c.section != sec:
            sec = c.section
            out.append(f"\n■ {sec}")
        n_ok += v.ok
        out.append(f"  {'✓' if v.ok else '✗'} {c.title[:85]}" + (f"   [{c.dates}]" if c.dates else ""))
        for line in v.lines:
            url = verdict_url(line)
            out.append(f"      {line}")
            if url and url in db:
                out.append(f"      {db[url]}")
            elif url and with_db:
                out.append("      DB: CHƯA CÓ")
            if show and url in cov.inline:
                out += [f"        │ {ln}" for ln in cov.popup_lines.get(url, [])]
    if cov.extra:
        out.append(f"\n■ Lấy được nhưng KHÔNG ứng với thẻ nào đang hiển thị ({len(cov.extra)}) — vd JSON có, giao diện ẩn")
        out += [f"    {x}" + (f"   {db[x]}" if x in db else "") for x in cov.extra]
    out.append(f"\n{'═' * W}\nKẾT QUẢ: {n_ok}/{n_cards} thẻ trên trang được lấy · "
               f"{n_cards - n_ok} bỏ (lý do ở trên) · tổng {len(cov.pages)} URL để fetch + {len(cov.inline)} popup")
    return "\n".join(out)


# ── inspect page ──────────────────────────────────────────────────────────────────────────────────────────────

def page_review_text(r: PageReview, show: bool = False) -> str:
    out = [f"\n{'═' * W}\n{r.url}\n  trạng thái {r.status} · lưu: {r.saved_issues} · "
           f"tính lại: {r.issues} · prompt {r.prompt}",
           f"  extract {r.src_len:,} ký tự → format {r.out_len:,} ký tự (tỉ lệ {r.length_ratio}) · "
           f"{len(r.sections)} section · is_substantive={r.is_substantive}"]
    out += [f"    - {' > '.join(path) or '(không tên)':70.70s} {len(text):6,}" for path, text in r.sections]
    if r.lost_lines:
        out.append(f"  {len(r.lost_lines)} dòng gốc có vẻ KHÔNG có trong kết quả (dưới 50% số từ xuất hiện):")
        out += [f"    · {ln[:150]}" for ln in r.lost_lines[:25]]
    if show:
        out += [f"\n  ## {' > '.join(path)}\n    " + text.replace("\n", "\n    ") for path, text in r.sections]
    return "\n".join(out)


# ── inspect extract ───────────────────────────────────────────────────────────────────────────────────────────

def extract_trial_text(p: ExtractTrial) -> str:
    out = ["\n" + "═" * 100, f"[{p.index}] {p.code or '?'}  {p.url}"]
    if p.final_url != p.url:
        out.append(f"    → chuyển hướng: {p.final_url}")
    if p.error:
        out.append(f"    ✗ LỖI TẢI: {p.error}")
        return "\n".join(out)
    info = p.info
    verdict = f"BỎ ({info['reason']})" if info["reason"] else "GIỮ"
    out.append(f"    {verdict} · tải bằng {p.method} · HTTP {p.status} · {info['text_len']} ký tự · "
               f"mật độ link {info['link_density']} · {info['n_sentences']} câu · {info['n_images']} ảnh")
    out += [f"    title: {p.title}", "─" * 100, p.text or "(rỗng)"]
    return "\n".join(out)


def extract_debug_text(p: ExtractTrial, d: DebugInfo) -> str:
    out = ["\n" + "▓" * 100, f"[{p.index}] DEBUG {p.code} {p.url}",
           f"    HTML {d.html_bytes:,} byte · chữ trong body {d.body_chars:,} ký tự · title: {d.title}",
           f"    vùng tab đã gom (data-kb-tabs): {d.n_tab_boxes}"]
    out += [f"    {sel:22s} {n:3d} phần tử · lớn nhất {size:7,} ký tự  <{ident}>" for sel, n, size, ident in d.candidates]
    out.append("    thẻ con lớn nhất của body: " + ", ".join(f"<{ident}> {n:,}" for ident, n in d.body_children))
    out.append("    400 ký tự đầu của body: " + d.body_head)
    out.append(f"    vùng chính được chọn: <{d.main_ident}> {d.main_chars:,} ký tự")
    out.append(f"    khối dùng chung bị bỏ (header/footer/form...): {len(d.shared_dropped)}"
               + ("" if d.shared_dropped else " (không bỏ gì)"))
    out += [f"      - <{x}> {n:,} ký tự: {head}" for x, n, head in d.shared_dropped]
    out.append(f"    khối toàn link bị bỏ trong vùng chính: {len(d.link_blocks)}"
               + ("" if d.link_blocks else " (không bỏ gì)"))
    out += [f"      - <{x}> {n:,} ký tự: {head}" for x, n, head in d.link_blocks]
    out.append("    cây phần tử trong vùng chính (≥ 80 ký tự, sâu tối đa 6 tầng) — để tìm selector của phần nội dung:")
    out += [f"      {'  ' * depth}<{ident}> {n:,}  │ {head}" for depth, ident, n, head in d.tree]
    return "\n".join(out)


def extract_table_text(trials: list[ExtractTrial], saved: dict[int, int | None], save: bool) -> str:
    out = ["\n" + "═" * 100,
           f"{'#':>2}  {'HÃNG':4} {'KẾT QUẢ':16} {'CÁCH TẢI':8} {'HTTP':>4} {'KÝ TỰ':>6} {'LINK%':>5} {'CÂU':>4}  URL"]
    for p in trials:
        info = p.info
        verdict = "LỖI TẢI" if p.error else (f"BỎ {info['reason']}" if info["reason"] else "GIỮ")
        out.append(f"{p.index:>2}  {p.code or '?':4} {verdict:16} {p.method or '-':8} {str(p.status or '-'):>4} "
                   f"{info.get('text_len', 0):>6} {info.get('link_density', '-')!s:>5} {info.get('n_sentences', 0):>4}  "
                   f"{p.url}" + (f"   → url_id {saved[p.index]}" if saved.get(p.index)
                                 else ("   (không có trong DB)" if save else "")))
    if saved:
        ids = ", ".join(str(x) for x in saved.values() if x)
        out.append(f"\nXem trong DB:  SELECT url_id, status, skip_reason, text_len, extracted_text "
                   f"FROM crawler_staging WHERE url_id IN ({ids});")
    return "\n".join(out)


# ── inspect search / trace ────────────────────────────────────────────────────────────────────────────────────

def search_text(r: SearchResult, full: bool = False) -> str:
    out = [f"\n{'═' * W}\nHỎI: {r.q}   (phạm vi: {r.scope or 'không lọc'}, {r.n_candidates} ứng viên)"]
    if not r.hits:
        out.append("  (không có kết quả)")
    for h in r.hits:
        p = h.payload
        where = " > ".join(x for x in [p.get("title"), p.get("section")] if x)
        out.append(f"\n  #{h.rank}  rerank {h.score:.3f} · hybrid #{h.hybrid_rank}  [{p.get('airline')} · "
                   f"{p.get('category')} · {p.get('scope')}]  {where}\n      {p.get('source_url')}")
        body = h.text if full else h.text[:300].replace("\n", " ") + ("…" if len(h.text) > 300 else "")
        out.append("      " + body.replace("\n", "\n      "))
    return "\n".join(out)


def _where(p: dict) -> str:
    """Mục trước, trang sau (tiêu đề trang thường dài và giống nhau)."""
    title = (p.get("title") or "").split("|")[-1].strip()
    return f"{p.get('section')} « {title}" if p.get("section") else title


def _row(rank: int, score: float, p: dict, extra: str = "") -> str:
    return (f"    #{rank:<2} {score:8.4f}  {p.get('airline', '?'):2} {p.get('category', ''):9.9} "
            f"{short(_where(p), 62):62}{extra}")


def _ms(sec: float) -> str:
    return f"{sec * 1000:.0f}"


def trace_text(r: TraceResult, full: bool = False) -> str:
    s = r.seconds
    out = [f"\n{'═' * W}\nHỎI: {r.q}" + (f"   [hãng {r.airline}]" if r.airline else "   [mọi hãng]"),
           f"\n[1] Chuẩn bị\n    phạm vi: {r.scope or 'không lọc'} · hãng: {r.airlines or 'tất cả'} · "
           f"loại: {', '.join(r.categories)} · còn hạn (valid_until_int ≥ hôm nay)",
           f"\n[2] Từ khoá sparse (BM25) — {len(r.tokens)} token, mỗi token trọng số 1 (IDF do Qdrant tính):\n    "
           + ", ".join(r.tokens),
           f"\n[3] Embed dense: {_ms(s['embed'])} ms · {r.dim} chiều · "
           f"đầu vector [{', '.join(f'{x:.3f}' for x in r.vec_head)}, …]",
           f"\n[4] Chỉ dense (ngữ nghĩa, cosine) — {_ms(s['dense'])} ms"]
    out += [_row(i, h.score, h.payload) for i, h in enumerate(r.dense, 1)]
    out.append(f"\n[5] Chỉ sparse (từ khoá, BM25) — {_ms(s['sparse'])} ms")
    out += [_row(i, h.score, h.payload, f"  khớp: {short(', '.join(h.matched or []), 40)}")
            for i, h in enumerate(r.sparse, 1)]
    out.append(f"\n[6] Hybrid RRF (hybrid_search, {r.n_hybrid} ứng viên, gồm cả embed lại) — {_ms(s['hybrid'])} ms"
               f"\n    điểm RRF do Qdrant tính chỉ từ THỨ HẠNG ở 2 danh sách (chunk đứng cao ở cả hai → điểm cao nhất)"
               f"\n    cột phải: hạng ở dense / sparse (– = ngoài top {r.top} đã in ở bước 4–5)")
    for i, h in enumerate(r.hybrid, 1):
        d = "–" if h.dense_rank is None else h.dense_rank
        sp = "–" if h.sparse_rank is None else h.sparse_rank
        out.append(_row(i, h.score, h.payload, f"  D{d} / S{sp}"))
    out.append(f"\n[7] Rerank cross-encoder — {r.n_unique} chunk (sau bỏ trùng), {_ms(s['rerank'])} ms · "
               f"giữ TOP_K={r.top_k}, điểm ≥ {r.min_score}")
    for i, h in enumerate(r.rerank, 1):
        out.append(_row(i, h.score, h.payload, f"  (hybrid #{h.hybrid_index + 1}) {'✔ dùng' if h.used else ''}"))
        if full and h.used:
            out.append("         " + short(h.payload.get("text", ""), 400))
    ctx = r.context
    out.append(f"\n[8] policy_retrieval_node — {_ms(s['node'])} ms · ngữ cảnh đưa cho LLM: {len(ctx):,} ký tự")
    shown = ctx if full or len(ctx) <= 1500 else ctx[:1500] + "\n… (thêm --full để in hết)"
    out.append("    " + shown.replace("\n", "\n    "))
    return "\n".join(out)


def trace_summary_text(rows: list[TraceResult]) -> str:
    out = [f"\n{'═' * W}\nTÓM TẮT ({len(rows)} câu)\n"
           f"  {'HÃNG':4} {'RERANK':>7} {'DÙNG':>4} {'EMBED':>6} {'HYBRID':>7} {'RERANK':>7} {'NODE':>6}  TOP-1 / CÂU HỎI"]
    for r in rows:
        airline = r.airline or "*"
        s = r.seconds
        warn = "  ⚠ hãng khác" if airline != "*" and r.top1.get("airline") != airline else ""
        score = "None" if r.top1_score is None else round(r.top1_score, 3)
        out.append(f"  {airline:4} {score:>7} {r.n_used:>4} {_ms(s['embed']):>6} {_ms(s['hybrid']):>7} "
                   f"{_ms(s['rerank']):>7} {_ms(s['node']):>6}  {short(_where(r.top1), 55)}{warn}\n"
                   f"{'':45}↳ {short(r.q, 60)}")
    low = [r for r in rows if r.top1_score is not None and r.top1_score < 0.3]
    if low:
        out.append(f"\n  {len(low)} câu có điểm rerank top-1 < 0.3 (có thể chưa có trang trả lời, hoặc tìm sai) "
                   "— xem chi tiết ở trên.")
    return "\n".join(out)


# ── discover ──────────────────────────────────────────────────────────────────────────────────────────────────

def discovery_diff_text(d: DiscoveryDiff, lost_file: str | None = None) -> str:
    if d.missing:
        return f"{d.code}: thiếu {d.code}_all.jsonl ở {d.missing} — bỏ qua"
    out = [f"\n{d.code}  (cũ {d.n_old} URL, mới {d.n_new} URL)",
           f"  {'LOẠI':14s} {'CŨ':>6s} {'MỚI':>6s} {'CHUNG':>6s} {'CHỈ CŨ':>7s} {'(đã mở)':>8s} {'CHỈ MỚI':>8s}"]
    out += [f"  {r.category:14s} {r.n_old:6d} {r.n_new:6d} {r.common:6d} {r.only_old:7d} {r.only_old_opened:8d} "
            f"{r.only_new:8d}" for r in d.rows]
    if lost_file:
        out.append(f"  → danh sách URL chỉ có ở bản cũ: {lost_file}")
    return "\n".join(out)
