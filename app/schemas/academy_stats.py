"""学院运营统计接口的出入参模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class CourseStatsItem(BaseModel):
    """单门课程的指标。"""

    course_id: str = Field(description="课程 ID")
    title: str = Field(description="课程标题")
    category: str | None = Field(default=None, description="课程类别")
    course_type: str = Field(description="课程类型：offline 线下课 / bootcamp 训练营")
    session_count: int = Field(description="命中的课期数")
    enrollment_count: int = Field(description="有效报名数（不含已取消与审核未通过）")
    attendance_count: int = Field(description="签到数")
    review_count: int = Field(description="visible 评价数")
    non_member_enrollment_count: int = Field(description="非会员报名数")
    lead_count: int = Field(description="非会员报名产生的线索数")
    connection_count: int = Field(description="课程带来的连接数")
    attendance_rate: float | None = Field(default=None, description="出勤率 = 签到数 ÷ 有效报名数")
    completion_rate: float | None = Field(default=None, description="完课率")
    satisfaction_score: float | None = Field(default=None, description="满意度 = visible 评价总体均分")
    review_rate: float | None = Field(default=None, description="评价率 = 评价数 ÷ 签到数")


class CourseStatsResponse(BaseModel):
    """GET /api/admin/academy/stats/courses 响应。"""

    total_courses: int = Field(description="命中的课程数")
    items: list[CourseStatsItem] = Field(description="按课程返回的指标列表")
    review_stats_source: str = Field(
        default="summary",
        description="评价数据来源：summary 评价汇总表 / detail 评价明细（回退路径）",
    )


class OverviewTotals(BaseModel):
    """合计指标。"""

    course_count: int
    session_count: int
    enrollment_count: int
    attendance_count: int
    review_count: int
    non_member_enrollment_count: int
    lead_count: int
    connection_count: int
    attendance_rate: float | None = None
    completion_rate: float | None = None
    satisfaction_score: float | None = None
    review_rate: float | None = None


class MonthlyPoint(BaseModel):
    """按月趋势的一点。"""

    month: str = Field(description="月份，格式 YYYY-MM")
    enrollment_count: int
    attendance_count: int
    review_count: int
    non_member_enrollment_count: int
    lead_count: int
    connection_count: int
    attendance_rate: float | None = None
    satisfaction_score: float | None = None
    review_rate: float | None = None


class OverviewResponse(BaseModel):
    """GET /api/admin/academy/stats/overview 响应。"""

    totals: OverviewTotals = Field(description="合计指标")
    monthly: list[MonthlyPoint] = Field(description="最近 12 个月按月趋势")
    review_stats_source: str = Field(
        default="summary",
        description="评价数据来源：summary 评价汇总表 / detail 评价明细（回退路径）",
    )
