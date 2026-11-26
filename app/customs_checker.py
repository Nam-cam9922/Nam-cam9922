"""Tra cứu trạng thái tờ khai trên https://pus.customs.gov.vn/faces/ContainerBarcode bằng Playwright.

Trang dùng Oracle ADF Faces (id dạng `pt1:it1::content`, submit bằng AJAX/PPR), nên
module này KHÔNG phụ thuộc id cố định mà dò ô nhập theo nhãn tiếng Việt. Nếu trang đổi
giao diện, có thể ghi đè selector qua biến môi trường SELECTOR_* (xem .env.example).
"""
from __future__ import annotations

import asyncio
import enum
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass

from playwright.async_api import (
    Browser,
    Error as PlaywrightError,
    Locator,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeout,
    async_playwright,
)

from .config import Settings

log = logging.getLogger(__name__)


class CheckStatus(str, enum.Enum):
    CLEARED = "cleared"       # Đã có bảng kê mã vạch -> đã thông quan
    PENDING = "pending"       # Trang báo lỗi nghiệp vụ (chưa đủ điều kiện, không tìm thấy...)
    UNKNOWN = "unknown"       # Lỗi mạng / timeout / không đọc được kết quả -> thử lại chu kỳ sau


@dataclass
class CheckResult:
    status: CheckStatus
    message: str


# Nhãn của 4 ô nhập (so khớp không dấu, không phân biệt hoa thường)
FIELD_LABELS = {
    "ma_dn": [r"ma\s*(doanh\s*nghiep|dn)", r"ma\s*so\s*thue"],
    "so_tk": [r"so\s*to\s*khai", r"so\s*tk"],
    "ma_hq": [r"ma\s*(hai\s*quan|hq)", r"ma\s*cuc|chi\s*cuc"],
    "ngay_tk": [r"ngay\s*(to\s*khai|tk|dang\s*ky)"],
}
FIELD_ORDER = ["ma_dn", "so_tk", "ma_hq", "ngay_tk"]

# Thông báo cho thấy tờ khai CHƯA có mã vạch (so khớp không dấu)
NOT_READY_PATTERNS = [
    r"khong tim thay",
    r"chua du dieu kien",
    r"khong ton tai",
    r"chua (duoc )?thong quan",
    r"chua (duoc )?giai phong",
    r"khong co du lieu",
    r"khong hop le",
    r"sai (ma|so|ngay)",
    r"chua co thong tin",
]
# Dấu hiệu đã có bảng kê mã vạch
READY_TEXT_PATTERNS = [r"bang ke", r"danh sach container", r"so hieu container", r"so container"]
PRINT_BUTTON_RE = re.compile(r"^\s*(in\b|in trang|in bảng kê|in mã vạch|print)", re.I)
SUBMIT_TEXT_RE = re.compile(r"lấy\s*thông\s*tin|lay\s*thong\s*tin", re.I)


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower()


def classify(page_text: str, baseline_text: str, has_print_button: bool) -> CheckResult | None:
    """Phân loại kết quả dựa trên nội dung trang sau khi bấm 'Lấy thông tin'.
    Trả None nếu chưa thấy kết quả (đang tải)."""
    text = strip_accents(page_text)
    base = strip_accents(baseline_text)

    for pat in NOT_READY_PATTERNS:
        m = re.search(pat, text)
        if m and not re.search(pat, base):
            return CheckResult(CheckStatus.PENDING, _extract_sentence(page_text, m.start()))

    new_ready_text = any(re.search(p, text) and not re.search(p, base) for p in READY_TEXT_PATTERNS)
    if has_print_button or new_ready_text:
        return CheckResult(CheckStatus.CLEARED, "Đã có bảng kê mã vạch container")
    return None


def _extract_sentence(original: str, pos: int, width: int = 160) -> str:
    """Lấy đoạn thông báo lỗi quanh vị trí khớp (vị trí trên chuỗi không dấu ~ chuỗi gốc)."""
    start = original.rfind("\n", 0, pos) + 1
    end = original.find("\n", pos)
    end = len(original) if end == -1 else end
    snippet = original[start:end].strip()
    return snippet[:width] or "Chưa có mã vạch"


