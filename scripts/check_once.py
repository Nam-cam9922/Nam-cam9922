"""Tra cứu thử 1 tờ khai, KHÔNG cần Zalo. Dùng để kiểm tra Playwright + trang Hải quan.

    python scripts/check_once.py 0314883211 108854042030 06B1 26/11/2026
    python scripts/check_once.py ... --show     # mở trình duyệt có giao diện để quan sát

Kết quả ghi vào thư mục debug/: before.png, after.png, page.html, inputs.txt
-> gửi các file này nếu bot không đọc được trang.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from playwright.async_api import async_playwright  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.customs_checker import CustomsChecker  # noqa: E402

OUT = Path("debug")


async def dump_page(url: str, headless: bool, executable: str = "") -> None:
    """Chụp trang + liệt kê các ô nhập/nút để biết selector thật."""
    OUT.mkdir(exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless, executable_path=executable or None)
        page = await browser.new_page(ignore_https_errors=True)
        resp = await page.goto(url, wait_until="networkidle", timeout=60000)
        print(f"[1] Mở trang: HTTP {resp.status if resp else '?'} -> {page.url}")
        await page.screenshot(path=OUT / "before.png", full_page=True)
        (OUT / "page.html").write_text(await page.content(), encoding="utf-8")
        items = await page.evaluate("""() => [...document.querySelectorAll('input,button,a,label,select')]
            .filter(e => e.offsetParent !== null)
            .map(e => `${e.tagName} id=${e.id} name=${e.name||''} type=${e.type||''} text=${(e.innerText||e.value||e.placeholder||'').trim().slice(0,50)}`)""")
        (OUT / "inputs.txt").write_text("\n".join(items), encoding="utf-8")
        print(f"    Tìm thấy {len(items)} phần tử -> debug/inputs.txt, debug/page.html, debug/before.png")
        await browser.close()


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("ma_dn"); p.add_argument("so_tk"); p.add_argument("ma_hq"); p.add_argument("ngay_tk")
    p.add_argument("--show", action="store_true", help="hiện trình duyệt")
    a = p.parse_args()

    s = get_settings()
    s.headless = not a.show
    s.debug_screenshots = True
    try:
        await dump_page(s.customs_url, s.headless, s.browser_executable_path)
    except Exception as e:  # noqa: BLE001
        print(f"[1] KHÔNG mở được trang Hải quan: {e}")
        print("    -> Kiểm tra mạng / máy có ở Việt Nam không / đã chạy `playwright install chromium` chưa.")
        return

    print("[2] Điền form và bấm 'Lấy thông tin'...")
    checker = CustomsChecker(s)
    try:
        r = await checker.check(a.ma_dn, a.so_tk, a.ma_hq, a.ngay_tk)
    finally:
        await checker.stop()
    print(f"[3] KẾT QUẢ: {r.status.value.upper()} - {r.message}")
    if r.status.value == "unknown":
        print("    -> Xem ảnh trong debug_screenshots/ và gửi kèm debug/inputs.txt để chỉnh selector.")


if __name__ == "__main__":
    asyncio.run(main())
