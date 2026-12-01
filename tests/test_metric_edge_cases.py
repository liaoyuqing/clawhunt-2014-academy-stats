"""指标口径的边界值与「不合格判定」用例。

这些用例把 README「边界值与不合格判定」一节写下的规则固化成可执行断言：
- 分母为 0 时比率返回 null，不记 0；
- 已取消与审核未通过的报名不计入有效报名；
- 不可见评价不进入满意度与评价率；
- 训练营完课率用开营签到数；
- 线下课完课率等于出勤率；
- 连接必须同时满足「30 天内」与「两端都是该课期学员企业」；
- 软删除的数据不参与统计。
"""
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
    AcademyLead,
    AcademyReview,
    AcademySession,
    MockOpportunityEvent,
)
from app.domain.clock import utc_now  # noqa: E402
from app.domain.metrics import rate  # noqa: E402

ORG = uuid4()
SITE = uuid4()
BASE = datetime(2026, 3, 10, 9, 0, 0)


def _audit(now, created_at=None):
    return {
        "org_id": ORG,
        "site_id": SITE,
        "created_at": created_at or now,
        "created_by": None,
        "updated_at": now,
        "deleted_at": None,
    }


def _base_entities(session, course_type="offline", session_role="regular"):
    now = utc_now()
    club = AcademyClub(name="测试会所", city="示意城市", **_audit(now))
    company = AcademyCompany(name="示意企业甲", is_member=True, industry="智能制造", **_audit(now))
    session.add_all([club, company])
    session.flush()
    contact = AcademyContact(company_id=company.id, display_name="学员甲", **_audit(now))
    session.add(contact)
    session.flush()
    course = AcademyCourse(
        title="边界用例课程", category="产业认知", course_type=course_type, outline=[], **_audit(now)
    )
    session.add(course)
    session.flush()
    sess = AcademySession(
        course_id=course.id, club_id=club.id, label="期次",
        start_at=BASE, end_at=BASE + timedelta(hours=2), session_role=session_role,
        capacity=10, **_audit(now)
    )
    session.add(sess)
    session.flush()
    return {"club": club, "company": company, "contact": contact, "course": course, "session": sess}


def _new_contact(session, company, name):
    """新建一个联系人。

    academy_enrollment 对 (session_id, contact_id) 建了唯一约束，
    同一课期里要造多条不同状态的报名，必须用不同联系人。
    """
    contact = AcademyContact(company_id=company.id, display_name=name, **_audit(utc_now()))
    session.add(contact)
    session.flush()
    return contact


def _enroll(session, ctx, contact, state="approved"):
    enrollment = AcademyEnrollment(
        session_id=ctx["session"].id, contact_id=contact.id, state=state, **_audit(utc_now())
    )
    session.add(enrollment)
    session.flush()
    return enrollment


def _attend(session, ctx, enrollment, contact):
    row = AcademyAttendance(
        session_id=ctx["session"].id, enrollment_id=enrollment.id, contact_id=contact.id,
        checked_in_at=ctx["session"].start_at + timedelta(minutes=5), **_audit(utc_now())
    )
    session.add(row)
    session.flush()
    return row


def test_rate_returns_none_when_denominator_is_zero():
    """分母为 0 时比率不可计算，返回 None 而不是 0。"""
    assert rate(0, 0) is None
    assert rate(5, 0) is None
    assert rate(0, 10) == 0


def test_zero_enrollment_course_returns_null_rates(client, session):
    """没有任何有效报名的课程，出勤率/评价率/满意度为 null。"""
    ctx = _base_entities(session)
    _enroll(session, ctx, ctx["contact"], state="cancelled")
    session.commit()

    items = client.get("/api/admin/academy/stats/courses").json()["items"]
    item = items[0]
    assert item["enrollment_count"] == 0
    assert item["attendance_rate"] is None
    assert item["completion_rate"] is None
    assert item["review_rate"] is None
    assert item["satisfaction_score"] is None
    assert item["connection_count"] == 0


