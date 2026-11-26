import os
from pathlib import Path

import pytest

from app.config import Settings
from app.customs_checker import CheckStatus, CustomsChecker, classify
from app.zalo_client import _split, verify_signature


def test_classify():
    base = "Lấy thông tin mã vạch container\nMã doanh nghiệp"
    assert classify(base, base, False) is None
    r = classify(base + "\nTờ khai chưa đủ điều kiện qua khu vực giám sát", base, False)
    assert r.status == CheckStatus.PENDING and "chưa đủ điều kiện" in r.message
    assert classify(base + "\nBẢNG KÊ CONTAINER", base, False).status == CheckStatus.CLEARED
    assert classify(base, base, True).status == CheckStatus.CLEARED


def test_signature():
    import hashlib
    body, ts = b'{"a":1}', "123"
    mac = hashlib.sha256(("app" + body.decode() + ts + "sec").encode()).hexdigest()
    assert verify_signature(body, "app", ts, "sec", f"mac={mac}")
    assert not verify_signature(body, "app", ts, "wrong", f"mac={mac}")


def test_split():
    assert _split("abc", 10) == ["abc"]
    parts = _split("x" * 25, 10)
    assert "".join(parts) == "x" * 25 and all(len(p) <= 10 for p in parts)


CHROMIUM = os.environ.get("BROWSER_EXECUTABLE_PATH", "")


@pytest.mark.asyncio
@pytest.mark.parametrize("so_tk,expected", [
    ("108854042030", CheckStatus.CLEARED),
    ("108854042031", CheckStatus.PENDING),
])
async def test_checker_against_mock_page(so_tk, expected):
    url = (Path(__file__).parent / "fixtures" / "mock_customs.html").resolve().as_uri()
    s = Settings(_env_file=None, customs_url=url, browser_executable_path=CHROMIUM, check_timeout_seconds=15)
    checker = CustomsChecker(s)
    try:
        r = await checker.check("0314883211", so_tk, "06B1", "26/11/2026")
    finally:
        await checker.stop()
    assert r.status == expected, r.message


@pytest.mark.asyncio
async def test_checker_network_error_does_not_raise():
    s = Settings(_env_file=None, customs_url="http://127.0.0.1:9/", browser_executable_path=CHROMIUM,
                 check_timeout_seconds=5)
    checker = CustomsChecker(s)
    try:
        r = await checker.check("0314883211", "108854042030", "06B1", "26/11/2026")
    finally:
        await checker.stop()
    assert r.status == CheckStatus.UNKNOWN
