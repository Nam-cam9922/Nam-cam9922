import pytest

from app.commands import CommandError, CommandHandler, parse_check_args
from app.db import Database


def test_parse_ok():
    a = parse_check_args(["0314883211", "108854042030", "06b1", "26/11/2026"])
    assert (a.ma_dn, a.so_tk, a.ma_hq, a.ngay_tk) == ("0314883211", "108854042030", "06B1", "26/11/2026")


def test_parse_normalizes_date():
    assert parse_check_args(["0314883211", "108854042030", "06B1", "1-2-2026"]).ngay_tk == "01/02/2026"


@pytest.mark.parametrize("args", [
    ["0314883211", "108854042030", "06B1"],
    ["031488", "108854042030", "06B1", "26/11/2026"],
    ["0314883211", "1088540", "06B1", "26/11/2026"],
    ["0314883211", "108854042030", "06B1", "31/02/2026"],
])
def test_parse_errors(args):
    with pytest.raises(CommandError):
        parse_check_args(args)


@pytest.mark.asyncio
async def test_flow(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    await db.init()
    h = CommandHandler(db, 5)

    reply, to_check = await h.handle("u1", "/check 0314883211 108854042030 06B1 26/11/2026")
    assert "Đã nhận theo dõi tờ khai 108854042030" in reply and to_check
    reply, _ = await h.handle("u1", "/check 0314883211 108854042030 06B1 26/11/2026")
    assert "cập nhật" in reply

    reply, _ = await h.handle("u1", "/list")
    assert "108854042030" in reply and "Đang theo dõi" in reply
    assert "chưa theo dõi" in (await h.handle("u2", "/list"))[0]

    decl = (await db.list_pending())[0]
    assert await db.mark_cleared(decl.id, "ok") is True
    assert await db.mark_cleared(decl.id, "ok") is False  # không báo trùng
    assert "ĐÃ THÔNG QUAN" in (await h.handle("u1", "/list"))[0]

    assert "Đã xóa" in (await h.handle("u1", "/xoa 108854042030"))[0]
    assert "Không tìm thấy" in (await h.handle("u1", "/xoa 108854042030"))[0]
    assert "/check" in (await h.handle("u1", "xin chào"))[0]
