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

Giai đoạn G1 (REFACTOR_PLAN.md): mỗi lệnh con tạm gọi lại `main()` / khối `__main__` của file cũ với đúng tham số
— hành vi y như lệnh cũ. Các giai đoạn sau thay dần bằng hàm trong pipeline.py / inspect/.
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


def _legacy(module: str, prog: str, argv: list[str], *, call_main: bool = True,
            main_takes_argv: bool = False) -> int:
    """Chạy điểm vào cũ với argv đã cho. sys.argv được đặt tạm vì các main() cũ tự đọc sys.argv."""
    old_argv = sys.argv
    sys.argv = [f"{PROG} {prog}", *argv]
    try:
        if call_main:
            main = importlib.import_module(f"{PKG}.{module}").main
            return _exit_code(main(argv) if main_takes_argv else main())
        runpy.run_module(f"{PKG}.{module}", run_name="__main__", alter_sys=False)   # file chỉ có khối __main__
        return 0
    except SystemExit as e:
        return _exit_code(e.code)
    finally:
        sys.argv = old_argv


# ── lệnh con ─────────────────────────────────────────────────────────────────────────────────────────────────

def _run(argv: list[str]) -> int:
    return _legacy("run", "run", argv, main_takes_argv=True)


def _report(argv: list[str]) -> int:
    return _legacy("run", "report", ["report", *argv], main_takes_argv=True)


def _inspect_page(argv: list[str]) -> int:
    argv = ["--all" if a == "--needs-review" else a for a in argv]   # tên cờ mới; file cũ gọi là --all
    return _legacy("tools.review_page", "inspect page", argv)


def _discover_compare(argv: list[str]) -> int:
    # file cũ đọc thẳng sys.argv (không argparse) → kiểm tham số ở đây để có --help
    ap = argparse.ArgumentParser(prog=f"{PROG} discover compare",
                                 description="So 2 lần tìm URL theo loại; ghi {thư mục mới}/compare_{HÃNG}.txt")
    ap.add_argument("old_dir", help="vd crawler_logs/old")
    ap.add_argument("new_dir", help="vd crawler_logs/new")
    ap.add_argument("codes", nargs="*", metavar="HÃNG", help="mặc định VN QH VJ")
    a = ap.parse_args(argv)
    return _legacy("tools.compare_discovery", "discover compare", [a.old_dir, a.new_dir, *a.codes], call_main=False)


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


def _passthrough(module: str, prog: str, *, call_main: bool = True) -> Callable[[list[str]], int]:
    return lambda argv: _legacy(module, prog, argv, call_main=call_main)


# nhóm → {lệnh → (mô tả, hàm)};  nhóm có lệnh "" là lệnh không có lệnh con (run, report)
COMMANDS: dict[str, dict[str, tuple[str, Callable[[list[str]], int]]]] = {
    "run": {"": ("chạy pipeline: import|fetch|extract|format|chunk|index|all|promo (xem run --help)", _run)},
    "report": {"": ("thống kê trạng thái URL, chunk, trang NEEDS_REVIEW, lỗi", _report)},
    "discover": {
        "crawl": ("tìm URL website hãng bay (crawl + sitemap)", _passthrough("discovery.discover", "discover crawl")),
        "categorize": ("phân loại URL đã crawl → crawler_urls",
                       _passthrough("discovery.categorize", "discover categorize", call_main=False)),
        "compare": ("so 2 lần tìm URL theo loại: compare <thư mục cũ> <thư mục mới> [HÃNG…]", _discover_compare),
    },
    "promo": {
        "list": ("in link khuyến mãi tìm được từ trang danh sách (không ghi DB)",
                 _passthrough("discovery.promo_lists", "promo list")),
        "status": ("xem kết quả luồng khuyến mãi trong DB", _passthrough("tools.show_promos", "promo status")),
        "check-vn": ("đối chiếu từng thẻ trang monthly-offers của VN",
                     _passthrough("tools.check_vn_offers", "promo check-vn")),
    },
    "inspect": {
        "page": ("xem vì sao trang bị NEEDS_REVIEW (--needs-review: mọi trang)", _inspect_page),
        "extract": ("thử fetch + extract URL bất kỳ (không ghi DB trừ --save)",
                    _passthrough("tools.try_extract", "inspect extract")),
        "search": ("thử tìm kiếm trên kho tri thức", _passthrough("tools.try_search", "inspect search")),
        "trace": ("chạy thử truy vấn node chính sách, in từng bước", _passthrough("tools.trace_query", "inspect trace")),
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
