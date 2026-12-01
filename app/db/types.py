"""跨库通用列类型：UUID、JSON 与时间戳在 PostgreSQL 16 与 sqlite 上语义一致。

时间统一按 UTC 存 naive 时间戳（约定：所有 start_at / end_at / created_at 均为 UTC）。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Uuid
from sqlalchemy.orm import mapped_column


def uuid_pk():
    """业务表统一主键：UUID，由应用层生成。"""
    return mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


def uuid_fk(nullable: bool = False, index: bool = True):
    return mapped_column(Uuid(as_uuid=True), nullable=nullable, index=index)


def utc_datetime(nullable: bool = False, index: bool = False):
    return mapped_column(DateTime(timezone=False), nullable=nullable, index=index)


def json_list():
    return mapped_column(JSON, nullable=False, default=list)


__all__ = [
    "datetime",
    "JSON",
    "uuid_pk",
    "uuid_fk",
    "utc_datetime",
    "json_list",
]
