"""Zalo OA API client: gửi tin nhắn tư vấn (CS) + tự động refresh access token."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import datetime, timedelta, timezone

import httpx

from .db import Database

log = logging.getLogger(__name__)

SEND_CS_URL = "https://openapi.zalo.me/v3.0/oa/message/cs"
TOKEN_URL = "https://oauth.zaloapp.com/v4/oa/access_token"

# Mã lỗi Zalo liên quan tới access token hết hạn / không hợp lệ
TOKEN_ERROR_CODES = {-216, -124}
MAX_TEXT_LEN = 2000
# Refresh sớm hơn hạn thực tế để tránh token hết hạn giữa chừng
REFRESH_MARGIN = timedelta(minutes=30)


class ZaloError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(f"Zalo error {code}: {message}")
        self.code = code


class ZaloClient:
    def __init__(self, db: Database, app_id: str, secret_key: str,
                 initial_access_token: str, initial_refresh_token: str):
        self.db = db
        self.app_id = app_id
        self.secret_key = secret_key
        self._initial_access = initial_access_token
        self._initial_refresh = initial_refresh_token
        self._access_token: str = ""
        self._refresh_token: str = ""
        self._expires_at: datetime = datetime.min.replace(tzinfo=timezone.utc)
        self._lock = asyncio.Lock()
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))

    async def init(self) -> None:
        """Ưu tiên token đã lưu trong DB (vì refresh token xoay vòng), fallback .env."""
        stored = await self.db.get_tokens()
        if stored:
            self._access_token, self._refresh_token, exp = stored
            self._expires_at = datetime.fromisoformat(exp)
            log.info("Đã nạp Zalo token từ DB (hết hạn lúc %s)", exp)
        else:
            self._access_token = self._initial_access
            self._refresh_token = self._initial_refresh
            # Không biết hạn của token trong .env -> giả định còn 1 giờ, sẽ refresh sớm.
            self._expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
            if self._access_token and self._refresh_token:
                await self.db.save_tokens(self._access_token, self._refresh_token,
                                          self._expires_at.isoformat(timespec="seconds"))
            log.info("Đã nạp Zalo token từ .env")

    async def close(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ token
    def _needs_refresh(self) -> bool:
        return datetime.now(timezone.utc) >= self._expires_at - REFRESH_MARGIN

    async def ensure_fresh_token(self) -> None:
        if self._needs_refresh():
            await self.refresh_access_token()

    async def refresh_access_token(self, rejected_token: str | None = None) -> None:
        """Refresh token. `rejected_token`: token vừa bị Zalo từ chối -> refresh bất kể hạn."""
        async with self._lock:
            # Một coroutine khác có thể đã refresh trong lúc chờ lock
            if rejected_token is not None:
                if self._access_token != rejected_token:
                    return
            elif not self._needs_refresh():
                return
            if not self._refresh_token:
                raise ZaloError(-1, "Chưa cấu hình OA_REFRESH_TOKEN")
            resp = await self._http.post(
                TOKEN_URL,
                headers={"secret_key": self.secret_key,
                         "Content-Type": "application/x-www-form-urlencoded"},
                data={"refresh_token": self._refresh_token, "app_id": self.app_id,
                      "grant_type": "refresh_token"},
            )
            data = resp.json()
            if "access_token" not in data:
                # Ví dụ: {"error": -14014, "error_name": "Invalid refresh token", ...}
                raise ZaloError(int(data.get("error", -1)),
                                str(data.get("error_description") or data.get("error_name") or data))
            self._access_token = data["access_token"]
            self._refresh_token = data.get("refresh_token", self._refresh_token)
            expires_in = int(data.get("expires_in", 90000))
            self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
            await self.db.save_tokens(self._access_token, self._refresh_token,
                                      self._expires_at.isoformat(timespec="seconds"))
            log.info("Đã refresh Zalo access token, hết hạn lúc %s", self._expires_at.isoformat())

    # --------------------------------------------------------------- messaging
    async def send_text(self, user_id: str, text: str) -> None:
        for chunk in _split(text, MAX_TEXT_LEN):
            await self._send_chunk(user_id, chunk)

    async def _send_chunk(self, user_id: str, text: str) -> None:
        payload = {"recipient": {"user_id": user_id}, "message": {"text": text}}
        await self.ensure_fresh_token()
        for attempt in range(2):
            token = self._access_token
            resp = await self._http.post(
                SEND_CS_URL,
                headers={"access_token": token, "Content-Type": "application/json"},
                json=payload,
            )
            data = resp.json()
            code = int(data.get("error", 0))
            if code == 0:
                return
            if code in TOKEN_ERROR_CODES and attempt == 0:
                log.warning("Access token bị từ chối (%s), refresh và gửi lại", code)
                await self.refresh_access_token(rejected_token=token)
                continue
            raise ZaloError(code, str(data.get("message")))


def _split(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    chunks, buf = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(line[:size])
            line = line[size:]
        if len(buf) + len(line) > size:
            chunks.append(buf)
            buf = ""
        buf += line
    if buf:
        chunks.append(buf)
    return chunks


def verify_signature(raw_body: bytes, app_id: str, timestamp: str, oa_secret: str,
                     signature_header: str | None) -> bool:
    """Xác thực header X-ZEvent-Signature: mac=sha256(appId + data + timeStamp + OASecretKey)."""
    if not signature_header:
        return False
    expected = hashlib.sha256(
        (app_id + raw_body.decode("utf-8") + str(timestamp) + oa_secret).encode("utf-8")
    ).hexdigest()
    received = signature_header.split("=", 1)[-1].strip()
    return hmac.compare_digest(expected, received)
