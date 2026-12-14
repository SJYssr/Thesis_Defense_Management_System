"""审核列表的归属、时间、状态和计数。每次读取只加载当前页的详情。"""
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.core.response import page_dict
from app.shared.query import filtered, paginate, time_range_conditions


def review_page(db: Session, stmt, model, serialize: Callable[[Session, list], list[dict]], *,
                page: int, page_size: int, status: str | None, keyword: str | None, keyword_fields: Sequence[Any],
                filters: Sequence[Any], timestamp, date_from: str | None, date_to: str | None,
                include_summary: bool, pending_first: bool, pending: str = "SUBMITTED") -> dict:
    # 身份、日期、关键词、定向记录限制同时作用于列表和概览。状态仅切换结果列表。
    base = filtered(stmt, keyword=keyword, keyword_fields=keyword_fields,
                    filters=[*filters, *time_range_conditions(timestamp, date_from, date_to)])
    if pending_first:
        # 待审按提交顺序，已处理记录维持原先的新记录在前。没有时间戳的待办排在有时间的后面。
        waiting = model.status == pending
        base = base.order_by(None).order_by(
            case((waiting, 0), else_=1),
            case((waiting, timestamp)).asc().nulls_last(),
            case((waiting, model.id)).asc(),
            model.id.desc(),
        )
    rows, total = paginate(db, base, page=page, size=page_size,
                           filters=[model.status.in_(status.split(","))] if status else [])
    data = page_dict(serialize(db, rows), total, page, page_size)
    if include_summary:
        groups = base.order_by(None).with_only_columns(model.status, func.count(), maintain_column_froms=True)
        by_status = {name: count for name, count in db.execute(groups.group_by(model.status))}
        data["summary"] = {"all": sum(by_status.values()), "by_status": by_status}
    return data
