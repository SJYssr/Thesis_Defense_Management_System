"""Agent 执行轨迹: 优先共享 Redis 环形列表, Redis 不可用时自动降级为进程内环形缓冲.

单测直接构造 AgentTrace(keep=...) 时默认不连 Redis(use_redis=False), 保证测试隔离与速度;
全局单例 agent_trace 默认启用 Redis 共享(use_redis=True), 多 uvicorn worker 下轨迹可互通。
"""
from __future__ import annotations

import json
import threading
from collections import deque
from collections.abc import Iterable
from datetime import datetime

from app.core.config import settings

REDIS_TRACE_KEY = "ai:agent:traces"


class AgentTrace:
    """最近 N 次 Super-Agent / Agent-RAG 问答的轨迹快照(线程安全, 有界)."""

    def __init__(self, keep: int | None = None, *, use_redis: bool = False) -> None:
        self._lock = threading.Lock()
        self._use_redis = use_redis
        # 显式传入的 keep 必须一直生效; 只有 None 才跟随 settings(支持配置热改/测试 patch)
        self._explicit_keep = None if keep is None else self._resolve_keep(keep)
        self._items: deque[dict] = deque(maxlen=self._resolve_keep(keep))

    @staticmethod
    def _resolve_keep(keep: int | None) -> int:
        value = keep if keep is not None else getattr(settings, "agent_trace_keep", 50)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 50
        return max(1, value)

    def _keep_limit(self) -> int:
        return self._explicit_keep if self._explicit_keep is not None else self._resolve_keep(None)

    def _current(self) -> deque[dict]:
        keep = self._keep_limit()
        if self._items.maxlen != keep:  # 配置热改(或测试 patch)后重建, 保留最新的部分
            self._items = deque(list(self._items)[-keep:], maxlen=keep)
        return self._items

    def _redis_push(self, entry: dict, keep: int) -> None:
        if not self._use_redis:
            return
        try:
            from app.db.redis import redis_client

            pipe = redis_client.pipeline(transaction=True)
            pipe.rpush(REDIS_TRACE_KEY, json.dumps(entry, ensure_ascii=False))
            pipe.ltrim(REDIS_TRACE_KEY, -keep, -1)
            pipe.execute()
        except Exception:  # noqa: BLE001 — Redis 不可用时无缝回落进程内缓冲
            pass

    def _redis_snapshot(self) -> list[dict] | None:
        if not self._use_redis:
            return None
        try:
            from app.db.redis import redis_client

            raw = redis_client.lrange(REDIS_TRACE_KEY, -self._keep_limit(), -1)
            if not raw:
                return None
            out: list[dict] = []
            for item in raw:
                try:
                    data = json.loads(item.decode("utf-8") if isinstance(item, bytes) else item)
                    if isinstance(data, dict):
                        out.append(data)
                except Exception:  # noqa: BLE001
                    continue
            return out
        except Exception:  # noqa: BLE001
            return None

    def _redis_clear(self) -> None:
        if not self._use_redis:
            return
        try:
            from app.db.redis import redis_client

            redis_client.delete(REDIS_TRACE_KEY)
        except Exception:  # noqa: BLE001
            pass

    @property
    def backend_scope(self) -> str:
        if self._use_redis:
            try:
                from app.db.redis import redis_available

                if redis_available():
                    return "redis-shared-ring-buffer"
            except Exception:  # noqa: BLE001
                pass
        return "process-local-ring-buffer"

    def record(self, *, query: str, student_id: int | None, steps: int, elapsed_ms: int,
               tool_calls: Iterable[str] = (), status: str = "SUCCESS",
               degraded: bool = False, forced: str = "", sources: int = 0,
               role: str = "STUDENT", specialist: str = "agent_rag",
               user_id: int | None = None) -> dict:
        entry = {
            "query": (query or "")[:200],
            "role": role,
            "specialist": specialist,
            "user_id": user_id,
            "student_id": student_id,
            "steps": int(steps),
            "elapsed_ms": int(elapsed_ms),
            "tool_calls": list(tool_calls),
            "status": status,
            "degraded": bool(degraded),
            "forced": forced or "",
            "sources": int(sources),
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        keep = self._keep_limit()
        with self._lock:
            self._current().append(entry)
        self._redis_push(entry, keep)
        return entry

    def snapshot(self) -> list[dict]:
        shared = self._redis_snapshot()
        if shared is not None:
            return shared
        with self._lock:
            return list(self._current())

    def recent(self, n: int = 10) -> list[dict]:
        try:
            limit = max(0, int(n))
        except (TypeError, ValueError):
            limit = 10
        if not limit:
            return []
        shared = self._redis_snapshot()
        if shared is not None:
            return shared[-limit:]
        with self._lock:
            items = list(self._current())
        return items[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._current().clear()
        self._redis_clear()


agent_trace = AgentTrace(use_redis=True)
