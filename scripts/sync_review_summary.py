"""重建评价汇总表（桩）数据。

订单要求满意度与评价数取自评价汇总表。该表由评价域其他工单产出，本单内置同名桩表，
本脚本按 README 2.1 的归属规则（visible 评价归属评价人签到过的最晚课期，未签到则归属
该课程最晚课期）从评价明细行生成 (课程, 月份) 粒度的汇总行。

用法：

    python scripts/sync_review_summary.py             # 重建并提交
    python scripts/sync_review_summary.py --dry-run   # 只统计将写入的行数，不提交
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.session import get_session_factory  # noqa: E402
from app.services.academy_stats import sync_review_summary  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="重建评价汇总表（桩）数据")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不提交")
    args = parser.parse_args()

    factory = get_session_factory()
    session = factory()
    try:
        count = sync_review_summary(session)
        if args.dry_run:
            session.rollback()
            print(f"REVIEW_SUMMARY_DRY_RUN rows={count}")
        else:
            session.commit()
            print(f"REVIEW_SUMMARY rows={count}")
    finally:
        session.close()


if __name__ == "__main__":
    main()
