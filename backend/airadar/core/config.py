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
    # 备路（SearXNG）使用的引擎列表。主路是 Bing 直连。
    #
    # 实测结论（2026-12-14，服务器上逐一压测 5+ 个查询）：
    #   yandex  —— 可用，但偶发限流，单独用会返回空
    #   mwmbl   —— yandex 的关键补充，加进组合后总条数 80 → 124
    #   naver   —— 边际 +62，加完 124 → 186，平均耗时反而降到 1.2s
    #   360search —— 边际 0（风控已生效，单用 0/5 成功）
    #
    # 最终组合 5/5 查询全部成功，合计 186 条，
    # 原来的 360search,yandex 只有 80 条。
    #
    # 垂直引擎（github/arxiv/hackernews）没启用：能加到 440 条，
    # 但实测前 8 条里垂直来源与不加时相同（0-2 个），
    # 延迟却从 1.2s 涨到 3.9s。
    search_engines: str = Field(default="yandex,mwmbl,naver")
    # 主检索通道：Bing 网页直连（实测最稳）；SearXNG 作为备路。
    bing_search_url: str = Field(default="https://www.bing.com/search")
    # 内部检索端点的共享令牌，供上游深研引擎调用；未配置时端点直接拒绝服务。
    internal_search_token: str = Field(default="")
    # 上游深研引擎访问内部检索端点的地址（容器内网）。
    internal_search_endpoint: str = Field(default="http://airadar-api:8000/internal/search")

    # 国内搜索 API（按次计费，不计 token）。未配置 Key 时该通道自动跳过。
    # 智谱：search_std 0.01 元/次，可选搜狗/夸克引擎覆盖腾讯系内容。
    zhipu_api_key: str = Field(default="")
    zhipu_search_url: str = Field(default="https://open.bigmodel.cn/api/paas/v4/web_search")
    zhipu_search_engine: str = Field(default="search_std")
    # 百度：标准版 0.036 元/次，每月 1500 次免费额度（按天发放约 50 次）。
    baidu_search_api_key: str = Field(default="")
    baidu_search_url: str = Field(default="https://qianfan.baidubce.com/v2/ai_search/web_search")
    # 百度每日免费额度上限（百度侧每天发放约 50 次）。
    # 本地按天计数，达到上限后不再发请求，避免持续触发 429。
    # 留少量余量，防止本地计数与百度发放节奏不一致把当天额度用穿。
    baidu_daily_free_limit: int = Field(default=45)
    # 百度通道开关。
    #
    # 2026-12-14 起停用：实测 SearXNG 备路单独可用（5 个查询全部返回 10 条，
    # 而 Bing 在「vLLM 推理优化」上返回 0 条时由它补上），覆盖面不比百度差，
    # 却没有按次计费的成本。
    #
    # Key 保留在配置里便于日后恢复——只需把 enabled 改回 true 即可，
    # 不用重新申请。恢复后记得同步检查分级日预算
    # （baidu_quota_*_budget），否则会按默认额度直接烧。
    baidu_search_enabled: bool = Field(default=False)
    # 百度免费额度的分级日预算（次/天）。
    # 百度每月赠送 1500 次，按天发放约 50 次/天，超出即按 0.036 元/次扣费。
    # 按用途分级：后台任务预算最紧，把额度留给用户交互。
    baidu_quota_user_budget: int = Field(default=20, ge=0, le=100)
    baidu_quota_interactive_budget: int = Field(default=15, ge=0, le=100)
    baidu_quota_background_budget: int = Field(default=5, ge=0, le=100)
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
