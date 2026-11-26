"""Phân tích & xử lý lệnh chat: /check, /list, /xoa, /help."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from .db import STATUS_CLEARED, Database

VN_TZ = timezone(timedelta(hours=7))

HELP_TEXT = (
    "🤖 Bot theo dõi thông quan tờ khai Hải quan\n\n"
    "• Thêm tờ khai:\n/check <Mã_DN> <Số_TK> <Mã_HQ> <Ngày_TK>\n"
    "VD: /check 0314883211 108854042030 06B1 26/11/2026\n\n"
    "• Xem danh sách: /list\n"
    "• Xóa tờ khai: /xoa <Số_TK>\n"
    "• Hướng dẫn: /help"
)


class CommandError(ValueError):
    pass


@dataclass
class CheckArgs:
    ma_dn: str
    so_tk: str
    ma_hq: str
    ngay_tk: str


def parse_check_args(args: list[str]) -> CheckArgs:
    if len(args) != 4:
        raise CommandError("Sai cú pháp. Dùng:\n/check <Mã_DN> <Số_TK> <Mã_HQ> <Ngày_TK>\n"
                           "VD: /check 0314883211 108854042030 06B1 26/11/2026")
    ma_dn, so_tk, ma_hq, ngay_tk = args
    if not re.fullmatch(r"\d{10}(-?\d{3})?", ma_dn):
        raise CommandError(f"Mã DN '{ma_dn}' không hợp lệ (10 hoặc 13 chữ số).")
    if not re.fullmatch(r"\d{12}", so_tk):
        raise CommandError(f"Số tờ khai '{so_tk}' không hợp lệ (12 chữ số).")
    ma_hq = ma_hq.upper()
    if not re.fullmatch(r"[0-9A-Z]{2,6}", ma_hq):
        raise CommandError(f"Mã HQ '{ma_hq}' không hợp lệ (VD: 06B1, 02CI).")
    ngay_tk = ngay_tk.replace("-", "/").replace(".", "/")
    try:
        d = datetime.strptime(ngay_tk, "%d/%m/%Y")
    except ValueError:
        raise CommandError(f"Ngày tờ khai '{ngay_tk}' không hợp lệ (định dạng dd/mm/yyyy).") from None
    return CheckArgs(ma_dn.replace("-", ""), so_tk, ma_hq, d.strftime("%d/%m/%Y"))


def parse(text: str) -> tuple[str, list[str]]:
    parts = text.strip().split()
    if not parts:
        return "", []
    cmd = parts[0].lower()
    if not cmd.startswith("/"):
        return "", parts
    return cmd, parts[1:]


def _fmt_time(iso: str | None) -> str:
    if not iso:
        return "chưa kiểm tra"
    return datetime.fromisoformat(iso).astimezone(VN_TZ).strftime("%H:%M %d/%m")


class CommandHandler:
    def __init__(self, db: Database, interval_minutes: int):
        self.db = db
        self.interval = interval_minutes

    async def handle(self, user_id: str, text: str) -> tuple[str, CheckArgs | None]:
        """Trả về (tin nhắn phản hồi, tờ khai cần check ngay nếu có)."""
        cmd, args = parse(text)
        try:
            if cmd == "/check":
                a = parse_check_args(args)
                is_new = await self.db.upsert_declaration(user_id, a.ma_dn, a.so_tk, a.ma_hq, a.ngay_tk)
                verb = "Đã nhận theo dõi" if is_new else "Đã cập nhật & theo dõi lại"
                return (
                    f"📥 {verb} tờ khai {a.so_tk}\n"
                    f"• Mã DN: {a.ma_dn}\n• Mã HQ: {a.ma_hq}\n• Ngày TK: {a.ngay_tk}\n"
                    f"Bot sẽ kiểm tra ngay và lặp lại mỗi {self.interval} phút. "
                    "Khi có mã vạch bot sẽ báo bạn."
                ), a
            if cmd == "/list":
                return await self._list(user_id), None
            if cmd in ("/xoa", "/xóa", "/delete", "/del"):
                if len(args) != 1:
                    raise CommandError("Cú pháp: /xoa <Số_tờ_khai>")
                ok = await self.db.delete_declaration(user_id, args[0])
                return (f"🗑️ Đã xóa tờ khai {args[0]} khỏi danh sách theo dõi." if ok
                        else f"Không tìm thấy tờ khai {args[0]} trong danh sách của bạn."), None
            return HELP_TEXT, None
        except CommandError as e:
            return f"⚠️ {e}", None

    async def _list(self, user_id: str) -> str:
        items = await self.db.list_by_user(user_id)
        if not items:
            return "Bạn chưa theo dõi tờ khai nào.\nThêm bằng: /check <Mã_DN> <Số_TK> <Mã_HQ> <Ngày_TK>"
        lines = [f"📋 Danh sách tờ khai ({len(items)}):"]
        for i, d in enumerate(items, 1):
            if d.status == STATUS_CLEARED:
                state = f"✅ ĐÃ THÔNG QUAN ({_fmt_time(d.cleared_at)})"
            else:
                state = "⏳ Đang theo dõi"
            lines.append(
                f"\n{i}. {d.so_tk} | {d.ma_hq} | {d.ngay_tk}\n   {state}\n"
                f"   Lần check cuối: {_fmt_time(d.last_checked_at)} (#{d.check_count})"
                + (f"\n   Kết quả: {d.last_message}" if d.last_message and d.status != STATUS_CLEARED else "")
            )
        return "\n".join(lines)
