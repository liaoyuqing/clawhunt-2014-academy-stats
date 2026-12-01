"""pytest 夹具。

默认使用 sqlite 内存库跑功能测试（快、无外部依赖）；
设置 TEST_DATABASE_URL 可切换到 PostgreSQL 16 跑同一套用例。

客户端夹具从 app.main 导入应用，因此需要先注入管理员令牌环境变量：
服务按 fail closed 设计，未设置 ADMIN_API_TOKEN 时进程无法启动。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 测试令牌在运行时随机生成并注入环境变量，仓库内不保存任何令牌字面量。
TEST_ADMIN_TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("test-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", TEST_ADMIN_TOKEN)

from app.db import models  # noqa: E402,F401
from app.db.base import Base  # noqa: E402
from app.db.session import init_engine  # noqa: E402


@pytest.fixture()
def engine():
    """每个用例一个独立的测试库。"""
    url = os.environ.get("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    eng = init_engine(url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()


def build_test_client(engine, headers: dict | None = None):
    """按给定引擎构造 TestClient，默认携带正确的管理员令牌请求头。"""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.api.deps import get_db_session
    from app.main import app

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_get_db
    test_client = TestClient(app)
    test_client.headers.update(headers if headers is not None else {"X-Admin-Token": TEST_ADMIN_TOKEN})
    return app, test_client


@pytest.fixture()
def client(engine):
    """FastAPI 测试客户端，数据库会话指向测试库，默认带正确令牌。"""
    app, test_client = build_test_client(engine)
    with test_client:
        yield test_client
    app.dependency_overrides.clear()
