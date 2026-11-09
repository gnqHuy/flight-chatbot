"""
Khởi động server khi phát triển trên Windows.

psycopg (AsyncPostgresSaver, pool async) KHÔNG chạy được với ProactorEventLoop — loop mặc định của
Python trên Windows — và báo lỗi: "Psycopg cannot use the 'ProactorEventLoop' to run in async mode".
File này đặt SelectorEventLoop TRƯỚC khi uvicorn tạo event loop.

Chạy:  python run_dev.py          (thay cho: uvicorn app.main:app --reload)
"""
import asyncio
import sys

import uvicorn

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

if __name__ == "__main__":
    # reload=False: chế độ reload sinh tiến trình con và có thể dùng lại loop Proactor trên một số bản uvicorn.
    # Cần auto-reload thì dùng: python -m uvicorn app.main:app --reload --loop asyncio  (và kiểm tra lỗi trên).
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=False)
