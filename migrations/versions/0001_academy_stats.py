"""学院运营统计初始表结构

Revision ID: 0001_academy_stats
Revises:
Create Date: 2026-12-01

工单 2014 / S6-ACAD-036。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_academy_stats"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "academy_club",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("city", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_academy_club_deleted_at", "academy_club", ["deleted_at"])

    op.create_table(
        "academy_company",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_member", sa.Boolean(), nullable=False),
        sa.Column("industry", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_academy_company_deleted_at", "academy_company", ["deleted_at"])

    op.create_table(
        "academy_contact",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("job_title", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_academy_contact_deleted_at", "academy_contact", ["deleted_at"])
    op.create_index("ix_academy_contact_company_id", "academy_contact", ["company_id"])

    op.create_table(
        "academy_course",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("course_type", sa.String(length=20), nullable=False),
        sa.Column("intro", sa.Text(), nullable=True),
        sa.Column("outline", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_academy_course_deleted_at", "academy_course", ["deleted_at"])
    op.create_index("ix_academy_course_category", "academy_course", ["category"])

    op.create_table(
        "academy_session",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("club_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("start_at", sa.DateTime(), nullable=False),
        sa.Column("end_at", sa.DateTime(), nullable=False),
        sa.Column("session_role", sa.String(length=20), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_academy_session_deleted_at", "academy_session", ["deleted_at"])
    op.create_index("ix_academy_session_start_at", "academy_session", ["start_at"])
    op.create_index("ix_academy_session_end_at", "academy_session", ["end_at"])
    op.create_index("ix_academy_session_course_id", "academy_session", ["course_id"])
    op.create_index("ix_academy_session_club_id", "academy_session", ["club_id"])
    op.create_index("ix_academy_session_course_start", "academy_session", ["course_id", "start_at"])
    op.create_index("ix_academy_session_club_start", "academy_session", ["club_id", "start_at"])

    op.create_table(
        "academy_enrollment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "contact_id", name="uq_enrollment_session_contact"),
    )
    op.create_index("ix_academy_enrollment_deleted_at", "academy_enrollment", ["deleted_at"])
    op.create_index("ix_academy_enrollment_session_id", "academy_enrollment", ["session_id"])
    op.create_index("ix_academy_enrollment_contact_id", "academy_enrollment", ["contact_id"])
    op.create_index("ix_academy_enrollment_state_session", "academy_enrollment", ["state", "session_id"])
    op.create_index("ix_academy_enrollment_contact_state", "academy_enrollment", ["contact_id", "state"])

    op.create_table(
        "academy_attendance",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("enrollment_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "contact_id", name="uq_attendance_session_contact"),
    )
    op.create_index("ix_academy_attendance_deleted_at", "academy_attendance", ["deleted_at"])
    op.create_index("ix_academy_attendance_session_id", "academy_attendance", ["session_id"])
    op.create_index("ix_academy_attendance_enrollment_id", "academy_attendance", ["enrollment_id"])
    op.create_index("ix_academy_attendance_contact_id", "academy_attendance", ["contact_id"])
    op.create_index("ix_academy_attendance_session", "academy_attendance", ["session_id"])
    op.create_index("ix_academy_attendance_enrollment", "academy_attendance", ["enrollment_id"])

    op.create_table(
        "academy_review",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("visible", sa.Boolean(), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("course_id", "contact_id", name="uq_review_course_contact"),
    )
    op.create_index("ix_academy_review_deleted_at", "academy_review", ["deleted_at"])
    op.create_index("ix_academy_review_course_id", "academy_review", ["course_id"])
    op.create_index("ix_academy_review_contact_id", "academy_review", ["contact_id"])
    op.create_index("ix_academy_review_visible", "academy_review", ["visible"])
    op.create_index("ix_academy_review_course_visible", "academy_review", ["course_id", "visible"])

    op.create_table(
        "academy_lead",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("enrollment_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enrollment_id", name="uq_lead_enrollment"),
    )
    op.create_index("ix_academy_lead_deleted_at", "academy_lead", ["deleted_at"])
    op.create_index("ix_academy_lead_enrollment_id", "academy_lead", ["enrollment_id"])
    op.create_index("ix_academy_lead_contact_id", "academy_lead", ["contact_id"])
    op.create_index("ix_academy_lead_company_id", "academy_lead", ["company_id"])
    op.create_index("ix_academy_lead_enrollment", "academy_lead", ["enrollment_id"])

    op.create_table(
        "mock_opportunity_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("company_a_id", sa.Uuid(), nullable=False),
        sa.Column("company_b_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mock_opportunity_event_deleted_at", "mock_opportunity_event", ["deleted_at"])
    op.create_index("ix_mock_opportunity_event_session_id", "mock_opportunity_event", ["session_id"])
    op.create_index("ix_mock_opportunity_event_created_at", "mock_opportunity_event", ["created_at"])
    op.create_index("ix_mock_opportunity_session", "mock_opportunity_event", ["session_id"])


def downgrade() -> None:
    op.drop_table("mock_opportunity_event")
    op.drop_table("academy_lead")
    op.drop_table("academy_review")
    op.drop_table("academy_attendance")
    op.drop_table("academy_enrollment")
    op.drop_table("academy_session")
    op.drop_table("academy_course")
    op.drop_table("academy_contact")
    op.drop_table("academy_company")
    op.drop_table("academy_club")
