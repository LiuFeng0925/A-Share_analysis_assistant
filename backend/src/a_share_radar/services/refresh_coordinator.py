import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from a_share_radar.domain.cache_state import BarSeriesKey, RefreshPriority

logger = logging.getLogger(__name__)
RefreshOperation = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class RefreshKey:
    kind: str
    market: str
    code: str
    period: str
    adjustment: str
    range_name: str = ""


@dataclass(slots=True)
class _PendingRefresh:
    priority: RefreshPriority
    generation: int
    operation: RefreshOperation
    started: bool = False


class RefreshCoordinator:
    def __init__(self, worker_count: int) -> None:
        if worker_count < 1:
            raise ValueError("刷新协程数量必须大于零")
        self.worker_count = worker_count
        self._queue: asyncio.PriorityQueue[
            tuple[int, int, int, RefreshKey | None]
        ] = (
            asyncio.PriorityQueue()
        )
        self._pending: dict[RefreshKey, _PendingRefresh] = {}
        self._workers: list[asyncio.Task[None]] = []
        self._sequence = 0
        self._started = False
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._closed:
            raise RuntimeError("刷新协调器已关闭")
        if self._started:
            return
        self._started = True
        self._workers = [
            asyncio.create_task(self._worker(), name=f"bar-refresh-{index}")
            for index in range(self.worker_count)
        ]

    async def submit(
        self,
        key: RefreshKey,
        priority: RefreshPriority,
        operation: RefreshOperation,
    ) -> bool:
        if self._closed:
            raise RuntimeError("刷新协调器已关闭")
        if not self._started:
            raise RuntimeError("刷新协调器尚未启动")
        pending = self._pending.get(key)
        if pending is not None:
            if not pending.started and priority < pending.priority:
                pending.priority = priority
                pending.generation += 1
                pending.operation = operation
                self._enqueue(key, pending)
            return False
        pending = _PendingRefresh(priority, 0, operation)
        self._pending[key] = pending
        self._enqueue(key, pending)
        return True

    def _enqueue(self, key: RefreshKey, pending: _PendingRefresh) -> None:
        self._sequence += 1
        self._queue.put_nowait((int(pending.priority), self._sequence, pending.generation, key))

    async def join(self) -> None:
        await self._queue.join()

    async def close(self) -> None:
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(
                self._shutdown(), name="bar-refresh-shutdown"
            )
        await asyncio.shield(self._close_task)

    async def _shutdown(self) -> None:
        if not self._started:
            return
        live_workers = [worker for worker in self._workers if not worker.done()]
        for _ in live_workers:
            self._sequence += 1
            self._queue.put_nowait((2**31 - 1, self._sequence, 0, None))
        await asyncio.gather(*self._workers, return_exceptions=True)
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._queue.task_done()
        self._pending.clear()
        await self._queue.join()
        self._workers.clear()

    async def _worker(self) -> None:
        while True:
            _, _, generation, key = await self._queue.get()
            try:
                if key is None:
                    return
                pending = self._pending.get(key)
                if pending is None or generation != pending.generation:
                    continue
                if self._closed and not pending.started:
                    self._pending.pop(key, None)
                    continue
                pending.started = True
                try:
                    await pending.operation()
                except asyncio.CancelledError:
                    current = asyncio.current_task()
                    if current is not None and current.cancelling():
                        raise
                    logger.warning("后台刷新任务被业务逻辑取消：%s", key)
                except Exception:
                    logger.exception("后台刷新任务失败：%s", key)
                finally:
                    if self._pending.get(key) is pending:
                        self._pending.pop(key, None)
            finally:
                self._queue.task_done()


class ActiveSeriesRegistry:
    def __init__(self) -> None:
        self._last_seen: dict[BarSeriesKey, datetime] = {}

    def touch(self, key: BarSeriesKey, at: datetime) -> None:
        self._last_seen[key] = at

    def list_active(
        self,
        at: datetime,
        ttl: timedelta = timedelta(minutes=5),
    ) -> tuple[BarSeriesKey, ...]:
        cutoff = at - ttl
        expired = [key for key, last_seen in self._last_seen.items() if last_seen < cutoff]
        for key in expired:
            self._last_seen.pop(key, None)
        active = list(self._last_seen)
        return tuple(
            sorted(
                active,
                key=lambda key: (
                    key.market.value,
                    key.code,
                    key.period,
                    key.adjustment,
                ),
            )
        )
