"""集中配置：全部从环境变量读取，仓库内不保存任何真实密钥。

约定：
- 配置项只允许从环境变量读取，缺省值一律是无密钥的本地可用值；
- 真实口令、令牌、数据库主机地址由部署方在运行环境注入，不进仓库、不进日志。
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """运行期配置快照。每次读取现算，便于容器与测试注入。"""

    app_name: str
    app_env: str
    database_url: str
    admin_api_token: str
    opportunity_api_base: str
    opportunity_api_key: str
    opportunity_timeout_seconds: float
    connection_window_days: int
    review_summary_source: str
    review_summary_table: str
    log_level: str

    @property
    def use_mock_opportunity(self) -> bool:
        """未配置商机模块地址时使用本地 mock（v1 交付口径）。"""
        return not self.opportunity_api_base


class ConfigurationError(RuntimeError):
    """配置缺失导致服务无法安全启动。"""


def require_admin_token_configured(settings: Settings | None = None) -> str:
    """取出管理端令牌；未配置时直接报错（fail closed）。

    管理端接口处理运营数据，令牌缺失时不允许以「不校验」的方式运行：
    - 进程启动阶段调用本函数，缺配置即抛 ConfigurationError，进程直接退出；
    - 请求阶段调用本函数，缺配置时端点返回 503，而不是放行。
    令牌值只从环境变量 ADMIN_API_TOKEN 读取，仓库内不保存任何真实令牌。
    """
    current = settings or load_settings()
    token = current.admin_api_token
    if not token:
        raise ConfigurationError(
            "未设置环境变量 ADMIN_API_TOKEN：管理端接口必须携带令牌鉴权，"
            "拒绝以无鉴权方式启动或提供服务。"
        )
    return token


def load_settings() -> Settings:
    return Settings(
        app_name=_env("APP_NAME", "academy-stats-api"),
        app_env=_env("APP_ENV", "prod"),
        database_url=_env("DATABASE_URL", "sqlite+pysqlite:///./academy_stats.sqlite3"),
        admin_api_token=_env("ADMIN_API_TOKEN"),
        opportunity_api_base=_env("OPPORTUNITY_API_BASE"),
        opportunity_api_key=_env("OPPORTUNITY_API_KEY"),
        opportunity_timeout_seconds=_env_float("OPPORTUNITY_TIMEOUT_SECONDS", 2.0),
        connection_window_days=_env_int("CONNECTION_WINDOW_DAYS", 30),
        review_summary_source=_env("REVIEW_SUMMARY_SOURCE", "summary").lower(),
        review_summary_table=_env("REVIEW_SUMMARY_TABLE", "academy_review_summary"),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
    )
