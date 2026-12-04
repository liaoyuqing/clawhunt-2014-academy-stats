"""指标口径的唯一真源。

本单 7 个指标的口径常量与计算函数全部集中在此，README 口径表、接口实现与
测试三方都引用这里的定义，避免口径在多处漂移。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

# ---- 报名口径 ----------------------------------------------------------
# 有效报名 = 全部报名记录 - 已取消 - 审核未通过
VALID_ENROLLMENT_STATES: tuple[str, ...] = ("pending", "approved")
EXCLUDED_ENROLLMENT_STATES: tuple[str, ...] = ("cancelled", "rejected")

# ---- 评价口径 ----------------------------------------------------------
# 同一指标体系内评价类口径统一取 visible 评价（不可见评价视为未生效），
# 满意度与评价率使用同一批评价，不混用两种口径。
REVIEW_VISIBLE_ONLY = True

# ---- 课程带来的连接 ----------------------------------------------------
# 课期结束后 30 天内，同课期学员企业之间新建的对接或商机
CONNECTION_WINDOW_DAYS = 30
CONNECTION_KINDS: tuple[str, ...] = ("match", "deal")

# ---- 比率精度 ----------------------------------------------------------
# 所有比率统一保留 4 位小数，四舍五入（ROUND_HALF_UP），保证接口返回值
# 与手算结果可逐位比较。
RATE_PRECISION = Decimal("0.0001")
RATE_ROUNDING = ROUND_HALF_UP

# ---- 课程类型 ----------------------------------------------------------
COURSE_TYPE_OFFLINE = "offline"
COURSE_TYPE_BOOTCAMP = "bootcamp"
SESSION_ROLE_REGULAR = "regular"
SESSION_ROLE_OPENING = "opening"


@dataclass(frozen=True)
class MetricDefinition:
    """口径表的一行：编号、名称、公式、来源与过滤条件。"""

    key: str
    name: str
    formula: str
    source: str
    filter_note: str


METRIC_DEFINITIONS: tuple[MetricDefinition, ...] = (
    MetricDefinition(
        key="enrollment_count",
        name="报名数（有效报名）",
        formula="COUNT(报名记录) WHERE state IN ('pending','approved') AND 未软删除",
        source="academy_enrollment JOIN academy_session",
        filter_note="不含已取消（cancelled）与审核未通过（rejected）；按课期开课日/会所/类别过滤课期后再汇总",
    ),
    MetricDefinition(
        key="attendance_rate",
        name="出勤率",
        formula="签到数 ÷ 有效报名数",
        source="academy_attendance ÷ academy_enrollment",
        filter_note="分母为有效报名数；分母为 0 时返回 null（不可计算），不记 0",
    ),
    MetricDefinition(
        key="completion_rate",
        name="完课率",
        formula="线下课：签到数 ÷ 有效报名数（等于出勤率）；训练营：开营签到数 ÷ 录取数",
        source="academy_attendance / academy_session(session_role='opening') ÷ academy_enrollment",
        filter_note=(
            "线下课签到即完成；训练营取开营期去重签到人数与该课程全部课期有效报名数之和；"
            "overview 合计同口径（训练营计开营签到、线下课计签到，分母为全部有效报名）"
        ),
    ),
    MetricDefinition(
        key="satisfaction_score",
        name="满意度",
        formula="AVG(rating) WHERE visible = true",
        source="academy_review_summary（评价汇总表）",
        filter_note=(
            "仅统计 visible 评价的总体均分（1~5 分）；按课程+月从汇总表取 rating_sum 与 "
            "visible_review_count，无样本返回 null；REVIEW_SUMMARY_SOURCE=detail 时回退 academy_review 明细"
        ),
    ),
    MetricDefinition(
        key="review_rate",
        name="评价率",
        formula="评价数 ÷ 签到数",
        source="academy_review_summary ÷ academy_attendance",
        filter_note=(
            "评价数与满意度同源（汇总表 visible 评价条数）；签到数为 0 时返回 null；"
            "回退明细时响应 review_stats_source 标注 detail 或 detail_fallback"
        ),
    ),
    MetricDefinition(
        key="non_member_enrollment_count",
        name="非会员报名数与由此产生的线索数",
        formula=(
            "非会员报名数 = COUNT(有效报名) WHERE 学员所属企业 is_member = false；"
            "线索数 = COUNT(线索) WHERE 线索来源为有效非会员报名"
        ),
        source=(
            "academy_enrollment JOIN academy_contact JOIN academy_company；"
            "academy_lead JOIN academy_enrollment JOIN academy_company"
        ),
        filter_note=(
            "非会员报名数按报名人次计，会员身份取学员所属企业的会员标记；"
            "一条有效非会员报名最多产生 1 条线索，已取消/审核未通过的报名不产生线索"
        ),
    ),
    MetricDefinition(
        key="connection_count",
        name="课程带来的连接",
        formula="COUNT(对接或商机) WHERE 课期结束后 30 天内 且 两端企业均为同课期学员企业",
        source="商机模块统计接口（S3-MATCH），本单用 mock 实现",
        filter_note="窗口 = [课期 end_at, end_at + 30 天]；对接(match)与商机(deal)都计入",
    ),
)


def rate(numerator: int | Decimal, denominator: int | Decimal) -> Decimal | None:
    """按统一口径计算比率；分母 <= 0 时返回 None（不可计算）。"""
    if denominator is None or denominator <= 0:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(
        RATE_PRECISION, rounding=RATE_ROUNDING
    )


def rate_to_float(value: Decimal | None) -> float | None:
    """把口径计算出的 Decimal 比率转成接口用的 float。"""
    if value is None:
        return None
    return float(value)


def average(total: int | Decimal, count: int | Decimal) -> Decimal | None:
    """均分；样本数为 0 时返回 None。"""
    if count is None or count <= 0:
        return None
    return (Decimal(total) / Decimal(count)).quantize(RATE_PRECISION, rounding=RATE_ROUNDING)
