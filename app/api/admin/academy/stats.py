"""GET /api/admin/academy/stats/courses 与 GET /api/admin/academy/stats/overview。"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db_session, get_now, require_admin_token
from app.schemas.academy_stats import (
    CourseStatsItem,
    CourseStatsResponse,
    OverviewResponse,
)
from app.services.academy_stats import StatsFilter, build_course_stats, build_overview

router = APIRouter(prefix="/api/admin/academy/stats", tags=["学院运营统计"])

# 纯日期参数的长度：YYYY-MM-DD
DATE_ONLY_LENGTH = 10


def _parse_dt(value: str | None, field_name: str) -> datetime | None:
    """解析 ISO 日期或日期时间。日期按当日 00:00:00 UTC 起算。"""
    if value is None or value == "":
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} 不是合法的 ISO 日期时间：{value}") from exc
    if parsed.tzinfo is not None:
        # 统一转成 UTC naive 时间，与库内存储口径一致
        from datetime import timezone

        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _is_date_only(value: str | None) -> bool:
    """判断参数是不是只给了日期（YYYY-MM-DD）。

    只给日期时，end_date 的语义是「结束日当天整天」，见 StatsFilter.end_date_full_day；
    给了具体时刻时按该时刻闭区间截止。
    """
    if not value:
        return False
    text = value.strip()
    if len(text) != DATE_ONLY_LENGTH:
        return False
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return True


@router.get(
    "/courses",
    response_model=CourseStatsResponse,
    summary="按课程返回学院运营指标",
    dependencies=[Depends(require_admin_token)],
)
def get_course_stats(
    start_date: str | None = Query(default=None, description="时间段起（按课期开课日），ISO 日期或日期时间"),
    end_date: str | None = Query(default=None, description="时间段止（按课期开课日）；只给日期时覆盖结束日全天"),
    club_id: str | None = Query(default=None, description="会所 ID"),
    course_category: str | None = Query(default=None, description="课程类别"),
    course_type: str | None = Query(default=None, description="课程类型：offline / bootcamp"),
    session: Session = Depends(get_db_session),
) -> CourseStatsResponse:
    """按课程返回指标列表。"""
    flt = StatsFilter(
        start_date=_parse_dt(start_date, "start_date"),
        end_date=_parse_dt(end_date, "end_date"),
        end_date_full_day=_is_date_only(end_date),
        club_id=UUID(club_id) if club_id else None,
        course_category=course_category,
        course_type=course_type,
    )
    rows, review_source = build_course_stats(session, flt, with_source=True)
    return CourseStatsResponse(
        total_courses=len(rows),
        items=[CourseStatsItem(**r.to_dict()) for r in rows],
        review_stats_source=review_source,
    )


@router.get(
    "/overview",
    response_model=OverviewResponse,
    summary="学院运营指标合计与最近 12 个月趋势",
    dependencies=[Depends(require_admin_token)],
)
def get_overview_stats(
    start_date: str | None = Query(default=None, description="时间段起（按课期开课日），ISO 日期或日期时间"),
    end_date: str | None = Query(default=None, description="时间段止（按课期开课日）；只给日期时覆盖结束日全天"),
    club_id: str | None = Query(default=None, description="会所 ID"),
    course_category: str | None = Query(default=None, description="课程类别"),
    course_type: str | None = Query(default=None, description="课程类型：offline / bootcamp"),
    months: int = Query(default=12, ge=1, le=24, description="趋势月数，默认 12"),
    session: Session = Depends(get_db_session),
    now: datetime = Depends(get_now),
) -> OverviewResponse:
    """返回合计指标与最近 N 个月按月趋势。"""
    flt = StatsFilter(
        start_date=_parse_dt(start_date, "start_date"),
        end_date=_parse_dt(end_date, "end_date"),
        end_date_full_day=_is_date_only(end_date),
        club_id=UUID(club_id) if club_id else None,
        course_category=course_category,
        course_type=course_type,
    )
    overview = build_overview(session, flt, months=months, now=now)
    return OverviewResponse(
        totals=overview.totals,
        monthly=[m.to_dict() for m in overview.monthly],
        review_stats_source=overview.review_stats_source,
    )
