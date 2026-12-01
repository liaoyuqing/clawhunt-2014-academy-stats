"""pytest 夹具。

默认使用 sqlite 内存库跑功能测试（快、无外部依赖）；
设置 TEST_DATABASE_URL 可切换到 PostgreSQL 16 跑同一套用例。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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


@pytest.fixture()
def client(engine):
    """FastAPI 测试客户端，数据库会话指向测试库。"""
    from fastapi.testclient import TestClient

    from app.api.deps import get_db_session
    from app.main import app
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
