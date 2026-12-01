"""AC2：给定虚构数据集，接口返回的出勤率与评价率与手算结果一致。

本文件是本单的核心验收用例。手算值写死在 HANDCHECK 常量里，
与 tests/fixtures/handcheck_dataset.md 中的人工推导一一对应；
接口算出的比率必须与手算值逐位相等（字符串级比较）。
"""
from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.seed_demo import seed_handcheck  # noqa: E402

# ---- 手算结果（人工推导，见 tests/fixtures/handcheck_dataset.md） --------
HANDCHECK = {
    "offline_course": {
        # 12 条报名记录 - 1 已取消 - 1 审核未通过 = 10 条有效报名
        "enrollment_count": 10,
        # 签到 6 人
        "attendance_count": 6,
        # 评价：3 条 visible（5 + 4 + 5），另有 1 条不可见不计入
        "review_count": 3,
        "rating_sum": 14,
        # 出勤率 = 6 / 10 = 0.6000
        "attendance_rate": "0.6000",
        # 完课率（线下课签到即完成）= 6 / 10 = 0.6000
        "completion_rate": "0.6000",
        # 满意度 = (5 + 4 + 5) / 3 = 14 / 3 = 4.6667
        "satisfaction_score": "4.6667",
        # 评价率 = 3 / 6 = 0.5000
        "review_rate": "0.5000",
        # 线索数：有效报名中非会员学员产生的线索
        "non_member_enrollment_count": 4,
        "lead_count": 4,
        # 连接：4 条 mock 事件中 2 条满足「30 天内 + 两端都是该课期学员企业」
        "connection_count": 2,
    },
    "bootcamp_course": {
        # 8 条有效报名
        "enrollment_count": 8,
        # 开营期签到 5 人
        "opening_attendance_count": 5,
        # 完课率（训练营）= 开营签到数 5 / 录取数 8 = 0.6250
        "completion_rate": "0.6250",
        # 出勤率 = 总签到 5 / 有效报名 8 = 0.6250
        "attendance_rate": "0.6250",
        # 无 visible 评价 -> 满意度不可计算（均分无样本）
        # 评价率可计算：0 条评价 / 5 次签到 = 0.0000
        "satisfaction_score": None,
        "review_rate": "0.0000",
        # 8 条有效报名中 3 条来自非会员企业
        "non_member_enrollment_count": 3,
        "lead_count": 3,
    },
    "overview": {
        # 合计有效报名 = 10 + 8 = 18
        "enrollment_count": 18,
        # 合计签到 = 6 + 5 = 11
        "attendance_count": 11,
        # 合计 visible 评价 = 3
        "review_count": 3,
        "rating_sum": 14,
        # 合计出勤率 = 11 / 18 = 0.6111
        "attendance_rate": "0.6111",
        # 合计满意度 = 14 / 3 = 4.6667
        "satisfaction_score": "4.6667",
        # 合计评价率 = 3 / 11 = 0.2727
        "review_rate": "0.2727",
        # 合计连接 = 2
        "connection_count": 2,
        # 合计线索 = 4 + 3 = 7
        "non_member_enrollment_count": 7,
        "lead_count": 7,
    },
}


def _fmt(value) -> str | None:
    """把接口返回的比率格式化成 4 位小数字符串，用于逐位比较。"""
    if value is None:
        return None
    return f"{value:.4f}"


def _find(items: list[dict], title_contains: str) -> dict:
    for item in items:
        if title_contains in item["title"]:
            return item
    raise AssertionError(f"未找到标题包含「{title_contains}」的课程")


