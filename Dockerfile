# Image chính thức của Playwright đã có sẵn Chromium + thư viện hệ thống (khớp bản playwright==1.49.1)
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_BREAK_SYSTEM_PACKAGES=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY verify ./verify

ENV DB_PATH=/data/bot.db PORT=8000
RUN mkdir -p /data
EXPOSE 8000

# 1 worker duy nhất: scheduler chạy trong process, nhiều worker sẽ check trùng
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1"]
