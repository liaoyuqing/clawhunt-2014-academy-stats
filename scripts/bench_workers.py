"""多 worker 并发压测脚本：以多个 uvicorn worker 进程跑同一套统计端点。

用法（需要 PostgreSQL 16 与已灌入的压测数据集）：

    export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
    python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
    python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 60 \
        --output logs/bench-c8-workers.txt

脚本以子进程方式启动 `python -m uvicorn app.main:app --workers N`，
这是生产部署的真实形态（每个 worker 独立进程，各自持有 GIL，绕开单进程排队）。
随后用线程池并发发起真实 HTTP 请求，统计 P50 / P95 / P99。

说明：脚本不打印、不写入任何连接串、口令或部署地址；绑定地址由运行时解析本机
主机名得到，不在代码里写死；worker 的标准输出重定向到 logs/ 下的日志文件。
"""
from __future__ import annotations

import argparse
import os
import socket
import statistics
import subprocess
import sys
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
# 令牌只从环境变量读取；缺省时随机生成一次性令牌并注入 worker 环境。
ADMIN_TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("bench-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", ADMIN_TOKEN)
AUTH_HEADERS = {"X-Admin-Token": ADMIN_TOKEN}


def percentile(values: list[float], ratio: float) -> float:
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
    return socket.gethostname()


def _wait_ready(base_url: str, timeout: float = 60.0) -> None:
    import httpx

    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=3.0) as client:
                if client.get(base_url + "/healthz").status_code == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.4)
    raise RuntimeError(f"多 worker 服务启动超时: {last_err}")


def _terminate_tree(proc: "subprocess.Popen") -> None:
    """结束 uvicorn 及其 worker 子进程。

    uvicorn --workers 在 Windows 上会由父进程 spawn 出多个 worker 子进程；
    只 terminate 父进程会留下孤儿 worker 继续占 CPU 与数据库连接。这里按进程树整体结束。
    """
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()


def run_bench(workers: int, concurrency: int, rounds: int, warmup: int, output: str) -> dict:
    host = _local_host()
    port = _free_port()
    base = f"http://{host}:{port}"
    log_path = ROOT / "logs" / "bench-workers-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")

    cmd = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", host, "--port", str(port), "--workers", str(workers),
        "--log-level", "warning", "--access-log",
    ]
    with open(log_path, "ab") as server_log:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_ready(base)
            import httpx

            timings: dict[str, list[float]] = {name: [] for name in ENDPOINTS}
            failures: dict[str, int] = {name: 0 for name in ENDPOINTS}
            client_limits = httpx.Limits(
                max_connections=concurrency * 2 + 8, max_keepalive_connections=concurrency * 2 + 8
            )
            with httpx.Client(timeout=30.0, limits=client_limits, headers=AUTH_HEADERS) as client:
                # 并发预热：多 worker 部署下每个 worker 进程首次处理请求会懒加载引擎与
                # 连接池，单线程串行预热只会打到一个 worker。这里用与正式测量相同的并发度
                # 反复预热，确保所有 worker 都已建立连接、完成首轮初始化。
                def warm(name: str, path: str) -> None:
                    client.get(base + path)

                for _ in range(max(3, warmup)):
                    for name, path in ENDPOINTS.items():
                        with ThreadPoolExecutor(max_workers=concurrency) as pool:
                            list(pool.map(lambda _i, n=name, p=path: warm(n, p), range(concurrency)))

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
            _terminate_tree(proc)

    lines: list[str] = []
    lines.append("学院统计接口多 worker 压测结果")
    lines.append("=" * 60)
    lines.append("数据集：200 门课 / 2000 条有效报名（scripts/seed_demo.py --mode load）")
    lines.append(f"部署形态：uvicorn --workers {workers}（多进程）")
    lines.append(f"并发线程数：{concurrency}")
    lines.append(f"每端点请求轮数：{rounds}")
    lines.append(f"预热请求数：{warmup}")
    lines.append("")
    lines.append("端点          请求数  失败数   P50(ms)   P95(ms)   P99(ms)   最大(ms)")
    for name in ENDPOINTS:
        s = summarize(timings[name])
        lines.append(
            f"{name:<13} {int(s['count']):>6}  {failures[name]:>6}  "
            f"{s['p50_ms']:>8.1f}  {s['p95_ms']:>8.1f}  "
            f"{s['p99_ms']:>8.1f}  {s['max_ms']:>8.1f}"
        )
    lines.append("")
    p95_values = [summarize(timings[name])["p95_ms"] for name in ENDPOINTS]
    worst_p95 = max(p95_values) if p95_values else 0.0
    lines.append(f"两端点 P95 中的较大值：{worst_p95:.1f} ms")
    lines.append(f"验收目标 P95 ≤ 800 ms：{'达标' if worst_p95 <= 800 else '未达标'}")

    out_path = ROOT / output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"结果已写入 {output}")
    return {"worst_p95": worst_p95, "timings": timings, "failures": failures}


def main() -> None:
    parser = argparse.ArgumentParser(description="学院统计接口多 worker 并发压测")
    parser.add_argument("--workers", type=int, default=4, help="uvicorn worker 进程数")
    parser.add_argument("--concurrency", type=int, default=8, help="客户端并发线程数")
    parser.add_argument("--rounds", type=int, default=60, help="每个端点的请求轮数")
    parser.add_argument("--warmup", type=int, default=10, help="预热请求数（不计入统计）")
    parser.add_argument("--output", default="logs/bench-workers.txt", help="结果输出文件")
    args = parser.parse_args()
    run_bench(args.workers, args.concurrency, args.rounds, args.warmup, args.output)


if __name__ == "__main__":
    main()
