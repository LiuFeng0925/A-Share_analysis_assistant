import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import duckdb
import pytest

import a_share_radar.main as main_module
import a_share_radar.services.scheduler as scheduler_module
import a_share_radar.services.snapshot_collector as collector_module
from a_share_radar.config import Settings
from a_share_radar.domain.cache_state import BarSeriesKey, RefreshPriority
from a_share_radar.domain.models import Bar, Market, QualityStatus, Stock
from a_share_radar.services.market_clock import MarketClock
from a_share_radar.services.refresh_coordinator import (
    ActiveSeriesRegistry,
    RefreshCoordinator,
)
from a_share_radar.services.scheduler import create_scheduler
from a_share_radar.services.snapshot_collector import SnapshotCollector, SnapshotValidationError

TZ = ZoneInfo("Asia/Shanghai")


def test_market_clock_obeys_trading_days_and_session_boundaries():
    trading_day = datetime(2026, 8, 4, tzinfo=TZ).date()
    clock = MarketClock(trading_days={trading_day})

    assert clock.is_open(datetime(2026, 8, 4, 9, 29, tzinfo=TZ)) is False
    assert clock.is_open(datetime(2026, 8, 4, 9, 30, tzinfo=TZ)) is True
    assert clock.is_open(datetime(2026, 8, 4, 11, 30, 5, tzinfo=TZ)) is True
    assert clock.is_open(datetime(2026, 8, 4, 11, 31, tzinfo=TZ)) is False
    assert clock.is_open(datetime(2026, 8, 4, 12, 0, tzinfo=TZ)) is False
    assert clock.is_open(datetime(2026, 8, 4, 13, 0, tzinfo=TZ)) is True
    assert clock.is_open(datetime(2026, 8, 4, 15, 0, 5, tzinfo=TZ)) is True
    assert clock.is_open(datetime(2026, 8, 4, 15, 1, tzinfo=TZ)) is False
    assert clock.is_open(datetime(2026, 8, 8, 10, 0, tzinfo=TZ)) is False


def test_market_clock_converts_aware_datetime_to_shanghai_before_checking():
    trading_day = datetime(2026, 8, 4, tzinfo=TZ).date()
    clock = MarketClock(trading_days={trading_day})

    assert clock.is_open(datetime(2026, 8, 4, 2, 0, tzinfo=UTC)) is True
    assert clock.is_open(
        datetime(2026, 8, 3, 21, 30, tzinfo=timezone(timedelta(hours=-4)))
    ) is True


def test_market_clock_rejects_naive_datetime():
    trading_day = datetime(2026, 8, 4, tzinfo=TZ).date()
    clock = MarketClock(trading_days={trading_day})

    with pytest.raises(ValueError, match="时区"):
        clock.is_open(datetime(2026, 8, 4, 10, 0, tzinfo=TZ).replace(tzinfo=None))


async def test_collector_rejects_truncated_batch_without_overwriting(repository, fake_source):
    fake_source.snapshot_rows = fake_source.snapshot_rows[:1]
    collector = SnapshotCollector(fake_source, repository, minimum_expected_count=2)

    with pytest.raises(SnapshotValidationError, match="行情数量异常"):
        await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert repository.snapshot_count() == 0
    assert fake_source.snapshot_requests == 1


async def test_collector_rejects_duplicate_stock_without_overwriting(repository, fake_source):
    fake_source.snapshot_rows[1] = fake_source.snapshot_rows[0]
    collector = SnapshotCollector(fake_source, repository, minimum_expected_count=2)

    with pytest.raises(SnapshotValidationError, match="重复股票代码"):
        await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert repository.snapshot_count() == 0


async def test_collector_retries_transient_source_errors_exactly(repository, fake_source):
    repository.upsert_stocks(fake_source.stock_rows)
    fake_source.snapshot_failures = 2
    collector = SnapshotCollector(
        fake_source,
        repository,
        minimum_expected_count=2,
        retry_delays=(0, 0),
    )

    result = await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert result.row_count == 2
    assert fake_source.snapshot_requests == 3


