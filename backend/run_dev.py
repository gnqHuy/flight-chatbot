"""
Khởi động server khi phát triển trên Windows.

psycopg (AsyncPostgresSaver, pool async) KHÔNG chạy được với ProactorEventLoop — loop mặc định của
Python trên Windows — và báo lỗi: "Psycopg cannot use the 'ProactorEventLoop' to run in async mode".

Bản cũ chỉ đặt WindowsSelectorEventLoopPolicy, nhưng uvicorn bản mới tự tạo loop (loop_factory) và trên
Windows chọn thẳng ProactorEventLoop → policy bị bỏ qua. Ở đây tự tạo SelectorEventLoop rồi chạy uvicorn
trong loop đó, không phụ thuộc phiên bản uvicorn.

Chạy:  python run_dev.py          (thay cho: uvicorn app.main:app --reload)
"""
import asyncio
import selectors
import sys

import uvicorn


def _selector_loop() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop(selectors.SelectSelector())


def main() -> None:
    config = uvicorn.Config("app.main:app", host="0.0.0.0", port=8000, reload=False)
    server = uvicorn.Server(config)
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=_selector_loop) as runner:   # Python ≥ 3.11
            runner.run(server.serve())
    else:
        asyncio.run(server.serve())


if __name__ == "__main__":
    main()