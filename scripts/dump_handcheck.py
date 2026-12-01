"""打印手算对照数据集的接口实际输出，供人工核对与证据留存。

用法：python scripts/dump_handcheck.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 管理端接口 fail closed：导入 app.main 前必须先注入管理员令牌。
ADMIN_TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("dump-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", ADMIN_TOKEN)
AUTH_HEADERS = {"X-Admin-Token": ADMIN_TOKEN}

from app.db.base import Base  # noqa: E402
from app.db.session import init_engine  # noqa: E402
from scripts.seed_demo import seed_handcheck  # noqa: E402


def main() -> None:
    from fastapi.testclient import TestClient

    from app.api.deps import get_db_session
    from app.main import app
    from sqlalchemy.orm import sessionmaker

    url = os.environ.get("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    engine = init_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    seed_handcheck(db)
    db.close()

    def override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app, headers=AUTH_HEADERS) as client:
        courses = client.get("/api/admin/academy/stats/courses").json()
        overview = client.get("/api/admin/academy/stats/overview").json()
    app.dependency_overrides.clear()

    print("=== COURSES ===")
    print(json.dumps(courses, ensure_ascii=False, indent=2))
    print("=== OVERVIEW ===")
    print(json.dumps(overview, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
