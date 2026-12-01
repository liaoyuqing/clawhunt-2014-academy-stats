"""主路径性能冒烟：内存 SQLite + 200 门课 / 2000 条有效报名。

把 AC3 的关键数字做成不依赖外部 PostgreSQL 的可复现冒烟：
用内存 SQLite 灌同样的数据规模，用 FastAPI TestClient 直接打两个端点，
打印每次耗时与 P50 / P95 / 最大，末行给出机器可读结论。

它替代不了正式压测（正式证据是 PostgreSQL 16 + uvicorn --workers 4 的并发压测，
见 logs/bench-c4-workers.txt 与 logs/bench-c8-workers.txt），
作用是让任何人 clone 后零依赖就能看到主路径的时延量级，
并在超过阈值时以非零退出码失败。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
for _path in (str(ROOT), str(ROOT / "scripts")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# 鉴权 fail closed：令牌只从环境变量读，未设置时运行期随机生成一个，仓库内不留明文。
TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("smoke-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", TOKEN)
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from fastapi.testclient import TestClient  # noqa: E402

import seed_demo  # noqa: E402
from app.db.session import create_all, get_session_factory  # noqa: E402
from app.main import app  # noqa: E402

ENDPOINTS = (
    ("courses", "/api/admin/academy/stats/courses"),
    ("overview", "/api/admin/academy/stats/overview"),
)


def percentile(values: list[float], ratio: float) -> float:
    """线性插值分位数，与 bench_stats.py 口径一致。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * ratio
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def main() -> int:
    parser = argparse.ArgumentParser(description="主路径（内存 SQLite）性能冒烟")
    parser.add_argument("--requests", type=int, default=50, help="每个端点的请求次数")
    parser.add_argument("--warmup", type=int, default=5, help="每个端点的预热次数")
    parser.add_argument("--courses", type=int, default=200)
    parser.add_argument("--enrollments", type=int, default=2000)
    parser.add_argument("--threshold-ms", type=float, default=800.0)
    args = parser.parse_args()

    create_all(os.environ["DATABASE_URL"])
    factory = get_session_factory()
    session = factory()
    try:
        dataset = seed_demo.seed_load(session, args.courses, args.enrollments)
    finally:
        session.close()

    print("数据集：" + " / ".join(f"{key} {value}" for key, value in dataset.items()))
    print(f"每端点请求数：{args.requests}，预热：{args.warmup}，数据库：内存 SQLite，部署形态：单进程 TestClient")

    client = TestClient(app, headers={"X-Admin-Token": TOKEN})
    samples: dict[str, list[float]] = {}
    for name, path in ENDPOINTS:
        for _ in range(args.warmup):
            response = client.get(path)
            if response.status_code != 200:
                print(f"[{name}] 预热请求失败：HTTP {response.status_code} {response.text[:200]}")
                return 2
        values: list[float] = []
        for _ in range(args.requests):
            started = perf_counter()
            response = client.get(path)
            values.append((perf_counter() - started) * 1000)
            if response.status_code != 200:
                print(f"[{name}] 请求失败：HTTP {response.status_code} {response.text[:200]}")
                return 2
        samples[name] = values
        print(f"[{name}] 逐次耗时(ms)：" + " ".join(f"{value:.1f}" for value in values))

    print(f"{'端点':<10}{'请求数':>8}{'P50(ms)':>10}{'P95(ms)':>10}{'最大(ms)':>10}")
    for name, _path in ENDPOINTS:
        values = samples[name]
        print(
            f"{name:<10}{len(values):>8}{percentile(values, 0.5):>10.1f}"
            f"{percentile(values, 0.95):>10.1f}{max(values):>10.1f}"
        )

    p95 = {name: percentile(values, 0.95) for name, values in samples.items()}
    passed = all(value <= args.threshold_ms for value in p95.values())
    print(
        f"SQLITE_SMOKE courses_p95={p95['courses']:.1f}ms overview_p95={p95['overview']:.1f}ms "
        f"threshold={args.threshold_ms:.0f}ms RESULT={'PASS' if passed else 'FAIL'}"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
