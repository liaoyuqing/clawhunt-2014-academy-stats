"""商机模块（S3-MATCH）对接点。

本单依赖 S3-MATCH（供需、匹配与商机）统计「课程带来的连接」。v1 交付按需求
要求先用接口桩 / mock 先行：

- 未配置 OPPORTUNITY_API_BASE 时，走本地 mock 客户端，直接读 mock_opportunity_event；
- 配置了 OPPORTUNITY_API_BASE 时，走 HTTP 客户端调用商机模块统计接口。

两种实现返回同一种结构（OpportunityRecord），聚合层口径完全一致，替换时
不需要改动指标计算逻辑。对接点在 README 的「对接点」一节写明。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import load_settings
from app.db.models import MockOpportunityEvent


@dataclass(frozen=True)
class OpportunityRecord:
    """一次对接或商机事件。"""

    session_id: UUID
    kind: str
    company_a_id: UUID
    company_b_id: UUID
    created_at: datetime


class OpportunityClient:
    """商机模块统计接口的抽象基类。"""

    def fetch_between(self, session_id: UUID, start_at: datetime, end_at: datetime) -> list[OpportunityRecord]:
        """取某课期在 [start_at, end_at] 窗口内的对接/商机。"""
        raise NotImplementedError

    def fetch_many(self, windows: Sequence[tuple[UUID, datetime, datetime]]) -> dict[UUID, list[OpportunityRecord]]:
        """批量取多个课期窗口内的事件，返回 {session_id: [记录]}。

        默认实现逐个窗口调用 fetch_between（适用于 HTTP 客户端）；
        mock 客户端覆写为单条查询，避免逐课期往返。
        """
        result: dict[UUID, list[OpportunityRecord]] = {}
        for session_id, start_at, end_at in windows:
            result[session_id] = self.fetch_between(session_id, start_at, end_at)
        return result

    def close(self) -> None:
        """释放资源，默认无操作。"""
        return None


class MockOpportunityClient(OpportunityClient):
    """本地 mock 商机模块：数据落在 mock_opportunity_event 表。"""

    def __init__(self, session: Session):
        self._session = session

    def fetch_between(self, session_id: UUID, start_at: datetime, end_at: datetime) -> list[OpportunityRecord]:
        stmt = (
            select(MockOpportunityEvent)
            .where(
                MockOpportunityEvent.session_id == session_id,
                MockOpportunityEvent.deleted_at.is_(None),
                MockOpportunityEvent.created_at >= start_at,
                MockOpportunityEvent.created_at <= end_at,
            )
            .order_by(MockOpportunityEvent.created_at)
        )
        return [
            OpportunityRecord(
                session_id=row.session_id,
                kind=row.kind,
                company_a_id=row.company_a_id,
                company_b_id=row.company_b_id,
                created_at=row.created_at,
            )
            for row in self._session.execute(stmt).scalars()
        ]

    def fetch_many(self, windows: Sequence[tuple[UUID, datetime, datetime]]) -> dict[UUID, list[OpportunityRecord]]:
        """单条查询取回所有相关事件，再按每个课期的时间窗在内存里过滤。

        200 门课的压测场景下，逐课期查一次会产生 200+ 次往返，
        这里合并为一次查询。
        """
        result: dict[UUID, list[OpportunityRecord]] = {}
        if not windows:
            return result
        session_ids = [w[0] for w in windows]
        stmt = (
            select(MockOpportunityEvent)
            .where(
                MockOpportunityEvent.session_id.in_(session_ids),
                MockOpportunityEvent.deleted_at.is_(None),
            )
            .order_by(MockOpportunityEvent.created_at)
        )
        rows = list(self._session.execute(stmt).scalars())
        by_session: dict[UUID, list[OpportunityRecord]] = {}
        for row in rows:
            by_session.setdefault(row.session_id, []).append(
                OpportunityRecord(
                    session_id=row.session_id,
                    kind=row.kind,
                    company_a_id=row.company_a_id,
                    company_b_id=row.company_b_id,
                    created_at=row.created_at,
                )
            )
        for session_id, start_at, end_at in windows:
            result[session_id] = [
                record for record in by_session.get(session_id, []) if start_at <= record.created_at <= end_at
            ]
        return result


class HttpOpportunityClient(OpportunityClient):
    """真实商机模块 HTTP 客户端（对接点预留，v1 默认不启用）。

    期望商机模块提供 GET {base}/internal/stats/opportunities?session_id=...&since=...&until=...
    返回形如 {"items":[{"kind":"deal","company_a_id":"...","company_b_id":"...","created_at":"..."}]}。
    """

    def __init__(self, base_url: str, api_key: str, timeout_seconds: float):
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def fetch_between(self, session_id: UUID, start_at: datetime, end_at: datetime) -> list[OpportunityRecord]:
        import httpx  # 延迟导入：mock 模式不需要 HTTP 依赖

        params = {
            "session_id": str(session_id),
            "since": start_at.isoformat() + "Z",
            "until": end_at.isoformat() + "Z",
        }
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        with httpx.Client(timeout=self._timeout_seconds) as client:
            response = client.get(
                f"{self._base_url}/internal/stats/opportunities", params=params, headers=headers
            )
            response.raise_for_status()
            payload = response.json()
        return [
            OpportunityRecord(
                session_id=session_id,
                kind=item.get("kind", "deal"),
                company_a_id=UUID(str(item["company_a_id"])),
                company_b_id=UUID(str(item["company_b_id"])),
                created_at=datetime.fromisoformat(str(item["created_at"]).replace("Z", "+00:00")).replace(tzinfo=None),
            )
            for item in payload.get("items", [])
        ]


def build_opportunity_client(session: Session) -> OpportunityClient:
    """按环境变量选择商机模块客户端。"""
    settings = load_settings()
    if settings.use_mock_opportunity:
        return MockOpportunityClient(session)
    return HttpOpportunityClient(
        settings.opportunity_api_base, settings.opportunity_api_key, settings.opportunity_timeout_seconds
    )


def connection_window(session_end_at: datetime, window_days: int) -> tuple[datetime, datetime]:
    """课期结束后的连接统计窗口：[end_at, end_at + window_days 天]。"""
    return session_end_at, session_end_at + timedelta(days=window_days)