async def test_collector_does_not_retry_storage_errors(monkeypatch, repository, fake_source):
    repository.upsert_stocks(fake_source.stock_rows)
    collector = SnapshotCollector(fake_source, repository, minimum_expected_count=2)

    def fail_storage(quotes, **kwargs):
        raise RuntimeError("模拟存储失败")

    monkeypatch.setattr(repository, "commit_snapshot_success", fail_storage)

    with pytest.raises(RuntimeError, match="模拟存储失败"):
        await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert fake_source.snapshot_requests == 1


async def test_collector_notifies_after_snapshot_commit(repository, fake_source):
    repository.upsert_stocks(fake_source.stock_rows)
    notifications: list[tuple[list, datetime]] = []

    async def after_commit(quotes, market_time):
        assert repository.snapshot_count() == len(quotes)
        notifications.append((list(quotes), market_time))

    collector = SnapshotCollector(
        fake_source,
        repository,
        minimum_expected_count=2,
        after_commit=after_commit,
    )

    await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert notifications == [(fake_source.snapshot_rows, fake_source.snapshot_rows[0].captured_at)]


async def test_collector_keeps_committed_snapshot_when_notification_fails(
    caplog, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)

    async def after_commit(quotes, market_time):
        raise RuntimeError("模拟动态柱通知失败")

    collector = SnapshotCollector(
        fake_source,
        repository,
        minimum_expected_count=2,
        after_commit=after_commit,
    )

    result = await collector.collect_once(datetime(2026, 8, 4, 10, 31, tzinfo=TZ))

    assert result.row_count == 2
    assert repository.snapshot_count() == 2
    assert "行情提交后通知失败" in caplog.text


