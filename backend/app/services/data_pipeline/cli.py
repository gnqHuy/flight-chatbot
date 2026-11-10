"""
MỘT cửa vào cho pipeline kho tri thức:  python -m app.services.data_pipeline <nhóm> <lệnh> [cờ…]

    run <bước>              import | fetch | extract | format | chunk | index | all | promo   (cờ như cũ)
    report                  thống kê trạng thái, trang cần xem tay
    discover crawl|categorize|compare
    promo list|status|check-vn
    inspect page|extract|search|trace
    admin reset [--qdrant] --yes

Cờ chung (đặt TRƯỚC tên nhóm): -q chỉ in cảnh báo, -v in cả DEBUG.
`<lệnh> --help` in trợ giúp của lệnh đó.

Chỉ file này dùng argparse / print: mỗi lệnh đọc tham số → gọi pipeline.py / report.py / inspect/* /
discovery/* → in bằng render.py. Riêng `admin reset` còn gọi khối __main__ của tools/reset_tables.py
(G5 chuyển sang admin.py).
"""
import argparse
import importlib
import logging
import runpy
import sys
from collections.abc import Callable

PKG = "app.services.data_pipeline"
PROG = f"python -m {PKG}"


def _exit_code(code) -> int:
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    print(code, file=sys.stderr)          # sys.exit("thông báo") → in ra như Python vẫn làm
    return 1


def _legacy(module: str, prog: str, argv: list[str], *, call_main: bool = True) -> int:
    """Chạy điểm vào cũ với argv đã cho. sys.argv được đặt tạm vì các main() cũ tự đọc sys.argv."""
    old_argv = sys.argv
    sys.argv = [f"{PROG} {prog}", *argv]
    try:
        if call_main:
            main = importlib.import_module(f"{PKG}.{module}").main
            return _exit_code(main())
        runpy.run_module(f"{PKG}.{module}", run_name="__main__", alter_sys=False)   # file chỉ có khối __main__
        return 0
    except SystemExit as e:
        return _exit_code(e.code)
    finally:
        sys.argv = old_argv


# ── lệnh con ─────────────────────────────────────────────────────────────────────────────────────────────────

def _run_parser() -> argparse.ArgumentParser:
    from app.services.data_pipeline.options import DEFAULT_AIRLINES
    from app.services.data_pipeline.pipeline import STAGES
    ap = argparse.ArgumentParser(
        prog=f"{PROG} run", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Chạy pipeline xây kho tri thức (1 bước, cả luồng, hoặc luồng khuyến mãi)",
        epilog="""ví dụ:
  run all                                    import → fetch → extract → format → chunk → index
  run fetch --airline VJ                     1 bước, 1 hãng
  run extract --force                        trích lại từ HTML đã lưu (không tải lại)
  run format --limit 20                      thử LLM trên 20 trang
  run all --sample 9 --until extract         3 URL/hãng, chỉ tải + trích (không LLM)
  run all --sample 30 --category policy      10 URL policy/hãng, đủ luồng
  run promo                                  đọc trang danh sách khuyến mãi → thêm/tắt URL → fetch … index
  run promo --airline VN --page URL          chạy thử 1 trang danh sách (không tắt bài nào)""")
    ap.add_argument("stage", choices=STAGES + ["all", "promo"])
    ap.add_argument("--airline", nargs="*", default=list(DEFAULT_AIRLINES))
    ap.add_argument("--force", action="store_true", help="làm lại cả những URL đã qua bước đó")
    ap.add_argument("--retry-errors", action="store_true", help="(fetch) thử lại URL lỗi")
    ap.add_argument("--include-review", action="store_true", help="(chunk) nạp cả trang NEEDS_REVIEW sau khi đã soát")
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
    return ap


def _print_report(s) -> None:
    from app.services.data_pipeline.render import report_text
    from app.services.data_pipeline.report import build_report
    print(report_text(build_report(s)))


def _run(argv: list[str]) -> int:
    a = _run_parser().parse_args(argv)
    from sqlmodel import Session

    from app.database.database import engine
    from app.services.data_pipeline.pipeline import PipelineOptions, run_promo, run_stages
    opts = PipelineOptions(airlines=a.airline, categories=set(a.category) if a.category else None, force=a.force,
                           retry_errors=a.retry_errors, include_review=a.include_review, limit=a.limit,
                           sample=a.sample, seed=a.seed, until=a.until, from_csv=a.from_csv,
                           verified_only=a.verified_only, pages=a.page)
    with Session(engine) as s:
        res = run_promo(s, opts) if a.stage == "promo" else run_stages(s, a.stage, opts)
        _print_report(s)
    return 0 if res.status == "completed" else 1


