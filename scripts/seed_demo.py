"""虚构数据生成脚本。

两种模式：
1. 手算对照数据集（--mode handcheck）：一小份可人工验算的数据集，
   供接口测试与 README 口径表核对使用；
2. 压测数据集（--mode load）：200 门课 / 2000 条有效报名，
   供 P95 性能验收使用。

全部为虚构数据：企业名、课程名、学员名均为示意名称，不含真实个人信息或企业信息。
随机过程使用固定随机种子，保证每次生成的数据完全一致、可复现。
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

# 把仓库根目录插到模块搜索路径最前面，保证导入的是本仓库的 app 包
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete  # noqa: E402

from app.db.models import (  # noqa: E402
    AcademyAttendance,
    AcademyClub,
    AcademyCompany,
    AcademyContact,
    AcademyCourse,
    AcademyEnrollment,
    AcademyLead,
    AcademyReview,
    AcademyReviewSummary,
    AcademySession,
    MockOpportunityEvent,
)
from app.db.session import get_session_factory, init_engine
from app.domain.clock import utc_now
from app.services.academy_stats import sync_review_summary

ORG_ID = uuid4()
SITE_ID = uuid4()

CLUB_NAMES = ["虹桥会所", "浦东会所", "南山会所", "西湖会所"]
CATEGORY_NAMES = ["产业认知", "技术前沿", "资本与战略", "组织与管理", "市场与增长"]
COURSE_TYPE_WEIGHTS = [("offline", 0.85), ("bootcamp", 0.15)]
COMPANY_PREFIX = ["虚构企业", "示意企业", "示例企业", "演示企业"]
CONTACT_SURNAMES = ["学员甲", "学员乙", "学员丙", "学员丁", "学员戊", "学员己", "学员庚", "学员辛"]
INDUSTRIES = ["智能制造", "生物医药", "新能源", "企业服务", "消费品牌"]


def _audit(now: datetime, created_at: datetime | None = None) -> dict:
    """构造审计列。created_at 可覆盖：商机事件的创建时间即事件发生时间。"""
    return {
        "org_id": ORG_ID,
        "site_id": SITE_ID,
        "created_at": created_at or now,
        "created_by": None,
        "updated_at": now,
        "deleted_at": None,
    }


def _course_title(category: str, index: int) -> str:
    return f"{category}系列课程第{index}期"


def _clear(session) -> None:
    """清空演示数据，保证脚本可重复执行。"""
    for model in (
        AcademyReviewSummary,
        MockOpportunityEvent,
        AcademyLead,
        AcademyReview,
        AcademyAttendance,
        AcademyEnrollment,
        AcademySession,
        AcademyCourse,
        AcademyContact,
        AcademyCompany,
        AcademyClub,
    ):
        session.execute(delete(model))


def seed_handcheck(session) -> dict:
    """手算对照数据集。

    设计目标：每门课的报名、签到、评价数字小到能手算，且刻意包含
    已取消 / 审核未通过的报名、不可见评价、非会员学员等边界情形。
    """
    now = utc_now()
    _clear(session)

    clubs = []
    for name in CLUB_NAMES[:2]:
        club = AcademyClub(name=name, city="示意城市", **_audit(now))
        session.add(club)
        clubs.append(club)
    session.flush()

    # 8 家公司：前 7 家有学员，第 8 家故意不安排任何学员，
    # 用于验证「连接的两端必须都是该课期学员企业」这条口径
    companies = []
    for i in range(8):
        company = AcademyCompany(
            name=f"{COMPANY_PREFIX[i % len(COMPANY_PREFIX)]}{i + 1}号",
            is_member=(i % 2 == 0),
            industry=INDUSTRIES[i % len(INDUSTRIES)],
            **_audit(now),
        )
        session.add(company)
        companies.append(company)
    session.flush()

    contacts = []
    for i in range(12):
        contact = AcademyContact(
            company_id=companies[i % 7].id,
            display_name=f"{CONTACT_SURNAMES[i % len(CONTACT_SURNAMES)]}{i + 1}",
            job_title="示意职务",
            **_audit(now),
        )
        session.add(contact)
        contacts.append(contact)
    session.flush()

    # 基准月：2026-03-01 开课，便于按月趋势核对
    base = datetime(2026, 3, 1, 9, 0, 0)

    # 课程 A：线下课，10 有效报名 / 6 签到 / 3 条 visible 评价
    course_a = AcademyCourse(
        title="产业认知系列课程第1期",
        category="产业认知",
        course_type="offline",
        intro="手算对照用线下课",
        outline=["模块一", "模块二"],
        **_audit(now),
    )
    # 课程 B：训练营，开营 5 签到 / 8 有效报名
    course_b = AcademyCourse(
        title="资本与战略训练营第1期",
        category="资本与战略",
        course_type="bootcamp",
        intro="手算对照用训练营",
        outline=["开营", "结营"],
        **_audit(now),
    )
    session.add_all([course_a, course_b])
    session.flush()

    session_a = AcademySession(
        course_id=course_a.id,
        club_id=clubs[0].id,
        label="线下课单期",
        start_at=base,
        end_at=base + timedelta(hours=3),
        session_role="regular",
        capacity=50,
        **_audit(now),
    )
    session_b_opening = AcademySession(
        course_id=course_b.id,
        club_id=clubs[1].id,
        label="训练营开营",
        start_at=base + timedelta(days=30),
        end_at=base + timedelta(days=32),
        session_role="opening",
        capacity=40,
        **_audit(now),
    )
    session_b_regular = AcademySession(
        course_id=course_b.id,
        club_id=clubs[1].id,
        label="训练营常规期",
        start_at=base + timedelta(days=60),
        end_at=base + timedelta(days=61),
        session_role="regular",
        capacity=40,
        **_audit(now),
    )
    session.add_all([session_a, session_b_opening, session_b_regular])
    session.flush()

    # 课程 A 的 10 条有效报名 + 2 条无效报名（已取消 / 审核未通过）
    # 每个学员在同一课期只能有一条报名记录
    plan_a = [
        # (contact_index, state, checked_in, rating_visible)
        (0, "approved", True, 5),
        (1, "approved", True, 4),
        (2, "approved", True, 5),
        (3, "approved", True, None),   # 签到但没评价
        (4, "approved", True, None),
        (5, "approved", True, None),
        (6, "approved", False, None),  # 报名未签到
        (7, "approved", False, None),
        (8, "approved", False, None),
        (9, "approved", False, None),
        # 无效报名：已取消 / 审核未通过
        (10, "cancelled", False, None),
        (11, "rejected", False, None),
    ]
    # contacts[0..1] 属会员企业（companies[0]），
    # contacts[2..3] 属非会员企业（companies[1]），其余交替
    for idx, (contact_index, state, checked_in, rating) in enumerate(plan_a):
        contact = contacts[contact_index]
        enrollment = AcademyEnrollment(
            session_id=session_a.id,
            contact_id=contact.id,
            state=state,
            **_audit(now),
        )
        session.add(enrollment)
        session.flush()
        if checked_in:
            session.add(
                AcademyAttendance(
                    session_id=session_a.id,
                    enrollment_id=enrollment.id,
                    contact_id=contact.id,
                    checked_in_at=base + timedelta(minutes=5),
                    **_audit(now),
                )
            )
        if rating is not None:
            session.add(
                AcademyReview(
                    course_id=course_a.id,
                    contact_id=contact.id,
                    rating=rating,
                    visible=True,
                    content="示意评价内容",
                    **_audit(now),
                )
            )
        # 非会员且报名有效 -> 产生线索
        company = session.get(AcademyCompany, contact.company_id)
        if state in ("pending", "approved") and not company.is_member:
            session.add(
                AcademyLead(
                    enrollment_id=enrollment.id,
                    contact_id=contact.id,
                    company_id=company.id,
                    source="academy_signup",
                    **_audit(now),
                )
            )

    # 课程 B：8 条有效报名，开营期 5 人签到
    for i in range(8):
        contact = contacts[i % len(contacts)]
        enrollment = AcademyEnrollment(
            session_id=session_b_opening.id,
            contact_id=contact.id,
            state="approved",
            **_audit(now),
        )
        session.add(enrollment)
        session.flush()
        if i < 5:
            session.add(
                AcademyAttendance(
                    session_id=session_b_opening.id,
                    enrollment_id=enrollment.id,
                    contact_id=contact.id,
                    checked_in_at=session_b_opening.start_at + timedelta(minutes=5),
                    **_audit(now),
                )
            )
        company = session.get(AcademyCompany, contact.company_id)
        if not company.is_member:
            session.add(
                AcademyLead(
                    enrollment_id=enrollment.id,
                    contact_id=contact.id,
                    company_id=company.id,
                    source="academy_signup",
                    **_audit(now),
                )
            )

    # 一条不可见评价：不得进入满意度与评价率
    session.add(
        AcademyReview(
            course_id=course_a.id,
            contact_id=contacts[6].id,
            rating=1,
            visible=False,
            content="示意不可见评价",
            **_audit(now),
        )
    )

    # 商机 mock 事件：课程 A 的课期结束后 30 天内，两端都是该课期学员企业
    company_a_id = session.get(AcademyContact, contacts[0].id).company_id
    company_b_id = session.get(AcademyContact, contacts[2].id).company_id
    company_c_id = session.get(AcademyContact, contacts[4].id).company_id
    outside_company = companies[7].id
    session.add_all(
        [
            MockOpportunityEvent(
                session_id=session_a.id,
                kind="deal",
                company_a_id=company_a_id,
                company_b_id=company_b_id,
                **_audit(now, created_at=base + timedelta(days=5)),
            ),
            MockOpportunityEvent(
                session_id=session_a.id,
                kind="match",
                company_a_id=company_a_id,
                company_b_id=company_c_id,
                **_audit(now, created_at=base + timedelta(days=29)),
            ),
            # 超出 30 天窗口，不计入
            MockOpportunityEvent(
                session_id=session_a.id,
                kind="deal",
                company_a_id=company_a_id,
                company_b_id=company_b_id,
                **_audit(now, created_at=base + timedelta(days=31)),
            ),
            # 一端不是该课期学员企业，不计入
            MockOpportunityEvent(
                session_id=session_a.id,
                kind="deal",
                company_a_id=company_a_id,
                company_b_id=outside_company,
                **_audit(now, created_at=base + timedelta(days=10)),
            ),
        ]
    )
    # 评价汇总表（桩）：订单要求从汇总表取数，这里按归属规则同步一份
    sync_review_summary(session)
    session.commit()
    return {
        "courses": 2,
        "sessions": 3,
        "contacts": len(contacts),
    }


def seed_load(session, course_count: int = 200, enrollment_target: int = 2000) -> dict:
    """压测数据集：200 门课、2000 条有效报名。

    数据分布贴近真实：多会所、多类别、多月份覆盖（含最近 12 个月），
    线下课与训练营混合，报名状态含已取消与审核未通过，评价含不可见。
    """
    now = utc_now()
    _clear(session)
    rng = random.Random(20261201)

    clubs = []
    for name in CLUB_NAMES:
        club = AcademyClub(name=name, city="示意城市", **_audit(now))
        session.add(club)
        clubs.append(club)
    session.flush()

    company_count = 100
    companies = []
    for i in range(company_count):
        company = AcademyCompany(
            name=f"{COMPANY_PREFIX[i % len(COMPANY_PREFIX)]}{i + 1:03d}号",
            is_member=(i % 3 != 0),   # 约 2/3 会员，约 1/3 非会员
            industry=INDUSTRIES[i % len(INDUSTRIES)],
            **_audit(now),
        )
        session.add(company)
        companies.append(company)
    session.flush()

    contact_count = 600
    contacts = []
    for i in range(contact_count):
        contact = AcademyContact(
            company_id=companies[rng.randrange(company_count)].id,
            display_name=f"{CONTACT_SURNAMES[i % len(CONTACT_SURNAMES)]}{i + 1:04d}",
            job_title="示意职务",
            **_audit(now),
        )
        session.add(contact)
        contacts.append(contact)
    session.flush()

    # 课程最近 12 个月内开课，跨月份分布
    anchor = datetime(2026, 11, 20, 9, 0, 0)
    courses = []
    for i in range(course_count):
        category = CATEGORY_NAMES[i % len(CATEGORY_NAMES)]
        is_bootcamp = (i % 7 == 0)
        course = AcademyCourse(
            title=_course_title(category, i + 1),
            category=category,
            course_type="bootcamp" if is_bootcamp else "offline",
            intro="压测用虚构课程",
            outline=["模块一", "模块二"],
            **_audit(now),
        )
        session.add(course)
        courses.append(course)
    session.flush()

    sessions = []
    for i, course in enumerate(courses):
        # 开课日分布在最近 12 个月内
        month_offset = i % 12
        start_at = (anchor - timedelta(days=30 * month_offset)).replace(
            hour=9, minute=0, second=0, microsecond=0
        ) + timedelta(days=(i * 3) % 20)
        club = clubs[i % len(clubs)]
        if course.course_type == "bootcamp":
            opening = AcademySession(
                course_id=course.id,
                club_id=club.id,
                label="训练营开营",
                start_at=start_at,
                end_at=start_at + timedelta(days=2),
                session_role="opening",
                capacity=80,
                **_audit(now),
            )
            session.add(opening)
            sessions.append(opening)
        sess = AcademySession(
            course_id=course.id,
            club_id=club.id,
            label="常规期",
            start_at=start_at + timedelta(days=3),
            end_at=start_at + timedelta(days=3, hours=3),
            session_role="regular",
            capacity=80,
            **_audit(now),
        )
        session.add(sess)
        sessions.append(sess)
    session.flush()

    # 报名：先造满 enrollment_target 条有效报名，再额外补一批已取消/审核未通过，
    # 保证「有效报名数」正好等于目标值（压测口径按 2000 条有效报名算）
    enrollments = []
    seen_pairs: set = set()
    target_valid = enrollment_target
    invalid_ratio = 0.08
    invalid_target = int(target_valid * invalid_ratio)
    attempt = 0
    made_valid = 0
    made_invalid = 0
    while (made_valid < target_valid or made_invalid < invalid_target) and attempt < 200000:
        attempt += 1
        want_valid = made_valid < target_valid
        sess = sessions[attempt % len(sessions)]
        contact = contacts[rng.randrange(contact_count)]
        # 避免 (session, contact) 重复（表上有唯一约束）
        pair = (sess.id, contact.id)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        if want_valid:
            state = "approved"
        else:
            roll = rng.random()
            state = "cancelled" if roll < 0.6 else "rejected"
        enrollment = AcademyEnrollment(
            session_id=sess.id,
            contact_id=contact.id,
            state=state,
            **_audit(now),
        )
        session.add(enrollment)
        enrollments.append(enrollment)
        if want_valid:
            made_valid += 1
        else:
            made_invalid += 1
    session.flush()

    valid_enrollments = [e for e in enrollments if e.state in ("pending", "approved")]
    # 签到：约 72% 的有效报名签到
    attendance_rows = []
    for enrollment in valid_enrollments:
        if rng.random() < 0.72:
            attendance_rows.append(
                AcademyAttendance(
                    session_id=enrollment.session_id,
                    enrollment_id=enrollment.id,
                    contact_id=enrollment.contact_id,
                    checked_in_at=utc_now(),
                    **_audit(now),
                )
            )
    session.add_all(attendance_rows)
    session.flush()

    # 线索：仅有效非会员报名产生
    company_by_contact = {c.id: c.company_id for c in contacts}
    company_is_member = {c.id: c.is_member for c in companies}
    lead_rows = []
    for enrollment in valid_enrollments:
        company_id = company_by_contact[enrollment.contact_id]
        if not company_is_member[company_id]:
            lead_rows.append(
                AcademyLead(
                    enrollment_id=enrollment.id,
                    contact_id=enrollment.contact_id,
                    company_id=company_id,
                    source="academy_signup",
                    **_audit(now),
                )
            )
    session.add_all(lead_rows)
    session.flush()

    # 评价：约 55% 的签到者评价，其中约 12% 不可见
    review_rows = []
    course_of_session = {s.id: s.course_id for s in sessions}
    seen_review_keys = set()
    for attendance in attendance_rows:
        if rng.random() < 0.55:
            key = (course_of_session[attendance.session_id], attendance.contact_id)
            if key in seen_review_keys:
                continue
            seen_review_keys.add(key)
            review_rows.append(
                AcademyReview(
                    course_id=course_of_session[attendance.session_id],
                    contact_id=attendance.contact_id,
                    rating=rng.choice([3, 4, 4, 5, 5, 5]),
                    visible=rng.random() >= 0.12,
                    content="压测用示意评价",
                    **_audit(now),
                )
            )
    session.add_all(review_rows)
    session.flush()

    # 商机 mock 事件：约 40% 的课期产生 1~3 条连接
    opportunity_rows = []
    companies_by_session: dict[object, list] = {}
    for enrollment in valid_enrollments:
        companies_by_session.setdefault(enrollment.session_id, []).append(
            company_by_contact[enrollment.contact_id]
        )
    for sess in sessions:
        if rng.random() < 0.4:
            pool = list({c for c in companies_by_session.get(sess.id, [])})
            if len(pool) < 2:
                continue
            for _ in range(rng.randint(1, 3)):
                a, b = rng.sample(pool, 2)
                offset_days = rng.randint(1, 29)
                opportunity_rows.append(
                    MockOpportunityEvent(
                        session_id=sess.id,
                        kind=rng.choice(["deal", "match"]),
                        company_a_id=a,
                        company_b_id=b,
                        **_audit(
                            now, created_at=sess.end_at + timedelta(days=offset_days)
                        ),
                    )
                )
    session.add_all(opportunity_rows)
    # 评价汇总表（桩）：订单要求从汇总表取数，这里按归属规则同步一份
    sync_review_summary(session)
    session.commit()

    return {
        "courses": len(courses),
        "sessions": len(sessions),
        "companies": len(companies),
        "contacts": len(contacts),
        "enrollments_total": len(enrollments),
        "enrollments_valid": len(valid_enrollments),
        "attendances": len(attendance_rows),
        "reviews": len(review_rows),
        "leads": len(lead_rows),
        "opportunity_events": len(opportunity_rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="生成虚构演示数据")
    parser.add_argument("--mode", choices=["handcheck", "load"], default="handcheck")
    parser.add_argument("--courses", type=int, default=200)
    parser.add_argument("--enrollments", type=int, default=2000)
    args = parser.parse_args()

    factory = get_session_factory()
    session = factory()
    try:
        if args.mode == "handcheck":
            result = seed_handcheck(session)
        else:
            result = seed_load(session, args.courses, args.enrollments)
        print("SEED_RESULT " + repr(result))
    finally:
        session.close()


if __name__ == "__main__":
    main()
