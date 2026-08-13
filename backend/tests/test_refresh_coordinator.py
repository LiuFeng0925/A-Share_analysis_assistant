import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.cache_state import BarSeriesKey, RefreshPriority
from a_share_radar.domain.models import Market
from a_share_radar.services.refresh_coordinator import (
    ActiveSeriesRegistry,
    RefreshCoordinator,
    RefreshKey,
)

TZ = ZoneInfo("Asia/Shanghai")


def _key(code: str = "600519") -> RefreshKey:
    return RefreshKey("bars", "SH", code, "30m", "qfq")


async def test_same_refresh_key_runs_once_and_promotes_priority():
    coordinator = RefreshCoordinator(worker_count=1)
    blocker = asyncio.Event()
    calls: list[str] = []

    async def record(value: str) -> None:
        calls.append(value)
        await blocker.wait()

    await coordinator.start()
    await coordinator.submit(
        _key(), RefreshPriority.HISTORY_BACKFILL, lambda: record("低优先级")
    )
    accepted = await coordinator.submit(
        _key(), RefreshPriority.ACTIVE_DETAIL, lambda: record("执行")
    )
    blocker.set()
    await coordinator.join()
    await coordinator.close()

    assert accepted is False
    assert calls == ["执行"]


async def test_active_detail_runs_before_history_backfill():
    coordinator = RefreshCoordinator(worker_count=1)
    calls: list[str] = []

    async def record(value: str) -> None:
        calls.append(value)

    await coordinator.start()
    await coordinator.submit(
        _key("600519"),
        RefreshPriority.HISTORY_BACKFILL,
        lambda: record("回补"),
    )
    await coordinator.submit(
        _key("000001"),
        RefreshPriority.ACTIVE_DETAIL,
        lambda: record("详情"),
    )
    await coordinator.join()
    await coordinator.close()

    assert calls == ["详情", "回补"]


async def test_different_keys_respect_worker_count():
    coordinator = RefreshCoordinator(worker_count=2)
    release = asyncio.Event()
    two_started = asyncio.Event()
    running = 0
    maximum_running = 0

    async def record() -> None:
        nonlocal running, maximum_running
        running += 1
        maximum_running = max(maximum_running, running)
        if running == 2:
            two_started.set()
        await release.wait()
        running -= 1

    await coordinator.start()
    for code in ("600519", "000001", "300750"):
        await coordinator.submit(_key(code), RefreshPriority.ACTIVE_DETAIL, record)
    await asyncio.wait_for(two_started.wait(), timeout=1)
    await asyncio.sleep(0)

    assert maximum_running == 2

    release.set()
    await coordinator.join()
    await coordinator.close()


async def test_close_cancels_started_task_and_drops_unstarted_task():
    coordinator = RefreshCoordinator(worker_count=1)
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def active() -> None:
        calls.append("已开始")
        started.set()
        await release.wait()

    async def pending() -> None:
        calls.append("未开始")

    await coordinator.start()
    await coordinator.submit(_key("600519"), RefreshPriority.ACTIVE_DETAIL, active)
    await coordinator.submit(_key("000001"), RefreshPriority.HISTORY_BACKFILL, pending)
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.wait_for(coordinator.close(), timeout=0.1)

    assert calls == ["已开始"]
    with pytest.raises(RuntimeError, match="关闭"):
        await coordinator.submit(_key("300750"), RefreshPriority.ACTIVE_DETAIL, pending)


async def test_close_cancels_running_operations_and_drops_pending_tasks():
    coordinator = RefreshCoordinator(worker_count=2)
    two_started = asyncio.Event()
    cancelled = 0
    calls: list[str] = []

    async def hangs() -> None:
        nonlocal cancelled
        calls.append("已开始")
        if calls.count("已开始") == 2:
            two_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled += 1

    async def pending() -> None:
        calls.append("未开始")

    await coordinator.start()
    await coordinator.submit(_key("600519"), RefreshPriority.HISTORY_BACKFILL, hangs)
    await coordinator.submit(_key("000001"), RefreshPriority.HISTORY_BACKFILL, hangs)
    await coordinator.submit(_key("300750"), RefreshPriority.HISTORY_BACKFILL, pending)
    await asyncio.wait_for(two_started.wait(), timeout=0.1)

    await asyncio.wait_for(coordinator.close(), timeout=0.1)

    assert cancelled == 2
    assert calls == ["已开始", "已开始"]
    assert coordinator._workers == []
    assert coordinator._pending == {}
    assert coordinator._queue.empty()


