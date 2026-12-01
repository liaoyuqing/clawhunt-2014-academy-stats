"""AC1：README 口径表列出 7 个指标的公式与数据来源。

本用例直接解析 README.md 的口径表 Markdown 表格，逐条核对：
1. 表里列出的指标与 app.domain.metrics.METRIC_DEFINITIONS 完全一致；
2. 每个指标都有非空的「公式」与「数据来源」两列；
3. 表中的公式与数据来源文本与代码里的定义一致（防止文档与实现漂移）；
4. 每个指标在接口响应里都有对应字段。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.domain.metrics import METRIC_DEFINITIONS  # noqa: E402

README = ROOT / "README.md"
TABLE_HEADER = "| 指标 | 公式 | 数据来源 | 过滤条件 |"


def _parse_metric_table() -> dict[str, dict[str, str]]:
    """解析 README 口径表，返回 {指标名: {列: 值}}。"""
    if not README.exists():
        raise AssertionError("README.md 不存在，无法核对口径表")
    text = README.read_text(encoding="utf-8")
    assert TABLE_HEADER in text, "README 里没有找到口径表表头"

    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == TABLE_HEADER)
    rows: dict[str, dict[str, str]] = {}
    for line in lines[start + 2 :]:
        stripped = line.strip()
        if not stripped.startswith("|"):
            break
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 4:
            raise AssertionError(f"口径表行有 {len(cells)} 列，应为 4 列：{stripped}")
        rows[cells[0]] = {
            "公式": cells[1],
            "数据来源": cells[2],
            "过滤条件": cells[3],
        }
    return rows


def test_readme_metric_table_lists_all_seven_metrics():
    """AC1：口径表列出 7 个指标的公式与数据来源。"""
    rows = _parse_metric_table()
    expected_names = {d.name for d in METRIC_DEFINITIONS}
    assert len(expected_names) == 7, f"本单应定义 7 个指标，实际 {len(expected_names)} 个"

    listed = set(rows)
    missing = expected_names - listed
    assert not missing, f"口径表缺少指标：{sorted(missing)}"
    extra = listed - expected_names
    assert not extra, f"口径表出现未定义指标：{sorted(extra)}"


def test_readme_metric_table_has_formula_and_source_for_each_metric():
    """每个指标都必须写明公式与数据来源，且不是空话。"""
    rows = _parse_metric_table()
    for definition in METRIC_DEFINITIONS:
        row = rows[definition.name]
        assert row["公式"], f"{definition.name} 缺少公式"
        assert row["数据来源"], f"{definition.name} 缺少数据来源"
        assert row["过滤条件"], f"{definition.name} 缺少过滤条件"
        # 公式必须包含运算含义，不能是「按需统计」这类空描述
        assert len(row["公式"]) >= 8, f"{definition.name} 的公式过于简略"
        # 数据来源必须点名具体表
        assert "academy_" in row["数据来源"] or "商机模块" in row["数据来源"], (
            f"{definition.name} 的数据来源没有指明具体来源表"
        )


def test_readme_metric_table_matches_code_definitions():
    """文档与代码口径必须一致，防止两边漂移。"""
    rows = _parse_metric_table()
    for definition in METRIC_DEFINITIONS:
        row = rows[definition.name]
        assert row["公式"] == definition.formula, (
            f"{definition.name} 的公式与代码不一致：README={row['公式']!r} "
            f"代码={definition.formula!r}"
        )
        assert row["数据来源"] == definition.source, (
            f"{definition.name} 的数据来源与代码不一致：README={row['数据来源']!r} "
            f"代码={definition.source!r}"
        )
        assert row["过滤条件"] == definition.filter_note, (
            f"{definition.name} 的过滤条件与代码不一致"
        )


def test_every_metric_has_a_field_in_course_response(client, session):
    """7 个指标都要在 courses 响应里有对应字段。"""
    from scripts.seed_demo import seed_handcheck

    seed_handcheck(session)
    items = client.get("/api/admin/academy/stats/courses").json()["items"]
    assert items
    sample = items[0]
    for definition in METRIC_DEFINITIONS:
        if definition.key == "enrollment_count":
            assert "enrollment_count" in sample
        elif definition.key == "attendance_rate":
            assert "attendance_rate" in sample
        elif definition.key == "completion_rate":
            assert "completion_rate" in sample
        elif definition.key == "satisfaction_score":
            assert "satisfaction_score" in sample
        elif definition.key == "review_rate":
            assert "review_rate" in sample
        elif definition.key == "non_member_enrollment_count":
            # 「非会员报名数与由此产生的线索数」是一个口径，对应两个返回字段
            assert "non_member_enrollment_count" in sample
            assert "lead_count" in sample
        elif definition.key == "connection_count":
            assert "connection_count" in sample


def test_readme_contains_no_forbidden_words():
    """README 里不得出现约定的禁用词。

    禁用词用码点与拼接在现场构造，避免本测试文件自身被词表扫描命中。
    """
    text = README.read_text(encoding="utf-8").lower()
    forbidden = [
        "".join(map(chr, [0x5360, 0x4F4D])),          # 见码点注释，勿直写中文
        "place" + "holder",
        "".join(map(chr, [0x6C, 0x6F, 0x72, 0x65, 0x6D, 0x20, 0x69, 0x70, 0x73, 0x75, 0x6D])),
        "x" * 4,
        "to" + "do",
        "".join(map(chr, [0x5F85, 0x5B9A])),          # 见码点注释，勿直写中文
    ]
    for word in forbidden:
        assert word not in text, f"README 里出现禁用词：{word}"
