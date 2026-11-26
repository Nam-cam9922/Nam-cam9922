"""Khởi động bot: python run.py

Dùng file này thay cho lệnh `uvicorn ...` (đặc biệt trên Windows): uvicorn có thể chọn
SelectorEventLoop, khiến Playwright lỗi `NotImplementedError` khi mở Chromium.
"""
import asyncio
import os
import sys

import uvicorn

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

if __name__ == "__main__":
    config = uvicorn.Config("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")),
                            loop="asyncio", workers=1)
    server = uvicorn.Server(config)
    asyncio.run(server.serve())