async def test_concurrent_close_callers_share_the_same_fast_shutdown():
    coordinator = RefreshCoordinator(worker_count=1)
    started = asyncio.Event()

    async def active() -> None:
        started.set()
        await asyncio.Event().wait()

    await coordinator.start()
    await coordinator.submit(_key(), RefreshPriority.ACTIVE_DETAIL, active)
    await asyncio.wait_for(started.wait(), timeout=1)
    first = asyncio.create_task(coordinator.close())
    await asyncio.sleep(0)
    second = asyncio.create_task(coordinator.close())

    await asyncio.wait_for(asyncio.gather(first, second), timeout=0.1)

    assert coordinator._close_task is not None
    assert coordinator._close_task.done()


async def test_failed_key_can_be_submitted_again():
    coordinator = RefreshCoordinator(worker_count=1)
    attempts = 0

    async def fail_once() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("模拟失败")

    await coordinator.start()
    assert await coordinator.submit(_key(), RefreshPriority.ACTIVE_DETAIL, fail_once)
    await coordinator.join()
    assert await coordinator.submit(_key(), RefreshPriority.ACTIVE_DETAIL, fail_once)
    await coordinator.join()
    await coordinator.close()

    assert attempts == 2


async def test_cancelled_operation_does_not_stop_worker_and_key_can_be_retried():
    coordinator = RefreshCoordinator(worker_count=1)
    calls: list[str] = []

    async def cancelled() -> None:
        calls.append("取消")
        raise asyncio.CancelledError

    async def succeeds(value: str) -> None:
        calls.append(value)

    await coordinator.start()
    await coordinator.submit(_key("600519"), RefreshPriority.ACTIVE_DETAIL, cancelled)
    await coordinator.submit(
        _key("000001"),
        RefreshPriority.DETAIL_PREFETCH,
        lambda: succeeds("后续"),
    )
    await asyncio.wait_for(coordinator.join(), timeout=1)
    assert await coordinator.submit(
        _key("600519"),
        RefreshPriority.ACTIVE_DETAIL,
        lambda: succeeds("重提"),
    )
    await asyncio.wait_for(coordinator.join(), timeout=1)
    await asyncio.wait_for(coordinator.close(), timeout=1)

    assert calls == ["取消", "后续", "重提"]


async def test_external_worker_cancellation_is_not_swallowed_as_business_cancellation():
    coordinator = RefreshCoordinator(worker_count=1)
    started = asyncio.Event()
    wait_forever = asyncio.Event()

    async def active() -> None:
        started.set()
        await wait_forever.wait()

    await coordinator.start()
    await coordinator.submit(_key(), RefreshPriority.ACTIVE_DETAIL, active)
    await asyncio.wait_for(started.wait(), timeout=1)
    worker = coordinator._workers[0]
    worker.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(asyncio.shield(worker), timeout=0.1)
    await asyncio.wait_for(coordinator.close(), timeout=0.1)


async def test_close_finishes_if_worker_is_cancelled_after_shutdown_starts():
    coordinator = RefreshCoordinator(worker_count=1)
    started = asyncio.Event()
    wait_forever = asyncio.Event()

    async def active() -> None:
        started.set()
        await wait_forever.wait()

    await coordinator.start()
    await coordinator.submit(_key(), RefreshPriority.ACTIVE_DETAIL, active)
    await asyncio.wait_for(started.wait(), timeout=1)
    worker = coordinator._workers[0]
    closing = asyncio.create_task(coordinator.close())
    await asyncio.sleep(0)
    worker.cancel()
    await asyncio.gather(worker, return_exceptions=True)

    await asyncio.wait_for(closing, timeout=0.1)


def test_active_series_registry_returns_only_keys_within_ttl():
    registry = ActiveSeriesRegistry()
    now = datetime(2026, 8, 11, 10, 0, tzinfo=TZ)
    expired = BarSeriesKey(Market.SH, "600519", "30m", "qfq")
    active = BarSeriesKey(Market.SZ, "000001", "1d", "qfq")
    registry.touch(expired, now - timedelta(minutes=5, seconds=1))
    registry.touch(active, now - timedelta(minutes=5))

    assert registry.list_active(now) == (active,)
    assert expired not in registry._last_seen
