"""会员空间平台 · 学院运营数据聚合接口。

工单 2014 / S6-ACAD-036。提供两个管理端读接口：
- GET /api/admin/academy/stats/courses
- GET /api/admin/academy/stats/overview

启动：uvicorn app.main:app --port 8000
（监听地址与端口由部署方在启动时决定，仓库不写死具体部署地址）
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.api.admin.academy.stats import router as academy_stats_router
from app.core.config import ConfigurationError, load_settings, require_admin_token_configured

settings = load_settings()

# 启动即校验鉴权配置：未设置 ADMIN_API_TOKEN 时直接报错退出（fail closed），
# 不允许以「不校验」的方式启动管理端接口。
require_admin_token_configured(settings)

app = FastAPI(
    title="会员空间平台 · 学院运营数据聚合接口",
    description="工单 2014 / S6-ACAD-036：报名、出勤、满意度与连接指标聚合。",
    version="1.0.0",
)

app.include_router(academy_stats_router)


@app.middleware("http")
async def tag_worker_pid(request, call_next):
    """在响应头里带上处理该请求的进程 ID。

    多进程部署时压测脚本据此核对「实际有几个工作进程在服务」：
    统计响应头里出现的不同 PID 数即可，不依赖服务端日志的自述。
    """
    response = await call_next(request)
    response.headers["X-Worker-Pid"] = str(os.getpid())
    return response


@app.get("/healthz", summary="健康检查")
def healthz() -> dict:
    """健康检查：返回应用名与运行模式，不暴露任何配置值。"""
    return {
        "status": "ok",
        "app": settings.app_name,
        "env": settings.app_env,
        "opportunity_source": "mock" if settings.use_mock_opportunity else "http",
    }


@app.exception_handler(ValueError)
def value_error_handler(request, exc: ValueError) -> JSONResponse:
    """把参数解析错误转成 400，避免 500。"""
    return JSONResponse(status_code=400, content={"detail": str(exc)})
