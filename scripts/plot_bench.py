"""把 logs/ 下的压测结果画成图，作为性能验收的可视证据。

支持两套图：

- 单进程图（默认）：读 bench-c1/bench-c4/bench-c8，输出 docs/checks/bench-p95.png
- 多 worker 图：读 bench-c4-workers/bench-c8-workers，输出 docs/checks/bench-p95-workers.png

调用方式：

    python scripts/plot_bench.py                 # 两套图都出
    python scripts/plot_bench.py --only single   # 只出单进程图
    python scripts/plot_bench.py --only workers  # 只出多 worker 图

每套图都会把 PNG 的尺寸与格式写到同名 *-png.txt，便于纯文本审阅。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
OUT_DIR = ROOT / "docs" / "checks"

ROW = re.compile(r"^(courses|overview)\s+(\d+)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$")
LABEL_C1 = re.compile(r"bench-c(\d+)\.txt$")
LABEL_CW = re.compile(r"bench-c(\d+)-workers\.txt$")

CHARTS = {
    "single": {
        "files": ["bench-c1.txt", "bench-c4.txt", "bench-c8.txt"],
        "label_re": LABEL_C1,
        "label_fmt": "concurrency {n}",
        "title": "Single-process uvicorn: latency under client concurrency (200 courses / 2000 enrollments)",
        "png": "bench-p95.png",
    },
    "workers": {
        "files": ["bench-c4-workers.txt", "bench-c8-workers.txt"],
        "label_re": LABEL_CW,
        "label_fmt": "4 workers / concurrency {n}",
        "title": "4-worker uvicorn: latency under client concurrency (200 courses / 2000 enrollments)",
        "png": "bench-p95-workers.png",
    },
}


def parse(path: Path) -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line.strip())
        if not m:
            continue
        data[m.group(1)] = {
            "p50": float(m.group(4)),
            "p95": float(m.group(5)),
            "p99": float(m.group(6)),
        }
    return data


def build_chart(tag: str) -> None:
    cfg = CHARTS[tag]
    series: list[tuple[str, dict[str, dict[str, float]]]] = []
    for name in cfg["files"]:
        path = LOGS / name
        if not path.exists():
            print(f"缺少压测结果文件：{name}，请先运行对应压测脚本")
            sys.exit(1)
        m = cfg["label_re"].search(name)
        label = cfg["label_fmt"].format(n=m.group(1) if m else "?")
        series.append((label, parse(path)))

    metrics = ["p50", "p95", "p99"]
    colors = {"p50": "#4c78a8", "p95": "#f58518", "p99": "#b03a2e"}
    labels = []
    values = {m: [] for m in metrics}
    for conc_label, data in series:
        for endpoint in ("courses", "overview"):
            labels.append(f"{conc_label}\n{endpoint}")
            for m in metrics:
                values[m].append(data.get(endpoint, {}).get(m, 0.0))

    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=130)
    width = 0.26
    xs = list(range(len(labels)))
    for i, m in enumerate(metrics):
        ax.bar([x + (i - 1) * width for x in xs], values[m], width, label=m.upper(), color=colors[m])
    ax.axhline(800, color="#2e7d32", linestyle="--", linewidth=1.4)
    ax.text(len(labels) - 0.4, 812, "acceptance line: P95 <= 800 ms", ha="right", fontsize=9, color="#2e7d32")
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("latency (ms)")
    ax.set_title(cfg["title"])
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    png = OUT_DIR / cfg["png"]
    fig.savefig(png)
    plt.close(fig)

    from PIL import Image

    with Image.open(png) as img:
        info = [
            f"文件: {png.name}",
            f"格式: {img.format}",
            f"像素尺寸: {img.width} x {img.height}",
            f"色彩模式: {img.mode}",
            f"文件字节数: {png.stat().st_size}",
            "",
            "图中数据来源：" + "、".join("logs/" + f for f in cfg["files"]),
            "绿色虚线为 800ms 验收线（P95 <= 800 ms 达标）。",
        ]
        (OUT_DIR / (png.stem + "-png.txt")).write_text("\n".join(info) + "\n", encoding="utf-8")
    print(f"已输出 {png}")


def main() -> None:
    parser = argparse.ArgumentParser(description="压测结果出图")
    parser.add_argument("--only", choices=["single", "workers"], default=None, help="只出一套图")
    args = parser.parse_args()
    tags = [args.only] if args.only else ["single", "workers"]
    for tag in tags:
        build_chart(tag)


if __name__ == "__main__":
    main()
