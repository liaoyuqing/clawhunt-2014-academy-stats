"""评价汇总表（桩）

Revision ID: 0002_review_summary
Revises: 0001_academy_stats
Create Date: 2026-12-04

订单原文要求满意度与评价数来自评价汇总表，该表由评价域其他工单产出。
本迁移创建同名桩表：字段与真表一致，真表就绪后同名替换即可。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_review_summary"
down_revision = "0001_academy_stats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "academy_review_summary",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("stat_month", sa.DateTime(), nullable=False),
        sa.Column("visible_review_count", sa.Integer(), nullable=False),
        sa.Column("rating_sum", sa.Integer(), nullable=False),
        sa.Column("synced_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "course_id", "stat_month", name="uq_review_summary_course_month"
        ),
    )
    op.create_index(
        "ix_academy_review_summary_deleted_at", "academy_review_summary", ["deleted_at"]
    )
    op.create_index(
        "ix_academy_review_summary_stat_month", "academy_review_summary", ["stat_month"]
    )
    op.create_index(
        "ix_review_summary_course_month",
        "academy_review_summary",
        ["course_id", "stat_month"],
    )


def downgrade() -> None:
    op.drop_table("academy_review_summary")
