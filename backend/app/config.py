from functools import lru_cache
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "VM-VMS 1.0"
    app_env: str = "paper"
    trading_mode: str = "PAPER"
    paper_trading_enabled: bool = True
    live_trading_enabled: bool = False
    live_order_adapter_enabled: bool = False
    allow_live: bool = False
    require_human_approval: bool = True
    global_kill_switch: bool = True
    entry_confirmation_timeframe: str = "5m"
    allow_intrabar_signals: bool = False
    risk_per_trade_pct: float = Field(default=0.25, gt=0, le=1)
    max_daily_loss_pct: float = Field(default=1.0, gt=0, le=5)
    max_consecutive_losses: int = Field(default=2, ge=1)
    max_open_positions: int = Field(default=2, ge=1)
    min_reward_risk: float = Field(default=2.0, ge=1)
    paper_database_path: str = "data/vmvms-paper.sqlite3"
    # Must be set in the trusted server environment before execution composition.
    paper_start_of_day_equity_rupees: float = Field(default=0, ge=0, le=1000000000)
    operator_password_hash: str = ""
    operator_session_secret: str = ""
    operator_session_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    operator_allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @model_validator(mode="after")
    def enforce_paper_only(self):
        if self.trading_mode.upper() != "PAPER":
            raise ValueError("VM-VMS 1.0 supports PAPER mode only")
        if not self.paper_trading_enabled:
            raise ValueError("PAPER_TRADING_ENABLED must be true")
        if self.live_trading_enabled or self.live_order_adapter_enabled or self.allow_live:
            raise ValueError("Live execution flags must remain false in VM-VMS 1.0")
        if self.entry_confirmation_timeframe != "5m" or self.allow_intrabar_signals:
            raise ValueError("VM-VMS 1.0 requires completed 5-minute candle confirmation")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