async def test_snapshot_activity_updater_only_updates_recent_supported_series(
    repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    market_time = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    quotes = [replace(row, captured_at=market_time) for row in fake_source.snapshot_rows]
    registry = ActiveSeriesRegistry()
    active_keys = (
        BarSeriesKey(Market.SH, "600519", "1m", "none"),
        BarSeriesKey(Market.SH, "600519", "5m", "qfq"),
        BarSeriesKey(Market.SH, "600519", "1d", "qfq"),
    )
    for key in active_keys:
        registry.touch(key, market_time)
    expired = BarSeriesKey(Market.SH, "600519", "15m", "qfq")
    weekly = BarSeriesKey(Market.SH, "600519", "1w", "qfq")
    registry.touch(expired, market_time - timedelta(minutes=6))
    registry.touch(weekly, market_time)

    class RecordingIndicatorService:
        def __init__(self):
            self.calls = []
            self.market_calls = []

        async def request_bundle_refresh(
            self, stock, now, key, source_bar_version, priority
        ):
            self.calls.append((stock.code, now, key, source_bar_version, priority))
            return True

        async def queue_market_indicator_refreshes(
            self, targets, now, *, market_open
        ):
            self.market_calls.extend(
                (stock.code, now, key, version, market_open)
                for stock, key, version in targets
            )
            return len(targets)

    indicator_service = RecordingIndicatorService()
    updater = collector_module.ActiveSnapshotUpdater(
        repository,
        registry,
        indicator_service,
    )

    await updater(quotes, market_time)
    await updater(quotes, market_time)

    assert {
        key: repository.get_bar_series_state(key).bar_version for key in active_keys
    } == {key: 1 for key in active_keys}
    assert repository.get_bar_series_state(expired) is None
    assert repository.get_bar_series_state(weekly) is None
    assert {call[2] for call in indicator_service.calls} == {
        key for key in active_keys if key.period != "1d"
    }
    assert all(call[4] is RefreshPriority.ACTIVE_DETAIL for call in indicator_service.calls)
    assert {call[2] for call in indicator_service.market_calls} == {
        BarSeriesKey(quote.market, quote.code, "1d", "qfq") for quote in quotes
    }


async def test_snapshot_updater_updates_daily_bars_for_whole_market_without_active_touch(
    repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    first_time = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    second_time = first_time + timedelta(minutes=1)
    first_quotes = [
        replace(row, captured_at=first_time) for row in fake_source.snapshot_rows
    ]
    changed_quotes = [
        replace(
            row,
            captured_at=second_time,
            latest_price=(row.latest_price or 0) + 1,
            high_price=max(row.high_price or 0, (row.latest_price or 0) + 1),
            volume=(row.volume or 0) + 100,
            amount=(row.amount or 0) + 1_000,
        )
        for row in fake_source.snapshot_rows
    ]

    class RecordingIndicatorService:
        def __init__(self):
            self.calls = []

        async def request_bundle_refresh(
            self, stock, now, key, source_bar_version, priority
        ):
            self.calls.append((stock, now, key, source_bar_version, priority))
            return True

        async def queue_market_indicator_refreshes(
            self, targets, now, *, market_open
        ):
            self.calls.extend(
                (stock, now, key, version, RefreshPriority.MARKET_INDICATOR)
                for stock, key, version in targets
            )
            return len(targets)

    indicator_service = RecordingIndicatorService()
    updater = collector_module.ActiveSnapshotUpdater(
        repository,
        ActiveSeriesRegistry(),
        indicator_service,
    )

    await updater(first_quotes, first_time)
    first_versions = {
        (quote.market, quote.code): repository.get_bar_series_state(
            BarSeriesKey(quote.market, quote.code, "1d", "qfq")
        ).bar_version
        for quote in first_quotes
    }
    await updater(changed_quotes, second_time)
    second_versions = {
        (quote.market, quote.code): repository.get_bar_series_state(
            BarSeriesKey(quote.market, quote.code, "1d", "qfq")
        ).bar_version
        for quote in changed_quotes
    }
    await updater(changed_quotes, second_time)
    unchanged_versions = {
        (quote.market, quote.code): repository.get_bar_series_state(
            BarSeriesKey(quote.market, quote.code, "1d", "qfq")
        ).bar_version
        for quote in changed_quotes
    }

    assert first_versions == {(Market.SH, "600519"): 1, (Market.SZ, "000001"): 1}
    assert second_versions == {(Market.SH, "600519"): 2, (Market.SZ, "000001"): 2}
    assert unchanged_versions == second_versions
    assert len(indicator_service.calls) == 4
    assert all(call[2].period == "1d" for call in indicator_service.calls)
    assert all(call[2].adjustment == "qfq" for call in indicator_service.calls)
    assert all(call[4] is RefreshPriority.MARKET_INDICATOR for call in indicator_service.calls)


def test_snapshot_activity_updater_recovers_baseline_for_current_bucket_only(
    fake_source,
):
    bar_time = datetime(2026, 8, 4, 10, 35, tzinfo=TZ)
    previous = Bar(
        code="600519",
        market=Market.SH,
        period="5m",
        adjustment="qfq",
        bar_time=bar_time,
        open_price=10.0,
        high_price=10.0,
        low_price=10.0,
        close_price=10.0,
        volume=100,
        amount=1_000.0,
        source="fixture",
        is_complete=False,
        acquired_at=bar_time - timedelta(minutes=1),
        quality_status=QualityStatus.PARTIAL,
    )
    quote = next(row for row in fake_source.snapshot_rows if row.code == "600519")
    same_bucket = replace(
        quote,
        captured_at=datetime(2026, 8, 4, 10, 34, tzinfo=TZ),
        volume=1_000,
        amount=10_000.0,
    )
    next_bucket = replace(
        same_bucket,
        captured_at=datetime(2026, 8, 4, 10, 36, tzinfo=TZ),
    )

    assert collector_module.ActiveSnapshotUpdater._recover_baseline(
        previous, same_bucket, "5m"
    ) == collector_module.CumulativeBaseline(900, 9_000.0)
    assert collector_module.ActiveSnapshotUpdater._recover_baseline(
        previous, next_bucket, "5m"
    ) == collector_module.CumulativeBaseline(1_000, 10_000.0)


async def test_scheduler_only_submits_market_snapshot_to_coordinator():
    clock = RecordingClock(True)
    collector = RecordingCollector()

    class RecordingCoordinator:
        def __init__(self):
            self.submissions = []

        async def submit(self, key, priority, operation):
            self.submissions.append((key, priority, operation))
            return True

    coordinator = RecordingCoordinator()
    scheduler = create_scheduler(
        clock,
        collector,
        _do_nothing,
        coordinator=coordinator,
    )
    job = next(
        item for item in scheduler.get_jobs() if item.func.__name__ == "collect_if_open"
    )

    await job.func()

    assert collector.calls == 0
    assert len(coordinator.submissions) == 1
    key, priority, operation = coordinator.submissions[0]
    assert key.kind == "market-snapshot"
    assert priority is RefreshPriority.MARKET_SNAPSHOT

    await operation()

    assert collector.calls == 1


async def test_closed_history_repeats_without_overlap_and_stops_when_open():
    clock = RecordingClock(False)
    collector = RecordingCollector()
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    active = 0
    maximum_active = 0

    async def history_batch():
        nonlocal calls, active, maximum_active
        calls += 1
        active += 1
        maximum_active = max(maximum_active, active)
        started.set()
        await release.wait()
        active -= 1

    scheduler = create_scheduler(
        clock,
        collector,
        _do_nothing,
        daily_history_callback=history_batch,
        coordinator=coordinator,
    )
    job = next(
        item
        for item in scheduler.get_jobs()
        if item.func.__name__ == "daily_history_managed"
    )

    await job.func()
    await started.wait()
    await job.func()
    assert calls == 1
    assert maximum_active == 1

    release.set()
    await coordinator.join()
    await job.func()
    await coordinator.join()
    assert calls == 2

    clock.open = True
    await job.func()
    await coordinator.join()
    assert calls == 2
    await coordinator.close()


class RecordingClock:
    def __init__(self, is_open: bool):
        self.open = is_open
        self.checks = 0

    def is_open(self, at: datetime) -> bool:
        self.checks += 1
        return self.open


class RecordingCollector:
    def __init__(self):
        self.calls = 0

    async def collect_once(self, at: datetime | None = None):
        self.calls += 1


async def _do_nothing() -> None:
    return None


def set_fixed_now(monkeypatch, fixed_now: datetime) -> None:
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == TZ
            return fixed_now

    monkeypatch.setattr(main_module, "datetime", FixedDateTime)
    monkeypatch.setattr(scheduler_module, "datetime", FixedDateTime)


def assert_app_database_is_closed(app) -> None:
    with pytest.raises(duckdb.ConnectionException):
        app.state.repository.database.connection.execute("SELECT 1")


async def test_scheduler_collects_only_when_market_is_open():
    closed_clock = RecordingClock(False)
    closed_collector = RecordingCollector()
    closed_scheduler = create_scheduler(closed_clock, closed_collector, _do_nothing)
    closed_job = next(job for job in closed_scheduler.get_jobs() if job.func.__name__ == "collect_if_open")

    await closed_job.func()

    assert closed_clock.checks == 1
    assert closed_collector.calls == 0

    open_clock = RecordingClock(True)
    open_collector = RecordingCollector()
    open_scheduler = create_scheduler(open_clock, open_collector, _do_nothing)
    open_job = next(job for job in open_scheduler.get_jobs() if job.func.__name__ == "collect_if_open")

    await open_job.func()

    assert open_clock.checks == 1
    assert open_collector.calls == 1


async def test_scheduler_triggers_indicators_without_blocking_next_collection():
    clock = RecordingClock(True)
    collector = RecordingCollector()
    refresh_times: list[datetime] = []
    refresh_started = asyncio.Event()
    refresh_release = asyncio.Event()

    async def refresh_indicators(at: datetime) -> None:
        refresh_started.set()
        refresh_times.append(at)
        await refresh_release.wait()

    scheduler = create_scheduler(
        clock,
        collector,
        _do_nothing,
        indicator_callback=refresh_indicators,
    )
    job = next(
        job for job in scheduler.get_jobs() if job.func.__name__ == "collect_if_open"
    )

    await asyncio.wait_for(job.func(), timeout=0.1)
    await asyncio.wait_for(refresh_started.wait(), timeout=0.1)

    assert collector.calls == 1
    assert len(refresh_times) == 1

    await asyncio.wait_for(job.func(), timeout=0.1)

    assert collector.calls == 2
    assert len(refresh_times) == 1

    refresh_release.set()
    await asyncio.sleep(0)


async def test_lifespan_uses_shanghai_date_for_trading_day_window(
    monkeypatch, repository, fake_source
):
    fixed_now = datetime(2030, 1, 2, 0, 30, tzinfo=TZ)
    set_fixed_now(monkeypatch, fixed_now)
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        pass

    assert fake_source.trading_day_requests == [
        (fixed_now.date() - timedelta(days=370), fixed_now.date() + timedelta(days=370))
    ]
    repository.database.connection.execute("SELECT 1")


def test_create_app_defers_default_database_until_lifespan(tmp_path, fake_source):
    settings = Settings(data_dir=tmp_path / "延迟数据库")

    app = main_module.create_app(settings=settings, source=fake_source)

    assert app.state.repository is None
    assert app.state.bar_service is None
    assert settings.database_path.exists() is False


async def test_lifespan_wires_one_coordinator_registry_and_detail_service(
    monkeypatch, repository, fake_source
):
    class NoOpBootstrapper:
        def __init__(self, *args, **kwargs):
            pass

        async def run_batch(self, **kwargs):
            return None

    monkeypatch.setattr(main_module, "HistoryBootstrapper", NoOpBootstrapper)
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        assert app.state.refresh_coordinator is app.state.bar_service.coordinator
        assert app.state.refresh_coordinator is app.state.indicator_service.coordinator
        assert app.state.detail_service.bar_service is app.state.bar_service
        assert app.state.detail_service.indicator_service is app.state.indicator_service
        assert app.state.detail_service.active_series is app.state.active_series_registry

    assert app.state.refresh_coordinator._workers == []
    assert app.state.refresh_coordinator._pending == {}
    assert app.state.refresh_coordinator._queue.empty()


@pytest.mark.parametrize(
    ("fixed_now", "should_archive"),
    [
        (datetime(2026, 8, 4, 12, 0, tzinfo=TZ), False),
        (datetime(2026, 8, 4, 15, 10, tzinfo=TZ), True),
    ],
)
async def test_lifespan_archive_callback_enforces_close_threshold(
    monkeypatch, tmp_path, repository, fake_source, fixed_now, should_archive
):
    set_fixed_now(monkeypatch, fixed_now)
    repository.save_snapshot(fake_source.snapshot_rows[:1])
    settings = Settings(data_dir=tmp_path / "生命周期归档")
    app = main_module.create_app(
        settings=settings, source=fake_source, database=repository.database
    )

    async with app.router.lifespan_context(app):
        archive_job = next(
            job
            for job in app.state.scheduler.get_jobs()
            if job.func.__name__ == "archive_managed"
        )
        await archive_job.func()

    target = (
        settings.data_dir
        / "snapshots"
        / "trade_date=2026-08-04"
        / "part-000.parquet"
    )
    assert target.exists() is should_archive
    assert repository.snapshot_count_for_date(fixed_now.date()) == (
        0 if should_archive else 1
    )


async def test_lifespan_finishes_bounded_history_batch_before_coordinator_shutdown(
    monkeypatch, repository, fake_source
):
    bootstrap_started = asyncio.Event()
    bootstrap_finished = asyncio.Event()

    class BoundedBootstrapper:
        def __init__(
            self, bar_service, repository, delay_seconds, now_provider=None
        ):
            pass

        async def run_batch(self, **kwargs):
            bootstrap_started.set()
            bootstrap_finished.set()

    monkeypatch.setattr(main_module, "HistoryBootstrapper", BoundedBootstrapper)
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        await bootstrap_started.wait()

    assert bootstrap_finished.is_set()
    assert app.state.scheduler.running is False
    assert app.state.refresh_coordinator._workers == []


async def test_lifespan_preserves_local_stocks_when_stock_source_fails(
    monkeypatch, caplog, repository, fake_source
):
    repository.upsert_stocks([Stock("600519", Market.SH, "本地贵州茅台")])
    fake_source.stock_error = RuntimeError("模拟股票主数据失败")
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    with caplog.at_level(logging.ERROR):
        async with app.router.lifespan_context(app):
            assert app.state.repository.list_all_stocks() == [
                Stock("600519", Market.SH, "本地贵州茅台")
            ]

    assert "加载股票主数据失败，继续使用本地已有数据" in caplog.text


async def test_lifespan_rejects_truncated_default_stock_master(
    monkeypatch, caplog, repository, fake_source
):
    repository.upsert_stocks([Stock("600519", Market.SH, "本地贵州茅台")])
    fake_source.stock_rows = [
        Stock("000001", Market.SZ, "平安银行"),
        Stock("000002", Market.SZ, "万  科Ａ"),
    ]
    monkeypatch.setattr(main_module, "AkshareSource", lambda **_kwargs: fake_source)
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    app = main_module.create_app(database=repository.database)

    with caplog.at_level(logging.ERROR):
        async with app.router.lifespan_context(app):
            assert app.state.repository.list_all_stocks() == [
                Stock("600519", Market.SH, "本地贵州茅台")
            ]

    assert "股票主数据数量异常" in caplog.text
    assert "加载股票主数据失败，继续使用本地已有数据" in caplog.text


async def test_lifespan_seeds_stock_master_from_initial_snapshot_when_master_fails(
    monkeypatch, repository, fake_source
):
    fake_source.stock_error = RuntimeError("模拟股票主数据失败")
    fixed_now = datetime(2026, 8, 4, 12, 0, tzinfo=TZ)
    fake_source.snapshot_rows = [
        replace(snapshot, captured_at=fixed_now)
        for snapshot in fake_source.snapshot_rows
    ]
    set_fixed_now(monkeypatch, fixed_now)
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        assert app.state.initial_snapshot_task is not None
        await app.state.initial_snapshot_task
        page = app.state.repository.list_stocks(
            "平安", None, "code", "asc", 1, 10
        )

    assert fake_source.snapshot_requests == 1
    assert app.state.repository.data_status().latest_quote_count == 2
    assert page.total == 1
    assert page.items[0].code == "000001"
    assert page.items[0].latest_price == 12.5


async def test_lifespan_refreshes_initial_snapshot_when_quote_coverage_is_low(
    monkeypatch, repository, fake_source
):
    fixed_now = datetime(2026, 8, 4, 12, 0, tzinfo=TZ)
    fake_source.snapshot_rows = [
        replace(snapshot, captured_at=fixed_now)
        for snapshot in fake_source.snapshot_rows
    ]
    repository.upsert_stocks(fake_source.stock_rows[:1])
    repository.commit_snapshot_success(
        [replace(fake_source.snapshot_rows[0], captured_at=fixed_now)],
        started_at=fixed_now,
        source="fixture",
        market_time=fixed_now,
        expected_row_count=1,
        quality_status="ok",
    )
    set_fixed_now(monkeypatch, fixed_now)
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        assert app.state.initial_snapshot_task is not None
        await app.state.initial_snapshot_task
        status = app.state.repository.data_status()

    assert fake_source.snapshot_requests == 1
    assert status.stock_count == 2
    assert status.latest_quote_count == 2


async def test_lifespan_does_not_block_on_running_initial_snapshot(
    monkeypatch, repository, fake_source
):
    fixed_now = datetime(2026, 8, 4, 10, 0, tzinfo=TZ)
    fake_source.snapshot_rows = [
        replace(snapshot, captured_at=fixed_now)
        for snapshot in fake_source.snapshot_rows
    ]
    fake_source.snapshot_started = asyncio.Event()
    fake_source.snapshot_release = asyncio.Event()
    set_fixed_now(monkeypatch, fixed_now)
    app = main_module.create_app(source=fake_source, database=repository.database)
    lifespan = app.router.lifespan_context(app)

    await asyncio.wait_for(lifespan.__aenter__(), timeout=0.5)
    try:
        assert app.state.initial_snapshot_task is not None
        await asyncio.wait_for(fake_source.snapshot_started.wait(), timeout=0.5)
        assert app.state.repository.data_status().latest_quote_count == 0

        fake_source.snapshot_release.set()
        await asyncio.wait_for(app.state.initial_snapshot_task, timeout=1)

        assert app.state.repository.data_status().latest_quote_count == 2
    finally:
        await lifespan.__aexit__(None, None, None)


async def test_lifespan_treats_trading_day_failure_as_closed(
    monkeypatch, caplog, repository, fake_source
):
    fake_source.trading_day_error = RuntimeError("模拟交易日失败")
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 10, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    with caplog.at_level(logging.ERROR):
        async with app.router.lifespan_context(app):
            assert app.state.clock.trading_days == set()

    assert fake_source.snapshot_requests == 0
    assert "加载交易日失败，继续使用本地交易日历" in caplog.text


async def test_lifespan_continues_when_initial_snapshot_fails(
    monkeypatch, caplog, repository, fake_source
):
    async def skip_retry_delay(delay):
        return None

    fake_source.snapshot_failures = 3
    monkeypatch.setattr(collector_module.asyncio, "sleep", skip_retry_delay)
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 10, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    with caplog.at_level(logging.ERROR):
        async with app.router.lifespan_context(app):
            assert app.state.scheduler.running is True
            assert app.state.initial_snapshot_task is not None
            await app.state.initial_snapshot_task

    assert fake_source.snapshot_requests == 3
    assert "首次全市场行情采集失败，继续使用本地已有数据" in caplog.text


async def test_lifespan_skips_initial_snapshot_during_lunch_break(
    monkeypatch, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    repository.commit_snapshot_success(
        fake_source.snapshot_rows,
        started_at=fake_source.snapshot_rows[0].captured_at,
        source="fixture",
        market_time=fake_source.snapshot_rows[0].captured_at,
        expected_row_count=2,
        quality_status="ok",
    )
    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    app = main_module.create_app(source=fake_source, database=repository.database)

    async with app.router.lifespan_context(app):
        assert app.state.scheduler is not None

    assert fake_source.snapshot_requests == 0


async def test_default_database_closes_when_scheduler_creation_fails(
    monkeypatch, tmp_path, fake_source
):
    def fail_scheduler_creation(
        clock,
        collector,
        archive_callback,
        maintenance_callback,
        daily_history_callback,
        indicator_callback,
        **kwargs,
    ):
        raise RuntimeError("模拟调度器创建失败")

    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    monkeypatch.setattr(main_module, "create_scheduler", fail_scheduler_creation)
    settings = Settings(data_dir=tmp_path / "创建失败")
    app = main_module.create_app(settings=settings, source=fake_source)

    with pytest.raises(RuntimeError, match="模拟调度器创建失败"):
        async with app.router.lifespan_context(app):
            pass

    assert_app_database_is_closed(app)


async def test_default_database_closes_when_scheduler_start_fails(
    monkeypatch, tmp_path, fake_source
):
    class StartFailureScheduler:
        running = False

        def start(self):
            raise RuntimeError("模拟调度器启动失败")

    set_fixed_now(monkeypatch, datetime(2026, 8, 4, 12, 0, tzinfo=TZ))
    monkeypatch.setattr(
        main_module,
        "create_scheduler",
        lambda clock, collector, archive_callback, maintenance_callback,
        daily_history_callback, indicator_callback, **kwargs: StartFailureScheduler(),
    )
    settings = Settings(data_dir=tmp_path / "启动失败")
    app = main_module.create_app(settings=settings, source=fake_source)

    with pytest.raises(RuntimeError, match="模拟调度器启动失败"):
        async with app.router.lifespan_context(app):
            pass

    assert app.state.scheduler is not None
    assert_app_database_is_closed(app)


async def test_lifespan_waits_for_running_collection_before_closing_default_database(
    monkeypatch, tmp_path, fake_source
):
    fixed_now = datetime(2026, 8, 4, 10, 0, tzinfo=TZ)
    set_fixed_now(monkeypatch, fixed_now)
    settings = Settings(data_dir=tmp_path / "安全关闭")
    app = main_module.create_app(settings=settings, source=fake_source)
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    collection_job = next(
        job for job in app.state.scheduler.get_jobs() if job.func.__name__ == "collect_if_open"
    )
    fake_source.snapshot_started = asyncio.Event()
    fake_source.snapshot_release = asyncio.Event()
    running_collection = asyncio.create_task(collection_job.func())
    await fake_source.snapshot_started.wait()

    shutdown = asyncio.create_task(lifespan.__aexit__(None, None, None))
    try:
        await asyncio.sleep(0)
        assert shutdown.done() is False
        app.state.repository.database.connection.execute("SELECT 1")
    finally:
        fake_source.snapshot_release.set()
        await running_collection
        await shutdown

    assert app.state.scheduler.running is False
    assert_app_database_is_closed(app)
