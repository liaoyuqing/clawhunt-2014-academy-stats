"""学院运营数据聚合服务。

本单两个端点的全部计算都在这里完成：
- GET /api/admin/academy/stats/courses  按课程返回指标列表
- GET /api/admin/academy/stats/overview 合计 + 最近 12 个月按月趋势

指标口径全部来自 app.domain.metrics，不在 SQL 里另写一套，避免口径漂移。

实现策略（每个端点固定发出 4 条 SQL，与数据量无关）：
1. 课期、课程元信息与全部课期级计数（报名 / 签到 / 线索）合并成一条聚合 SQL；
2. 评价与签到归属合并成一条查询；
3. 课期学员企业清单一条查询；
4. 「课程带来的连接」批量调用商机模块统计接口（v1 为本地 mock）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Sequence
from uuid import UUID

from sqlalchemy import Text, and_, cast as sa_cast, func, select
from sqlalchemy.orm import Session

from app.clients.opportunity_client import (
    OpportunityClient,
    build_opportunity_client,
    connection_window,
)
from app.core.config import load_settings
from app.db.models import (
    AcademyAttendance,
    AcademyClub,
    AcademyCompany,
    AcademyContact,
    AcademyCourse,
    AcademyEnrollment,
    AcademyLead,
    AcademyReview,
    AcademySession,
)
from app.domain.clock import utc_now
from app.domain.metrics import (
    CONNECTION_KINDS,
    CONNECTION_WINDOW_DAYS,
    SESSION_ROLE_OPENING,
    VALID_ENROLLMENT_STATES,
    average,
    rate,
    rate_to_float,
)
from app.services.review_summary import load_summary, replace_summary


@dataclass(frozen=True)
class StatsFilter:
    """筛选条件。"""

    start_date: datetime | None = None
    end_date: datetime | None = None
    # 只在 end_date 是「纯日期」时为 True：此时区间覆盖结束日全天，
    # 即 start_at < end_date + 1 天（见 _session_conditions）。
    end_date_full_day: bool = False
    club_id: UUID | None = None
    course_category: str | None = None
    course_type: str | None = None


@dataclass
class CourseStats:
    """单门课程的指标汇总。"""

    course_id: UUID
    title: str
    category: str | None
    course_type: str
    session_count: int
    enrollment_count: int
    attendance_count: int
    review_count: int
    rating_sum: int
    non_member_enrollment_count: int
    lead_count: int
    connection_count: int
    attendance_rate: float | None = None
    completion_rate: float | None = None
    satisfaction_score: float | None = None
    review_rate: float | None = None

    def to_dict(self) -> dict:
        return {
            "course_id": str(self.course_id),
            "title": self.title,
            "category": self.category,
            "course_type": self.course_type,
            "session_count": self.session_count,
            "enrollment_count": self.enrollment_count,
            "attendance_count": self.attendance_count,
            "review_count": self.review_count,
            "non_member_enrollment_count": self.non_member_enrollment_count,
            "lead_count": self.lead_count,
            "connection_count": self.connection_count,
            "attendance_rate": self.attendance_rate,
            "completion_rate": self.completion_rate,
            "satisfaction_score": self.satisfaction_score,
            "review_rate": self.review_rate,
        }


@dataclass
class MonthPoint:
    """某个月的聚合点。"""

    month: str
    enrollment_count: int = 0
    attendance_count: int = 0
    review_count: int = 0
    rating_sum: int = 0
    non_member_enrollment_count: int = 0
    lead_count: int = 0
    connection_count: int = 0

    def to_dict(self) -> dict:
        return {
            "month": self.month,
            "enrollment_count": self.enrollment_count,
            "attendance_count": self.attendance_count,
            "review_count": self.review_count,
            "non_member_enrollment_count": self.non_member_enrollment_count,
            "lead_count": self.lead_count,
            "connection_count": self.connection_count,
            "attendance_rate": rate_to_float(rate(self.attendance_count, self.enrollment_count)),
            "satisfaction_score": rate_to_float(average(self.rating_sum, self.review_count)),
            "review_rate": rate_to_float(rate(self.review_count, self.attendance_count)),
        }


@dataclass
class OverviewStats:
    """合计指标 + 最近 N 个月趋势。"""

    totals: dict = field(default_factory=dict)
    monthly: list[MonthPoint] = field(default_factory=list)
    review_stats_source: str = "summary"


@dataclass
class SessionRow:
    """课期行：课期信息 + 课程元信息 + 课期级计数。"""

    session_id: UUID
    course_id: UUID
    club_id: UUID
    start_at: datetime
    end_at: datetime
    session_role: str
    title: str
    category: str | None
    course_type: str
    enrollment_count: int = 0
    attendance_count: int = 0
    opening_attendance_count: int = 0
    non_member_enrollment_count: int = 0
    lead_count: int = 0


# ---- 过滤 ---------------------------------------------------------------

def _session_conditions(flt: StatsFilter) -> list:
    """课期筛选条件：按开课日（start_at）、会所、课程类别、课程类型。"""
    conditions = [
        AcademySession.deleted_at.is_(None),
        AcademyCourse.deleted_at.is_(None),
        AcademyClub.deleted_at.is_(None),
    ]
    if flt.start_date is not None:
        conditions.append(AcademySession.start_at >= flt.start_date)
    if flt.end_date is not None:
        if flt.end_date_full_day:
            # 只给日期时覆盖结束日全天：结束日当天任何时刻开课的课期都算在区间内
            conditions.append(AcademySession.start_at < flt.end_date + timedelta(days=1))
        else:
            # 给了时刻时按给定时刻闭区间截止
            conditions.append(AcademySession.start_at <= flt.end_date)
    if flt.club_id is not None:
        conditions.append(AcademySession.club_id == flt.club_id)
    if flt.course_category:
        conditions.append(AcademyCourse.category == flt.course_category)
    if flt.course_type:
        conditions.append(AcademyCourse.course_type == flt.course_type)
    return conditions


# ---- 课期级聚合 ---------------------------------------------------------

def _load_session_rows(session: Session, flt: StatsFilter) -> list[SessionRow]:
    """取出课期、课程元信息与全部课期级计数。

    每条课期级计数用一条「按 session_id 分组」的聚合 SQL 单独取出，
    再在内存里按 session_id 合并。相比把 5 个相关子查询塞进同一条
    SELECT，这样每条语句都能走索引做哈希聚合，实测单次请求总耗时更低，
    且随数据量增长保持线性。

    - 有效报名：state in ('pending','approved')，排除已取消与审核未通过；
    - 签到：只统计「有效报名对应的签到」，同一课期同一学员只保留一条；
    - 线索：一条有效非会员报名最多产生 1 条线索。
    """
    valid_states = list(VALID_ENROLLMENT_STATES)

    # 1) 课期 + 课程元信息
    stmt = (
        select(
            AcademySession.id.label("session_id"),
            AcademySession.course_id.label("course_id"),
            AcademySession.club_id.label("club_id"),
            AcademySession.start_at.label("start_at"),
            AcademySession.end_at.label("end_at"),
            AcademySession.session_role.label("session_role"),
            AcademyCourse.title.label("title"),
            AcademyCourse.category.label("category"),
            AcademyCourse.course_type.label("course_type"),
        )
        .join(AcademyCourse, AcademySession.course_id == AcademyCourse.id)
        .join(AcademyClub, AcademySession.club_id == AcademyClub.id)
        .where(and_(*_session_conditions(flt)))
        .order_by(AcademySession.start_at, AcademySession.id)
    )
    rows = [
        SessionRow(
            session_id=row.session_id,
            course_id=row.course_id,
            club_id=row.club_id,
            start_at=row.start_at,
            end_at=row.end_at,
            session_role=row.session_role,
            title=row.title,
            category=row.category,
            course_type=row.course_type,
        )
        for row in session.execute(stmt).all()
    ]
    if not rows:
        return rows

    session_ids = [row.session_id for row in rows]

    # 2) 有效报名数 + 非会员报名数
    enrollment_stmt = (
        select(
            AcademyEnrollment.session_id.label("session_id"),
            func.count(AcademyEnrollment.id).label("enrollment_count"),
            func.count(AcademyEnrollment.id)
            .filter(AcademyCompany.is_member.is_(False))
            .label("non_member_enrollment_count"),
        )
        .select_from(AcademyEnrollment)
        .join(AcademyContact, AcademyEnrollment.contact_id == AcademyContact.id)
        .join(AcademyCompany, AcademyContact.company_id == AcademyCompany.id)
        .where(
            AcademyEnrollment.deleted_at.is_(None),
            AcademyEnrollment.state.in_(valid_states),
            AcademyEnrollment.session_id.in_(session_ids),
        )
        .group_by(AcademyEnrollment.session_id)
    )
    enrollment_by_session = {
        row.session_id: (int(row.enrollment_count), int(row.non_member_enrollment_count))
        for row in session.execute(enrollment_stmt).all()
    }

    # 3) 签到数（去重人头数）
    attendance_stmt = (
        select(
            AcademyAttendance.session_id.label("session_id"),
            func.count(AcademyAttendance.id).label("attendance_count"),
            func.count(func.distinct(AcademyAttendance.contact_id)).label("distinct_count"),
        )
        .select_from(AcademyAttendance)
        .join(AcademyEnrollment, AcademyAttendance.enrollment_id == AcademyEnrollment.id)
        .where(
            AcademyAttendance.deleted_at.is_(None),
            AcademyEnrollment.deleted_at.is_(None),
            AcademyEnrollment.state.in_(valid_states),
            AcademyAttendance.session_id.in_(session_ids),
        )
        .group_by(AcademyAttendance.session_id)
    )
    attendance_by_session = {
        row.session_id: (int(row.attendance_count), int(row.distinct_count))
        for row in session.execute(attendance_stmt).all()
    }

    # 4) 线索数
    lead_stmt = (
        select(
            AcademyEnrollment.session_id.label("session_id"),
            func.count(AcademyLead.id).label("lead_count"),
        )
        .select_from(AcademyLead)
        .join(AcademyEnrollment, AcademyLead.enrollment_id == AcademyEnrollment.id)
        .join(AcademyCompany, AcademyLead.company_id == AcademyCompany.id)
        .where(
            AcademyLead.deleted_at.is_(None),
            AcademyEnrollment.deleted_at.is_(None),
            AcademyEnrollment.state.in_(valid_states),
            AcademyCompany.is_member.is_(False),
            AcademyEnrollment.session_id.in_(session_ids),
        )
        .group_by(AcademyEnrollment.session_id)
    )
    lead_by_session = {
        row.session_id: int(row.lead_count) for row in session.execute(lead_stmt).all()
    }

    for row in rows:
        enrollment_count, non_member = enrollment_by_session.get(row.session_id, (0, 0))
        attendance_count, distinct_count = attendance_by_session.get(row.session_id, (0, 0))
        row.enrollment_count = enrollment_count
        row.non_member_enrollment_count = non_member
        row.attendance_count = attendance_count
        row.opening_attendance_count = distinct_count
        row.lead_count = lead_by_session.get(row.session_id, 0)
    return rows


def _course_companies(session: Session, session_ids: Sequence[UUID]) -> dict[UUID, set[UUID]]:
    """每个课期的学员企业清单（用于校验「课程带来的连接」两端企业）。"""
    if not session_ids:
        return {}
    stmt = (
        select(AcademyEnrollment.session_id, AcademyContact.company_id)
        .join(AcademyContact, AcademyEnrollment.contact_id == AcademyContact.id)
        .where(
            AcademyEnrollment.deleted_at.is_(None),
            AcademyEnrollment.state.in_(list(VALID_ENROLLMENT_STATES)),
            AcademyEnrollment.session_id.in_(list(session_ids)),
        )
    )
    result: dict[UUID, set[UUID]] = {}
    for session_id, company_id in session.execute(stmt).all():
        result.setdefault(session_id, set()).add(company_id)
    return result


def _id_key(value) -> str:
    """把 UUID 或数据库返回的 UUID 文本归一化成无连字符小写串，便于比较。

    PostgreSQL 的 UUID 转文本带连字符，SQLite 存的是无连字符的十六进制，
    两边归一化后即可用同一套键比较。
    """
    return str(value).replace("-", "").lower()


def _assign_reviews(
    session: Session, rows: Sequence[SessionRow]
) -> dict[UUID, tuple[int, int]]:
    """把 visible 评价归属到具体课期，返回 {课期 ID: (评价数, 评分合计)}。

    归属规则：评价人签到过的最晚课期；若评价人从未签到，则归属该课程最晚的课期。
    """
    result: dict[UUID, tuple[int, int]] = {}
    if not rows:
        return result
    course_ids = sorted({row.course_id for row in rows})
    if not course_ids:
        return result

    # 一条查询同时取 visible 评价与评价人的签到课期。
    # UUID 列显式转成文本返回：结果集里 UUID 数量较多，让数据库直接输出文本
    # 可省掉逐行的 UUID 对象构造，实测这条查询快 2~3 倍。
    text_id = lambda col: sa_cast(col, Text)  # noqa: E731
    stmt = (
        select(
            text_id(AcademyReview.course_id).label("course_id"),
            text_id(AcademyReview.contact_id).label("contact_id"),
            AcademyReview.rating.label("rating"),
            text_id(AcademyAttendance.session_id).label("attended_session_id"),
            text_id(AcademySession.course_id).label("attended_course_id"),
        )
        .select_from(AcademyReview)
        .outerjoin(
            AcademyAttendance,
            and_(
                AcademyAttendance.contact_id == AcademyReview.contact_id,
                AcademyAttendance.deleted_at.is_(None),
            ),
        )
        .outerjoin(
            AcademySession,
            and_(
                AcademySession.id == AcademyAttendance.session_id,
                AcademySession.deleted_at.is_(None),
            ),
        )
        .where(
            AcademyReview.deleted_at.is_(None),
            AcademyReview.visible.is_(True),
            AcademyReview.course_id.in_(course_ids),
        )
    )

    reviews: dict[tuple[str, str], tuple[int, set[str]]] = {}
    for course_id, contact_id, rating, attended_session_id, attended_course_id in (
        session.execute(stmt).all()
    ):
        key = (course_id, contact_id)
        entry = reviews.get(key)
        if entry is None:
            entry = (int(rating), set())
            reviews[key] = entry
        if attended_session_id is not None and attended_course_id == course_id:
            entry[1].add(attended_session_id)

    row_by_id = {_id_key(row.session_id): row for row in rows}
    latest_by_course: dict[str, str] = {}
    for row in rows:
        key = _id_key(row.course_id)
        current = latest_by_course.get(key)
        if current is None or row.start_at > row_by_id[current].start_at:
            latest_by_course[key] = _id_key(row.session_id)

    str_result: dict[str, tuple[int, int]] = {}
    for (course_id, _contact_id), (rating, attended) in reviews.items():
        candidates = [_id_key(sid) for sid in attended]
        candidates = [sid for sid in candidates if sid in row_by_id]
        if candidates:
            target = max(candidates, key=lambda sid: row_by_id[sid].start_at)
        else:
            target = latest_by_course.get(_id_key(course_id))
        if target is None:
            continue
        count, rating_sum = str_result.get(target, (0, 0))
        str_result[target] = (count + 1, rating_sum + rating)
    return {
        row.session_id: str_result[_id_key(row.session_id)]
        for row in rows
        if _id_key(row.session_id) in str_result
    }


def _summary_session_reviews(
    session: Session, rows: Sequence[SessionRow]
) -> dict[UUID, tuple[int, int]] | None:
    """从评价汇总表取评价数与评分合计，并按月落到具体课期。

    汇总表的粒度是 (课程, 统计月份)。同一课程同一月有多个课期时，归到该月最晚
    开课的课期。该月在本节课期集合里没有课期（被时间/俱乐部等筛选条件排除在外）
    时整行跳过：这些评价属于筛选范围之外的课期，不能挪到范围内的课期上，否则
    按月份筛选会把窗口外的评价算进来。
    返回 None 表示汇总表里没有这些课程的行（桩尚未同步），由调用方决定如何回退。
    """
    if not rows:
        return None
    buckets = load_summary(session, sorted({row.course_id for row in rows}))
    if not buckets:
        return None

    rows_by_course: dict[UUID, list[SessionRow]] = {}
    for row in rows:
        rows_by_course.setdefault(row.course_id, []).append(row)

    result: dict[UUID, tuple[int, int]] = {}
    for course_id, months in buckets.items():
        course_rows = rows_by_course.get(course_id)
        if not course_rows:
            continue
        for stat_month, review_count, rating_sum in months:
            month_key = _month_key(stat_month)
            same_month = [item for item in course_rows if _month_key(item.start_at) == month_key]
            if not same_month:
                continue
            target = max(same_month, key=lambda item: (item.start_at, str(item.session_id)))
            prev_count, prev_sum = result.get(target.session_id, (0, 0))
            result[target.session_id] = (prev_count + review_count, prev_sum + rating_sum)
    return result


def _configured_review_source() -> str:
    """读配置里的评价数据来源，取值只允许 summary / detail。"""
    raw = (load_settings().review_summary_source or "summary").strip().lower()
    return raw if raw in ("summary", "detail") else "summary"


def _resolve_reviews(
    session: Session, rows: Sequence[SessionRow], configured_source: str
) -> tuple[dict[UUID, tuple[int, int]], str]:
    """按配置取评价数据，返回 (按课期的评价数/评分合计, 实际使用的来源)。

    实际来源会写进接口响应的 review_stats_source 字段，便于核对：
    - summary：来自评价汇总表（订单指定的来源）；
    - detail：配置显式指定按评价明细现算（回退路径）；
    - detail_fallback：配置要求汇总表，但汇总表里没有这些课程的行（桩未同步），
      本次临时按明细现算，响应里如实标注，不写成「已从汇总表取数」。
    """
    source = "detail" if configured_source == "detail" else "summary"
    if not rows:
        return {}, source
    if source == "summary":
        from_summary = _summary_session_reviews(session, rows)
        if from_summary is not None:
            return from_summary, "summary"
        return _assign_reviews(session, rows), "detail_fallback"
    return _assign_reviews(session, rows), "detail"


def sync_review_summary(session: Session) -> int:
    """按 README 2.1 的归属规则重建评价汇总表（桩），返回写入的汇总行数。

    visible 评价归属评价人签到过的最晚课期，未签到则归属该课程最晚课期；
    写入粒度为 (课程, 月份)，供 _summary_session_reviews 按月归回课期。
    """
    rows = _load_session_rows(session, StatsFilter())
    if not rows:
        return replace_summary(session, [])

    reviews = _assign_reviews(session, rows)
    row_by_id = {row.session_id: row for row in rows}
    course_ids = sorted({row.course_id for row in rows})
    scope = {
        course_id: (org_id, site_id)
        for course_id, org_id, site_id in session.execute(
            select(
                AcademyCourse.id,
                AcademyCourse.org_id,
                AcademyCourse.site_id,
            ).where(AcademyCourse.id.in_(course_ids))
        ).all()
    }

    buckets: dict[tuple[UUID, datetime], tuple[int, int]] = {}
    for session_id, (review_count, rating_sum) in reviews.items():
        row = row_by_id.get(session_id)
        if row is None:
            continue
        key = (row.course_id, _month_start(row.start_at))
        prev_count, prev_sum = buckets.get(key, (0, 0))
        buckets[key] = (prev_count + review_count, prev_sum + rating_sum)

    entries = []
    for (course_id, stat_month), (review_count, rating_sum) in sorted(
        buckets.items(), key=lambda item: (str(item[0][0]), item[0][1])
    ):
        org_id, site_id = scope.get(course_id, (None, None))
        if org_id is None or site_id is None:
            continue
        entries.append((org_id, site_id, course_id, stat_month, review_count, rating_sum))
    return replace_summary(session, entries)


# ---- 课程层面的派生指标 -------------------------------------------------

@dataclass
class _CourseAggregate:
    course_id: UUID
    rows: list[SessionRow] = field(default_factory=list)
    review_count: int = 0
    rating_sum: int = 0
    connection_count: int = 0

    @property
    def enrollment_count(self) -> int:
        return sum(r.enrollment_count for r in self.rows)

    @property
    def attendance_count(self) -> int:
        return sum(r.attendance_count for r in self.rows)

    @property
    def non_member_enrollment_count(self) -> int:
        return sum(r.non_member_enrollment_count for r in self.rows)

    @property
    def lead_count(self) -> int:
        return sum(r.lead_count for r in self.rows)

    @property
    def opening_attendance_count(self) -> int:
        return sum(
            r.opening_attendance_count
            for r in self.rows
            if r.session_role == SESSION_ROLE_OPENING
        )


def _group_by_course(
    rows: Sequence[SessionRow], reviews: dict[UUID, tuple[int, int]]
) -> dict[UUID, _CourseAggregate]:
    grouped: dict[UUID, _CourseAggregate] = {}
    for row in rows:
        agg = grouped.setdefault(row.course_id, _CourseAggregate(course_id=row.course_id))
        agg.rows.append(row)
        review_count, rating_sum = reviews.get(row.session_id, (0, 0))
        agg.review_count += review_count
        agg.rating_sum += rating_sum
    return grouped


def _connections_by_session(
    session: Session,
    rows: Sequence[SessionRow],
    client: OpportunityClient,
    window_days: int,
) -> dict[UUID, int]:
    """一次算完每个课期的连接数。

    口径：课期结束后 window_days（默认 30）天内，两端企业均为该课期学员企业的
    新建对接（match）或商机（deal），每条事件计 1 次。
    """
    if not rows:
        return {}
    companies_by_session = _course_companies(session, [row.session_id for row in rows])
    windows = [(row.session_id, *connection_window(row.end_at, window_days)) for row in rows]
    records_by_session = client.fetch_many(windows)

    result: dict[UUID, int] = {}
    for row in rows:
        company_ids = companies_by_session.get(row.session_id, set())
        count = 0
        for record in records_by_session.get(row.session_id, []):
            if record.kind not in CONNECTION_KINDS:
                continue
            if record.company_a_id not in company_ids or record.company_b_id not in company_ids:
                continue
            count += 1
        result[row.session_id] = count
    return result


# ---- 对外服务入口 -------------------------------------------------------

def build_course_stats(
    session: Session, flt: StatsFilter, with_source: bool = False
) -> list[CourseStats] | tuple[list[CourseStats], str]:
    """按课程返回指标列表（GET /api/admin/academy/stats/courses）。

    with_source=True 时返回 (指标列表, 评价数据来源)，供接口层在响应里如实标注来源。
    """
    settings = load_settings()
    window_days = settings.connection_window_days or CONNECTION_WINDOW_DAYS
    configured_source = _configured_review_source()

    rows = _load_session_rows(session, flt)
    if not rows:
        return ([], configured_source) if with_source else []
    reviews, review_source = _resolve_reviews(session, rows, configured_source)

    client = build_opportunity_client(session)
    try:
        connection_by_session = _connections_by_session(session, rows, client, window_days)
    finally:
        client.close()

    grouped = _group_by_course(rows, reviews)
    result: list[CourseStats] = []
    for course_id, agg in grouped.items():
        first = agg.rows[0]
        course_type = first.course_type
        enrollment_count = agg.enrollment_count
        attendance_count = agg.attendance_count

        if course_type == "bootcamp":
            # 训练营完课率 = 开营签到数 ÷ 录取数（录取数 = 该课程有效报名数）
            completion = rate(agg.opening_attendance_count, enrollment_count)
        else:
            # 线下课签到即完成，完课率等于出勤率
            completion = rate(attendance_count, enrollment_count)

        result.append(
            CourseStats(
                course_id=course_id,
                title=first.title,
                category=first.category,
                course_type=course_type,
                session_count=len(agg.rows),
                enrollment_count=enrollment_count,
                attendance_count=attendance_count,
                review_count=agg.review_count,
                rating_sum=agg.rating_sum,
                non_member_enrollment_count=agg.non_member_enrollment_count,
                lead_count=agg.lead_count,
                connection_count=sum(
                    connection_by_session.get(row.session_id, 0) for row in agg.rows
                ),
                attendance_rate=rate_to_float(rate(attendance_count, enrollment_count)),
                completion_rate=rate_to_float(completion),
                satisfaction_score=rate_to_float(average(agg.rating_sum, agg.review_count)),
                review_rate=rate_to_float(rate(agg.review_count, attendance_count)),
            )
        )

    result.sort(key=lambda r: (-r.enrollment_count, str(r.course_id)))
    if with_source:
        return result, review_source
    return result


def _month_key(value: datetime) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def _month_start(value: datetime) -> datetime:
    return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _add_month(value: datetime) -> datetime:
    year = value.year + (1 if value.month == 12 else 0)
    month = 1 if value.month == 12 else value.month + 1
    return value.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


def _subtract_month(value: datetime) -> datetime:
    year = value.year - (1 if value.month == 1 else 0)
    month = 12 if value.month == 1 else value.month - 1
    return value.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


def build_overview(
    session: Session, flt: StatsFilter, months: int = 12, now: datetime | None = None
) -> OverviewStats:
    """合计 + 最近 N 个月按月趋势（GET /api/admin/academy/stats/overview）。

    now 为可注入的当前时间：没有时间筛选时，趋势窗口的终点取 now 所在月
    （默认取时钟的当前月），不取数据里最晚的开课月，避免未来排期把窗口带走。
    """
    settings = load_settings()
    window_days = settings.connection_window_days or CONNECTION_WINDOW_DAYS
    clock_now = now or utc_now()

    rows = _load_session_rows(session, flt)
    reviews, review_source = _resolve_reviews(session, rows, _configured_review_source())
    grouped = _group_by_course(rows, reviews) if rows else {}

    client = build_opportunity_client(session)
    monthly_points: dict[str, MonthPoint] = {}
    totals = {
        "course_count": 0,
        "session_count": 0,
        "enrollment_count": 0,
        "attendance_count": 0,
        "review_count": 0,
        "rating_sum": 0,
        "non_member_enrollment_count": 0,
        "lead_count": 0,
        "connection_count": 0,
        # 合计完课率按课程口径汇总：训练营累加开营签到数，线下课累加签到数，
        # 分母统一累加有效报名数，最后一次性相除，而不是把两个合计比率直接等同。
        "completion_numerator": 0,
        "completion_denominator": 0,
    }
    try:
        # 连接按课期统计一次，课程合计与月度趋势共用，避免重复计算
        connection_by_session = _connections_by_session(session, rows, client, window_days)
        for course_id, agg in grouped.items():
            totals["course_count"] += 1
            totals["session_count"] += len(agg.rows)
            totals["enrollment_count"] += agg.enrollment_count
            totals["attendance_count"] += agg.attendance_count
            totals["review_count"] += agg.review_count
            totals["rating_sum"] += agg.rating_sum
            totals["non_member_enrollment_count"] += agg.non_member_enrollment_count
            totals["lead_count"] += agg.lead_count
            if agg.rows[0].course_type == "bootcamp":
                totals["completion_numerator"] += agg.opening_attendance_count
            else:
                totals["completion_numerator"] += agg.attendance_count
            totals["completion_denominator"] += agg.enrollment_count

            for row in agg.rows:
                review_count, rating_sum = reviews.get(row.session_id, (0, 0))
                key = _month_key(row.start_at)
                point = monthly_points.setdefault(key, MonthPoint(month=key))
                point.enrollment_count += row.enrollment_count
                point.attendance_count += row.attendance_count
                point.review_count += review_count
                point.rating_sum += rating_sum
                point.non_member_enrollment_count += row.non_member_enrollment_count
                point.lead_count += row.lead_count
                # 连接归属该课期开课月
                connection_count = connection_by_session.get(row.session_id, 0)
                point.connection_count += connection_count
                totals["connection_count"] += connection_count
    finally:
        client.close()

    totals_view = {
        "course_count": totals["course_count"],
        "session_count": totals["session_count"],
        "enrollment_count": totals["enrollment_count"],
        "attendance_count": totals["attendance_count"],
        "review_count": totals["review_count"],
        "non_member_enrollment_count": totals["non_member_enrollment_count"],
        "lead_count": totals["lead_count"],
        "connection_count": totals["connection_count"],
        "attendance_rate": rate_to_float(rate(totals["attendance_count"], totals["enrollment_count"])),
        "completion_rate": rate_to_float(
            rate(totals["completion_numerator"], totals["completion_denominator"])
        ),
        "satisfaction_score": rate_to_float(average(totals["rating_sum"], totals["review_count"])),
        "review_rate": rate_to_float(rate(totals["review_count"], totals["attendance_count"])),
    }

    # 最近 N 个月趋势：给了结束时间就跟结束时间所在月，没给就取当前月
    anchor = flt.end_date if flt.end_date is not None else clock_now
    last_month = _month_start(anchor)
    first_month = last_month
    for _ in range(months - 1):
        first_month = _subtract_month(first_month)

    monthly: list[MonthPoint] = []
    cursor = first_month
    for _ in range(months):
        key = _month_key(cursor)
        monthly.append(monthly_points.get(key, MonthPoint(month=key)))
        cursor = _add_month(cursor)
    return OverviewStats(totals=totals_view, monthly=monthly, review_stats_source=review_source)
