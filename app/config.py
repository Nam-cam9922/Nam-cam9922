from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Zalo OA
    app_id: str = ""
    secret_key: str = ""
    oa_access_token: str = ""
    oa_refresh_token: str = ""
    zalo_webhook_secret: str = ""
    zalo_site_verification: str = ""
    allowed_user_ids: str = ""

    # Worker
    check_interval_minutes: int = 5
    max_concurrent_checks: int = 2
    check_timeout_seconds: int = 60

    # App
    db_path: str = "data/bot.db"
    log_level: str = "INFO"
    debug_screenshots: bool = False

    # Playwright
    customs_url: str = "https://pus.customs.gov.vn/faces/ContainerBarcode"
    headless: bool = True
    browser_executable_path: str = ""
    selector_ma_dn: str = ""
    selector_so_tk: str = ""
    selector_ma_hq: str = ""
    selector_ngay_tk: str = ""
    selector_submit: str = ""

    @property
    def allowed_users(self) -> set[str]:
        return {u.strip() for u in self.allowed_user_ids.split(",") if u.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