class CustomsChecker:
    def __init__(self, settings: Settings):
        self.s = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._browser_lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(max(1, settings.max_concurrent_checks))

    async def start(self) -> None:
        await self._ensure_browser()

    async def stop(self) -> None:
        try:
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        except Exception:  # noqa: BLE001
            log.exception("Lỗi khi đóng trình duyệt")
        self._browser = None
        self._pw = None

    async def _ensure_browser(self) -> Browser:
        async with self._browser_lock:
            if self._browser and self._browser.is_connected():
                return self._browser
            if self._pw is None:
                self._pw = await async_playwright().start()
            kwargs: dict = {"headless": self.s.headless,
                            "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            if self.s.browser_executable_path:
                kwargs["executable_path"] = self.s.browser_executable_path
            self._browser = await self._pw.chromium.launch(**kwargs)
            log.info("Đã khởi động Chromium headless=%s", self.s.headless)
            return self._browser

    async def check(self, ma_dn: str, so_tk: str, ma_hq: str, ngay_tk: str) -> CheckResult:
        """Không bao giờ raise: mọi lỗi đều trả về CheckStatus.UNKNOWN."""
        async with self._sem:
            try:
                return await asyncio.wait_for(
                    self._check(ma_dn, so_tk, ma_hq, ngay_tk),
                    timeout=self.s.check_timeout_seconds + 15,
                )
            except (PlaywrightTimeout, asyncio.TimeoutError):
                return CheckResult(CheckStatus.UNKNOWN, "Hết thời gian chờ trang Hải quan")
            except PlaywrightError as e:
                msg = str(e).splitlines()[0][:200]
                if "closed" in msg.lower() or "disconnected" in msg.lower():
                    await self.stop()  # khởi động lại browser ở lần sau
                return CheckResult(CheckStatus.UNKNOWN, f"Lỗi trình duyệt/mạng: {msg}")
            except Exception as e:  # noqa: BLE001
                log.exception("Lỗi không mong đợi khi tra cứu %s", so_tk)
                return CheckResult(CheckStatus.UNKNOWN, f"Lỗi: {e}"[:200])

    async def _check(self, ma_dn: str, so_tk: str, ma_hq: str, ngay_tk: str) -> CheckResult:
        browser = await self._ensure_browser()
        context = await browser.new_context(
            ignore_https_errors=True, locale="vi-VN",
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
        )
        timeout_ms = self.s.check_timeout_seconds * 1000
        context.set_default_timeout(timeout_ms)
        page = await context.new_page()
        try:
            resp = await page.goto(self.s.customs_url, wait_until="domcontentloaded", timeout=timeout_ms)
            if resp is not None and resp.status >= 500:
                return CheckResult(CheckStatus.UNKNOWN, f"Trang Hải quan lỗi HTTP {resp.status}")
            await page.wait_for_load_state("networkidle", timeout=timeout_ms)

            values = {"ma_dn": ma_dn, "so_tk": so_tk, "ma_hq": ma_hq, "ngay_tk": ngay_tk}
            fields = await self._locate_fields(page)
            for key in FIELD_ORDER:
                await _fill(fields[key], values[key])

            baseline = await _body_text(page)
            submit = await self._locate_submit(page)
            await submit.click()

            # ADF submit bằng AJAX -> poll nội dung trang cho tới khi thấy kết quả
            deadline = time.monotonic() + self.s.check_timeout_seconds
            while time.monotonic() < deadline:
                await page.wait_for_timeout(1000)
                text = await _body_text(page)
                result = classify(text, baseline, await _has_print_button(page))
                if result:
                    return result
            await self._debug_screenshot(page, so_tk)
            return CheckResult(CheckStatus.UNKNOWN, "Không đọc được kết quả từ trang Hải quan")
        finally:
            await context.close()

    # ------------------------------------------------------------ locating
    async def _locate_fields(self, page: Page) -> dict[str, Locator]:
        overrides = {"ma_dn": self.s.selector_ma_dn, "so_tk": self.s.selector_so_tk,
                     "ma_hq": self.s.selector_ma_hq, "ngay_tk": self.s.selector_ngay_tk}
        found: dict[str, Locator] = {}
        for key in FIELD_ORDER:
            if overrides[key]:
                found[key] = page.locator(overrides[key]).first
                continue
            loc = await _find_by_label(page, FIELD_LABELS[key])
            if loc is not None:
                found[key] = loc

        missing = [k for k in FIELD_ORDER if k not in found]
        if missing:
            # Fallback: 4 ô text hiển thị đầu tiên theo thứ tự DN, TK, HQ, Ngày
            inputs = page.locator(
                "input:visible:not([type=hidden]):not([type=submit]):not([type=button])"
                ":not([type=checkbox]):not([type=radio]):not([readonly])"
            )
            count = await inputs.count()
            if count < 4:
                raise PlaywrightError(f"Không tìm thấy đủ ô nhập (thiếu {missing}, chỉ có {count} input)")
            log.warning("Không dò được nhãn cho %s, dùng thứ tự input trên trang", missing)
            for i, key in enumerate(FIELD_ORDER):
                found.setdefault(key, inputs.nth(i))
        return found

    async def _locate_submit(self, page: Page) -> Locator:
        if self.s.selector_submit:
            return page.locator(self.s.selector_submit).first
        candidates = [
            page.get_by_role("button", name=SUBMIT_TEXT_RE),
            page.get_by_role("link", name=SUBMIT_TEXT_RE),
            page.locator("input[type=submit], input[type=button]").filter(has_text=SUBMIT_TEXT_RE),
            page.locator(f"xpath=//input[@type='submit' or @type='button'][contains(@value,'Lấy thông tin')]"),
            page.get_by_text(SUBMIT_TEXT_RE),
        ]
        for loc in candidates:
            if await loc.count() > 0 and await loc.first.is_visible():
                return loc.first
        raise PlaywrightError("Không tìm thấy nút 'Lấy thông tin'")

    async def _debug_screenshot(self, page: Page, so_tk: str) -> None:
        if not self.s.debug_screenshots:
            return
        try:
            os.makedirs("debug_screenshots", exist_ok=True)
            path = f"debug_screenshots/{so_tk}_{int(time.time())}.png"
            await page.screenshot(path=path, full_page=True)
            log.info("Đã lưu ảnh debug: %s", path)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- helpers
async def _find_by_label(page: Page, patterns: list[str]) -> Locator | None:
    """Tìm input theo <label for=...> hoặc theo ô chữ đứng cạnh (layout bảng của ADF)."""
    pairs = await page.evaluate(
        """() => {
          const out = [];
          const isInput = el => el && el.tagName === 'INPUT' &&
              !['hidden','submit','button','checkbox','radio'].includes((el.type||'').toLowerCase());
          const sel = el => el.id ? '#' + CSS.escape(el.id)
                                  : (el.name ? `input[name="${el.name}"]` : null);
          document.querySelectorAll('label').forEach(l => {
            let inp = l.htmlFor ? document.getElementById(l.htmlFor) : l.querySelector('input');
            if (isInput(inp) && sel(inp)) out.push([l.innerText, sel(inp)]);
          });
          // Layout bảng: <td>Nhãn</td><td><input></td>
          document.querySelectorAll('input').forEach(inp => {
            if (!isInput(inp) || !sel(inp)) return;
            const td = inp.closest('td');
            const prev = td && td.previousElementSibling;
            if (prev && prev.innerText.trim()) out.push([prev.innerText, sel(inp)]);
            if (inp.placeholder) out.push([inp.placeholder, sel(inp)]);
            if (inp.title) out.push([inp.title, sel(inp)]);
          });
          return out;
        }"""
    )
    for pat in patterns:
        for label, selector in pairs:
            if re.search(pat, strip_accents(label or "")):
                return page.locator(selector).first
    return None


async def _fill(loc: Locator, value: str) -> None:
    await loc.click()
    await loc.fill("")
    await loc.fill(value)
    # Tab để kích hoạt sự kiện change/blur (ADF autoSubmit, inputDate)
    await loc.press("Tab")


async def _body_text(page: Page) -> str:
    try:
        return await page.locator("body").inner_text(timeout=5000)
    except PlaywrightError:
        return ""


async def _has_print_button(page: Page) -> bool:
    loc = page.locator("button:visible, a:visible, input[type=button]:visible, input[type=submit]:visible")
    count = min(await loc.count(), 200)
    for i in range(count):
        el = loc.nth(i)
        try:
            label = (await el.inner_text(timeout=500)) or (await el.get_attribute("value") or "")
        except PlaywrightError:
            continue
        if PRINT_BUTTON_RE.search(label.strip()):
            return True
    return False
