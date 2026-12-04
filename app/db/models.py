"""学院域数据模型。

业务表统一含 id(UUID) / org_id / site_id / created_at / created_by / updated_at /
deleted_at（软删除）；金额一律以「分」存整数。本单只涉及运营统计所需的
课期、报名、签到、评价、线索与会员企业关系。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import json_list, utc_datetime, uuid_fk, uuid_pk


class OrgScopedMixin:
    """所有业务表共用的租户与审计列。"""

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = uuid_fk()
    site_id: Mapped[uuid.UUID] = uuid_fk()
    created_at: Mapped[datetime] = utc_datetime(nullable=False)
    created_by: Mapped[uuid.UUID | None] = uuid_fk(nullable=True)
    updated_at: Mapped[datetime] = utc_datetime(nullable=False)
    deleted_at: Mapped[datetime | None] = utc_datetime(nullable=True, index=True)


class AcademyCompany(OrgScopedMixin, Base):
    """会员企业。is_member 决定其学员算不算「非会员报名」。"""

    __tablename__ = "academy_company"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_member: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    industry: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AcademyClub(OrgScopedMixin, Base):
    """会所（课期举办地点）。筛选维度之一。"""

    __tablename__ = "academy_club"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AcademyContact(OrgScopedMixin, Base):
    """学员（联系人）。归属一家企业。"""

    __tablename__ = "academy_contact"

    company_id: Mapped[uuid.UUID] = uuid_fk()
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AcademyCourse(OrgScopedMixin, Base):
    """课程。course_type 区分线下课与训练营，完课率口径随之不同。"""

    __tablename__ = "academy_course"

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    course_type: Mapped[str] = mapped_column(String(20), nullable=False, default="offline")
    intro: Mapped[str | None] = mapped_column(Text, nullable=True)
    outline: Mapped[list] = json_list()


class AcademySession(OrgScopedMixin, Base):
    """课期。start_at 为开课日（时间段筛选按此列）。"""

    __tablename__ = "academy_session"

    course_id: Mapped[uuid.UUID] = uuid_fk()
    club_id: Mapped[uuid.UUID] = uuid_fk()
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    start_at: Mapped[datetime] = utc_datetime(nullable=False, index=True)
    end_at: Mapped[datetime] = utc_datetime(nullable=False, index=True)
    session_role: Mapped[str] = mapped_column(String(20), nullable=False, default="regular")
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("ix_academy_session_course_start", "course_id", "start_at"),
        Index("ix_academy_session_club_start", "club_id", "start_at"),
    )


class AcademyEnrollment(OrgScopedMixin, Base):
    """报名。state 决定是否计入有效报名。"""

    __tablename__ = "academy_enrollment"

    session_id: Mapped[uuid.UUID] = uuid_fk()
    contact_id: Mapped[uuid.UUID] = uuid_fk()
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")

    __table_args__ = (
        UniqueConstraint("session_id", "contact_id", name="uq_enrollment_session_contact"),
        Index("ix_academy_enrollment_state_session", "state", "session_id"),
        Index("ix_academy_enrollment_contact_state", "contact_id", "state"),
    )


class AcademyAttendance(OrgScopedMixin, Base):
    """签到。同一课期同一学员只保留一条有效签到。"""

    __tablename__ = "academy_attendance"

    session_id: Mapped[uuid.UUID] = uuid_fk()
    enrollment_id: Mapped[uuid.UUID] = uuid_fk()
    contact_id: Mapped[uuid.UUID] = uuid_fk()
    checked_in_at: Mapped[datetime] = utc_datetime(nullable=False)

    __table_args__ = (
        UniqueConstraint("session_id", "contact_id", name="uq_attendance_session_contact"),
        Index("ix_academy_attendance_session", "session_id"),
        Index("ix_academy_attendance_enrollment", "enrollment_id"),
    )


class AcademyReview(OrgScopedMixin, Base):
    """课程评价。visible=false 表示评价不可见，不进入满意度与评价率。"""

    __tablename__ = "academy_review"

    course_id: Mapped[uuid.UUID] = uuid_fk()
    contact_id: Mapped[uuid.UUID] = uuid_fk()
    rating: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("course_id", "contact_id", name="uq_review_course_contact"),
        Index("ix_academy_review_course_visible", "course_id", "visible"),
    )


class AcademyLead(OrgScopedMixin, Base):
    """线索。有效非会员报名产生的经营线索。"""

    __tablename__ = "academy_lead"

    enrollment_id: Mapped[uuid.UUID] = uuid_fk()
    contact_id: Mapped[uuid.UUID] = uuid_fk()
    company_id: Mapped[uuid.UUID] = uuid_fk()
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="academy_signup")

    __table_args__ = (
        UniqueConstraint("enrollment_id", name="uq_lead_enrollment"),
        Index("ix_academy_lead_enrollment", "enrollment_id"),
    )


class AcademyReviewSummary(OrgScopedMixin, Base):
    """评价汇总表（订单指定的满意度与评价数来源）。

    订单原文写明「数据来自学院表与评价汇总表」。汇总表由评价域的其他工单产出，
    本单交付时尚未就绪，因此仓库内置同名表作为桩：字段与真表一致，按
    (课程, 统计月份) 记录 visible 评价数与评分合计，由 scripts/sync_review_summary.py
    从评价明细行生成。真表就绪后同名替换即可，聚合层口径不变。
    """

    __tablename__ = "academy_review_summary"

    course_id: Mapped[uuid.UUID] = uuid_fk()
    stat_month: Mapped[datetime] = utc_datetime(nullable=False, index=True)
    visible_review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rating_sum: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    synced_at: Mapped[datetime] = utc_datetime(nullable=False)

    __table_args__ = (
        UniqueConstraint("course_id", "stat_month", name="uq_review_summary_course_month"),
        Index("ix_review_summary_course_month", "course_id", "stat_month"),
    )


class MockOpportunityEvent(OrgScopedMixin, Base):
    """S3-MATCH 商机模块的本地 mock 数据源。

    本单依赖 S3-MATCH（供需、匹配与商机），v1 阶段先用本地 mock 代替：
    每一行代表一次「对接或商机」事件，记录它发生在哪个课期、连接哪两家企业、
    属于对接(match)还是商机(deal)。mock 客户端仍按真实口径做校验
    （时间窗 + 两端企业均为该课期学员企业），因此替换成真实 HTTP 客户端时
    聚合口径不变。
    """

    __tablename__ = "mock_opportunity_event"

    session_id: Mapped[uuid.UUID] = uuid_fk()
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="deal")
    company_a_id: Mapped[uuid.UUID] = uuid_fk()
    company_b_id: Mapped[uuid.UUID] = uuid_fk()
    created_at: Mapped[datetime] = utc_datetime(nullable=False, index=True)

    __table_args__ = (
        Index("ix_mock_opportunity_session", "session_id"),
    )


def new_id() -> uuid.UUID:
    return uuid.uuid4()