def _report(argv: list[str]) -> int:
    argparse.ArgumentParser(prog=f"{PROG} report",
                            description="Thống kê trạng thái URL, chunk, trang NEEDS_REVIEW, lỗi").parse_args(argv)
    from sqlmodel import Session

    from app.database.database import engine
    with Session(engine) as s:
        _print_report(s)
    return 0


def _session():
    from sqlmodel import Session

    from app.database.database import engine
    return Session(engine)


def _out(text: str) -> None:
    if text:
        print(text)


# ── discover ──────────────────────────────────────────────────────────────────────────────────────────────────

def _discover_crawl(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery import discover, sites
    ap = argparse.ArgumentParser(prog=f"{PROG} discover crawl", description="Tìm URL website hãng bay")
    ap.add_argument("codes", nargs="+", choices=list(sites.SITES), help="VN QH VJ")
    ap.add_argument("--max-pages", type=int, help="số trang tối đa được mở (mặc định theo config)")
    ap.add_argument("--max-depth", type=int, help="độ sâu tối đa (mặc định theo config)")
    ap.add_argument("--no-sitemap", action="store_true", help="không đọc sitemap, chỉ crawl từ seeds")
    ap.add_argument("--no-db", action="store_true", help="chỉ ghi file, không lưu bảng crawler_urls")
    ap.add_argument("--seed-file", help="thêm URL từ file (vd crawler_logs/old/VN_all.jsonl) làm điểm xuất phát; "
                                        "có thể dùng {code} trong đường dẫn khi chạy nhiều hãng")
    ap.add_argument("--out-dir", help="ghi kết quả vào thư mục khác (vd crawler_logs/new) để so với lần trước; "
                                      "kèm --out-dir thì không lưu DB")
    a = ap.parse_args(argv)
    if a.out_dir:
        sites.LOG_DIR, a.no_db = a.out_dir, True
    for code in a.codes:
        discover.discover_urls(code, max_pages=a.max_pages, max_depth=a.max_depth, use_sitemap=not a.no_sitemap,
                               seed_file=a.seed_file.format(code=code) if a.seed_file else None)
        if not a.no_db:
            try:
                from app.services.data_pipeline.discovery.categorize import save_to_db
                save_to_db([code])
            except Exception as e:  # noqa: BLE001 — DB chưa sẵn sàng: file vẫn còn, import sau
                discover.logger.warning(f"[discovery] {code}: chưa lưu được DB ({e}) — chạy sau: "
                                        f"{PROG} run import --airline {code}")
    return 0


def _discover_categorize(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery import categorize
    ap = argparse.ArgumentParser(prog=f"{PROG} discover categorize",
                                 description="phân loại URL đã crawl → lưu DB (crawler_urls)")
    ap.add_argument("codes", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--csv", action="store_true", help="xuất thêm crawler_logs/{HÃNG}_categories.csv để soát")
    ap.add_argument("--no-db", action="store_true", help="không lưu DB")
    a = ap.parse_args(argv)
    codes = [c.upper() for c in a.codes]
    counts = categorize.run(codes, csv_out=a.csv)
    print(categorize.summary_table(counts))
    if a.csv:
        print(f"→ CSV: {categorize.LOG_DIR}/{{HÃNG}}_categories.csv")
    if not a.no_db:
        print("→ DB crawler_urls:", categorize.save_to_db(codes))
    return 0


def _discover_compare(argv: list[str]) -> int:
    from app.services.data_pipeline.discovery.compare import compare, write_lost_file
    from app.services.data_pipeline.render import discovery_diff_text
    ap = argparse.ArgumentParser(prog=f"{PROG} discover compare",
                                 description="So 2 lần tìm URL theo loại; ghi {thư mục mới}/compare_{HÃNG}.txt")
    ap.add_argument("old_dir", help="vd crawler_logs/old")
    ap.add_argument("new_dir", help="vd crawler_logs/new")
    ap.add_argument("codes", nargs="*", metavar="HÃNG", help="mặc định VN QH VJ")
    a = ap.parse_args(argv)
    for code in a.codes or ["VN", "QH", "VJ"]:
        d = compare(a.old_dir, a.new_dir, code)
        print(discovery_diff_text(d, None if d.missing else write_lost_file(d, a.new_dir)))
    return 0


# ── promo ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _promo_list(argv: list[str]) -> int:
    import asyncio

    from app.services.data_pipeline.discovery import promo_lists
    from app.services.data_pipeline.render import promo_list_text
    ap = argparse.ArgumentParser(prog=f"{PROG} promo list",
                                 description="In link bài khuyến mãi tìm được từ trang danh sách (không ghi DB)")
    ap.add_argument("airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--html", action="store_true", help="lưu HTML trang danh sách ra promo_list_{HÃNG}_{i}.html")
    a = ap.parse_args(argv)
    _out(promo_list_text(asyncio.run(promo_lists.acollect([c.upper() for c in a.airline], a.html))))
    return 0


def _promo_status(argv: list[str]) -> int:
    import json
    from dataclasses import asdict

    from app.services.data_pipeline.inspect.promos import promo_status
    from app.services.data_pipeline.render import promo_status_text
    ap = argparse.ArgumentParser(prog=f"{PROG} promo status", description="Xem kết quả luồng khuyến mãi (chỉ đọc DB)")
    ap.add_argument("airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--full", action="store_true", help="in đủ mô tả + điều kiện")
    ap.add_argument("--off", action="store_true", help="in cả khuyến mãi đã tắt")
    ap.add_argument("--url", metavar="X", help="chỉ khuyến mãi có URL chứa X")
    ap.add_argument("--dump", metavar="FILE", help="ghi thêm toàn bộ kết quả ra FILE (JSON)")
    a = ap.parse_args(argv)
    with _session() as s:
        groups = promo_status(s, a.airline, url_part=a.url, include_off=a.off)
    _out(promo_status_text(groups, a.full))
    if a.dump:
        with open(a.dump, "w", encoding="utf-8") as f:
            json.dump([asdict(g) for g in groups], f, ensure_ascii=False, indent=2, default=str)
        print(f"→ đã ghi {a.dump}", file=sys.stderr)
    return 0


def _promo_check_vn(argv: list[str]) -> int:
    import asyncio
    from datetime import datetime, timezone

    from app.services.data_pipeline.discovery.promo_lists import raw_from_html
    from app.services.data_pipeline.inspect.promos import (VN_OFFERS_PAGE, db_status, fetch_vn_offers_raw,
                                                           vn_offer_coverage)
    from app.services.data_pipeline.render import vn_offers_text
    ap = argparse.ArgumentParser(prog=f"{PROG} promo check-vn",
                                 description="Code lấy được những khuyến mãi nào từ trang monthly-offers của VN "
                                             "(không ghi DB)")
    ap.add_argument("--html", help="đọc từ file HTML đã lưu thay vì mở trang thật")
    ap.add_argument("--show", action="store_true", help="in nội dung từng popup (đúng chữ bước extract nhận)")
    ap.add_argument("--db", action="store_true", help="đối chiếu với crawler_urls / staging / flight_promotions")
    a = ap.parse_args(argv)
    if a.html:
        with open(a.html, encoding="utf-8") as f:
            raw = raw_from_html("VN", VN_OFFERS_PAGE, f.read())
    else:
        raw = asyncio.run(fetch_vn_offers_raw())
    cov = vn_offer_coverage(raw, datetime.now(timezone.utc))
    db = {}
    if a.db:
        with _session() as s:
            db = db_status(s, sorted(cov.pages | set(cov.inline)))
    print(vn_offers_text(cov, db, with_db=a.db, show=a.show))
    return 0


# ── inspect ───────────────────────────────────────────────────────────────────────────────────────────────────

def _inspect_page(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.pages import review_pages
    from app.services.data_pipeline.render import page_review_text
    ap = argparse.ArgumentParser(prog=f"{PROG} inspect page",
                                 description="Xem vì sao trang bị NEEDS_REVIEW (chỉ đọc DB)")
    ap.add_argument("url", nargs="?", help="URL hoặc 1 phần URL")
    ap.add_argument("--needs-review", "--all", dest="needs_review", action="store_true",
                    help="mọi trang NEEDS_REVIEW")
    ap.add_argument("--show", action="store_true", help="in cả kết quả format")
    a = ap.parse_args(argv)
    if not a.url and not a.needs_review:
        ap.error("cần URL hoặc --needs-review")
    with _session() as s:
        reviews = review_pages(s, url_part=a.url, needs_review=a.needs_review)
    if not reviews:
        print("Không tìm thấy trang nào.")
    for r in reviews:
        print(page_review_text(r, a.show))
    return 0


def _inspect_extract(argv: list[str]) -> int:
    from app.services.data_pipeline.inspect.extract import debug_blocks, fetch_and_extract, save_trials
    from app.services.data_pipeline.render import extract_debug_text, extract_table_text, extract_trial_text
    ap = argparse.ArgumentParser(prog=f"{PROG} inspect extract",
                                 description="Thử fetch + extract trên URL (không dùng DB, trừ --save)")
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--file", help="file chứa URL, 1 dòng 1 URL (dòng bắt đầu bằng # bị bỏ qua)")
    ap.add_argument("--brief", action="store_true", help="chỉ in bảng tóm tắt, không in toàn văn")
    ap.add_argument("--vision", action="store_true",
                    help="trang bị đánh IMAGE_ONLY → đọc chữ trong ảnh bằng LLM thị giác (tốn token, xem vision.py)")
    ap.add_argument("--debug", action="store_true",
                    help="in cấu trúc HTML nhận được (độ dài chữ theo từng vùng) — để tìm vì sao trang bị trích rỗng")
    ap.add_argument("--save", action="store_true",
                    help="ghi kết quả vào crawler_staging cho URL đã có trong crawler_urls (không thêm URL mới)")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):           # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    urls = list(a.urls)
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            urls += [line.strip() for line in f if line.strip().startswith("http")]
    if not urls:
        ap.error("cần ít nhất 1 URL (hoặc --file)")

    trials = fetch_and_extract(urls, vision=a.vision, log=lambda m: print(m, file=sys.stderr))
    if not a.brief:
        for p in trials:
            print(extract_trial_text(p))
    if a.debug:
        for p in trials:
            if not p.error:
                print(extract_debug_text(p, debug_blocks(p)))
    saved = {}
    if a.save:
        with _session() as s:
            saved = save_trials(s, trials)
    print(extract_table_text(trials, saved, a.save))
    return 0


def _inspect_search(argv: list[str]) -> int:
    import asyncio

    from app.services.data_pipeline.inspect.search import POLICY_CATEGORIES, search
    from app.services.data_pipeline.render import search_text
    ap = argparse.ArgumentParser(prog=f"{PROG} inspect search",
                                 description="Thử tìm kiếm trên kho tri thức (hybrid → rerank, không ghi gì)")
    ap.add_argument("query", nargs="?")
    ap.add_argument("--file", help="file câu hỏi, mỗi dòng 1 câu")
    ap.add_argument("--airline", nargs="*", help="lọc hãng, vd VN VJ")
    ap.add_argument("--category", nargs="*", default=POLICY_CATEGORIES, help="mặc định: các loại của node chính sách")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--full", action="store_true", help="in đủ nội dung chunk")
    a = ap.parse_args(argv)
    qs = [a.query] if a.query else []
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            qs += [line.strip() for line in f if line.strip() and not line.startswith("#")]
    if not qs:
        ap.error("cần câu hỏi hoặc --file")
    airlines = [x.upper() for x in a.airline] if a.airline else None

    async def run():
        for q in qs:
            print(search_text(await search(q, airlines, a.category, a.top), a.full))

    asyncio.run(run())
    return 0


def _inspect_trace(argv: list[str]) -> int:
    import asyncio
    import contextlib

    from app.services.data_pipeline.inspect.search import SAMPLE_QUESTIONS, load_models, trace
    from app.services.data_pipeline.render import Tee, trace_summary_text, trace_text
    ap = argparse.ArgumentParser(prog=f"{PROG} inspect trace",
                                 description="Chạy thử truy vấn node chính sách, in từng bước (không ghi gì). "
                                             "Không có câu hỏi / --file → bộ câu hỏi mẫu.")
    ap.add_argument("query", nargs="?")
    ap.add_argument("--airline", help="VN / VJ / QH (bỏ trống = mọi hãng)")
    ap.add_argument("--file", help="file câu hỏi; mỗi dòng 'VN | câu hỏi' hoặc chỉ 'câu hỏi'")
    ap.add_argument("--top", type=int, default=6, help="số dòng in ở mỗi bước (mặc định 6)")
    ap.add_argument("--full", action="store_true", help="in đủ ngữ cảnh + nội dung chunk được dùng")
    ap.add_argument("--out", help="ghi thêm toàn bộ log ra file này")
    a = ap.parse_args(argv)
    if a.query:
        qs = [(a.airline.upper() if a.airline else None, a.query)]
    elif a.file:
        qs = []
        with open(a.file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                code, _, q = line.partition("|") if "|" in line else ("", "", line)
                qs.append(((code.strip().upper() or None) if q else None, (q or code).strip()))
    else:
        qs = SAMPLE_QUESTIONS

    print(f"Load model embed + rerank: {load_models():.1f} s (1 lần, không tính vào từng câu)")

    async def run():
        rows = []
        for code, q in qs:
            r = await trace(q, code, a.top)
            print(trace_text(r, a.full))
            rows.append(r)
        print(trace_summary_text(rows))

    with contextlib.ExitStack() as stack:
        if a.out:
            f = stack.enter_context(open(a.out, "w", encoding="utf-8"))
            stack.enter_context(contextlib.redirect_stdout(Tee(sys.stdout, f)))
        asyncio.run(run())
    return 0


# ── admin ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _admin_reset(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog=f"{PROG} admin reset",
                                 description="XOÁ & tạo lại các bảng pipeline (mất toàn bộ dữ liệu kho tri thức)")
    ap.add_argument("--qdrant", action="store_true", help="xoá luôn collection Qdrant")
    ap.add_argument("--yes", action="store_true", help="xác nhận xoá; thiếu cờ này chỉ in những gì sẽ bị xoá")
    a = ap.parse_args(argv)
    from app.services.data_pipeline.tools.reset_tables import TABLES
    targets = [f"bảng {t}" for t in TABLES]
    if a.qdrant:
        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME
        targets.append(f"collection Qdrant {COLLECTION_NAME}")
    if not a.yes:
        print("Sẽ XOÁ (rồi tạo lại rỗng):\n" + "\n".join(f"  - {t}" for t in targets)
              + "\nChạy lại kèm --yes để thực hiện.")
        return 1
    return _legacy("tools.reset_tables", "admin reset", ["--qdrant"] if a.qdrant else [], call_main=False)


# nhóm → {lệnh → (mô tả, hàm)};  nhóm có lệnh "" là lệnh không có lệnh con (run, report)
COMMANDS: dict[str, dict[str, tuple[str, Callable[[list[str]], int]]]] = {
    "run": {"": ("chạy pipeline: import|fetch|extract|format|chunk|index|all|promo (xem run --help)", _run)},
    "report": {"": ("thống kê trạng thái URL, chunk, trang NEEDS_REVIEW, lỗi", _report)},
    "discover": {
        "crawl": ("tìm URL website hãng bay (crawl + sitemap)", _discover_crawl),
        "categorize": ("phân loại URL đã crawl → crawler_urls", _discover_categorize),
        "compare": ("so 2 lần tìm URL theo loại: compare <thư mục cũ> <thư mục mới> [HÃNG…]", _discover_compare),
    },
    "promo": {
        "list": ("in link khuyến mãi tìm được từ trang danh sách (không ghi DB)", _promo_list),
        "status": ("xem kết quả luồng khuyến mãi trong DB", _promo_status),
        "check-vn": ("đối chiếu từng thẻ trang monthly-offers của VN", _promo_check_vn),
    },
    "inspect": {
        "page": ("xem vì sao trang bị NEEDS_REVIEW (--needs-review: mọi trang)", _inspect_page),
        "extract": ("thử fetch + extract URL bất kỳ (không ghi DB trừ --save)", _inspect_extract),
        "search": ("thử tìm kiếm trên kho tri thức", _inspect_search),
        "trace": ("chạy thử truy vấn node chính sách, in từng bước", _inspect_trace),
    },
    "admin": {"reset": ("XOÁ & tạo lại bảng pipeline (bắt buộc --yes)", _admin_reset)},
}


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=PROG, description="Pipeline xây kho tri thức hãng bay",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-q", "--quiet", action="store_true", help="chỉ in cảnh báo (WARNING)")
    ap.add_argument("-v", "--verbose", action="store_true", help="in cả DEBUG")
    groups = ap.add_subparsers(dest="group", metavar="<nhóm>", required=True)
    for group, cmds in COMMANDS.items():
        if "" in cmds:
            # lệnh không có lệnh con: mọi tham số (kể cả --help) chuyển nguyên cho lệnh
            groups.add_parser(group, help=cmds[""][0], add_help=False)
            continue
        gp = groups.add_parser(group, help=", ".join(cmds))
        sub = gp.add_subparsers(dest="cmd", metavar="<lệnh>", required=True)
        for cmd, (desc, _fn) in cmds.items():
            sub.add_parser(cmd, help=desc, add_help=False)
    return ap


def _setup_logging(quiet: bool, verbose: bool) -> None:
    level = logging.WARNING if quiet else logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    a, rest = _build_parser().parse_known_args(argv)
    _setup_logging(a.quiet, a.verbose)
    _desc, fn = COMMANDS[a.group][getattr(a, "cmd", None) or ""]
    return fn(rest)
