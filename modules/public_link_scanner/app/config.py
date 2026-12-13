from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, AnyHttpUrl
from functools import lru_cache


class Settings(BaseSettings):
    bot_token: str = Field(..., alias="BOT_TOKEN")
    webhook_base_url: AnyHttpUrl = Field(..., alias="WEBHOOK_BASE_URL")
    webhook_secret: str = Field(..., alias="WEBHOOK_SECRET", min_length=32)
    telegram_api_id: int | None = Field(default=None, alias="TELEGRAM_API_ID")
    telegram_api_hash: str | None = Field(default=None, alias="TELEGRAM_API_HASH")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def webhook_url(self) -> str:
        return f"{str(self.webhook_base_url).rstrip('/')}/telegram/webhook"


@lru_cache
def get_settings() -> Settings:
    return Settings()
