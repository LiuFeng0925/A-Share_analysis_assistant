import asyncio
import threading
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

from a_share_radar.domain.cache_state import BarSeriesKey, RefreshPriority, RefreshStatus
from a_share_radar.domain.indicators import BandQuality, KdjQuality, KdjSignal, MacdQuality
from a_share_radar.domain.models import Bar, Market, QualityStatus, QuoteSnapshot, Stock
from a_share_radar.services.indicator_service import (
    DMI_ALGORITHM_VERSION,
    MACD_DIVERGENCE_ALGORITHM_VERSION,
    IndicatorService,
)
from a_share_radar.services.refresh_coordinator import RefreshCoordinator, RefreshKey
from a_share_radar.storage.repository import BarIngestionAudit

TZ = ZoneInfo("Asia/Shanghai")


def daily_bar(index: int, close_price: float) -> Bar:
    bar_time = datetime.combine(date(2026, 6, 1) + timedelta(days=index), time(15, 0), tzinfo=TZ)
    return Bar(
        code="600519",
        market=Market.SH,
        period="1d",
        adjustment="qfq",
        bar_time=bar_time,
        open_price=close_price,
        high_price=close_price,
        low_price=close_price,
        close_price=close_price,
        volume=1_000_000,
        amount=close_price * 1_000_000,
        source="fixture",
        is_complete=True,
        acquired_at=bar_time,
        quality_status=QualityStatus.OK,
    )


def five_minute_bar(index: int, close_price: float) -> Bar:
    bar_time = datetime(2026, 7, 11, 9, 30, tzinfo=TZ) + timedelta(minutes=5 * index)
    return Bar(
        code="600519",
        market=Market.SH,
        period="5m",
        adjustment="qfq",
        bar_time=bar_time,
        open_price=close_price,
        high_price=close_price,
        low_price=close_price,
        close_price=close_price,
        volume=100_000,
        amount=close_price * 100_000,
        source="fixture",
        is_complete=True,
        acquired_at=bar_time,
        quality_status=QualityStatus.OK,
    )


