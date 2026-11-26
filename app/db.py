"""Lớp truy cập SQLite (aiosqlite)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS declarations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT    NOT NULL,
    ma_dn           TEXT    NOT NULL,
    so_tk           TEXT    NOT NULL,
    ma_hq           TEXT    NOT NULL,
    ngay_tk         TEXT    NOT NULL,          -- dd/mm/yyyy
    status          TEXT    NOT NULL DEFAULT 'pending',  -- pending | cleared
    last_message    TEXT,
    check_count     INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL,
    last_checked_at TEXT,
    cleared_at      TEXT,
    UNIQUE(user_id, so_tk)
);
CREATE INDEX IF NOT EXISTS idx_decl_status ON declarations(status);

CREATE TABLE IF NOT EXISTS oa_tokens (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    access_token  TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires_at    TEXT NOT NULL,   -- ISO8601 UTC
    updated_at    TEXT NOT NULL
);
"""

STATUS_PENDING = "pending"
STATUS_CLEARED = "cleared"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Declaration:
    id: int
    user_id: str
    ma_dn: str
    so_tk: str
    ma_hq: str
    ngay_tk: str
    status: str
    last_message: str | None
    check_count: int
    created_at: str
    last_checked_at: str | None
    cleared_at: str | None


class Database:
    def __init__(self, path: str):
        self.path = path

    async def init(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(SCHEMA)
            await db.commit()

    def _connect(self) -> aiosqlite.Connection:
        return aiosqlite.connect(self.path, timeout=30)

    # ---------- declarations ----------
    async def upsert_declaration(
        self, user_id: str, ma_dn: str, so_tk: str, ma_hq: str, ngay_tk: str
    ) -> bool:
        """Thêm/cập nhật tờ khai. Trả về True nếu là tờ khai mới."""
        async with self._connect() as db:
            cur = await db.execute(
                "SELECT id FROM declarations WHERE user_id=? AND so_tk=?", (user_id, so_tk)
            )
            existed = await cur.fetchone() is not None
            await db.execute(
                """
                INSERT INTO declarations (user_id, ma_dn, so_tk, ma_hq, ngay_tk, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, so_tk) DO UPDATE SET
                    ma_dn=excluded.ma_dn, ma_hq=excluded.ma_hq, ngay_tk=excluded.ngay_tk,
                    status=excluded.status, last_message=NULL, check_count=0,
                    last_checked_at=NULL, cleared_at=NULL
                """,
                (user_id, ma_dn, so_tk, ma_hq, ngay_tk, STATUS_PENDING, now_iso()),
            )
            await db.commit()
            return not existed

    async def delete_declaration(self, user_id: str, so_tk: str) -> bool:
        async with self._connect() as db:
            cur = await db.execute(
                "DELETE FROM declarations WHERE user_id=? AND so_tk=?", (user_id, so_tk)
            )
            await db.commit()
            return cur.rowcount > 0

    async def list_by_user(self, user_id: str) -> list[Declaration]:
        return await self._query(
            "SELECT * FROM declarations WHERE user_id=? ORDER BY status DESC, created_at", (user_id,)
        )

    async def list_pending(self) -> list[Declaration]:
        return await self._query(
            "SELECT * FROM declarations WHERE status=? ORDER BY last_checked_at IS NOT NULL, last_checked_at",
            (STATUS_PENDING,),
        )

    async def get(self, decl_id: int) -> Declaration | None:
        rows = await self._query("SELECT * FROM declarations WHERE id=?", (decl_id,))
        return rows[0] if rows else None

    async def record_check(self, decl_id: int, message: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "UPDATE declarations SET last_message=?, last_checked_at=?, check_count=check_count+1 WHERE id=?",
                (message, now_iso(), decl_id),
            )
            await db.commit()

    async def mark_cleared(self, decl_id: int, message: str) -> bool:
        """Đánh dấu đã thông quan. Trả về True nếu đây là lần chuyển trạng thái đầu tiên
        (tránh gửi thông báo trùng khi 2 lượt check chạy song song)."""
        async with self._connect() as db:
            cur = await db.execute(
                """UPDATE declarations
                   SET status=?, last_message=?, last_checked_at=?, cleared_at=?, check_count=check_count+1
                   WHERE id=? AND status=?""",
                (STATUS_CLEARED, message, now_iso(), now_iso(), decl_id, STATUS_PENDING),
            )
            await db.commit()
            return cur.rowcount > 0

    async def _query(self, sql: str, params: tuple) -> list[Declaration]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            return [Declaration(**dict(r)) for r in rows]

    # ---------- tokens ----------
    async def get_tokens(self) -> tuple[str, str, str] | None:
        async with self._connect() as db:
            cur = await db.execute(
                "SELECT access_token, refresh_token, expires_at FROM oa_tokens WHERE id=1"
            )
            row = await cur.fetchone()
            return tuple(row) if row else None  # type: ignore[return-value]

    async def save_tokens(self, access_token: str, refresh_token: str, expires_at: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO oa_tokens (id, access_token, refresh_token, expires_at, updated_at)
                   VALUES (1, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET access_token=excluded.access_token,
                       refresh_token=excluded.refresh_token, expires_at=excluded.expires_at,
                       updated_at=excluded.updated_at""",
                (access_token, refresh_token, expires_at, now_iso()),
            )
            await db.commit()
