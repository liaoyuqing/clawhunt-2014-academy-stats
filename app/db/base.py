"""SQLAlchemy 2 声明式基类。"""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有业务模型的基类。"""
