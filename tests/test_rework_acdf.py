"""返修 A–F 的锁定用例（对应退返说明逐条）。

A. 只给日期的 end_date 覆盖结束日全天；
B. overview 合计完课率按训练营 / 线下课口径汇总；
C. 无时间筛选时，「最近 12 个月」终点取当前月（时钟可注入）；
F. 满意度与评价数从评价汇总表取数，汇总表缺行时回退明细并在响应里标注。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.deps import get_now  # noqa: E402
from app.db.models import (  # noqa: E402
    AcademyAttendance,
    AcademyClub,
    AcademyCompany,
    AcademyContact,
    AcademyCourse,
    AcademyEnrollment,
    AcademyReview,
    AcademyReviewSummary,
    AcademySession,
)
from app.domain.clock import utc_now  # noqa: E402
from app.main import app  # noqa: E402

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


def _club_and_companies(session):
    now = utc_now()
    club = AcademyClub(name="返修用例会所", city="示意城市", **_audit(now))
    company = AcademyCompany(name="返修用例企业", is_member=True, industry="智能制造", **_audit(now))
    session.add_all([club, company])
    session.flush()
    contacts = [
        AcademyContact(company_id=company.id, display_name=f"学员{i + 1:02d}", **_audit(now))
        for i in range(12)
    ]
    session.add_all(contacts)
    session.flush()
    return club, company, contacts


def _course(session, title, course_type, now):
    course = AcademyCourse(
        title=title, category="产业认知", course_type=course_type, outline=[], **_audit(now)
    )
    session.add(course)
    session.flush()
    return course


def _session_row(session, course, club, start, role, now):
    row = AcademySession(
        course_id=course.id,
        club_id=club.id,
        label=f"课期{start:%m%d%H%M}",
        start_at=start,
        end_at=start + timedelta(hours=2),
        session_role=role,
        capacity=50,
        **_audit(now),
    )
    session.add(row)
    session.flush()
    return row


def _enroll_and_attend(session, sess, contact, attend, now):
    enrollment = AcademyEnrollment(
        session_id=sess.id, contact_id=contact.id, state="approved", **_audit(now)
    )
    session.add(enrollment)
    session.flush()
    if attend:
        session.add(
            AcademyAttendance(
                session_id=sess.id,
                enrollment_id=enrollment.id,
                contact_id=contact.id,
                checked_in_at=sess.start_at + timedelta(minutes=5),
                **_audit(now),
            )
        )
    return enrollment


def _seed_four_sessions(session):
    """一门课四个课期：结束日前一天、结束日 0 点、结束日 23:59、次日 0 点。"""
    now = utc_now()
    club, _company, _contacts = _club_and_companies(session)
    course = _course(session, "时间段边界课程", "offline", now)
    starts = [
        datetime(2026, 3, 30, 9, 0, 0),
        datetime(2026, 3, 31, 0, 0, 0),
        datetime(2026, 3, 31, 23, 59, 0),
        datetime(2026, 4, 1, 0, 0, 0),
    ]
    for start in starts:
        _session_row(session, course, club, start, "regular", now)
    session.commit()


def test_end_date_date_only_covers_whole_end_day(client, session):
    """A：只给日期时，结束日当天任何时刻开课的课期都计入。"""
    _seed_four_sessions(session)
    payload = client.get(
        "/api/admin/academy/stats/courses",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31"},
    ).json()
    assert payload["items"][0]["session_count"] == 3, "结束日 23:59 开课的课期被漏掉了"


def test_end_date_with_explicit_time_keeps_closed_interval(client, session):
    """A：给了具体时刻时仍按该时刻闭区间截止，不扩大到全天。"""
    _seed_four_sessions(session)
    payload = client.get(
        "/api/admin/academy/stats/courses",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31T12:00:00"},
    ).json()
    assert payload["items"][0]["session_count"] == 2, "带时刻的上界不应覆盖 12:00 之后的课期"


def test_overview_time_filter_also_covers_end_day(client, session):
    """A：overview 与 courses 共用同一套筛选口径。"""
    _seed_four_sessions(session)
    totals = client.get(
        "/api/admin/academy/stats/overview",
        params={"start_date": "2026-03-31", "end_date": "2026-03-31"},
    ).json()["totals"]
    assert totals["session_count"] == 2, "结束日 0 点与 23:59 的两节课期都应命中"


def _seed_bootcamp_and_offline(session):
    """训练营（开营签到 2 / 录取 5，另常规期签到 2）+ 线下课（签到 4 / 报名 4）。"""
    now = utc_now()
    club, _company, contacts = _club_and_companies(session)
    bootcamp = _course(session, "返修训练营", "bootcamp", now)
    opening = _session_row(session, bootcamp, club, datetime(2026, 4, 1, 9, 0, 0), "opening", now)
    regular = _session_row(session, bootcamp, club, datetime(2026, 4, 10, 9, 0, 0), "regular", now)
    for index in range(3):
        _enroll_and_attend(session, opening, contacts[index], index < 2, now)
    for index in range(3, 5):
        _enroll_and_attend(session, regular, contacts[index], True, now)

    offline = _course(session, "返修线下课", "offline", now)
    offline_session = _session_row(
        session, offline, club, datetime(2026, 4, 5, 9, 0, 0), "regular", now
    )
    for index in range(5, 9):
        _enroll_and_attend(session, offline_session, contacts[index], True, now)
    session.commit()


def test_overview_completion_rate_uses_bootcamp_rule(client, session):
    """B：合计完课率按课程口径汇总（训练营用开营签到 ÷ 录取），不等于合计出勤率。"""
    _seed_bootcamp_and_offline(session)
    items = client.get("/api/admin/academy/stats/courses").json()["items"]
    totals = client.get("/api/admin/academy/stats/overview").json()["totals"]

    bootcamp_item = [i for i in items if i["course_type"] == "bootcamp"][0]
    offline_item = [i for i in items if i["course_type"] == "offline"][0]
    assert f"{bootcamp_item['completion_rate']:.4f}" == "0.4000", "训练营：开营签到 2 ÷ 录取 5"
    assert f"{offline_item['completion_rate']:.4f}" == "1.0000", "线下课：签到 4 ÷ 报名 4"

    # 合计出勤率 = 总签到 8 ÷ 总报名 9；合计完课率 = (2 + 4) ÷ 9
    assert f"{totals['attendance_rate']:.4f}" == "0.8889"
    assert f"{totals['completion_rate']:.4f}" == "0.6667"
    assert totals["completion_rate"] != totals["attendance_rate"], "合计完课率不应与出勤率同式"
    assert f"{(0.4 * 5 + 1.0 * 4) / 9:.4f}" == "0.6667", "合计应与按课程口径加权汇总一致"


def test_overview_window_ends_at_current_month_when_no_filter(client, session):
    """C：数据里有未来课期时，趋势窗口仍是以当前月结尾的 12 个月。"""
    _seed_four_sessions(session)
    now = utc_now()
    club, _company, _contacts = _club_and_companies(session)
    future_course = _course(session, "未来排期课程", "offline", now)
    _session_row(
        session,
        future_course,
        club,
        datetime(2027, 2, 1, 9, 0, 0),
        "regular",
        now,
    )
    session.commit()

    fixed_now = datetime(2026, 6, 15, 12, 0, 0)
    app.dependency_overrides[get_now] = lambda: fixed_now
    monthly = client.get("/api/admin/academy/stats/overview").json()["monthly"]
    months = [point["month"] for point in monthly]
    assert len(months) == 12
    assert months[-1] == "2026-06", "终点应为注入的当前月"
    assert months[0] == "2025-07"
    assert "2027-02" not in months, "未来课期不应把窗口带到未来"


def _seed_handcheck(session):
    from scripts.seed_demo import seed_handcheck

    seed_handcheck(session)


def test_satisfaction_and_review_count_come_from_summary_table(client, session):
    """F：删除评价明细后指标不变，证明满意度与评价数取自评价汇总表。"""
    _seed_handcheck(session)
    summary_rows = session.query(AcademyReviewSummary).count()
    assert summary_rows > 0, "同步脚本应写入评价汇总行"

    session.execute(delete(AcademyReview))
    session.commit()

    payload = client.get("/api/admin/academy/stats/overview").json()
    assert payload["review_stats_source"] == "summary"
    assert payload["totals"]["review_count"] == 3
    assert f"{payload['totals']['satisfaction_score']:.4f}" == "4.6667"


def test_review_source_switch_to_detail(client, session, monkeypatch):
    """F：切换开关 REVIEW_SUMMARY_SOURCE=detail 后走明细路径，响应如实标注来源。"""
    _seed_handcheck(session)
    session.execute(delete(AcademyReview))
    session.commit()
    monkeypatch.setenv("REVIEW_SUMMARY_SOURCE", "detail")

    payload = client.get("/api/admin/academy/stats/overview").json()
    assert payload["review_stats_source"] == "detail"
    assert payload["totals"]["review_count"] == 0, "明细已删除，detail 路径下评价数为 0"
    assert payload["totals"]["satisfaction_score"] is None


def test_missing_summary_rows_fall_back_to_detail_and_say_so(client, session):
    """F：汇总表尚未同步时回退明细，并在响应里标注 detail_fallback，不假装取自汇总表。"""
    now = utc_now()
    club, _company, contacts = _club_and_companies(session)
    course = _course(session, "回退路径课程", "offline", now)
    sess = _session_row(session, course, club, datetime(2026, 5, 6, 9, 0, 0), "regular", now)
    _enroll_and_attend(session, sess, contacts[0], True, now)
    session.add(
        AcademyReview(
            course_id=course.id,
            contact_id=contacts[0].id,
            rating=5,
            visible=True,
            content="示意评价",
            **_audit(now),
        )
    )
    session.commit()

    payload = client.get("/api/admin/academy/stats/courses").json()
    assert payload["review_stats_source"] == "detail_fallback"
    assert payload["items"][0]["review_count"] == 1


def test_summary_month_outside_filtered_window_is_not_counted(client, session):
    """F：按月份筛选时，筛选范围外月份的评价不能挪进范围内的课期。"""
    from app.services.academy_stats import sync_review_summary

    now = utc_now()
    club, _company, contacts = _club_and_companies(session)
    course = _course(session, "跨月评价课程", "offline", now)
    jan = _session_row(session, course, club, datetime(2026, 1, 10, 9, 0, 0), "regular", now)
    mar = _session_row(session, course, club, datetime(2026, 3, 10, 9, 0, 0), "regular", now)
    for index, sess in enumerate((jan, mar, jan)):
        _enroll_and_attend(session, sess, contacts[index], True, now)
    for contact, rating in zip(contacts[:3], (5, 4, 3)):
        session.add(
            AcademyReview(
                course_id=course.id,
                contact_id=contact.id,
                rating=rating,
                visible=True,
                content="示意评价",
                **_audit(now),
            )
        )
    session.commit()
    assert sync_review_summary(session) == 2, "一门课两个月应写两行汇总"
    session.commit()

    whole = client.get("/api/admin/academy/stats/courses").json()
    assert whole["items"][0]["review_count"] == 3
    assert f"{whole['items'][0]['satisfaction_score']:.4f}" == "4.0000"

    march = client.get(
        "/api/admin/academy/stats/courses",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31"},
    ).json()
    assert march["review_stats_source"] == "summary"
    assert march["items"][0]["session_count"] == 1
    assert march["items"][0]["review_count"] == 1, "1 月那两行评价不应算进 3 月窗口"
    assert f"{march['items'][0]['satisfaction_score']:.4f}" == "4.0000"

