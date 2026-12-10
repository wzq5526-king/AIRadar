"""集中配置。所有配置来自环境变量，密钥不落库、不进日志。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 应用
    app_env: str = Field(default="development")
    app_name: str = "AIRadar"
    public_base_url: str = Field(default="http://localhost")
    api_prefix: str = Field(default="/api/v1")

    # 数据库与目录
    database_url: str = Field(default="sqlite:////data/sqlite/airadar.db")
    evidence_dir: Path = Field(default=Path("/data/evidence"))
    cache_dir: Path = Field(default=Path("/data/cache"))
    report_dir: Path = Field(default=Path("/data/reports"))
    transport_private_key_file: Path = Field(
        default=Path("/data/security/transport_x25519_private.key")
    )

    # 会话与安全
    session_cookie_name: str = Field(default="airadar_session")
    session_cookie_secure: bool = Field(default=False)
    session_ttl_hours: int = Field(default=8)
    session_same_site: str = Field(default="lax")
    csrf_header_name: str = Field(default="X-CSRF-Token")
    login_rate_limit_per_minute: int = Field(default=10)
    challenge_rate_limit_per_minute: int = Field(default=20)
    transport_challenge_ttl_seconds: int = Field(default=300)
    allow_internal_http_llm: bool = Field(default=False)

    # 配额
    user_daily_learning_card_limit: int = Field(default=5)
    user_daily_research_limit: int = Field(default=1)
    global_daily_research_limit: int = Field(default=5)
    user_research_concurrency: int = Field(default=1)
    global_research_concurrency: int = Field(default=1)
    quota_timezone: str = Field(default="Asia/Shanghai")

    # Provider
    searxng_base_url: str = Field(default="http://searxng:8080")
    # 显式指定 SearXNG 引擎，避免走通到当前网络下已失效的引擎。
    # 360search 为实测主引擎（稳定、快、中文质量好）。
    search_engines: str = Field(default="360search")
    # 兜底直连地址：SearXNG 无结果时改走 Bing 网页直连。
    bing_fallback_search_url: str = Field(default="https://www.bing.com/search")
    gpt_researcher_base_url: str = Field(default="http://gpt-researcher:8000")
    trendradar_output_dir: str = Field(default="/opt/airadar/vendor/trendradar/output")
    llm_base_url: str = Field(default="")
    llm_api_key: str = Field(default="")
    llm_fast_model: str = Field(default="")
    llm_research_model: str = Field(default="")
    llm_timeout_seconds: float = Field(default=60.0)
    llm_max_retries: int = Field(default=2)
    llm_max_tokens: int = Field(default=4096)
    llm_reasoning_effort: str = Field(default="high")

    # 单任务安全预算
    budget_max_pages: int = Field(default=20)
    budget_max_searches: int = Field(default=8)
    budget_max_tokens: int = Field(default=120_000)
    budget_max_duration_seconds: int = Field(default=900)

    # 网络抓取
    fetch_timeout_seconds: float = Field(default=20.0)
    fetch_max_bytes: int = Field(default=3_000_000)
    github_token: str = Field(default="")

    @property
    def is_admin_unlimited(self) -> bool:
        """唯一 admin 账号豁免每日次数限制。"""
        return True


@lru_cache
def get_settings() -> Settings:
    return Settings()
