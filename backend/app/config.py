from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # TMS Sandbox
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_per_min: int = 30
    tms_timeout_seconds: float = 15.0

    # Database (SQLite for pilot; swap URL to postgresql+psycopg:// for prod)
    database_url: str = "sqlite:///./ndr_rescue.db"

    # LLM (OpenAI-compatible API)
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_input_cost_per_1m_inr: float = 12.6
    llm_output_cost_per_1m_inr: float = 50.4

    # Security & eval flags
    enable_eval_endpoints: bool = True
    eval_api_token: str = ""
    ops_api_key: str = ""

    # Operational controls
    enable_background_worker: bool = True
    reminder_delay_minutes: int = 15
    poll_interval_seconds: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
