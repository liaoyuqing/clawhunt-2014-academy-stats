"""接口依赖：数据库会话与鉴权。"""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import load_settings
from app.db.session import get_db


def get_db_session() -> Iterator[Session]:
    """FastAPI 依赖：注入数据库会话。"""
    yield from get_db()


def require_admin_token(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """管理端鉴权。

    配置了 ADMIN_API_TOKEN 时校验请求头 X-Admin-Token；未配置时放行，
    便于本地演示与自动化测试。令牌只从环境变量读取。
    """
    expected = load_settings().admin_api_token
    if not expected:
        return
    if x_admin_token != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理端令牌无效",
        )
