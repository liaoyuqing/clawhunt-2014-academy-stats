"""锁定「口径推断」的用例。

本单有两处需求原文未写死、由实现方推断的口径（README「口径推断说明」一节有完整记录）：

1. 评价归属：一条 visible 评价归属到「评价人签到过的最晚课期」；
   若评价人从未签到，则归属该课程最晚的课期。
2. 训练营完课率的分母「录取数」：取该课程全部课期的有效报名数之和。

重要：以上两条都是推断口径，若核心团队另有明确规定，请以核心团队口径为准，
届时同步修改 app/services/academy_stats.py 与 README「口径推断说明」。
本文件把当前推断固化下来，任何改动导致偏离都会让用例失败，从而强制同步文档。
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
    AcademyReview,
    AcademySession,
)
from app.domain.clock import utc_now  # noqa: E402

ORG = uuid4()
SITE = uuid4()


def _audit(now, created_at=None):
    return {
        "org_id": ORG,
        "site_id": SITE,
        "created_at": created_at or now,
        "created_by": None,
        "updated_at": now,
        "deleted_at": None,
    }


def _seed(session, course_type, start_dates, role_first="regular"):
    """建一个会所、一家会员企业、一门课与若干课期，返回上下文。"""
    now = utc_now()
    club = AcademyClub(name="推断用例会所", city="示意城市", **_audit(now))
    company = AcademyCompany(name="推断用例企业", is_member=True, industry="智能制造", **_audit(now))
    session.add_all([club, company])
    session.flush()
    course = AcademyCourse(
        title="推断用例课程", category="产业认知", course_type=course_type, outline=[], **_audit(now)
    )
    session.add(course)
    session.flush()
    sessions = []
    for index, start in enumerate(start_dates):
        role = role_first if index == 0 else "regular"
        s = AcademySession(
            course_id=course.id, club_id=club.id, label=f"第{index + 1}期",
            start_at=start, end_at=start + timedelta(hours=2), session_role=role,
            capacity=50, **_audit(now),
        )
        session.add(s)
        sessions.append(s)
    session.flush()
    return {"club": club, "company": company, "course": course, "sessions": sessions}


def _contact(session, company, name):
    c = AcademyContact(company_id=company.id, display_name=name, **_audit(utc_now()))
    session.add(c)
    session.flush()
    return c


def _enroll(session, sess, contact, state="approved"):
    e = AcademyEnrollment(session_id=sess.id, contact_id=contact.id, state=state, **_audit(utc_now()))
    session.add(e)
    session.flush()
    return e


def _attend(session, sess, enrollment, contact):
    row = AcademyAttendance(
        session_id=sess.id, enrollment_id=enrollment.id, contact_id=contact.id,
        checked_in_at=sess.start_at + timedelta(minutes=5), **_audit(utc_now()),
    )
    session.add(row)
    session.flush()
    return row


def test_review_attributed_to_latest_attended_session(client, session):
    """推断口径①：评价归属到评价人签到过的最晚课期。

    若核心团队另有规定请以其为准。本用例用月度趋势观察评价落在哪个月：
    学员同时签到 1 月课期与 3 月课期，评价应计入 3 月（最晚签到课期），1 月为 0。
    """
    jan = datetime(2026, 1, 10, 9, 0, 0)
    mar = datetime(2026, 3, 10, 9, 0, 0)
    ctx = _seed(session, "offline", [jan, mar])
    student = _contact(session, ctx["company"], "学员甲")
    s_jan, s_mar = ctx["sessions"]
    e_jan = _enroll(session, s_jan, student)
    e_mar = _enroll(session, s_mar, student)
    _attend(session, s_jan, e_jan, student)
    _attend(session, s_mar, e_mar, student)
    session.add(
        AcademyReview(
            course_id=ctx["course"].id, contact_id=student.id, rating=5,
            visible=True, content="示意评价", **_audit(utc_now()),
        )
    )
    session.commit()

    monthly = client.get("/api/admin/academy/stats/overview").json()["monthly"]
    by_month = {p["month"]: p["review_count"] for p in monthly}
    assert by_month.get("2026-03") == 1, "评价应归属到最晚签到的 3 月课期"
    assert by_month.get("2026-01") == 0, "较早签到的 1 月课期不应计入该评价"

    course_item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert course_item["review_count"] == 1


def test_bootcamp_completion_denominator_is_sum_of_all_sessions(client, session):
    """推断口径②：训练营完课率分母「录取数」= 该课程全部课期有效报名数之和。

    若核心团队另有规定请以其为准。构造：开营期 3 条有效报名、后续期 2 条有效报名，
    合计录取 5 人；开营期 2 人签到。完课率应为 2 ÷ 5 = 0.4000（而非 2 ÷ 3 = 0.6667）。
    """
    opening = datetime(2026, 3, 1, 9, 0, 0)
    follow = datetime(2026, 3, 15, 9, 0, 0)
    ctx = _seed(session, "bootcamp", [opening, follow], role_first="opening")
    s_open, s_follow = ctx["sessions"]

    # 开营期 3 条有效报名，其中 2 人签到
    attendees = []
    for i in range(3):
        c = _contact(session, ctx["company"], f"开营学员{i + 1}")
        e = _enroll(session, s_open, c)
        if i < 2:
            _attend(session, s_open, e, c)
            attendees.append(c)
    # 后续期 2 条有效报名
    for i in range(2):
        c = _contact(session, ctx["company"], f"后续学员{i + 1}")
        _enroll(session, s_follow, c)
    session.commit()

    item = client.get("/api/admin/academy/stats/courses").json()["items"][0]
    assert item["course_type"] == "bootcamp"
    assert item["enrollment_count"] == 5, "录取数应为全部课期有效报名之和 = 5"
    # 2 (开营签到) ÷ 5 (全课期有效报名) = 0.4000
    assert f"{item['completion_rate']:.4f}" == "0.4000"
    # 反证：若分母错用开营期报名数 3，则会得到 0.6667
    assert f"{item['completion_rate']:.4f}" != "0.6667"

