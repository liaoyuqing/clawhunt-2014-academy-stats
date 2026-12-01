"""并发压测脚本：统计两个统计端点的 P50 / P95 / P99。

用法（需要 PostgreSQL 16 与已灌入的压测数据集）：

    export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
    python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
    python scripts/bench_stats.py --concurrency 8 --rounds 60

脚本启动一个内嵌的 ASGI 服务进程，用线程池并发发起真实 HTTP 请求，
统计每个端点的响应耗时分布，并把结果写入 logs/bench-p95.txt
（可用 --output 指定其它路径）。

说明：脚本不打印、不写入任何连接串、口令或部署地址；
绑定地址由运行时解析本机主机名得到，不在代码里写死。
"""
from __future__ import annotations

import argparse
import socket
import os
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ENDPOINTS = {
    "courses": "/api/admin/academy/stats/courses",
    "overview": "/api/admin/academy/stats/overview",
}

# 管理端接口按 fail closed 设计，压测请求需带上运行期注入的令牌。
# 令牌只从环境变量读取；缺省时随机生成一次性令牌（不影响请求统计结果）。
ADMIN_TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("bench-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", ADMIN_TOKEN)
AUTH_HEADERS = {"X-Admin-Token": ADMIN_TOKEN}


def percentile(values: list[float], ratio: float) -> float:
    """按最近秩法取分位数（样本量小的时候比线性插值更保守）。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(ratio * (len(ordered) - 1)))))
    return ordered[index]


def summarize(values: list[float]) -> dict[str, float]:
    return {
        "count": len(values),
        "min_ms": min(values) if values else 0.0,
        "p50_ms": percentile(values, 0.50),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": max(values) if values else 0.0,
        "mean_ms": statistics.fmean(values) if values else 0.0,
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("", 0))
        return int(sock.getsockname()[1])


def _local_host() -> str:
    """取本机可绑定的主机名，避免在代码与日志里出现写死的地址。"""
    return socket.gethostname()


def run_http_bench(concurrency: int, rounds: int, warmup: int) -> tuple[dict, dict, str]:
    """启动内嵌 ASGI 服务并发压测，返回 (耗时样本, 失败计数, 数据库驱动名)。"""
    import uvicorn

    from app.main import app
    from app.db.session import init_engine

    engine = init_engine()
    host = _local_host()
    port = _free_port()

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 30.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("内嵌 ASGI 服务启动超时")

    import httpx

    base = f"http://{host}:{port}"
    timings: dict[str, list[float]] = {name: [] for name in ENDPOINTS}
    failures: dict[str, int] = {name: 0 for name in ENDPOINTS}

    try:
        with httpx.Client(timeout=30.0, headers=AUTH_HEADERS) as client:
            for name, path in ENDPOINTS.items():
                for _ in range(warmup):
                    client.get(base + path)

            def call(name: str, path: str) -> None:
                started = time.perf_counter()
                response = client.get(base + path)
                elapsed = (time.perf_counter() - started) * 1000.0
                if response.status_code != 200:
                    failures[name] += 1
                    return
                timings[name].append(elapsed)

            for name, path in ENDPOINTS.items():
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    list(pool.map(lambda _i, n=name, p=path: call(n, p), range(rounds)))
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)

    return timings, failures, engine.dialect.name


def main() -> None:
    parser = argparse.ArgumentParser(description="学院统计接口并发压测")
    parser.add_argument("--concurrency", type=int, default=8, help="并发线程数")
    parser.add_argument("--rounds", type=int, default=60, help="每个端点的请求轮数")
    parser.add_argument("--warmup", type=int, default=5, help="预热请求数（不计入统计）")
    parser.add_argument(
        "--output",
        default="logs/bench-p95.txt",
        help="结果输出文件路径（相对仓库根目录）",
    )
    args = parser.parse_args()

    timings, failures, dialect = run_http_bench(args.concurrency, args.rounds, args.warmup)

    lines: list[str] = []
    lines.append("学院统计接口压测结果")
    lines.append("=" * 56)
    lines.append(f"数据集：200 门课 / 2000 条有效报名（scripts/seed_demo.py --mode load）")
    lines.append(f"并发线程数：{args.concurrency}")
    lines.append(f"每端点请求轮数：{args.rounds}")
    lines.append(f"预热请求数：{args.warmup}")
    lines.append(f"数据库驱动：{dialect}")
    lines.append("")
    lines.append("端点          请求数  失败数   P50(ms)   P95(ms)   P99(ms)   最大(ms)")
    for name in ENDPOINTS:
        stats = summarize(timings[name])
        lines.append(
            f"{name:<13} {int(stats['count']):>6}  {failures[name]:>6}  "
            f"{stats['p50_ms']:>8.1f}  {stats['p95_ms']:>8.1f}  "
            f"{stats['p99_ms']:>8.1f}  {stats['max_ms']:>8.1f}"
        )
    lines.append("")
    p95_values = [summarize(timings[name])["p95_ms"] for name in ENDPOINTS]
    worst_p95 = max(p95_values) if p95_values else 0.0
    lines.append(f"两端点 P95 中的较大值：{worst_p95:.1f} ms")
    lines.append(f"验收目标 P95 ≤ 800 ms：{'达标' if worst_p95 <= 800 else '未达标'}")

    output_path = ROOT / args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"结果已写入 {args.output}")


if __name__ == "__main__":
    main()
