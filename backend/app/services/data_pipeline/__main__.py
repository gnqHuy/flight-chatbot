"""
Worker chạy nền pipeline kho tri thức — `python -m app.services.data_pipeline worker`.

Mọi thao tác pipeline (chạy bước, đồng bộ khuyến mãi, báo cáo, soát URL) làm trên trang admin; trang admin chỉ ghi
run vào hàng đợi pipeline_runs, tiến trình này lấy ra chạy (runs.Worker). Log của lần chạy xem trên trang admin
(pipeline_events) — terminal chỉ in cảnh báo / lỗi.
Xoá & tạo lại bảng: `python -m app.services.data_pipeline.tools.reset_tables` (có bước xác nhận riêng).
"""
import argparse
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI: chạy worker lấy các lần chạy admin xếp hàng."""
    for stream in (sys.stdout, sys.stderr):          # console Windows (cp1252) không in được tiếng Việt (cả --help)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m app.services.data_pipeline",
                                     description="Worker chạy các lần chạy pipeline admin xếp hàng")
    parser.add_argument("command", choices=["worker"])
    parser.add_argument("--until-empty", action="store_true",
                        help="chạy hết các run đang chờ rồi thoát (backend tự bật worker kiểu này khi admin xếp run)")
    args = parser.parse_args(argv)
    # terminal: chỉ cảnh báo / lỗi. Log INFO vẫn vào pipeline_events (runs.monitor_run tự bật mức INFO cho logger
    # pipeline) — handler đặt mức riêng vì log con vẫn truyền lên handler gốc dù logger gốc ở mức WARNING
    terminal = logging.StreamHandler()
    terminal.setLevel(logging.WARNING)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[terminal])
    # import trong hàm: nạp DB / .env — `--help` không cần
    from app.services.data_pipeline.runs import Worker
    if args.until_empty:
        print("Worker (tự bật) — chạy các run đang chờ rồi thoát. Log xem ở trang admin.")
        return Worker().run_forever(until_empty=True)
    print("Worker sẵn sàng — chờ run admin xếp hàng (Ctrl+C để dừng). Log xem ở trang admin.")
    return Worker().run_forever()


if __name__ == "__main__":
    sys.exit(main())
