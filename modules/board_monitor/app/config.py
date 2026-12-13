from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    bot_token: str = Field(default='', alias='BOT_TOKEN')
    owner_telegram_ids: str = Field(default='', alias='OWNER_TELEGRAM_IDS')
    api_id: int | None = Field(default=None, alias='API_ID')
    api_hash: str = Field(default='', alias='API_HASH')
    session_encryption_key: str = Field(default='', alias='SESSION_ENCRYPTION_KEY')
    session_transfer_private_key_b64: str = Field(default='', alias='SESSION_TRANSFER_PRIVATE_KEY_B64')
    board_monitor_queue_url: str = Field(default='', alias='BOARD_MONITOR_QUEUE_URL')
    board_monitor_queue_secret: str = Field(default='', alias='BOARD_MONITOR_QUEUE_SECRET')
    database_url: str = Field(default='sqlite+aiosqlite:///./data/board_monitor.db', alias='DATABASE_URL')
    log_level: str = Field(default='INFO', alias='LOG_LEVEL')
    timezone: str = Field(default='Asia/Jakarta', alias='TIMEZONE')

    @property
    def owner_ids(self) -> set[int]:
        return {int(value.strip()) for value in self.owner_telegram_ids.split(',') if value.strip().isdigit()}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
