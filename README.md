# Zalo Customs Bot: theo dõi thông quan tờ khai Hải quan

Bot Zalo OA tự động kiểm tra trạng thái **mã vạch container / thông quan** của tờ khai trên
[pus.customs.gov.vn/faces/ContainerBarcode](https://pus.customs.gov.vn/faces/ContainerBarcode)
và nhắn Zalo cho bạn ngay khi tờ khai có mã vạch.

**Stack:** Python 3.11+ · FastAPI · Playwright (Chromium headless) · APScheduler · SQLite (aiosqlite) · httpx

## Lệnh chat

| Lệnh | Ý nghĩa |
|---|---|
| `/check <Mã_DN> <Số_TK> <Mã_HQ> <Ngày_TK>` | Thêm tờ khai cần theo dõi. VD: `/check 0314883211 108854042030 06B1 26/11/2026` |
| `/list` | Xem các tờ khai đang theo dõi + trạng thái + kết quả lần check cuối |
| `/xoa <Số_TK>` | Xóa tờ khai khỏi danh sách |
| `/help` | Hướng dẫn |

Khi nhận `/check`, bot kiểm tra **ngay lập tức**, sau đó lặp lại mỗi `CHECK_INTERVAL_MINUTES` phút
(mặc định 5). Khi đã có bảng kê mã vạch, bot gửi `✅ Tờ khai ... ĐÃ THÔNG QUAN / CÓ MÃ VẠCH!` rồi
ngừng check tờ khai đó. Gõ lại `/check` với cùng số tờ khai sẽ theo dõi lại từ đầu.

## Cấu trúc thư mục

```
.
├── app/
│   ├── main.py             # FastAPI: webhook /webhook, health check, xác thực domain, khởi động worker
│   ├── config.py           # Đọc cấu hình từ .env (pydantic-settings)
│   ├── db.py               # SQLite: bảng declarations + oa_tokens
│   ├── commands.py         # Phân tích & xử lý /check, /list, /xoa, /help
│   ├── customs_checker.py  # Playwright: điền form, bấm "Lấy thông tin", phân loại kết quả
│   ├── worker.py           # APScheduler: chu kỳ kiểm tra + refresh token định kỳ
│   └── zalo_client.py      # Zalo OA API: gửi tin CS, tự refresh token, xác thực chữ ký webhook
├── tests/                  # pytest (gồm test Playwright với trang giả lập kiểu ADF)
├── verify/                 # Đặt file zalo_verifierXXXX.html (xác thực domain) vào đây
├── Dockerfile · railway.json · render.yaml
├── requirements.txt · requirements-dev.txt
└── .env.example
```

## Cách hoạt động

```
Zalo user ──tin nhắn──▶ Zalo OA ──POST /webhook──▶ FastAPI ──▶ commands.py ──▶ SQLite
                                                      │                         ▲
                                       trả lời (API CS)◀── zalo_client.py       │
                                                      ▲                         │
              APScheduler (5 phút) ──▶ worker.py ──▶ customs_checker.py (Playwright) ──▶ pus.customs.gov.vn
```

- **Phân loại kết quả** (`customs_checker.classify`):
  - Trang hiện thông báo kiểu *"không tìm thấy"*, *"chưa đủ điều kiện"*, *"không tồn tại"*… → `pending`, check tiếp ở chu kỳ sau.
  - Xuất hiện nút **In / In trang** hoặc nội dung **"Bảng kê"/"Danh sách container"** → `cleared`, gửi thông báo.
  - Timeout, lỗi mạng, trang lỗi 5xx, không đọc được kết quả → `unknown`, ghi lỗi vào `/list` và thử lại chu kỳ sau. **Mọi lỗi đều được bắt, bot không bị sập.** Nếu trình duyệt bị crash, bot tự khởi động lại.
- **Token Zalo:** access token sống khoảng 25 giờ, còn refresh token **chỉ dùng được 1 lần**. Bot lưu cặp token mới vào
  SQLite sau mỗi lần refresh, tự refresh khi còn dưới 30 phút (job chạy mỗi giờ) và refresh ngay khi Zalo trả lỗi
  token (`-216`/`-124`) rồi gửi lại tin.
- Webhook trả `200` ngay lập tức và xử lý ở nền để Zalo không gửi lại sự kiện.

---

## Hướng dẫn từng bước

### Bước 1: Tạo Zalo Official Account

1. Vào https://oa.zalo.me, đăng nhập bằng Zalo và tạo OA (loại Doanh nghiệp hoặc Cá nhân/Nhà sáng tạo).
2. Xác thực OA nếu được yêu cầu. Kiểm tra trong trang quản lý OA xem gói dịch vụ hiện tại có cho phép dùng
   **API gửi tin tư vấn** không, vì chính sách của Zalo thay đổi theo thời gian.

### Bước 2: Tạo ứng dụng trên Zalo for Developers

1. Vào https://developers.zalo.me, chọn **Tạo ứng dụng mới**.
2. Trong **Cài đặt ứng dụng**, lấy **ID ứng dụng** (điền vào `APP_ID`) và **Khóa bí mật của ứng dụng** (điền vào `SECRET_KEY`).
3. Vào **Sản phẩm → Official Account**, liên kết với OA vừa tạo, khai báo **Callback URL** (VD: `https://<domain>/`)
   và cấp các quyền liên quan đến **tin nhắn** (gửi/nhận tin, quản lý tin nhắn).

### Bước 3: Lấy Access Token và Refresh Token

**Cách nhanh nhất là API Explorer:** vào https://developers.zalo.me/tools/explorer, chọn ứng dụng, chọn loại
**OA Access Token**, bấm **Lấy Access Token** và đồng ý cấp quyền cho OA. Sau đó copy:
- `access_token` → `OA_ACCESS_TOKEN`
- `refresh_token` → `OA_REFRESH_TOKEN`

<details><summary>Cách thủ công (OAuth v4)</summary>

1. Mở trình duyệt:
   `https://oauth.zaloapp.com/v4/oa/permission?app_id=<APP_ID>&redirect_uri=<CALLBACK_URL>`
   (nếu app bật PKCE thì thêm `&code_challenge=...&state=...`).
2. Đồng ý cấp quyền. Zalo redirect về `<CALLBACK_URL>?code=...&oa_id=...`.
3. Đổi code lấy token:
   ```bash
   curl -X POST https://oauth.zaloapp.com/v4/oa/access_token \
     -H "secret_key: <SECRET_KEY>" \
     -H "Content-Type: application/x-www-form-urlencoded" \
     -d "code=<CODE>&app_id=<APP_ID>&grant_type=authorization_code"   # thêm &code_verifier=... nếu dùng PKCE
   ```
</details>

> ⚠️ Token trong `.env` chỉ dùng cho **lần chạy đầu tiên**. Sau đó bot đọc token từ database (`DB_PATH`).
> Nếu mất database (deploy lại mà không có volume), refresh token cũ trong `.env` đã bị dùng nên sẽ báo lỗi
> `Invalid refresh token`. Khi đó cần lấy lại token ở Bước 3.

### Bước 4: Cài đặt và chạy local

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install --with-deps chromium                # Windows/macOS: playwright install chromium
cp .env.example .env                                   # rồi điền APP_ID, SECRET_KEY, OA_ACCESS_TOKEN, OA_REFRESH_TOKEN

# B1: Thử tra cứu 1 tờ khai (không cần Zalo) để chắc chắn Playwright đọc được trang Hải quan
python scripts/check_once.py 0314883211 108854042030 06B1 26/11/2026          # thêm --show để xem trình duyệt

# B2: Chạy bot (dùng run.py thay vì uvicorn, nhất là trên Windows)
python run.py
```

### Sửa lỗi thường gặp

| Lỗi | Nguyên nhân / Cách sửa |
|---|---|
| `Executable doesn't exist ... Please run playwright install` | Chưa tải Chromium. Chạy `playwright install chromium` (Linux: `playwright install --with-deps chromium`) |
| `NotImplementedError` khi mở trình duyệt (Windows) | uvicorn dùng sai event loop. Chạy bằng `python run.py`, không dùng `uvicorn --reload` |
| `ERR_CONNECTION_RESET` / `502` / `Hết thời gian chờ` | Trang Hải quan chặn IP nước ngoài hoặc đang chậm. Chạy bot trên máy/VPS **tại Việt Nam**, hoặc tăng `CHECK_TIMEOUT_SECONDS` |
| `Không tìm thấy đủ ô nhập` / `Không tìm thấy nút 'Lấy thông tin'` / kết quả `UNKNOWN` | Bot không nhận ra form. Chạy `scripts/check_once.py`, mở `debug/inputs.txt` để lấy id thật, rồi đặt `SELECTOR_*` trong `.env` |
| `Zalo error -216` | Access token sai hoặc hết hạn. Bot tự refresh, nếu vẫn lỗi thì lấy lại token (Bước 3) |
| `Zalo error -14002 Invalid app id` / `-14014 Invalid refresh token` | Sai `APP_ID`/`SECRET_KEY`, hoặc refresh token đã bị dùng. Lấy lại token (Bước 3) và **xóa** file `data/bot.db` để bot nạp token mới từ `.env` |
| `ModuleNotFoundError: app` | Phải chạy lệnh từ thư mục gốc của project (thư mục chứa `run.py`) |

Chạy test: `pip install -r requirements-dev.txt && pytest -q`

### Bước 5: Đưa ra Internet bằng ngrok (để test)

```bash
ngrok config add-authtoken <TOKEN>
ngrok http --domain=<ten-cua-ban>.ngrok-free.app 8000
```

Nên dùng **static domain miễn phí** của ngrok (lấy tại dashboard → Domains). Nếu không, URL đổi mỗi lần chạy
và bạn phải xác thực domain lại với Zalo.

### Bước 6: Xác thực domain và cài Webhook

1. Trong developers.zalo.me, vào **Xác thực domain**, nhập domain (VD `ten-cua-ban.ngrok-free.app`). Chọn một trong hai cách:
   - **Meta tag:** copy giá trị `content` vào `ZALO_SITE_VERIFICATION` trong `.env`, khởi động lại bot (trang `/` sẽ có meta tag).
   - **File HTML:** tải file `zalo_verifierXXXX.html` về, đặt vào thư mục `verify/` (bot phục vụ file tại `/zalo_verifierXXXX.html`).

   Sau đó bấm **Xác thực**.
2. Vào **Webhook**:
   - **Webhook URL:** `https://<domain>/webhook`
   - Bật sự kiện **`user_send_text`** (Người dùng gửi tin nhắn văn bản).
   - Copy **OA Secret Key** của webhook vào `ZALO_WEBHOOK_SECRET` để bật xác thực chữ ký `X-ZEvent-Signature`.
     Khóa này khác với `SECRET_KEY` của ứng dụng.
3. Mở Zalo, **Quan tâm** OA của bạn và nhắn `/help`. Bot sẽ trả lời.
4. (Khuyến nghị) Gửi một tin bất kỳ, lấy `user_id` của bạn trong log rồi điền vào `ALLOWED_USER_IDS` để người lạ không dùng được bot.

### Bước 7: Deploy chạy 24/7

Bot cần **chạy liên tục** (vì có scheduler) và cần **lưu trữ bền vững** (vì có SQLite chứa token đã xoay vòng).

**Railway (khuyến nghị):**
1. Push repo lên GitHub. Trên Railway chọn **New Project → Deploy from GitHub repo** (Railway tự nhận `Dockerfile`).
2. **Variables:** thêm các biến trong `.env.example` (`DB_PATH=/data/bot.db` đã đặt sẵn trong Dockerfile).
3. **Add Volume**, mount tại `/data`, để token và danh sách tờ khai còn lại sau mỗi lần deploy.
4. **Settings → Networking → Generate Domain**, rồi làm lại Bước 6 với domain này.

Railway chỉ có gói dùng thử / tín dụng miễn phí giới hạn. Một VPS rẻ chạy `docker run` cũng là lựa chọn tốt.

**Render:** dùng `render.yaml` (Blueprint). Lưu ý gói **Free** sẽ *ngủ* sau 15 phút không có request (scheduler
dừng theo) và không có disk (mất token khi deploy lại). Nếu vẫn muốn dùng Free, hãy đặt một dịch vụ ping
(VD UptimeRobot) gọi `/health` mỗi 5–10 phút, và chấp nhận phải lấy lại token sau mỗi lần deploy.

**Docker thủ công:**
```bash
docker build -t zalo-customs-bot .
docker run -d --name zalo-bot --restart unless-stopped -p 8000:8000 \
  --env-file .env -v $(pwd)/data:/data zalo-customs-bot
```

> Chỉ chạy **1 process/1 replica**: scheduler chạy bên trong app, nếu chạy nhiều bản sẽ check và báo trùng.

---

## Lưu ý quan trọng

- **Giới hạn tin tư vấn (CS) của Zalo:** OA chỉ được gửi tin tư vấn trong một khoảng thời gian sau lần cuối người
  dùng tương tác với OA (xem chính sách hiện hành của Zalo). Nếu tờ khai chờ quá lâu, hãy nhắn `/list` định kỳ
  để duy trì cửa sổ tương tác.
- **Nếu trang Hải quan đổi giao diện:** checker dò ô nhập theo nhãn tiếng Việt ("Mã doanh nghiệp", "Số tờ khai",
  "Mã hải quan", "Ngày tờ khai") và nút "Lấy thông tin", nếu không được thì lấy 4 ô nhập đầu tiên. Khi vẫn lỗi:
  1. Đặt `DEBUG_SCREENSHOTS=true` và xem ảnh trong `debug_screenshots/`, hoặc chạy `HEADLESS=false` ở máy local để quan sát.
  2. Mở DevTools trên trang, lấy id của từng ô (ADF thường có dạng `pt1:it1::content`) rồi ghi đè, ví dụ:
     `SELECTOR_SO_TK=[id="pt1:it2::content"]`.
  3. Nếu thông báo lỗi của trang dùng câu chữ khác, bổ sung vào `NOT_READY_PATTERNS` / `READY_TEXT_PATTERNS` trong `app/customs_checker.py`.
- **Captcha:** nếu sau này trang thêm captcha thì cần tích hợp thêm dịch vụ giải captcha. Code hiện tại không xử lý captcha.
- **Mạng:** trang Hải quan có thể chặn hoặc chậm với IP nước ngoài. Nếu log liên tục báo `Hết thời gian chờ` /
  `HTTP 502`, hãy deploy ở máy chủ đặt tại Việt Nam/Singapore hoặc tăng `CHECK_TIMEOUT_SECONDS`.
- Đừng đặt chu kỳ quá ngắn (dưới 5 phút) để tránh gây tải cho hệ thống của Hải quan.
