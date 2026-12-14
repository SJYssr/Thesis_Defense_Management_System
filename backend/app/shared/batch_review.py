"""多条独立审核共用一个外层事务，每条失败只回滚本条，调用方负责审计和提交。"""
import logging
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException

logger = logging.getLogger(__name__)


def review_batch(db: Session, ids: list[int], apply: Callable[[int], object], *, action: str) -> tuple[list[int], list[dict]]:
    succeeded: list[int] = []
    errors: list[dict] = []
    # 同一批记录按稳定顺序加锁，避免两位审核人反向勾选时互相等待。
    for record_id in sorted(set(ids)):
        try:
            with db.begin_nested():
                apply(record_id)
            succeeded.append(record_id)
        except BusinessException as exc:
            errors.append({"id": record_id, "reason": exc.message})
        except Exception as exc:
            logger.error("批量操作未完成 action=%s id=%s error=%s", action, record_id, type(exc).__name__)
            errors.append({"id": record_id, "reason": f"{action}失败，请稍后重试"})
    return succeeded, errors