def test_handcheck_courses_endpoint_matches_manual_calculation(client, session: Session):
    """接口返回的出勤率与评价率必须与手算结果逐位相等。"""
    seed_handcheck(session)

    response = client.get("/api/admin/academy/stats/courses")
    assert response.status_code == 200, response.text
    payload = response.json()
    items = payload["items"]
    assert payload["total_courses"] == 2, payload

    offline = _find(items, "产业认知系列课程第1期")
    bootcamp = _find(items, "资本与战略训练营第1期")

    expected_offline = HANDCHECK["offline_course"]
    assert offline["enrollment_count"] == expected_offline["enrollment_count"]
    assert offline["attendance_count"] == expected_offline["attendance_count"]
    assert offline["review_count"] == expected_offline["review_count"]
    assert _fmt(offline["attendance_rate"]) == expected_offline["attendance_rate"]
    assert _fmt(offline["completion_rate"]) == expected_offline["completion_rate"]
    assert _fmt(offline["satisfaction_score"]) == expected_offline["satisfaction_score"]
    assert _fmt(offline["review_rate"]) == expected_offline["review_rate"]
    assert offline["non_member_enrollment_count"] == expected_offline["non_member_enrollment_count"]
    assert offline["lead_count"] == expected_offline["lead_count"]
    assert offline["connection_count"] == expected_offline["connection_count"]

    expected_bootcamp = HANDCHECK["bootcamp_course"]
    assert bootcamp["enrollment_count"] == expected_bootcamp["enrollment_count"]
    assert _fmt(bootcamp["completion_rate"]) == expected_bootcamp["completion_rate"]
    assert _fmt(bootcamp["attendance_rate"]) == expected_bootcamp["attendance_rate"]
    assert _fmt(bootcamp["satisfaction_score"]) == expected_bootcamp["satisfaction_score"]
    assert _fmt(bootcamp["review_rate"]) == expected_bootcamp["review_rate"]
    assert bootcamp["non_member_enrollment_count"] == expected_bootcamp["non_member_enrollment_count"]
    assert bootcamp["lead_count"] == expected_bootcamp["lead_count"]


def test_handcheck_overview_matches_manual_calculation(client, session: Session):
    """合计口径同样与手算结果逐位相等。"""
    seed_handcheck(session)

    response = client.get("/api/admin/academy/stats/overview")
    assert response.status_code == 200, response.text
    totals = response.json()["totals"]

    expected = HANDCHECK["overview"]
    assert totals["enrollment_count"] == expected["enrollment_count"]
    assert totals["attendance_count"] == expected["attendance_count"]
    assert totals["review_count"] == expected["review_count"]
    assert _fmt(totals["attendance_rate"]) == expected["attendance_rate"]
    assert _fmt(totals["satisfaction_score"]) == expected["satisfaction_score"]
    assert _fmt(totals["review_rate"]) == expected["review_rate"]
    assert totals["connection_count"] == expected["connection_count"]
    assert totals["lead_count"] == expected["lead_count"]
    assert totals["non_member_enrollment_count"] == expected["non_member_enrollment_count"]


def test_handcheck_monthly_trend_sums_match_totals(client, session: Session):
    """按月趋势的合计必须等于 totals，且月份连续 12 个月。"""
    seed_handcheck(session)

    response = client.get("/api/admin/academy/stats/overview")
    assert response.status_code == 200, response.text
    payload = response.json()
    monthly = payload["monthly"]
    assert len(monthly) == 12, monthly

    months = [point["month"] for point in monthly]
    assert months == sorted(months), months
    assert len(set(months)) == 12, months

    assert sum(p["enrollment_count"] for p in monthly) == payload["totals"]["enrollment_count"]
    assert sum(p["attendance_count"] for p in monthly) == payload["totals"]["attendance_count"]
    assert sum(p["review_count"] for p in monthly) == payload["totals"]["review_count"]
    assert sum(p["connection_count"] for p in monthly) == payload["totals"]["connection_count"]
    assert sum(p["lead_count"] for p in monthly) == payload["totals"]["lead_count"]


def test_rate_precision_is_four_decimals(client, session: Session):
    """比率精度固定 4 位小数，四舍五入（ROUND_HALF_UP）。"""
    seed_handcheck(session)

    response = client.get("/api/admin/academy/stats/courses")
    items = response.json()["items"]
    offline = _find(items, "产业认知系列课程第1期")
    bootcamp = _find(items, "资本与战略训练营第1期")

    # 14 / 3 = 4.6666... -> 4.6667（半进位）
    assert f"{offline['satisfaction_score']:.4f}" == "4.6667"
    # 3 / 11 = 0.272727... -> 0.2727
    overview = client.get("/api/admin/academy/stats/overview").json()["totals"]
    assert f"{overview['review_rate']:.4f}" == "0.2727"
    # 5 / 8 = 0.6250
    assert f"{bootcamp['completion_rate']:.4f}" == "0.6250"
