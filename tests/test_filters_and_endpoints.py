"""端点行为、筛选条件与边界情形测试。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.models import (  # noqa: E402
    AcademyAttendance,
    AcademyClub,
    AcademyCompany,
    AcademyContact,
    AcademyCourse,
    AcademyEnrollment,
    AcademyReview,
    AcademySession,
)
from app.domain.clock import utc_now  # noqa: E402

ORG = uuid4()
SITE = uuid4()


def _audit(now):
    return {
        "org_id": ORG,
        "site_id": SITE,
        "created_at": now,
        "created_by": None,
        "updated_at": now,
        "deleted_at": None,
    }


def _build(session):
    """构造两门课、两个会所、跨月份的最小数据集。"""
    now = utc_now()
    club_a = AcademyClub(name="甲会所", city="示意城市", **_audit(now))
    club_b = AcademyClub(name="乙会所", city="示意城市", **_audit(now))
    company_member = AcademyCompany(name="示意会员企业", is_member=True, industry="智能制造", **_audit(now))
    company_non_member = AcademyCompany(name="示意非会员企业", is_member=False, industry="新能源", **_audit(now))
    session.add_all([club_a, club_b, company_member, company_non_member])
    session.flush()

    c1 = AcademyContact(company_id=company_member.id, display_name="学员甲", **_audit(now))
    c2 = AcademyContact(company_id=company_non_member.id, display_name="学员乙", **_audit(now))
    session.add_all([c1, c2])
    session.flush()

    course_1 = AcademyCourse(
        title="甲类别课程", category="产业认知", course_type="offline", outline=[], **_audit(now)
    )
    course_2 = AcademyCourse(
        title="乙类别课程", category="资本与战略", course_type="offline", outline=[], **_audit(now)
    )
    session.add_all([course_1, course_2])
    session.flush()

    march = datetime(2026, 3, 10, 9, 0, 0)
    may = datetime(2026, 5, 10, 9, 0, 0)
    s1 = AcademySession(
        course_id=course_1.id, club_id=club_a.id, label="三月期",
        start_at=march, end_at=march + timedelta(hours=2), session_role="regular", capacity=10, **_audit(now)
    )
    s2 = AcademySession(
        course_id=course_2.id, club_id=club_b.id, label="五月期",
        start_at=may, end_at=may + timedelta(hours=2), session_role="regular", capacity=10, **_audit(now)
    )
    session.add_all([s1, s2])
    session.flush()

    for sess, contact, state, checked in [
        (s1, c1, "approved", True),
        (s1, c2, "approved", True),
    ]:
        enrollment = AcademyEnrollment(
            session_id=sess.id, contact_id=contact.id, state=state, **_audit(now)
        )
        session.add(enrollment)
        session.flush()
        if checked:
            session.add(
                AcademyAttendance(
                    session_id=sess.id, enrollment_id=enrollment.id, contact_id=contact.id,
                    checked_in_at=sess.start_at + timedelta(minutes=5), **_audit(now)
                )
            )

    # 五月课：1 条有效报名 + 1 条已取消
    e_valid = AcademyEnrollment(session_id=s2.id, contact_id=c1.id, state="approved", **_audit(now))
    session.add(e_valid)
    session.flush()
    session.add(
        AcademyAttendance(
            session_id=s2.id, enrollment_id=e_valid.id, contact_id=c1.id,
            checked_in_at=s2.start_at + timedelta(minutes=5), **_audit(now)
        )
    )
    session.add(
        AcademyEnrollment(session_id=s2.id, contact_id=c2.id, state="cancelled", **_audit(now))
    )

    session.add(
        AcademyReview(
            course_id=course_1.id, contact_id=c1.id, rating=5, visible=True,
            content="示意评价", **_audit(now)
        )
    )
    session.commit()
    return {
        "club_a": club_a.id,
        "club_b": club_b.id,
        "course_1": course_1.id,
        "course_2": course_2.id,
    }


def test_courses_endpoint_returns_items(client, session):
    """courses 端点按课程返回指标列表。"""
    _build(session)
    response = client.get("/api/admin/academy/stats/courses")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_courses"] == 2
    titles = sorted(item["title"] for item in payload["items"])
    assert titles == ["乙类别课程", "甲类别课程"]


def test_filter_by_time_range_uses_session_start_date(client, session):
    """时间段按课期开课日过滤。"""
    _build(session)
    response = client.get(
        "/api/admin/academy/stats/courses",
        params={"start_date": "2026-04-01", "end_date": "2026-06-30"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_courses"] == 1
    assert payload["items"][0]["title"] == "乙类别课程"


def test_filter_by_club(client, session):
    """会所筛选生效。"""
    ids = _build(session)
    response = client.get(
        "/api/admin/academy/stats/courses", params={"club_id": str(ids["club_a"])}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_courses"] == 1
    assert payload["items"][0]["title"] == "甲类别课程"


def test_filter_by_course_category(client, session):
    """课程类别筛选生效。"""
    _build(session)
    response = client.get(
        "/api/admin/academy/stats/courses", params={"course_category": "资本与战略"}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_courses"] == 1
    assert payload["items"][0]["title"] == "乙类别课程"


def test_cancelled_enrollment_is_excluded(client, session):
    """已取消与审核未通过的报名不计入有效报名数。"""
    _build(session)
    items = client.get("/api/admin/academy/stats/courses").json()["items"]
    may_item = [i for i in items if i["title"] == "乙类别课程"][0]
    # 五月课：2 条报名记录（1 有效 + 1 已取消），有效报名数应为 1
    assert may_item["enrollment_count"] == 1


def test_overview_totals_equal_sum_of_courses(client, session):
    """合计应等于各课程指标之和。"""
    _build(session)
    payload = client.get("/api/admin/academy/stats/overview").json()
    items = client.get("/api/admin/academy/stats/courses").json()["items"]
    totals = payload["totals"]
    assert totals["enrollment_count"] == sum(i["enrollment_count"] for i in items)
    assert totals["attendance_count"] == sum(i["attendance_count"] for i in items)
    assert totals["review_count"] == sum(i["review_count"] for i in items)
    assert totals["non_member_enrollment_count"] == sum(
        i["non_member_enrollment_count"] for i in items
    )
    assert totals["lead_count"] == sum(i["lead_count"] for i in items)
    assert totals["connection_count"] == sum(i["connection_count"] for i in items)


def test_overview_monthly_has_12_continuous_months(client, session):
    """overview 返回最近 12 个月按月趋势，月份连续。"""
    _build(session)
    monthly = client.get("/api/admin/academy/stats/overview").json()["monthly"]
    assert len(monthly) == 12
    months = [p["month"] for p in monthly]
    assert months == sorted(months)
    # 三月与五月有数据
    assert [p for p in monthly if p["month"] == "2026-03"][0]["enrollment_count"] == 2
    assert [p for p in monthly if p["month"] == "2026-05"][0]["enrollment_count"] == 1


def test_invalid_date_returns_400(client, session):
    """非法日期参数返回 400 而不是 500。"""
    _build(session)
    response = client.get("/api/admin/academy/stats/courses", params={"start_date": "not-a-date"})
    assert response.status_code == 400, response.text


def test_healthz_reports_mock_source(client, session):
    """健康检查标明商机数据源模式，不暴露任何配置值。"""
    response = client.get("/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["opportunity_source"] in {"mock", "http"}
    assert "DATABASE_URL" not in payload
