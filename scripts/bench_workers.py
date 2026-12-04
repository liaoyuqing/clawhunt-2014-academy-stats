"""多进程并发压测脚本：N 个独立 uvicorn 进程共同服务统计端点。

为什么不用 `uvicorn --workers N`：Windows 下父进程把已 listen 的套接字交给 spawn
出的子进程，子进程再次 listen 会抛 OSError [WinError 10022]，子进程随即退出，
实际只有父进程在服务（旧日志 logs/bench-workers-server.log 即有该回溯）。这里改为
启动 N 个各自独立的单进程 uvicorn，各监听一个空闲端口，客户端按端口轮询分发；
再用响应头 X-Worker-Pid 统计真正处理过请求的进程数，少于 N 就判 FAIL，不虚报形态。

用法（需要 PostgreSQL 16 与已灌入的压测数据集）：

    export DATABASE_URL=...（连接串只从环境变量读取，脚本不打印）
    python scripts/seed_demo.py --mode load --courses 200 --enrollments 2000
    python scripts/bench_workers.py --workers 4 --concurrency 8 --rounds 60

输出：结果写入 --output 指定文件，每个进程的 stdout/stderr 写入 logs/bench-workers/。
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
ADMIN_TOKEN = os.environ.get("ADMIN_API_TOKEN") or ("bench-token-" + uuid4().hex)
os.environ.setdefault("ADMIN_API_TOKEN", ADMIN_TOKEN)
AUTH_HEADERS = {"X-Admin-Token": ADMIN_TOKEN}
THRESHOLD_MS = 800.0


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


def _wait_ready(base_url: str, timeout: float = 90.0) -> None:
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
    raise RuntimeError(f"进程启动超时: {last_err}")


def _terminate_tree(proc: "subprocess.Popen") -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()


def _start_worker(index: int, host: str, port: int, log_dir: Path) -> "subprocess.Popen":
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["ADMIN_API_TOKEN"] = ADMIN_TOKEN
    log_path = log_dir / f"worker-{index}.log"
    handle = open(log_path, "ab")
    cmd = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", host, "--port", str(port), "--workers", "1",
        # 不开 access log：访问日志会写入客户端地址，仓库里不留本机地址
        "--log-level", "info", "--no-access-log",
    ]
    proc = subprocess.Popen(
        cmd, cwd=str(ROOT), env=env, stdout=handle, stderr=subprocess.STDOUT
    )
    proc._bench_log = handle  # type: ignore[attr-defined]
    return proc


def run_bench(workers: int, concurrency: int, rounds: int, warmup: int, output: str) -> dict:
    host = _local_host()
    log_dir = ROOT / "logs" / "bench-workers"
    log_dir.mkdir(parents=True, exist_ok=True)
    for old in log_dir.glob("worker-*.log"):
        old.unlink()

    ports = [_free_port() for _ in range(workers)]
    bases = [f"http://{host}:{port}" for port in ports]
    procs = [_start_worker(index, host, port, log_dir) for index, port in enumerate(ports)]
    import httpx

    timings: dict[str, list[float]] = {name: [] for name in ENDPOINTS}
    failures: dict[str, int] = {name: 0 for name in ENDPOINTS}
    served_pids: dict[str, set[str]] = {name: set() for name in ENDPOINTS}
    errors: dict[str, str] = {}
    errors: dict[str, str] = {}
    requests_by_port: dict[int, int] = {index: 0 for index in range(workers)}
    alive_flags: list[bool] = []
    try:
        for base in bases:
            _wait_ready(base)

        # 直接问每个端口「你是哪个进程」，作为 N 个进程都在服务的启动期证据
        worker_pids: list[str] = []
        with httpx.Client(timeout=10.0, headers=AUTH_HEADERS) as probe:
            for base in bases:
                response = probe.get(base + "/healthz")
                worker_pids.append(response.headers.get("x-worker-pid", "unknown"))

        limits = httpx.Limits(max_connections=concurrency * 2 + 8, max_keepalive_connections=concurrency * 2 + 8)
        clients = [httpx.Client(timeout=30.0, limits=limits, headers=AUTH_HEADERS) for _ in bases]
        try:
            def call(index: int, name: str, path: str) -> None:
                client = clients[index]
                started = time.perf_counter()
                try:
                    response = client.get(bases[index] + path)
                except Exception as exc:  # noqa: BLE001
                    failures[name] += 1
                    errors.setdefault(name, f"{type(exc).__name__}: {exc}"[:200])
                    return
                elapsed = (time.perf_counter() - started) * 1000.0
                if response.status_code != 200:
                    failures[name] += 1
                    errors.setdefault(
                        name, f"HTTP {response.status_code}: {response.text[:160]}"
                    )
                    return
                pid = response.headers.get("x-worker-pid", "")
                if pid:
                    served_pids[name].add(pid)
                timings[name].append(elapsed)

            # 预热：每个进程各自预热，保证 N 个进程都完成引擎与连接池初始化
            for name, path in ENDPOINTS.items():
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    jobs = [
                        (index, name, path)
                        for _ in range(max(3, warmup))
                        for index in range(workers)
                    ]
                    list(pool.map(lambda job: call(*job), jobs))
            timings = {name: [] for name in ENDPOINTS}
            failures = {name: 0 for name in ENDPOINTS}

            for name, path in ENDPOINTS.items():
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    jobs = [(i % workers, name, path) for i in range(rounds)]
                    list(pool.map(lambda job: call(*job), jobs))
                    for index, _name, _path in jobs:
                        requests_by_port[index] += 1
        finally:
            for client in clients:
                client.close()
    finally:
        # 先记录终止前是否还活着，再结束进程树
        alive_flags = [proc.poll() is None for proc in procs]
        for proc in procs:
            _terminate_tree(proc)
            handle = getattr(proc, "_bench_log", None)
            if handle is not None:
                handle.close()

    # 终止前记录的存活标记：taskkill 会让 returncode 变成 1，不能用退出码判断进程是否在服务
    alive = [index for index, flag in enumerate(alive_flags) if flag]
    lines: list[str] = []
    lines.append("学院统计接口多进程压测结果")
    lines.append("=" * 68)
    lines.append("数据集：200 门课 / 2000 条有效报名（scripts/seed_demo.py --mode load）")
    lines.append(f"部署形态：{workers} 个独立单进程 uvicorn，各占一个端口，客户端轮询分发")
    lines.append(f"并发线程数：{concurrency}")
    lines.append(f"每端点请求轮数：{rounds}")
    lines.append(f"预热请求数：{warmup} × {workers} 进程")
    lines.append("")
    lines.append("端点          请求数  失败数  服务进程数   P50(ms)   P95(ms)   P99(ms)   最大(ms)")
    worst_p95 = 0.0
    for name in ENDPOINTS:
        s = summarize(timings[name])
        worst_p95 = max(worst_p95, s["p95_ms"])
        lines.append(
            f"{name:<13} {int(s['count']):>6}  {failures[name]:>6}  {len(served_pids[name]):>10}  "
            f"{s['p50_ms']:>8.1f}  {s['p95_ms']:>8.1f}  {s['p99_ms']:>8.1f}  {s['max_ms']:>8.1f}"
        )
    lines.append("")
    lines.append("每端口请求数：" + "  ".join(f"port{index}={count}" for index, count in requests_by_port.items()))
    lines.append("各端口对应进程：" + "  ".join(
        f"port{index}=pid{pid}" for index, pid in enumerate(worker_pids)
    ))
    lines.append(f"端口：{len(ports)} 个，全部就绪；终止前存活进程：" + "  ".join(
        f"worker{index}={'alive' if index in alive else 'dead'}" for index in range(workers)
    ))
    for name, message in errors.items():
        lines.append(f"首个失败样本（{name}）：{message}")
    all_pids = set().union(*served_pids.values()) if served_pids else set()
    lines.append(f"实际服务进程 PID 数：{len(all_pids)}（期望 {workers}）")
    lines.append(f"两端点 P95 中的较大值：{worst_p95:.1f} ms")
    ok = worst_p95 <= THRESHOLD_MS and all(len(served_pids[name]) >= workers for name in ENDPOINTS)
    lines.append(f"验收目标 P95 ≤ {THRESHOLD_MS:.0f} ms 且 {workers} 个进程都在服务：{'达标' if ok else '未达标'}")
    lines.append(f"RESULT={'PASS' if ok else 'FAIL'}")

    out_path = ROOT / output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"结果已写入 {output}")
    return {"worst_p95": worst_p95, "ok": ok, "served_pids": served_pids, "alive": alive}


def main() -> None:
    parser = argparse.ArgumentParser(description="学院统计接口多进程并发压测")
    parser.add_argument("--workers", type=int, default=4, help="独立 uvicorn 进程数")
    parser.add_argument("--concurrency", type=int, default=8, help="客户端并发线程数")
    parser.add_argument("--rounds", type=int, default=60, help="每个端点的请求轮数")
    parser.add_argument("--warmup", type=int, default=10, help="每进程预热请求数（不计入统计）")
    parser.add_argument("--output", default="logs/bench-workers.txt", help="结果输出文件")
    args = parser.parse_args()
    result = run_bench(args.workers, args.concurrency, args.rounds, args.warmup, args.output)
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()


