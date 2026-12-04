"""评价汇总表的读取与桩数据同步。

订单原文写明「数据来自学院表与评价汇总表」，满意度与评价数按订单从评价汇总表取数。
评价汇总表由评价域的其他工单产出，本单交付时尚未就绪，因此本仓库内置同名表
`academy_review_summary` 作为桩：字段与真表一致（课程、统计月份、visible 评价数、
评分合计、同步时间），由 scripts/sync_review_summary.py 从评价明细行生成。

真表就绪后的切换方式（不需要改聚合代码）：
1. 保持 REVIEW_SUMMARY_SOURCE=summary；
2. 用同名视图或同名表承接真表数据（REVIEW_SUMMARY_TABLE 可改表名，见 README 第八节）；
3. 停掉同步脚本（桩数据由真表替代）。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import AcademyReviewSummary
from app.domain.clock import utc_now

# 桩表名与真表同名：切换真表时表名不变，只换数据来源。
SUMMARY_TABLE_NAME = "academy_review_summary"

SummaryRow = tuple[UUID, datetime, int, int]


def load_summary(
    session: Session, course_ids: Sequence[UUID]
) -> dict[UUID, list[tuple[datetime, int, int]]]:
    """读取指定课程的评价汇总行：{课程 ID: [(统计月份, visible 评价数, 评分合计)]}。"""
    if not course_ids:
        return {}
    stmt = (
        select(
            AcademyReviewSummary.course_id,
            AcademyReviewSummary.stat_month,
            AcademyReviewSummary.visible_review_count,
            AcademyReviewSummary.rating_sum,
        )
        .where(
            AcademyReviewSummary.deleted_at.is_(None),
            AcademyReviewSummary.course_id.in_(list(course_ids)),
        )
        .order_by(AcademyReviewSummary.course_id, AcademyReviewSummary.stat_month)
    )
    result: dict[UUID, list[tuple[datetime, int, int]]] = {}
    for course_id, stat_month, review_count, rating_sum in session.execute(stmt).all():
        result.setdefault(course_id, []).append(
            (stat_month, int(review_count), int(rating_sum))
        )
    return result


def replace_summary(
    session: Session, entries: Iterable[tuple[UUID, UUID, UUID, datetime, int, int]]
) -> int:
    """用给定行整体替换桩表内容。

    每行依次为：(org_id, site_id, course_id, stat_month, visible_review_count, rating_sum)。
    同步是按课程整表重建，因此先清空再写入，避免残留已删除课程的行。
    """
    session.execute(delete(AcademyReviewSummary))
    now = utc_now()
    rows = [
        AcademyReviewSummary(
            org_id=org_id,
            site_id=site_id,
            course_id=course_id,
            stat_month=stat_month,
            visible_review_count=review_count,
            rating_sum=rating_sum,
            synced_at=now,
            created_at=now,
            created_by=None,
            updated_at=now,
            deleted_at=None,
        )
        for org_id, site_id, course_id, stat_month, review_count, rating_sum in entries
    ]
    session.add_all(rows)
    session.flush()
    return len(rows)
