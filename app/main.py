"""FastAPI app: webhook Zalo OA + khởi động background worker."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .commands import CommandHandler
from .config import get_settings
from .customs_checker import CustomsChecker
from .db import Database
from .worker import Worker
from .zalo_client import ZaloClient, verify_signature

settings = get_settings()
logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("app")

VERIFY_DIR = Path(__file__).resolve().parent.parent / "verify"
_background: set[asyncio.Task] = set()


def spawn(coro) -> None:
    """Chạy coroutine nền, giữ tham chiếu để task không bị GC."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database(settings.db_path)
    await db.init()
    zalo = ZaloClient(db, settings.app_id, settings.secret_key,
                      settings.oa_access_token, settings.oa_refresh_token)
    await zalo.init()
    checker = CustomsChecker(settings)
    worker = Worker(db, checker, zalo, settings.check_interval_minutes)

    app.state.db = db
    app.state.zalo = zalo
    app.state.worker = worker
    app.state.commands = CommandHandler(db, settings.check_interval_minutes)

    try:
        await checker.start()
    except Exception:  # noqa: BLE001
        log.exception("Không khởi động được Chromium (sẽ thử lại ở lần check đầu tiên)")
    worker.start()
    spawn(worker.run_cycle())  # chạy 1 lượt ngay khi khởi động
    try:
        yield
    finally:
        worker.shutdown()
        await checker.stop()
        await zalo.close()


app = FastAPI(title="Zalo Customs Clearance Bot", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
async def index():
    meta = ""
    if settings.zalo_site_verification:
        meta = f'<meta name="zalo-platform-site-verification" content="{settings.zalo_site_verification}" />'
    return f"<html><head>{meta}</head><body>Zalo Customs Bot is running.</body></html>"


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/{filename}")
async def zalo_verifier_file(filename: str):
    """Phục vụ file xác thực domain Zalo (zalo_verifierXXXX.html) đặt trong thư mục verify/."""
    if re.fullmatch(r"zalo_verifier[\w-]*\.html", filename):
        path = VERIFY_DIR / filename
        if path.is_file():
            return FileResponse(path, media_type="text/html")
    raise HTTPException(404)


@app.post("/webhook")
async def zalo_webhook(request: Request):
    raw = await request.body()
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(400, "Invalid JSON") from None

    if settings.zalo_webhook_secret:
        ok = verify_signature(raw, str(event.get("app_id", settings.app_id)),
                              str(event.get("timestamp", "")), settings.zalo_webhook_secret,
                              request.headers.get("X-ZEvent-Signature"))
        if not ok:
            log.warning("Sai chữ ký webhook, bỏ qua")
            raise HTTPException(401, "Invalid signature")

    # Trả 200 ngay cho Zalo, xử lý nền để không bị timeout/gửi lại
    if event.get("event_name") == "user_send_text":
        user_id = str(event.get("sender", {}).get("id", ""))
        text = str(event.get("message", {}).get("text", ""))
        if user_id and text:
            spawn(handle_text(request.app, user_id, text))
    return {"status": "ok"}


async def handle_text(app: FastAPI, user_id: str, text: str) -> None:
    zalo: ZaloClient = app.state.zalo
    try:
        if settings.allowed_users and user_id not in settings.allowed_users:
            log.info("Từ chối user không có quyền: %s", user_id)
            await zalo.send_text(user_id, f"⛔ Bạn chưa được cấp quyền dùng bot. User ID: {user_id}")
            return
        reply, to_check = await app.state.commands.handle(user_id, text)
        try:
            await zalo.send_text(user_id, reply)
        except Exception:  # noqa: BLE001 - gửi lỗi vẫn tiếp tục check tờ khai
            log.exception("Gửi phản hồi tới %s thất bại", user_id)
        if to_check:
            # Check ngay tờ khai vừa thêm, không đợi chu kỳ kế tiếp
            decl = next((d for d in await app.state.db.list_by_user(user_id)
                         if d.so_tk == to_check.so_tk), None)
            if decl:
                await app.state.worker.check_one(decl)
    except Exception:  # noqa: BLE001
        log.exception("Lỗi xử lý tin nhắn từ %s", user_id)
