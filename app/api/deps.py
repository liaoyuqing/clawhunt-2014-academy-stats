"""接口依赖：数据库会话与鉴权。

鉴权采用 fail closed（缺配置即拒绝）：管理端接口处理运营数据，环境变量
ADMIN_API_TOKEN 未设置或为空时，端点一律返回 503 并给出明确错误码，
绝不「留空放行」。进程启动时也会做同样的检查（见 app/main.py）。
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import ConfigurationError, load_settings
from app.db.session import get_db
from app.domain.clock import utc_now

# 令牌缺失时的稳定错误码，便于网关与运维按码告警。
TOKEN_NOT_CONFIGURED_CODE = "ADMIN_TOKEN_NOT_CONFIGURED"


def get_db_session() -> Iterator[Session]:
    """FastAPI 依赖：注入数据库会话。"""
    yield from get_db()


def get_now() -> datetime:
    """当前时间（UTC naive）。

    抽成依赖而不在函数里直接取时间，是为了让「最近 12 个月」的趋势窗口
    在测试里可以注入固定时钟（app.dependency_overrides[get_now]）。
    """
    return utc_now()


def require_admin_token(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """管理端鉴权（fail closed）。

    - 环境变量 ADMIN_API_TOKEN 未设置或为空：返回 503 + 明确错误码，不放行；
    - 请求头 X-Admin-Token 缺失或与配置不一致：返回 401。
    令牌值只从环境变量读取，仓库内不保存任何真实令牌。
    """
    try:
        expected = load_settings().admin_api_token
    except Exception as exc:  # noqa: BLE001 - 配置读取失败也不放行
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": TOKEN_NOT_CONFIGURED_CODE, "message": "管理端鉴权未配置，拒绝提供服务"},
        ) from exc
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": TOKEN_NOT_CONFIGURED_CODE, "message": "管理端鉴权未配置，拒绝提供服务"},
        )
    if not x_admin_token or x_admin_token != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "ADMIN_TOKEN_INVALID", "message": "管理端令牌无效"},
        )