def thirty_minute_bar(index: int, close_price: float) -> Bar:
    item = five_minute_bar(index, close_price)
    end_labels = (
        time(10, 0),
        time(10, 30),
        time(11, 0),
        time(11, 30),
        time(13, 30),
        time(14, 0),
        time(14, 30),
        time(15, 0),
    )
    trade_date = date(2026, 7, 9) + timedelta(days=index // len(end_labels))
    bar_time = datetime.combine(
        trade_date,
        end_labels[index % len(end_labels)],
        tzinfo=TZ,
    )
    return replace(
        item,
        period="30m",
        bar_time=bar_time,
        acquired_at=bar_time,
    )


def quote_snapshot(captured_at: datetime, latest_price: float) -> QuoteSnapshot:
    return QuoteSnapshot(
        code="600519",
        market=Market.SH,
        name="贵州茅台",
        captured_at=captured_at,
        latest_price=latest_price,
        change_percent=20.0,
        change_amount=2.0,
        open_price=10.0,
        high_price=latest_price,
        low_price=10.0,
        previous_close=10.0,
        volume=2_000_000,
        amount=latest_price * 2_000_000,
        turnover_rate=1.0,
        total_market_cap=100_000_000.0,
        source="fixture",
        quality_status=QualityStatus.PARTIAL,
    )


class RecordingBarService:
    def __init__(
        self,
        repository,
        bars: list[Bar],
        audit: BarIngestionAudit | None = None,
    ):
        self.repository = repository
        self.bars = bars
        self.audit = audit
        self.calls: list[tuple[Market, str, str, str, str]] = []

    async def get_bars(
        self,
        market: Market,
        code: str,
        period: str,
        range_name: str,
        adjustment: str,
        now: datetime,
    ) -> list[Bar]:
        self.calls.append((market, code, period, range_name, adjustment))
        matching = [
            bar
            for bar in self.bars
            if bar.market == market
            and bar.code == code
            and bar.period == period
            and bar.adjustment == adjustment
        ]
        self.repository.upsert_bars(matching)
        return matching

    async def latest_ingestion(
        self, market: Market, code: str, period: str, adjustment: str
    ) -> BarIngestionAudit | None:
        return self.audit


async def test_get_cached_bundle_never_fetches_bars_or_recalculates(
    repository, monkeypatch
):
    key = BarSeriesKey(Market.SH, "600519", "30m", "qfq")
    bar_service = AsyncMock()
    service = IndicatorService(repository, bar_service)
    calculate = Mock(side_effect=AssertionError("读取路径不应计算"))
    monkeypatch.setattr(service, "_calculate_bundle", calculate, raising=False)

    bundle = await service.get_cached_bundle(key)

    assert bundle is None
    bar_service.get_bars.assert_not_awaited()
    calculate.assert_not_called()


async def test_same_bar_version_submits_one_indicator_bundle_task(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 10, 0, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    key = BarSeriesKey(stock.market, stock.code, "30m", "qfq")
    coordinator = RefreshCoordinator(worker_count=1)
    service = IndicatorService(repository, coordinator=coordinator)
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[int] = []

    async def refresh_once(*args, source_bar_version: int, **kwargs):
        calls.append(source_bar_version)
        started.set()
        await release.wait()

    monkeypatch.setattr(service, "refresh_bundle", refresh_once, raising=False)
    try:
        first, second = await asyncio.gather(
            service.request_bundle_refresh(
                stock,
                now,
                key,
                source_bar_version=7,
                priority=RefreshPriority.ACTIVE_DETAIL,
            ),
            service.request_bundle_refresh(
                stock,
                now,
                key,
                source_bar_version=7,
                priority=RefreshPriority.ACTIVE_DETAIL,
            ),
        )
        await started.wait()

        assert sorted((first, second)) == [False, True]
        assert calls == [7]
    finally:
        release.set()
        await coordinator.join()
        await coordinator.close()


async def test_queued_prefetch_bundle_is_promoted_for_active_detail_without_duplicate_compute(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 10, 0, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    key = BarSeriesKey(stock.market, stock.code, "30m", "qfq")
    refresh_key = RefreshKey("indicators", "SH", "600519", "30m", "qfq")
    blocker_key = RefreshKey("blocker", "SH", "000001", "30m", "qfq")
    coordinator = RefreshCoordinator(worker_count=1)
    service = IndicatorService(repository, coordinator=coordinator)
    blocker_started = asyncio.Event()
    release_blocker = asyncio.Event()
    calculations: list[int] = []

    async def blocker():
        blocker_started.set()
        await release_blocker.wait()

    async def refresh_once(*args, source_bar_version: int, **kwargs):
        calculations.append(source_bar_version)

    monkeypatch.setattr(service, "refresh_bundle", refresh_once, raising=False)
    await coordinator.start()
    await coordinator.submit(blocker_key, RefreshPriority.ACTIVE_DETAIL, blocker)
    await blocker_started.wait()
    try:
        first = await service.request_bundle_refresh(
            stock,
            now,
            key,
            source_bar_version=7,
            priority=RefreshPriority.DETAIL_PREFETCH,
        )
        assert first is True
        assert coordinator._pending[refresh_key].priority is RefreshPriority.DETAIL_PREFETCH

        second = await service.request_bundle_refresh(
            stock,
            now,
            key,
            source_bar_version=7,
            priority=RefreshPriority.ACTIVE_DETAIL,
        )

        assert second is False
        assert coordinator._pending[refresh_key].priority is RefreshPriority.ACTIVE_DETAIL
    finally:
        release_blocker.set()
        await coordinator.join()
        await coordinator.close()

    assert calculations == [7]


async def test_legacy_and_market_refreshes_wait_for_one_shared_bundle_task(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    coordinator = RefreshCoordinator(worker_count=2)
    service = IndicatorService(repository, coordinator=coordinator)
    original_get_bars = repository.get_bars
    first_read_started = threading.Event()
    release_read = threading.Event()
    get_bars_calls = 0

    def blocking_get_bars(*args, **kwargs):
        nonlocal get_bars_calls
        get_bars_calls += 1
        first_read_started.set()
        assert release_read.wait(timeout=5)
        return original_get_bars(*args, **kwargs)

    monkeypatch.setattr(repository, "get_bars", blocking_get_bars)
    refreshes = [
        service.refresh_stock_macd(stock, now, market_open=True),
        service.refresh_stock_kdj(stock, now, market_open=True),
        service.refresh_stock_boll(stock, now, market_open=True),
        service.refresh_stock_bbiboll(stock, now, market_open=True),
        service.refresh_stock_psy(stock, now, market_open=True),
        service.refresh_stock_dmi(stock, now, market_open=True),
        service.refresh_market_indicators(now, market_open=True),
        service.request_bundle_refresh(stock, now, key, source_bar_version=1),
    ]
    task = asyncio.gather(*refreshes)
    try:
        assert await asyncio.to_thread(first_read_started.wait, 5)
        await asyncio.sleep(0.05)
        assert get_bars_calls == 1
        release_read.set()
        await task
        assert get_bars_calls == 1
    finally:
        release_read.set()
        if not task.done():
            await task
        await coordinator.close()


async def test_version_upgrade_during_freshness_check_waits_for_latest_refresh(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    coordinator = RefreshCoordinator(worker_count=2)
    service = IndicatorService(repository, coordinator=coordinator)
    await service.refresh_bundle(stock, now, key, source_bar_version=1)
    old_state = repository.get_indicator_bundle_state(key)
    assert old_state is not None
    repository.upsert_bars(
        [
            replace(
                bars[60],
                close_price=bars[60].close_price + 5,
                high_price=bars[60].high_price + 5,
                acquired_at=now + timedelta(minutes=1),
            )
        ]
    )
    assert repository.get_bar_series_state(key).bar_version == 2

    original_get_state = repository.get_indicator_bundle_state
    freshness_started = threading.Event()
    release_freshness = threading.Event()
    freshness_blocked = False

    def blocking_old_state(request_key):
        nonlocal freshness_blocked
        if request_key == key and not freshness_blocked:
            freshness_blocked = True
            freshness_started.set()
            assert release_freshness.wait(timeout=5)
            return old_state
        return original_get_state(request_key)

    original_get_bars = repository.get_bars
    calculation_started = threading.Event()
    release_calculation = threading.Event()

    def blocking_get_bars(*args, **kwargs):
        calculation_started.set()
        assert release_calculation.wait(timeout=5)
        return original_get_bars(*args, **kwargs)

    waiter_joined = asyncio.Event()
    original_wait = service._wait_for_bundle_refresh

    async def recording_wait(shared):
        waiter_joined.set()
        await original_wait(shared)

    monkeypatch.setattr(repository, "get_indicator_bundle_state", blocking_old_state)
    monkeypatch.setattr(repository, "get_bars", blocking_get_bars)
    monkeypatch.setattr(service, "_wait_for_bundle_refresh", recording_wait)
    owner = asyncio.create_task(
        service.request_bundle_refresh(stock, now, key, source_bar_version=1)
    )
    waiter = None
    try:
        assert await asyncio.to_thread(freshness_started.wait, 5)
        waiter = asyncio.create_task(
            service.refresh_stock_macd(
                stock,
                now + timedelta(minutes=1),
                market_open=True,
            )
        )
        await asyncio.wait_for(waiter_joined.wait(), timeout=5)
        release_freshness.set()
        assert await asyncio.to_thread(calculation_started.wait, 5)
        await owner
        await asyncio.sleep(0.05)

        assert not waiter.done(), "v2 等待者不能被 v1 的旧鲜度结果提前唤醒"
    finally:
        release_freshness.set()
        release_calculation.set()
        tasks = [owner, *([waiter] if waiter is not None else [])]
        await asyncio.gather(*tasks, return_exceptions=True)
        await coordinator.join()
        await coordinator.close()


async def test_third_caller_during_version_upgrade_joins_one_refresh(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    coordinator = RefreshCoordinator(worker_count=2)
    service = IndicatorService(repository, coordinator=coordinator)
    await service.refresh_bundle(stock, now, key, source_bar_version=1)
    old_state = repository.get_indicator_bundle_state(key)
    assert old_state is not None
    repository.upsert_bars(
        [
            replace(
                bars[60],
                close_price=bars[60].close_price + 5,
                high_price=bars[60].high_price + 5,
                acquired_at=now + timedelta(minutes=1),
            )
        ]
    )
    assert repository.get_bar_series_state(key).bar_version == 2

    original_get_state = repository.get_indicator_bundle_state
    freshness_started = threading.Event()
    release_freshness = threading.Event()
    freshness_blocked = False

    def blocking_old_state(request_key):
        nonlocal freshness_blocked
        if request_key == key and not freshness_blocked:
            freshness_blocked = True
            freshness_started.set()
            assert release_freshness.wait(timeout=5)
            return old_state
        return original_get_state(request_key)

    original_get_bars = repository.get_bars
    calculation_started = threading.Event()
    release_calculation = threading.Event()
    get_bars_calls = 0

    def blocking_get_bars(*args, **kwargs):
        nonlocal get_bars_calls
        get_bars_calls += 1
        calculation_started.set()
        assert release_calculation.wait(timeout=5)
        return original_get_bars(*args, **kwargs)

    waiters_joined = [asyncio.Event(), asyncio.Event()]
    original_wait = service._wait_for_bundle_refresh
    wait_count = 0

    async def recording_wait(shared):
        nonlocal wait_count
        index = wait_count
        wait_count += 1
        waiters_joined[index].set()
        await original_wait(shared)

    monkeypatch.setattr(repository, "get_indicator_bundle_state", blocking_old_state)
    monkeypatch.setattr(repository, "get_bars", blocking_get_bars)
    monkeypatch.setattr(service, "_wait_for_bundle_refresh", recording_wait)
    owner = asyncio.create_task(
        service.request_bundle_refresh(stock, now, key, source_bar_version=1)
    )
    second = None
    third = None
    try:
        assert await asyncio.to_thread(freshness_started.wait, 5)
        second = asyncio.create_task(
            service.refresh_stock_macd(
                stock,
                now + timedelta(minutes=1),
                market_open=True,
            )
        )
        await asyncio.wait_for(waiters_joined[0].wait(), timeout=5)
        release_freshness.set()
        assert await asyncio.to_thread(calculation_started.wait, 5)
        await owner
        third = asyncio.create_task(
            service.refresh_stock_kdj(
                stock,
                now + timedelta(minutes=2),
                market_open=True,
            )
        )
        await asyncio.wait_for(waiters_joined[1].wait(), timeout=5)
        release_calculation.set()
        done, pending = await asyncio.wait({second, third}, timeout=0.5)

        assert not pending, "第三个调用者应随同一个 v2 刷新完成，不能永久等待"
        assert len(done) == 2
        assert get_bars_calls == 1
    finally:
        release_freshness.set()
        release_calculation.set()
        tasks = [
            owner,
            *([second] if second is not None else []),
            *([third] if third is not None else []),
        ]
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await coordinator.join()
        await coordinator.close()


async def test_get_cached_bundle_uses_one_repository_snapshot_call(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 15, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    service = IndicatorService(repository)
    await service.refresh_bundle(stock, now, key, source_bar_version=1)

    def fail_split_state_read(*args, **kwargs):
        raise AssertionError("集合读取不应单独读状态")

    monkeypatch.setattr(
        repository,
        "get_indicator_bundle_state",
        fail_split_state_read,
    )

    bundle = await service.get_cached_bundle(key)

    assert bundle is not None
    assert bundle.state.source_bar_version == 1


async def test_refresh_bundle_reads_bars_once_and_calculates_off_event_loop(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 15, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    bar_state = repository.get_bar_series_state(key)
    assert bar_state is not None
    service = IndicatorService(repository)
    original_get_bars = repository.get_bars
    get_bars_calls = 0
    event_loop_thread = threading.get_ident()
    calculation_threads: list[int] = []

    def recording_get_bars(*args, **kwargs):
        nonlocal get_bars_calls
        get_bars_calls += 1
        return original_get_bars(*args, **kwargs)

    original_calculate = service._calculate_bundle if hasattr(service, "_calculate_bundle") else None

    def recording_calculate(*args, **kwargs):
        calculation_threads.append(threading.get_ident())
        assert original_calculate is not None
        return original_calculate(*args, **kwargs)

    monkeypatch.setattr(repository, "get_bars", recording_get_bars)
    monkeypatch.setattr(service, "_calculate_bundle", recording_calculate, raising=False)

    bundle = await service.refresh_bundle(
        stock,
        now,
        key,
        source_bar_version=bar_state.bar_version,
    )

    assert get_bars_calls == 1
    assert calculation_threads and calculation_threads[0] != event_loop_thread
    assert all(
        calculation is not None
        for calculation in (
            bundle.macd,
            bundle.kdj,
            bundle.boll,
            bundle.bbiboll,
            bundle.psy,
            bundle.dmi,
        )
    )
    assert bundle.state.source_bar_version == bar_state.bar_version
    assert bundle.state.refresh_status is RefreshStatus.FRESH


async def test_refreshing_bundle_keeps_previous_calculations_readable(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    service = IndicatorService(repository)
    first = await service.refresh_bundle(stock, now, key, source_bar_version=1)
    changed = replace(
        bars[-1],
        close_price=bars[-1].close_price + 5,
        high_price=bars[-1].high_price + 5,
        acquired_at=now + timedelta(minutes=1),
    )
    repository.upsert_bars([changed])
    started = threading.Event()
    release = threading.Event()
    original_calculate = service._calculate_bundle

    def blocked_calculate(*args, **kwargs):
        started.set()
        assert release.wait(timeout=5)
        return original_calculate(*args, **kwargs)

    monkeypatch.setattr(service, "_calculate_bundle", blocked_calculate)
    task = asyncio.create_task(
        service.refresh_bundle(
            stock,
            now + timedelta(minutes=1),
            key,
            source_bar_version=2,
        )
    )
    assert await asyncio.to_thread(started.wait, 5)

    cached_during_refresh = await service.get_cached_bundle(key)

    assert cached_during_refresh is not None
    assert cached_during_refresh.macd == first.macd
    assert cached_during_refresh.state.source_bar_version == 1
    assert cached_during_refresh.state.refresh_status is RefreshStatus.REFRESHING
    release.set()
    refreshed = await task
    assert refreshed.state.source_bar_version == 2
    assert refreshed.state.refresh_status is RefreshStatus.FRESH


async def test_one_indicator_failure_preserves_previous_item_and_commits_other_five(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    service = IndicatorService(repository)
    first = await service.refresh_bundle(stock, now, key, source_bar_version=1)
    changed = replace(
        bars[-1],
        close_price=bars[-1].close_price + 5,
        high_price=bars[-1].high_price + 5,
        acquired_at=now + timedelta(minutes=1),
    )
    repository.upsert_bars([changed])

    def fail_kdj(*args, **kwargs):
        raise RuntimeError("KDJ 故障")

    monkeypatch.setattr(
        "a_share_radar.services.indicator_service.calculate_kdj_series",
        fail_kdj,
    )
    partial = await service.refresh_bundle(
        stock,
        now + timedelta(minutes=1),
        key,
        source_bar_version=2,
    )

    assert partial.state.refresh_status is RefreshStatus.FAILED
    assert partial.state.source_bar_version == 1
    assert partial.kdj == first.kdj
    assert partial.macd != first.macd
    assert all(
        calculation is not None
        for calculation in (
            partial.macd,
            partial.boll,
            partial.bbiboll,
            partial.psy,
            partial.dmi,
        )
    )


async def test_new_bar_version_arriving_during_task_is_recalculated_after_old_work(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    coordinator = RefreshCoordinator(worker_count=1)
    service = IndicatorService(repository, coordinator=coordinator)
    started = threading.Event()
    release = threading.Event()
    original_calculate = service._calculate_bundle
    calculation_count = 0

    def block_first_calculation(*args, **kwargs):
        nonlocal calculation_count
        calculation_count += 1
        if calculation_count == 1:
            started.set()
            assert release.wait(timeout=5)
        return original_calculate(*args, **kwargs)

    monkeypatch.setattr(service, "_calculate_bundle", block_first_calculation)
    try:
        assert await service.request_bundle_refresh(
            stock, now, key, source_bar_version=1
        )
        assert await asyncio.to_thread(started.wait, 5)
        changed = replace(
            bars[-1],
            close_price=bars[-1].close_price + 5,
            high_price=bars[-1].high_price + 5,
            acquired_at=now + timedelta(minutes=1),
        )
        repository.upsert_bars([changed])
        assert not await service.request_bundle_refresh(
            stock,
            now + timedelta(minutes=1),
            key,
            source_bar_version=2,
        )
        release.set()
        await coordinator.join()

        latest = await service.get_cached_bundle(key)
        assert latest is not None
        assert latest.state.source_bar_version == 2
        assert latest.state.refresh_status is RefreshStatus.FRESH
        assert latest.state.indicator_version == 1
        assert calculation_count == 2
    finally:
        release.set()
        await coordinator.close()


async def test_bar_version_change_between_service_check_and_commit_never_writes_old_bundle(
    repository, monkeypatch
):
    now = datetime(2026, 8, 11, 14, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(80)]
    repository.upsert_stocks([stock])
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    coordinator = RefreshCoordinator(worker_count=1)
    service = IndicatorService(repository, coordinator=coordinator)
    first = await service.refresh_bundle(stock, now, key, source_bar_version=1)
    version_two_bar = replace(
        bars[-1],
        close_price=bars[-1].close_price + 3,
        high_price=bars[-1].high_price + 3,
        acquired_at=now + timedelta(minutes=1),
    )
    repository.upsert_bars([version_two_bar])
    original_commit = repository.commit_indicator_bundle
    inserted_version_three = False

    def commit_after_new_bar(*args, **kwargs):
        nonlocal inserted_version_three
        if not inserted_version_three:
            inserted_version_three = True
            repository.upsert_bars(
                [
                    replace(
                        version_two_bar,
                        close_price=version_two_bar.close_price + 2,
                        high_price=version_two_bar.high_price + 2,
                        acquired_at=now + timedelta(minutes=2),
                    )
                ]
            )
        return original_commit(*args, **kwargs)

    monkeypatch.setattr(repository, "commit_indicator_bundle", commit_after_new_bar)
    try:
        stale_result = await service.refresh_bundle(
            stock,
            now + timedelta(minutes=1),
            key,
            source_bar_version=2,
        )
        await coordinator.join()
        latest = await service.get_cached_bundle(key)

        assert stale_result.state.source_bar_version == 1
        assert latest is not None
        assert latest.state.source_bar_version == 3
        assert latest.state.indicator_version == first.state.indicator_version
        assert latest.state.refresh_status is RefreshStatus.FRESH
    finally:
        await coordinator.close()


async def test_indicator_service_refreshes_stock_macd_from_daily_bars_and_latest_quote(repository):
    now = datetime(2026, 7, 11, 10, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({*(bar.bar_time.date() for bar in [daily_bar(i, 10.0) for i in range(40)]), now.date()})
    repository.upsert_bars([daily_bar(index, 10.0) for index in range(40)])
    repository.commit_snapshot_success(
        [quote_snapshot(now, 12.0)],
        started_at=now,
        source="fixture",
        market_time=now,
        expected_row_count=1,
        quality_status="partial",
    )
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None

    await IndicatorService(repository).refresh_stock_macd(stock, now, market_open=True)

    calculation = repository.get_macd(Market.SH, "600519")
    assert calculation is not None
    assert calculation.summary.signal_type == "golden_cross"
    assert calculation.summary.recent_signal_label == "盘中金叉"
    assert calculation.summary.is_intraday is True


async def test_indicator_service_refreshes_stock_macd_for_requested_period(repository):
    now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0) for index in range(40)]
    bars[-1] = replace(
        bars[-1],
        close_price=12.0,
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
    )
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None

    await IndicatorService(repository).refresh_stock_macd(
        stock,
        now,
        market_open=True,
        period="5m",
    )

    calculation = repository.get_macd(Market.SH, "600519", "5m")
    assert calculation is not None
    assert calculation.summary.period == "5m"
    assert calculation.summary.market_time == bars[-1].bar_time
    assert calculation.summary.quality == "partial"


async def test_indicator_service_get_stock_macd_only_reads_cached_calculation(
    repository,
):
    now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(40)]
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    await IndicatorService(repository).refresh_stock_macd(
        stock, now, market_open=True, period="5m"
    )

    calculation = await IndicatorService(repository, bar_service).get_stock_macd(
        stock,
        now,
        market_open=True,
        period="5m",
    )

    assert bar_service.calls == []
    assert calculation is not None
    assert calculation.summary.period == "5m"
    assert calculation.summary.quality is not MacdQuality.INSUFFICIENT
    assert calculation.summary.market_time == bars[-1].bar_time


async def test_indicator_service_get_stock_macd_keeps_stale_cached_minute_result(
    repository,
):
    first_now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    second_now = datetime(2026, 7, 11, 11, 33, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({first_now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(40)]
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    service = IndicatorService(repository)
    await service.refresh_stock_macd(stock, first_now, market_open=True, period="5m")

    refreshed_tail = replace(
        bars[-1],
        close_price=13.0,
        acquired_at=first_now + timedelta(minutes=1),
    )
    repository.upsert_bars([refreshed_tail])

    calculation = await service.get_stock_macd(
        stock,
        second_now,
        market_open=True,
        period="5m",
    )

    assert calculation is not None
    assert calculation.summary.calculated_at == first_now
    assert calculation.summary.market_time == bars[-1].bar_time


async def test_indicator_service_get_stock_macd_does_not_recalculate_for_new_quote(
    repository,
):
    first_now = datetime(2026, 7, 11, 10, 30, tzinfo=TZ)
    second_now = datetime(2026, 7, 11, 10, 32, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    bars = [daily_bar(index, 10.0) for index in range(40)]
    repository.replace_trading_days({*(bar.bar_time.date() for bar in bars), first_now.date()})
    repository.upsert_bars(bars)
    repository.commit_snapshot_success(
        [quote_snapshot(first_now, 12.0)],
        started_at=first_now,
        source="fixture",
        market_time=first_now,
        expected_row_count=1,
        quality_status="partial",
    )
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    service = IndicatorService(repository)

    await service.refresh_stock_macd(
        stock, first_now, market_open=True, period="1d"
    )
    repository.commit_snapshot_success(
        [quote_snapshot(first_now + timedelta(minutes=1), 12.5)],
        started_at=first_now + timedelta(minutes=1),
        source="fixture",
        market_time=first_now + timedelta(minutes=1),
        expected_row_count=1,
        quality_status="partial",
    )

    calculation = await service.get_stock_macd(
        stock,
        second_now,
        market_open=True,
        period="1d",
    )

    assert calculation is not None
    assert calculation.summary.calculated_at == first_now


async def test_indicator_service_refreshes_requested_period_kdj(repository):
    now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(12)]
    bars[-1] = replace(
        bars[-1],
        close_price=12.0,
        high_price=12.0,
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
    )
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    await IndicatorService(repository).refresh_stock_kdj(
        stock, now, market_open=True, period="5m"
    )

    calculation = await IndicatorService(repository, bar_service).get_stock_kdj(
        stock,
        now,
        market_open=True,
        period="5m",
    )

    assert bar_service.calls == []
    assert calculation is not None
    assert calculation.summary.period == "5m"
    assert calculation.summary.quality is KdjQuality.PARTIAL
    assert calculation.summary.market_time == bars[-1].bar_time


async def test_indicator_service_两类布林指标读取均不补K线(repository):
    now = datetime(2026, 7, 11, 15, 0, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(180)]
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    service = IndicatorService(repository, bar_service)
    await IndicatorService(repository).refresh_stock_boll(
        stock, now, market_open=True, period="5m"
    )
    await IndicatorService(repository).refresh_stock_bbiboll(
        stock, now, market_open=True, period="5m"
    )

    boll = await service.get_stock_boll(stock, now, market_open=True, period="5m")
    bbiboll = await service.get_stock_bbiboll(stock, now, market_open=True, period="5m")

    assert boll is not None
    assert bbiboll is not None
    assert boll.summary.quality is not BandQuality.INSUFFICIENT
    assert bbiboll.summary.quality is not BandQuality.INSUFFICIENT
    assert boll.summary.period == bbiboll.summary.period == "5m"
    assert bar_service.calls == []


async def test_indicator_service_refreshes_daily_kdj_from_latest_quote(repository):
    now = datetime(2026, 7, 11, 10, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    bars = [daily_bar(index, 10.0) for index in range(12)]
    repository.replace_trading_days({*[item.bar_time.date() for item in bars], now.date()})
    repository.upsert_bars(bars)
    repository.commit_snapshot_success(
        [quote_snapshot(now, 12.0)],
        started_at=now,
        source="fixture",
        market_time=now,
        expected_row_count=1,
        quality_status="partial",
    )
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None

    await IndicatorService(repository).refresh_stock_kdj(
        stock, now, market_open=True
    )

    calculation = repository.get_kdj(Market.SH, "600519")
    assert calculation is not None
    assert calculation.summary.signal_type is KdjSignal.GOLDEN_CROSS
    assert calculation.summary.recent_signal_label == "盘中金叉"


async def test_indicator_service_get_kdj_does_not_fetch_new_30m_bar(repository):
    first_now = datetime(2026, 7, 10, 10, 35, tzinfo=TZ)
    second_now = datetime(2026, 7, 10, 11, 5, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({date(2026, 7, 9), first_now.date()})
    bars = [thirty_minute_bar(index, 10.0 + index * 0.02) for index in range(10)]
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    service = IndicatorService(repository, bar_service)
    await IndicatorService(repository).refresh_stock_kdj(
        stock,
        first_now,
        market_open=True,
        period="30m",
    )
    first = repository.get_kdj(Market.SH, "600519", "30m")
    assert first is not None

    next_bar = replace(
        thirty_minute_bar(10, 12.5),
        acquired_at=second_now,
    )
    bar_service.bars.append(next_bar)

    refreshed = await service.get_stock_kdj(
        stock,
        second_now,
        market_open=True,
        period="30m",
    )

    assert refreshed is not None
    assert refreshed == first
    assert bar_service.calls == []


async def test_indicator_service_get_bbiboll_keeps_cached_result_after_bar_backfill(
    repository,
):
    first_now = datetime(2026, 8, 8, 16, 0, tzinfo=TZ)
    second_now = first_now + timedelta(minutes=1)
    stock = Stock("600519", Market.SH, "贵州茅台")
    repository.upsert_stocks([stock])
    initial_bars = [daily_bar(index, 10.0 + index * 0.02) for index in range(61)]
    repository.replace_trading_days({bar.bar_time.date() for bar in initial_bars})
    repository.upsert_bars(initial_bars)
    service = IndicatorService(repository)

    await service.refresh_stock_bbiboll(
        stock,
        first_now,
        market_open=False,
        period="1d",
    )
    initial = repository.get_bbiboll(Market.SH, "600519", "1d")
    assert initial is not None
    assert len(initial.points) == 28

    historical_start = date(2026, 2, 1)
    historical_bars = [
        replace(
            daily_bar(0, 8.0 + index * 0.01),
            bar_time=datetime.combine(
                historical_start + timedelta(days=index),
                time(15, 0),
                tzinfo=TZ,
            ),
            acquired_at=second_now,
        )
        for index in range(100)
    ]
    repository.replace_trading_days(
        {
            *(bar.bar_time.date() for bar in historical_bars),
            *(bar.bar_time.date() for bar in initial_bars),
        }
    )
    repository.upsert_bars(historical_bars)

    refreshed = await service.get_stock_bbiboll(
        stock,
        second_now,
        market_open=False,
        period="1d",
    )

    assert refreshed is not None
    assert refreshed.summary.calculated_at == first_now
    assert len(refreshed.points) == 28


async def test_indicator_service_get_kdj_does_not_read_bar_refresh_audit(repository):
    first_now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    retry_now = datetime(2026, 7, 11, 11, 35, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({first_now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(12)]
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    initial_service = IndicatorService(repository)
    await initial_service.refresh_stock_kdj(
        stock,
        first_now,
        market_open=True,
        period="5m",
    )
    audit = BarIngestionAudit(
        acquired_at=retry_now,
        source="fixture",
        quality_status="error",
        raw_row_count=0,
        valid_row_count=0,
        invalid_row_count=0,
        status="failed",
    )

    bar_service = RecordingBarService(repository, bars, audit)
    result = await IndicatorService(
        repository,
        bar_service,
    ).get_stock_kdj(stock, retry_now, market_open=True, period="5m")

    assert result is not None
    assert result.summary.quality is KdjQuality.OK
    assert result.summary.calculated_at == first_now
    assert bar_service.calls == []
    stored = repository.get_kdj(Market.SH, "600519", "5m")
    assert stored is not None
    assert stored.summary.quality is KdjQuality.OK


async def test_market_indicator_refresh_calculates_one_bundle_per_stock(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    repository.upsert_stocks([stock])
    repository.upsert_bars([daily_bar(index, 10.0) for index in range(40)])
    service = IndicatorService(repository)
    calls: list[tuple[str, int]] = []

    async def record_bundle(stock, now, key, source_bar_version):
        calls.append((stock.code, source_bar_version))

    monkeypatch.setattr(service, "refresh_bundle", record_bundle)

    await service.refresh_market_indicators(now, market_open=False)

    assert calls == [("600519", 1)]


async def test_market_indicator_submission_batches_with_cursor_and_retries_stale_version(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    stocks = [
        Stock("600519", Market.SH, "贵州茅台"),
        Stock("000001", Market.SZ, "平安银行"),
    ]
    repository.upsert_stocks(stocks)
    for stock in stocks:
        repository.commit_bars(
            BarSeriesKey(stock.market, stock.code, "1d", "qfq"),
            [replace(daily_bar(0, 10.0), market=stock.market, code=stock.code)],
            now,
        )
    service = IndicatorService(repository, market_batch_size=1)
    calls: list[tuple[str, int, RefreshPriority]] = []

    async def record_targets(targets, now, *, market_open):
        calls.extend(
            (stock.code, source_bar_version, RefreshPriority.MARKET_INDICATOR)
            for stock, _key, source_bar_version in targets
        )
        return len(targets)

    monkeypatch.setattr(service, "queue_market_indicator_refreshes", record_targets)

    await service.submit_market_indicator_batch(now, market_open=False)
    await service.submit_market_indicator_batch(now, market_open=False)
    await service.submit_market_indicator_batch(now, market_open=False)

    assert calls == [
        ("600519", 1, RefreshPriority.MARKET_INDICATOR),
        ("000001", 1, RefreshPriority.MARKET_INDICATOR),
        ("600519", 1, RefreshPriority.MARKET_INDICATOR),
    ]


async def test_market_indicator_pump_continues_batches_and_allows_active_detail_to_cut_in(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    stocks = [
        Stock("600519", Market.SH, "贵州茅台"),
        Stock("000001", Market.SZ, "平安银行"),
        Stock("000002", Market.SZ, "万科A"),
        Stock("601398", Market.SH, "工商银行"),
    ]
    repository.upsert_stocks(stocks)
    keys = []
    for stock in stocks:
        key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
        keys.append(key)
        repository.commit_bars(
            key,
            [replace(daily_bar(0, 10.0), market=stock.market, code=stock.code)],
            now,
        )
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    retry_clock = [0.0]
    retry_waits: list[tuple[float, asyncio.Event]] = []

    async def controlled_retry_sleep(delay: float) -> None:
        release = asyncio.Event()
        retry_waits.append((delay, release))
        await release.wait()

    service = IndicatorService(
        repository,
        coordinator=coordinator,
        market_batch_size=1,
        market_retry_delays=(1.0, 5.0, 30.0, 60.0),
        monotonic_provider=lambda: retry_clock[0],
        retry_sleep=controlled_retry_sleep,
    )
    first_market_started = asyncio.Event()
    release_first_market = asyncio.Event()
    order: list[str] = []
    attempts: dict[str, int] = {}
    attempted_versions: list[tuple[str, int]] = []

    async def controlled_refresh(stock, refresh_now, key, source_bar_version):
        attempts[stock.code] = attempts.get(stock.code, 0) + 1
        attempted_versions.append((stock.code, source_bar_version))
        order.append(stock.code)
        if stock.code == "600519" and attempts[stock.code] == 1:
            first_market_started.set()
            await release_first_market.wait()
        if stock.code == "000001":
            raise RuntimeError("模拟指标持续失败")

    monkeypatch.setattr(service, "refresh_bundle", controlled_refresh)

    await service.queue_market_indicator_refreshes(
        [(stocks[index], keys[index], 1) for index in range(3)],
        now,
        market_open=False,
    )
    await asyncio.wait_for(first_market_started.wait(), timeout=1)
    active_submitted = await service.request_bundle_refresh(
        stocks[3],
        now,
        keys[3],
        1,
        RefreshPriority.ACTIVE_DETAIL,
    )
    heartbeat = asyncio.Event()
    asyncio.get_running_loop().call_soon(heartbeat.set)
    await asyncio.wait_for(heartbeat.wait(), timeout=1)
    release_first_market.set()

    await asyncio.wait_for(service.wait_market_indicator_idle(), timeout=2)
    await coordinator.join()

    assert active_submitted is True
    assert order[0] == "600519"
    assert order[1] == "601398"
    assert set(order) == {"600519", "000001", "000002", "601398"}
    assert attempts["000001"] == 1
    assert retry_waits[0][0] == 1.0
    assert service.market_cursor == 0

    retry_clock[0] = 1.0
    retry_waits[0][1].set()
    while attempts["000001"] < 2:
        await asyncio.sleep(0)
    await asyncio.wait_for(service.wait_market_indicator_idle(), timeout=1)
    assert retry_waits[-1][0] == 5.0

    await service.queue_market_indicator_refreshes(
        [(stocks[1], keys[1], 2)],
        now,
        market_open=False,
    )
    while attempts["000001"] < 3:
        await asyncio.sleep(0)
    await asyncio.wait_for(service.wait_market_indicator_idle(), timeout=1)

    assert [version for code, version in attempted_versions if code == "000001"] == [
        1,
        1,
        2,
    ]
    assert retry_waits[-1][0] == 1.0

    await service.close()
    await coordinator.close()


async def test_permanently_failing_market_target_does_not_hot_loop_and_other_target_finishes(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    stocks = [
        Stock("600519", Market.SH, "贵州茅台"),
        Stock("000001", Market.SZ, "平安银行"),
    ]
    repository.upsert_stocks(stocks)
    keys = [BarSeriesKey(stock.market, stock.code, "1d", "qfq") for stock in stocks]
    for stock, key in zip(stocks, keys, strict=True):
        repository.commit_bars(
            key,
            [replace(daily_bar(0, 10.0), market=stock.market, code=stock.code)],
            now,
        )
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    retry_waiting = asyncio.Event()

    async def blocked_retry_sleep(delay: float) -> None:
        assert delay == 1.0
        retry_waiting.set()
        await asyncio.Event().wait()

    service = IndicatorService(
        repository,
        coordinator=coordinator,
        market_batch_size=10,
        market_pump_budget_seconds=0.1,
        market_retry_delays=(1.0, 5.0, 30.0, 60.0),
        monotonic_provider=lambda: 0.0,
        retry_sleep=blocked_retry_sleep,
    )
    attempts: dict[str, int] = {}

    async def controlled_refresh(stock, refresh_now, key, source_bar_version):
        attempts[stock.code] = attempts.get(stock.code, 0) + 1
        if stock.code == "600519":
            raise RuntimeError("永久失败")

    monkeypatch.setattr(service, "refresh_bundle", controlled_refresh)
    await service.queue_market_indicator_refreshes(
        [(stocks[index], keys[index], 1) for index in range(2)],
        now,
        market_open=False,
    )

    await asyncio.wait_for(retry_waiting.wait(), timeout=1)
    await asyncio.wait_for(service.wait_market_indicator_idle(), timeout=1)
    await asyncio.sleep(0.12)

    assert attempts == {"600519": 1, "000001": 1}

    await service.close()
    await coordinator.close()

    assert service._market_retry_task is not None
    assert service._market_retry_task.done()


async def test_market_indicator_pump_stops_cleanly_on_service_close(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    stock = Stock("600519", Market.SH, "贵州茅台")
    repository.upsert_stocks([stock])
    key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
    repository.commit_bars(key, [daily_bar(0, 10.0)], now)
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = IndicatorService(repository, coordinator=coordinator)
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait_forever(stock, refresh_now, key, source_bar_version):
        started.set()
        await release.wait()

    monkeypatch.setattr(service, "refresh_bundle", wait_forever)
    await service.queue_market_indicator_refreshes(
        [(stock, key, 1)],
        now,
        market_open=False,
    )
    await asyncio.wait_for(started.wait(), timeout=1)

    await asyncio.wait_for(service.close(), timeout=1)
    release.set()
    await coordinator.close()

    assert service._market_pump_task is not None
    assert service._market_pump_task.done()
    assert not service._market_queue
    assert not service._market_targets


async def test_indicator_service_get_stock_macd_does_not_refresh_for_algorithm_version(
    repository,
):
    first_now = MACD_DIVERGENCE_ALGORITHM_VERSION - timedelta(minutes=1)
    second_now = MACD_DIVERGENCE_ALGORITHM_VERSION + timedelta(minutes=1)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    bars = [daily_bar(index, 10.0 + index * 0.01) for index in range(80)]
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    service = IndicatorService(repository)

    await service.refresh_stock_macd(stock, first_now, market_open=False, period="1d")
    cached = repository.get_macd(Market.SH, "600519", "1d")
    assert cached is not None
    assert cached.summary.calculated_at == first_now

    calculation = await service.get_stock_macd(
        stock,
        second_now,
        market_open=False,
        period="1d",
    )

    assert calculation is not None
    assert calculation.summary.calculated_at == first_now


async def test_indicator_service_get_stock_dmi_does_not_refresh_for_algorithm_version(
    repository,
):
    first_now = DMI_ALGORITHM_VERSION - timedelta(minutes=1)
    second_now = DMI_ALGORITHM_VERSION + timedelta(minutes=1)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    bars = [daily_bar(index, 10.0 + index * 0.01) for index in range(40)]
    repository.replace_trading_days({bar.bar_time.date() for bar in bars})
    repository.upsert_bars(bars)
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    service = IndicatorService(repository)

    await service.refresh_stock_dmi(stock, first_now, market_open=False, period="1d")
    cached = repository.get_dmi(Market.SH, "600519", "1d")
    assert cached is not None
    assert cached.summary.calculated_at == first_now

    calculation = await service.get_stock_dmi(
        stock,
        second_now,
        market_open=False,
        period="1d",
    )

    assert calculation is not None
    assert calculation.summary.calculated_at == first_now