def test_cancelled_and_rejected_are_excluded(client, session):
    """已取消与审核未通过的报名都不计入有效报名数。"""
    ctx = _base_entities(session)
    contact_b = _new_contact(session, ctx["company"], "学员乙")
    _enroll(session, ctx, ctx["contact"], state="approved")
    _enroll(session, ctx, contact_b, state="cancelled")
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["enrollment_count"] == 1


def test_rejected_state_is_excluded(client, session):
    """审核未通过（rejected）不计入有效报名数。"""
    ctx = _base_entities(session)
    _enroll(session, ctx, ctx["contact"], state="rejected")
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["enrollment_count"] == 0


def test_invisible_review_is_excluded_from_satisfaction_and_review_rate(client, session):
    """不可见评价不进入满意度与评价率。"""
    ctx = _base_entities(session)
    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    session.add(
        AcademyReview(
            course_id=ctx["course"].id, contact_id=ctx["contact"].id, rating=1,
            visible=False, content="示意不可见评价", **_audit(utc_now())
        )
    )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["review_count"] == 0
    assert item["satisfaction_score"] is None
    assert item["review_rate"] == 0.0


def test_soft_deleted_records_are_excluded(client, session):
    """软删除的数据不参与统计。"""
    ctx = _base_entities(session)
    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    session.flush()
    enrollment.deleted_at = utc_now()
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["enrollment_count"] == 0
    assert item["attendance_count"] == 0


def test_offline_completion_rate_equals_attendance_rate(client, session):
    """线下课签到即完成，完课率等于出勤率。"""
    ctx = _base_entities(session, course_type="offline")
    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["attendance_rate"] == item["completion_rate"]
    assert f"{item['completion_rate']:.4f}" == "1.0000"


def test_bootcamp_completion_rate_uses_opening_attendance(client, session):
    """训练营完课率 = 开营签到数 ÷ 录取数。"""
    ctx = _base_entities(session, course_type="bootcamp", session_role="opening")
    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["course_type"] == "bootcamp"
    assert f"{item['completion_rate']:.4f}" == "1.0000"


def test_connection_requires_both_ends_to_be_session_company(client, session):
    """连接必须两端都是该课期学员企业。"""
    now = utc_now()
    ctx = _base_entities(session)
    company_a = ctx["company"]
    outsider = AcademyCompany(name="无学员企业", is_member=True, industry="新能源", **_audit(now))
    session.add(outsider)
    session.flush()

    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])

    session.add(
        MockOpportunityEvent(
            session_id=ctx["session"].id, kind="deal",
            company_a_id=company_a.id, company_b_id=outsider.id,
            **_audit(now, created_at=ctx["session"].end_at + timedelta(days=3)),
        )
    )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["connection_count"] == 0


def test_connection_outside_30_day_window_is_excluded(client, session):
    """超出课期结束后 30 天的连接不计入。"""
    now = utc_now()
    ctx = _base_entities(session)
    company_a = ctx["company"]
    company_b = AcademyCompany(name="示意企业乙", is_member=True, industry="生物医药", **_audit(now))
    session.add(company_b)
    session.flush()
    contact_b = _new_contact(session, company_b, "学员乙")

    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    enrollment_b = _enroll(session, ctx, contact_b)
    _attend(session, ctx, enrollment_b, contact_b)

    session.add(
        MockOpportunityEvent(
            session_id=ctx["session"].id, kind="deal",
            company_a_id=company_a.id, company_b_id=company_b.id,
            **_audit(now, created_at=ctx["session"].end_at + timedelta(days=31)),
        )
    )
    session.add(
        MockOpportunityEvent(
            session_id=ctx["session"].id, kind="match",
            company_a_id=company_a.id, company_b_id=company_b.id,
            **_audit(now, created_at=ctx["session"].end_at + timedelta(days=30)),
        )
    )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["connection_count"] == 1


