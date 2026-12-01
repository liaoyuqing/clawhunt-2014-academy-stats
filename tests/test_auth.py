"""鉴权用例：fail closed —— 缺令牌不放行。

覆盖两条安全要求：
1. ADMIN_API_TOKEN 未设置时：进程启动直接报错（ConfigurationError），端点同样 503；
2. 已设置令牌时：请求头缺失或错误返回 401，正确时放行。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.conftest import TEST_ADMIN_TOKEN, build_test_client  # noqa: E402

COURSES = "/api/admin/academy/stats/courses"


def test_missing_token_fails_closed_at_startup(monkeypatch):
    """未设置 ADMIN_API_TOKEN 时，启动校验必须抛错（进程直接退出）。"""
    from app.core.config import ConfigurationError, load_settings, require_admin_token_configured

    monkeypatch.delenv("ADMIN_API_TOKEN", raising=False)
    with pytest.raises(ConfigurationError):
        require_admin_token_configured(load_settings())


def test_unconfigured_token_returns_503(engine, monkeypatch):
    """运行期令牌被清空时，管理端端点返回 503 + 明确错误码，不返回数据。

    覆盖「应用已启动、但配置在后续被清空」的情形：依赖层必须 fail closed，
    不能用「未配置即放行」的旧逻辑。
    """
    import types

    from app.api import deps

    app, test_client = build_test_client(engine, headers={"X-Admin-Token": "anything"})
    monkeypatch.setattr(deps, "load_settings", lambda: types.SimpleNamespace(admin_api_token=""))
    try:
        response = test_client.get(COURSES)
        assert response.status_code == 503, response.text
        detail = response.json().get("detail")
        assert isinstance(detail, dict) and detail.get("code") == "ADMIN_TOKEN_NOT_CONFIGURED"
    finally:
        test_client.close()
        app.dependency_overrides.clear()


def test_missing_header_returns_401(engine):
    """已配置令牌但请求不带 X-Admin-Token：401。"""
    app, test_client = build_test_client(engine, headers={})
    try:
        response = test_client.get(COURSES)
        assert response.status_code == 401, response.text
        assert response.json()["detail"]["code"] == "ADMIN_TOKEN_INVALID"
    finally:
        test_client.close()
        app.dependency_overrides.clear()


def test_wrong_header_returns_401(engine):
    """令牌错误：401，且不泄露正确令牌。"""
    app, test_client = build_test_client(engine, headers={"X-Admin-Token": "wrong-token"})
    try:
        response = test_client.get(COURSES)
        assert response.status_code == 401, response.text
        assert TEST_ADMIN_TOKEN not in response.text
    finally:
        test_client.close()
        app.dependency_overrides.clear()


def test_correct_token_passes(engine):
    """令牌正确时端点正常返回 200。"""
    app, test_client = build_test_client(engine)
    try:
        response = test_client.get(COURSES)
        assert response.status_code == 200, response.text
    finally:
        test_client.close()
        app.dependency_overrides.clear()
