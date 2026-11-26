"""Background worker: định kỳ kiểm tra các tờ khai đang chờ và gửi thông báo Zalo."""
from __future__ import annotations

import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from .customs_checker import CheckStatus, CustomsChecker
from .db import Database, Declaration
from .zalo_client import ZaloClient

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, db: Database, checker: CustomsChecker, zalo: ZaloClient, interval_minutes: int):
        self.db = db
        self.checker = checker
        self.zalo = zalo
        self.interval = interval_minutes
        self.scheduler = AsyncIOScheduler(timezone="Asia/Ho_Chi_Minh")
        self._in_flight: set[int] = set()  # tránh check trùng 1 tờ khai cùng lúc

    def start(self) -> None:
        self.scheduler.add_job(
            self.run_cycle, "interval", minutes=self.interval, id="check_cycle",
            max_instances=1, coalesce=True, misfire_grace_time=60,
        )
        # Chủ động refresh token mỗi giờ (chỉ refresh thật khi gần hết hạn)
        self.scheduler.add_job(self._refresh_token_job, "interval", minutes=60, id="token_refresh",
                               max_instances=1, coalesce=True)
        self.scheduler.start()
        log.info("Worker đã chạy: kiểm tra mỗi %s phút", self.interval)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    async def _refresh_token_job(self) -> None:
        try:
            await self.zalo.ensure_fresh_token()
        except Exception:  # noqa: BLE001
            log.exception("Refresh Zalo token thất bại")

    async def run_cycle(self) -> None:
        try:
            pending = await self.db.list_pending()
        except Exception:  # noqa: BLE001
            log.exception("Không đọc được danh sách tờ khai")
            return
        if not pending:
            return
        log.info("Bắt đầu chu kỳ kiểm tra %d tờ khai", len(pending))
        # Semaphore trong checker giới hạn số trình duyệt chạy song song
        await asyncio.gather(*(self.check_one(d) for d in pending), return_exceptions=True)

    async def check_one(self, decl: Declaration) -> None:
        if decl.id in self._in_flight:
            return
        self._in_flight.add(decl.id)
        try:
            result = await self.checker.check(decl.ma_dn, decl.so_tk, decl.ma_hq, decl.ngay_tk)
            log.info("Tờ khai %s -> %s: %s", decl.so_tk, result.status.value, result.message)

            # Tờ khai có thể đã bị /xoa trong lúc đang check
            if await self.db.get(decl.id) is None:
                return

            if result.status == CheckStatus.CLEARED:
                if await self.db.mark_cleared(decl.id, result.message):
                    await self._notify(
                        decl.user_id,
                        f"✅ Tờ khai {decl.so_tk} ĐÃ THÔNG QUAN / CÓ MÃ VẠCH!\n"
                        f"• Mã DN: {decl.ma_dn}\n• Mã HQ: {decl.ma_hq}\n• Ngày TK: {decl.ngay_tk}\n"
                        f"In bảng kê tại: https://pus.customs.gov.vn/faces/ContainerBarcode",
                    )
            else:
                # PENDING (chưa đủ điều kiện) hoặc UNKNOWN (lỗi mạng) -> giữ lại, check chu kỳ sau
                await self.db.record_check(decl.id, result.message)
        except Exception:  # noqa: BLE001
            log.exception("Lỗi khi xử lý tờ khai %s", decl.so_tk)
        finally:
            self._in_flight.discard(decl.id)

    async def _notify(self, user_id: str, text: str) -> None:
        try:
            await self.zalo.send_text(user_id, text)
        except Exception:  # noqa: BLE001
            log.exception("Gửi tin Zalo tới %s thất bại", user_id)