def test_connection_before_session_end_is_excluded(client, session):
    """课期结束前发生的连接不计入（窗口从课期结束算起）。"""
    now = utc_now()
    ctx = _base_entities(session)
    company_a = ctx["company"]
    company_b = AcademyCompany(name="示意企业丙", is_member=True, industry="企业服务", **_audit(now))
    session.add(company_b)
    session.flush()
    contact_b = _new_contact(session, company_b, "学员乙")

    enrollment = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment, ctx["contact"])
    enrollment_b = _enroll(session, ctx, contact_b)
    _attend(session, ctx, enrollment_b, contact_b)
    session.add(
        MockOpportunityEvent(
            session_id=ctx["session"].id, kind="deal",
            company_a_id=company_a.id, company_b_id=company_b.id,
            **_audit(now, created_at=ctx["session"].start_at + timedelta(hours=1)),
        )
    )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["connection_count"] == 0


def test_non_member_enrollment_produces_lead(client, session):
    """非会员的有效报名产生线索；已取消报名对应的线索不计入。"""
    now = utc_now()
    ctx = _base_entities(session)
    non_member = AcademyCompany(name="示意非会员企业", is_member=False, industry="新能源", **_audit(now))
    session.add(non_member)
    session.flush()
    non_member_contact = AcademyContact(
        company_id=non_member.id, display_name="学员乙", **_audit(now)
    )
    session.add(non_member_contact)
    session.flush()

    valid = _enroll(session, ctx, non_member_contact, state="approved")
    cancelled_contact = _new_contact(session, non_member, "学员丙")
    cancelled = _enroll(session, ctx, cancelled_contact, state="cancelled")
    session.add(
        AcademyLead(
            enrollment_id=valid.id, contact_id=non_member_contact.id,
            company_id=non_member.id, source="academy_signup", **_audit(now)
        )
    )
    session.add(
        AcademyLead(
            enrollment_id=cancelled.id, contact_id=cancelled_contact.id,
            company_id=non_member.id, source="academy_signup", **_audit(now)
        )
    )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["enrollment_count"] == 1
    assert item["non_member_enrollment_count"] == 1
    assert item["lead_count"] == 1
def test_connection_window_boundaries_are_closed(client, session):
    """连接窗口取闭区间 [课期 end_at, end_at + 30 天]，两个端点时刻都计入。

    工单原文是「课期结束后 30 天内」，未规定端点开闭；本单取闭区间，因为 end 时刻属于
    课期结束那一刻，且与 opportunity_client.connection_window() 的实现一致。
    若核心团队另有规定以其为准。
    四个事件分别落在：恰好 end_at（计入）、恰好 end_at + 30 天（计入）、
    end_at - 1 秒（不计入）、end_at + 30 天 + 1 秒（不计入），断言连接数为 2。
    """
    now = utc_now()
    ctx = _base_entities(session)
    company_a = ctx["company"]
    company_b = AcademyCompany(name="示意企业丁", is_member=True, industry="现代物流", **_audit(now))
    session.add(company_b)
    session.flush()
    contact_b = _new_contact(session, company_b, "学员乙")

    enrollment_a = _enroll(session, ctx, ctx["contact"])
    _attend(session, ctx, enrollment_a, ctx["contact"])
    enrollment_b = _enroll(session, ctx, contact_b)
    _attend(session, ctx, enrollment_b, contact_b)

    end_at = ctx["session"].end_at
    cases = [
        (end_at, True, "恰好课期结束时刻，闭区间左端点"),
        (end_at + timedelta(days=30), True, "恰好结束第 30 天，闭区间右端点"),
        (end_at - timedelta(seconds=1), False, "结束前 1 秒，窗口之外"),
        (end_at + timedelta(days=30, seconds=1), False, "结束 30 天后再 1 秒，窗口之外"),
    ]
    for index, (created_at, _expected, _note) in enumerate(cases):
        session.add(
            MockOpportunityEvent(
                session_id=ctx["session"].id,
                kind="match" if index % 2 == 0 else "deal",
                company_a_id=company_a.id,
                company_b_id=company_b.id,
                **_audit(now, created_at=created_at),
            )
        )
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["connection_count"] == 2
