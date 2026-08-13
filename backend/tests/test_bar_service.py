import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from threading import Event, Thread, get_ident
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.cache_state import (
    BarSeriesKey,
    RefreshPriority,
    RefreshStatus,
)
from a_share_radar.domain.models import (
    Bar,
    BarFetchBatch,
    Market,
    QualityStatus,
    QuoteSnapshot,
    Stock,
)
from a_share_radar.main import create_app
from a_share_radar.services.bar_service import (
    BarService,
    CachedBarSeries,
    HistoryBootstrapper,
)
from a_share_radar.services.refresh_coordinator import RefreshCoordinator

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture(autouse=True)
def _seed_known_stocks(repository, fake_source):
    repository.upsert_stocks(fake_source.stock_rows)


def _trading_days_ending(end: date, count: int) -> list[date]:
    days: list[date] = []
    current = end
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current -= timedelta(days=1)
    return sorted(days)


async def test_cached_read_returns_immediately_without_calling_source(repository, fake_source):
    cached_bar = fake_source.bar_rows[0]
    key = BarSeriesKey(Market.SH, "600519", "1m", "none")
    repository.commit_bars(key, [cached_bar], refreshed_at=cached_bar.acquired_at)
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )

    result = await service.read_cached_bars(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
    )
    await service.close()

    assert result.bars == (cached_bar,)
    assert result.cache_hit is True
    assert result.state.refresh_status is RefreshStatus.FRESH
    assert fake_source.minute_requests == []


async def test_cached_read_uses_one_atomic_repository_snapshot(
    repository, fake_source, monkeypatch
):
    cached_bar = fake_source.bar_rows[0]
    key = BarSeriesKey(Market.SH, "600519", "1m", "none")
    repository.commit_bars(key, [cached_bar], refreshed_at=cached_bar.acquired_at)
    service = BarService(fake_source, repository, history_days=60)

    def fail_split_read(*args, **kwargs):
        raise AssertionError("缓存读取不能分别读取 K 线与版本状态")

    monkeypatch.setattr(repository, "get_bars", fail_split_read)
    monkeypatch.setattr(repository, "get_bar_series_state", fail_split_read)

    result = await service.read_cached_bars(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
    )

    assert result.bars == (cached_bar,)
    assert result.state.bar_version == 1


async def test_empty_cached_read_returns_preparing_without_calling_source(repository, fake_source):
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )

    result = await service.read_cached_bars(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
    )
    await service.close()

    assert result == CachedBarSeries((), result.state, cache_hit=False)
    assert result.state.refresh_status is RefreshStatus.PREPARING
    assert fake_source.minute_requests == []


async def test_failed_refresh_keeps_previous_bars(repository, fake_source):
    cached_bar = fake_source.bar_rows[0]
    key = BarSeriesKey(Market.SH, "600519", "1m", "none")
    repository.commit_bars(key, [cached_bar], refreshed_at=cached_bar.acquired_at)
    fake_source.minute_error = RuntimeError("模拟刷新失败")
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )
    now = datetime(2026, 8, 4, 10, 32, tzinfo=TZ)

    with pytest.raises(RuntimeError, match="模拟刷新失败"):
        await service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    result = await service.read_cached_bars(Market.SH, "600519", "1m", "today", "none", now)
    await service.close()

    assert result.bars == (cached_bar,)
    assert result.state.refresh_status is RefreshStatus.FAILED


async def test_request_refresh_deduplicates_and_returns_before_source_finishes(
    repository, fake_source, monkeypatch
):
    source_started = asyncio.Event()
    release_source = asyncio.Event()

    async def blocked_fetch(code, start, end, period, adjustment):
        source_started.set()
        await release_source.wait()
        return []

    monkeypatch.setattr(fake_source, "fetch_minute_bars", blocked_fetch)
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    first = await service.request_refresh(Market.SH, "600519", "1m", "today", "none", now)
    second = await service.request_refresh(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        now,
        priority=RefreshPriority.DETAIL_PREFETCH,
    )
    await asyncio.wait_for(source_started.wait(), timeout=1)

    assert first is True
    assert second is False

    release_source.set()
    await coordinator.join()
    await service.close()


async def test_two_hanging_sources_timeout_and_release_worker_for_active_detail(
    repository, fake_source, monkeypatch
):
    repository.upsert_stocks([Stock("300750", Market.SZ, "宁德时代")])
    coordinator = RefreshCoordinator(worker_count=2)
    await coordinator.start()
    two_started = asyncio.Event()
    started_codes: list[str] = []
    completed = asyncio.Event()

    async def controlled_fetch(code, start, end, period, adjustment):
        started_codes.append(code)
        if len(started_codes) == 2:
            two_started.set()
        if code == "300750":
            completed.set()
            return []
        await asyncio.Event().wait()

    monkeypatch.setattr(fake_source, "fetch_minute_bars", controlled_fetch)
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
        provider_timeout_seconds=0.01,
    )
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    await service.request_refresh(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        now,
        priority=RefreshPriority.HISTORY_BACKFILL,
    )
    await service.request_refresh(
        Market.SZ,
        "000001",
        "1m",
        "today",
        "none",
        now,
        priority=RefreshPriority.HISTORY_BACKFILL,
    )
    await asyncio.wait_for(two_started.wait(), timeout=0.1)
    await service.request_refresh(
        Market.SZ,
        "300750",
        "1m",
        "today",
        "none",
        now,
        priority=RefreshPriority.ACTIVE_DETAIL,
    )

    await asyncio.wait_for(completed.wait(), timeout=0.1)
    await asyncio.wait_for(coordinator.join(), timeout=0.1)
    await coordinator.close()

    assert started_codes == ["600519", "000001", "300750"]


async def test_larger_minute_range_is_not_swallowed_by_running_today_refresh(
    repository, fake_source, monkeypatch
):
    source_started = asyncio.Event()
    release_source = asyncio.Event()
    calls = []
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    repository.replace_trading_days(
        {date(2026, 7, 29), date(2026, 7, 30), date(2026, 7, 31), date(2026, 8, 4)}
    )
    older_bar = replace(
        fake_source.bar_rows[0],
        bar_time=datetime(2026, 7, 29, 10, 31, tzinfo=TZ),
        acquired_at=now,
    )
    today_bar = replace(fake_source.bar_rows[0], acquired_at=now)

    async def controlled_fetch(code, start, end, period, adjustment):
        calls.append((start, end))
        if len(calls) == 1:
            source_started.set()
            await release_source.wait()
            return [today_bar]
        return [older_bar, today_bar]

    monkeypatch.setattr(fake_source, "fetch_minute_bars", controlled_fetch)
    coordinator = RefreshCoordinator(worker_count=2)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )

    today_submitted = await service.request_refresh(
        Market.SH, "600519", "1m", "today", "none", now
    )
    await asyncio.wait_for(source_started.wait(), timeout=1)
    five_day_submitted = await service.request_refresh(
        Market.SH, "600519", "1m", "5d", "none", now
    )
    repeated_five_day = await service.request_refresh(
        Market.SH, "600519", "1m", "5d", "none", now
    )

    assert today_submitted is True
    assert five_day_submitted is True
    assert repeated_five_day is False

    release_source.set()
    await coordinator.join()
    cached = await service.read_cached_bars(
        Market.SH, "600519", "1m", "5d", "none", now
    )
    await service.close()

    assert len(calls) == 2
    assert [bar.bar_time for bar in cached.bars] == [
        older_bar.bar_time,
        today_bar.bar_time,
    ]


async def test_running_five_day_refresh_does_not_swallow_today_request(
    repository, fake_source, monkeypatch
):
    source_started = asyncio.Event()
    release_source = asyncio.Event()
    calls = []
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    repository.replace_trading_days(
        {date(2026, 7, 29), date(2026, 7, 30), date(2026, 7, 31), date(2026, 8, 4)}
    )
    older_bar = replace(
        fake_source.bar_rows[0],
        bar_time=datetime(2026, 7, 29, 10, 31, tzinfo=TZ),
        acquired_at=now,
    )
    today_bar = replace(fake_source.bar_rows[0], acquired_at=now)

    async def controlled_fetch(code, start, end, period, adjustment):
        calls.append((start, end))
        if len(calls) == 1:
            source_started.set()
            await release_source.wait()
        return [older_bar, today_bar]

    monkeypatch.setattr(fake_source, "fetch_minute_bars", controlled_fetch)
    coordinator = RefreshCoordinator(worker_count=2)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )

    five_day_submitted = await service.request_refresh(
        Market.SH, "600519", "1m", "5d", "none", now
    )
    await asyncio.wait_for(source_started.wait(), timeout=1)
    today_submitted = await service.request_refresh(
        Market.SH, "600519", "1m", "today", "none", now
    )

    release_source.set()
    await coordinator.join()
    cached = await service.read_cached_bars(
        Market.SH, "600519", "1m", "5d", "none", now
    )
    await service.close()

    assert five_day_submitted is True
    assert today_submitted is True
    assert len(calls) == 1
    assert [bar.bar_time for bar in cached.bars] == [
        older_bar.bar_time,
        today_bar.bar_time,
    ]


def test_dynamic_bar_range_uses_sixty_second_freshness(repository, fake_source):
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        query_ttl_seconds=2,
    )
    acquired_at = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    expires_at = service._range_expires_at(
        "minute", "1m", acquired_at, acquired_at, QualityStatus.OK
    )

    assert expires_at - acquired_at == timedelta(seconds=60)


def test_closed_bar_range_uses_long_recheck_interval(repository, fake_source):
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        range_recheck_seconds=7 * 24 * 60 * 60,
    )
    acquired_at = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    expires_at = service._range_expires_at(
        "minute",
        "1m",
        datetime(2026, 8, 1, 15, 0, tzinfo=TZ),
        acquired_at,
        QualityStatus.OK,
    )

    assert expires_at - acquired_at == timedelta(days=7)


async def test_incomplete_daily_bar_is_fresh_for_sixty_seconds(repository, fake_source):
    acquired_at = datetime(2026, 8, 4, 14, 0, tzinfo=TZ)
    cached_bar = replace(
        fake_source.bar_rows[1],
        is_complete=False,
        acquired_at=acquired_at,
        quality_status=QualityStatus.PARTIAL,
    )
    key = BarSeriesKey(Market.SH, "600519", "1d", "qfq")
    repository.commit_bars(key, [cached_bar], refreshed_at=acquired_at)
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: acquired_at + timedelta(seconds=30),
    )

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "5d",
        "qfq",
        acquired_at + timedelta(seconds=30),
    )

    assert result.bars == (cached_bar,)
    assert fake_source.daily_requests == []


async def test_completed_close_minute_bar_is_not_refetched_as_request_time_advances(
    repository, fake_source
):
    repository.replace_trading_days({date(2026, 8, 4), date(2026, 8, 5)})
    clock = [datetime(2026, 8, 4, 15, 1, tzinfo=TZ)]
    close_bar = replace(
        fake_source.bar_rows[0],
        bar_time=datetime(2026, 8, 4, 15, 0, tzinfo=TZ),
        acquired_at=clock[0],
        is_complete=True,
        quality_status=QualityStatus.OK,
    )
    fake_source.bar_rows = [close_bar]
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: clock[0],
    )

    await service.refresh_bars(
        Market.SH, "600519", "1m", "today", "none", clock[0]
    )
    clock[0] = datetime(2026, 8, 4, 15, 3, tzinfo=TZ)
    await service.refresh_bars(
        Market.SH, "600519", "1m", "today", "none", clock[0]
    )

    assert len(fake_source.minute_requests) == 1


async def test_partial_close_minute_bar_is_rechecked_after_freshness(
    repository, fake_source
):
    clock = [datetime(2026, 8, 4, 15, 1, tzinfo=TZ)]
    partial_close = replace(
        fake_source.bar_rows[0],
        bar_time=datetime(2026, 8, 4, 15, 0, tzinfo=TZ),
        acquired_at=clock[0],
        is_complete=True,
        quality_status=QualityStatus.PARTIAL,
    )
    fake_source.bar_rows = [partial_close]
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: clock[0],
    )

    await service.refresh_bars(
        Market.SH, "600519", "1m", "today", "none", clock[0]
    )
    clock[0] = datetime(2026, 8, 4, 15, 3, tzinfo=TZ)
    await service.refresh_bars(
        Market.SH, "600519", "1m", "today", "none", clock[0]
    )

    assert len(fake_source.minute_requests) == 2


async def test_partial_history_reuses_valid_days_and_retries_only_missing_tail(
    repository, fake_source, monkeypatch
):
    clock = [datetime(2026, 8, 3, 14, 0, tzinfo=TZ)]
    acquired_at = clock[0]
    template = fake_source.bar_rows[1]
    valid_bars = tuple(
        replace(
            template,
            bar_time=datetime(2026, 8, day, 15, 0, tzinfo=TZ),
            acquired_at=acquired_at,
        )
        for day in (1, 2)
    )
    requests: list[tuple[date, date]] = []

    async def partial_fetch(code, start, end, period, adjustment):
        requests.append((start, end))
        return BarFetchBatch(
            valid_bars,
            acquired_at,
            "fixture",
            QualityStatus.PARTIAL,
            raw_row_count=3,
            invalid_row_count=1,
        )

    monkeypatch.setattr(fake_source, "fetch_daily_bars", partial_fetch)
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: clock[0],
    )

    request = (
        Market.SH,
        "600519",
        date(2026, 8, 1),
        date(2026, 8, 3),
        "1d",
        "qfq",
    )
    await service._fetch_daily_provider(*request)
    clock[0] = acquired_at + timedelta(seconds=61)
    await service._fetch_daily_provider(*request)
    audit = repository.latest_bar_ingestion(Market.SH, "600519", "1d", "qfq")

    assert requests == [
        (date(2026, 8, 1), date(2026, 8, 3)),
        (date(2026, 8, 3), date(2026, 8, 3)),
    ]
    assert audit is not None
    assert audit.quality_status == "partial"


@pytest.mark.parametrize(
    ("period", "request_start", "request_end", "complete_days", "tail_day", "retry_start"),
    [
        (
            "1w",
            date(2026, 8, 3),
            date(2026, 8, 23),
            (date(2026, 8, 7), date(2026, 8, 14)),
            date(2026, 8, 21),
            date(2026, 8, 17),
        ),
        (
            "1mo",
            date(2026, 1, 1),
            date(2026, 3, 31),
            (date(2026, 1, 31), date(2026, 2, 28)),
            date(2026, 3, 31),
            date(2026, 3, 1),
        ),
    ],
)
async def test_partial_weekly_and_monthly_history_reuses_only_complete_ok_periods(
    repository,
    fake_source,
    monkeypatch,
    period,
    request_start,
    request_end,
    complete_days,
    tail_day,
    retry_start,
):
    acquired_at = datetime(2026, 8, 19, 14, 0, tzinfo=TZ)
    clock = [acquired_at]
    template = fake_source.bar_rows[1]
    returned_bars = tuple(
        [
            replace(
                template,
                period=period,
                bar_time=datetime.combine(day, datetime.min.time(), tzinfo=TZ),
                acquired_at=acquired_at,
                quality_status=QualityStatus.OK,
            )
            for day in complete_days
        ]
        + [
            replace(
                template,
                period=period,
                bar_time=datetime.combine(tail_day, datetime.min.time(), tzinfo=TZ),
                acquired_at=acquired_at,
                is_complete=False,
                quality_status=QualityStatus.PARTIAL,
            )
        ]
    )
    requests: list[tuple[date, date]] = []

    async def partial_fetch(code, start, end, requested_period, adjustment):
        requests.append((start, end))
        return BarFetchBatch(
            returned_bars,
            acquired_at,
            "fixture",
            QualityStatus.PARTIAL,
            raw_row_count=len(returned_bars) + 1,
            invalid_row_count=1,
        )

    monkeypatch.setattr(fake_source, "fetch_daily_bars", partial_fetch)
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: clock[0],
    )
    request = (
        Market.SH,
        "600519",
        request_start,
        request_end,
        period,
        "qfq",
    )

    await service._fetch_daily_provider(*request)
    clock[0] = acquired_at + timedelta(seconds=61)
    await service._fetch_daily_provider(*request)
    audit = repository.latest_bar_ingestion(Market.SH, "600519", period, "qfq")

    assert requests == [
        (request_start, request_end),
        (retry_start, request_end),
    ]
    assert audit is not None
    assert audit.quality_status == "partial"


def _closed_session_authority(fake_source, period, bar_time, quality=QualityStatus.OK):
    template = fake_source.bar_rows[0 if period.endswith("m") else 1]
    return replace(
        template,
        period=period,
        adjustment="none" if period.endswith("m") else "qfq",
        bar_time=bar_time,
        acquired_at=bar_time,
        is_complete=True,
        quality_status=quality,
    )


@pytest.mark.parametrize(
    "period", ["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1mo"]
)
async def test_weekend_empty_tail_stays_fresh_past_sixty_seconds(
    repository, fake_source, monkeypatch, period
):
    friday = date(2026, 8, 7)
    monday = date(2026, 8, 10)
    repository.replace_trading_days({friday, monday})
    authority = _closed_session_authority(
        fake_source, period, datetime(2026, 8, 7, 15, 0, tzinfo=TZ)
    )
    repository.commit_bars(
        BarSeriesKey(
            authority.market, authority.code, authority.period, authority.adjustment
        ),
        [authority],
        authority.acquired_at,
    )
    clock = [datetime(2026, 8, 8, 10, 0, tzinfo=TZ)]
    calls = 0

    async def empty_fetch(*args):
        nonlocal calls
        calls += 1
        return BarFetchBatch((), clock[0], "fixture", QualityStatus.OK, 0, 0)

    if period.endswith("m"):
        is_minute = True
        monkeypatch.setattr(fake_source, "fetch_minute_bars", empty_fetch)
        request = (
            Market.SH,
            "600519",
            datetime(2026, 8, 8, 9, 30, tzinfo=TZ),
            datetime(2026, 8, 8, 10, 0, tzinfo=TZ),
            period,
            "none",
        )
    else:
        is_minute = False
        monkeypatch.setattr(fake_source, "fetch_daily_bars", empty_fetch)
        request = (
            Market.SH,
            "600519",
            date(2026, 8, 8),
            date(2026, 8, 8),
            period,
            "qfq",
        )
    service = BarService(
        fake_source, repository, history_days=60, now_provider=lambda: clock[0]
    )

    if is_minute:
        await service._fetch_minute_provider(*request)
    else:
        await service._fetch_daily_provider(*request)
    clock[0] += timedelta(seconds=61)
    if is_minute:
        await service._fetch_minute_provider(*request)
    else:
        await service._fetch_daily_provider(*request)

    assert calls == 1


@pytest.mark.parametrize(
    ("first_at", "second_at", "resume_at", "calendar", "tail_at"),
    [
        (
            datetime(2026, 8, 4, 9, 0, tzinfo=TZ),
            datetime(2026, 8, 4, 9, 29, tzinfo=TZ),
            datetime(2026, 8, 4, 9, 30, 1, tzinfo=TZ),
            {date(2026, 8, 3), date(2026, 8, 4)},
            datetime(2026, 8, 3, 15, 0, tzinfo=TZ),
        ),
        (
            datetime(2026, 8, 4, 11, 31, tzinfo=TZ),
            datetime(2026, 8, 4, 12, 59, tzinfo=TZ),
            datetime(2026, 8, 4, 13, 0, 1, tzinfo=TZ),
            {date(2026, 8, 3), date(2026, 8, 4)},
            datetime(2026, 8, 4, 11, 30, tzinfo=TZ),
        ),
        (
            datetime(2026, 8, 5, 10, 0, tzinfo=TZ),
            datetime(2026, 8, 5, 15, 0, tzinfo=TZ),
            datetime(2026, 8, 6, 9, 30, 1, tzinfo=TZ),
            {date(2026, 8, 4), date(2026, 8, 6)},
            datetime(2026, 8, 4, 15, 0, tzinfo=TZ),
        ),
    ],
)
async def test_closed_session_empty_tail_rechecks_at_next_market_transition(
    repository,
    fake_source,
    monkeypatch,
    first_at,
    second_at,
    resume_at,
    calendar,
    tail_at,
):
    repository.replace_trading_days(calendar)
    authority = _closed_session_authority(fake_source, "1m", tail_at)
    repository.commit_bars(
        BarSeriesKey(Market.SH, "600519", "1m", "none"),
        [authority],
        authority.acquired_at,
    )
    clock = [first_at]
    calls = 0

    async def empty_fetch(*args):
        nonlocal calls
        calls += 1
        return BarFetchBatch((), clock[0], "fixture", QualityStatus.OK, 0, 0)

    monkeypatch.setattr(fake_source, "fetch_minute_bars", empty_fetch)
    service = BarService(
        fake_source, repository, history_days=60, now_provider=lambda: clock[0]
    )
    request = (
        Market.SH,
        "600519",
        first_at.replace(hour=9, minute=0, second=0),
        resume_at,
        "1m",
        "none",
    )

    await service._fetch_minute_provider(*request)
    clock[0] = second_at
    await service._fetch_minute_provider(*request)
    clock[0] = resume_at
    await service._fetch_minute_provider(*request)

    assert calls == 2


@pytest.mark.parametrize(
    ("at", "expected"),
    [
        (
            datetime(2026, 8, 4, 9, 30, tzinfo=TZ),
            None,
        ),
        (
            datetime(2026, 8, 4, 11, 30, tzinfo=TZ),
            datetime(2026, 8, 4, 13, 0, tzinfo=TZ),
        ),
        (
            datetime(2026, 8, 4, 13, 0, tzinfo=TZ),
            None,
        ),
        (
            datetime(2026, 8, 4, 15, 0, tzinfo=TZ),
            datetime(2026, 8, 5, 9, 30, tzinfo=TZ),
        ),
    ],
)
def test_market_transition_exact_boundaries(repository, fake_source, at, expected):
    service = BarService(fake_source, repository, history_days=60)

    assert service._next_market_recheck(
        at, {date(2026, 8, 4), date(2026, 8, 5)}
    ) == expected


async def test_daily_empty_tail_rechecks_at_daily_final_time(
    repository, fake_source, monkeypatch
):
    repository.replace_trading_days(
        {date(2026, 8, 6), date(2026, 8, 7), date(2026, 8, 10)}
    )
    authority = _closed_session_authority(
        fake_source, "1d", datetime(2026, 8, 6, 15, 0, tzinfo=TZ)
    )
    repository.commit_bars(
        BarSeriesKey(Market.SH, "600519", "1d", "qfq"),
        [authority],
        authority.acquired_at,
    )
    clock = [datetime(2026, 8, 7, 15, 1, tzinfo=TZ)]
    calls = 0

    async def empty_fetch(*args):
        nonlocal calls
        calls += 1
        return BarFetchBatch((), clock[0], "fixture", QualityStatus.OK, 0, 0)

    monkeypatch.setattr(fake_source, "fetch_daily_bars", empty_fetch)
    service = BarService(
        fake_source, repository, history_days=60, now_provider=lambda: clock[0]
    )
    request = (
        Market.SH,
        "600519",
        date(2026, 8, 7),
        date(2026, 8, 7),
        "1d",
        "qfq",
    )

    await service._fetch_daily_provider(*request)
    clock[0] = datetime(2026, 8, 7, 15, 19, 59, tzinfo=TZ)
    await service._fetch_daily_provider(*request)
    clock[0] = datetime(2026, 8, 7, 15, 20, 1, tzinfo=TZ)
    await service._fetch_daily_provider(*request)

    assert calls == 2


async def test_incomplete_calendar_does_not_freeze_weekend_minute_tail(
    repository, fake_source, monkeypatch
):
    repository.replace_trading_days({date(2026, 8, 6)})
    authority = _closed_session_authority(
        fake_source, "1m", datetime(2026, 8, 6, 15, 0, tzinfo=TZ)
    )
    repository.commit_bars(
        BarSeriesKey(Market.SH, "600519", "1m", "none"),
        [authority],
        authority.acquired_at,
    )
    clock = [datetime(2026, 8, 8, 10, 0, tzinfo=TZ)]
    calls = 0

    async def empty_fetch(*args):
        nonlocal calls
        calls += 1
        return BarFetchBatch((), clock[0], "fixture", QualityStatus.OK, 0, 0)

    monkeypatch.setattr(fake_source, "fetch_minute_bars", empty_fetch)
    service = BarService(
        fake_source, repository, history_days=60, now_provider=lambda: clock[0]
    )
    request = (
        Market.SH,
        "600519",
        datetime(2026, 8, 8, 9, 30, tzinfo=TZ),
        datetime(2026, 8, 8, 10, 0, tzinfo=TZ),
        "1m",
        "none",
    )

    await service._fetch_minute_provider(*request)
    clock[0] += timedelta(seconds=61)
    await service._fetch_minute_provider(*request)

    assert calls == 2


async def test_previous_trading_day_tail_supports_weekend_minute_shortcut(
    repository, fake_source
):
    repository.replace_trading_days({date(2026, 8, 7), date(2026, 8, 10)})
    authority = _closed_session_authority(
        fake_source, "5m", datetime(2026, 8, 7, 15, 0, tzinfo=TZ)
    )
    repository.commit_bars(
        BarSeriesKey(Market.SH, "600519", "5m", "none"),
        [authority],
        authority.acquired_at,
    )
    service = BarService(fake_source, repository, history_days=60)

    await service.refresh_bars(
        Market.SH,
        "600519",
        "5m",
        "5d",
        "none",
        datetime(2026, 8, 8, 10, 0, tzinfo=TZ),
    )

    assert fake_source.minute_requests == []


@pytest.mark.parametrize(
    ("tail_at", "quality"),
    [
        (datetime(2026, 8, 7, 15, 0, tzinfo=TZ), QualityStatus.PARTIAL),
        (datetime(2026, 8, 6, 15, 0, tzinfo=TZ), QualityStatus.OK),
    ],
)
async def test_non_authoritative_tail_does_not_gain_weekend_freshness(
    repository, fake_source, monkeypatch, tail_at, quality
):
    repository.replace_trading_days(
        {date(2026, 8, 6), date(2026, 8, 7), date(2026, 8, 10)}
    )
    tail = _closed_session_authority(
        fake_source,
        "1m",
        tail_at,
        quality,
    )
    repository.commit_bars(
        BarSeriesKey(Market.SH, "600519", "1m", "none"),
        [tail],
        tail.acquired_at,
    )
    clock = [datetime(2026, 8, 8, 10, 0, tzinfo=TZ)]
    calls = 0

    async def empty_fetch(*args):
        nonlocal calls
        calls += 1
        return BarFetchBatch((), clock[0], "fixture", QualityStatus.OK, 0, 0)

    monkeypatch.setattr(fake_source, "fetch_minute_bars", empty_fetch)
    service = BarService(
        fake_source, repository, history_days=60, now_provider=lambda: clock[0]
    )
    request = (
        Market.SH,
        "600519",
        datetime(2026, 8, 8, 9, 30, tzinfo=TZ),
        datetime(2026, 8, 8, 10, 0, tzinfo=TZ),
        "1m",
        "none",
    )

    await service._fetch_minute_provider(*request)
    clock[0] += timedelta(seconds=61)
    await service._fetch_minute_provider(*request)

    assert calls == 2


async def test_daily_history_delegates_to_refresh_path_and_coalesces_same_key(
    repository, fake_source, monkeypatch
):
    trading_days = _trading_days_ending(date(2026, 8, 4), 80)
    target_days = trading_days[-60:]
    repository.replace_trading_days(set(trading_days))
    template = fake_source.bar_rows[1]
    refreshed_bars = [
        replace(
            template,
            bar_time=datetime(day.year, day.month, day.day, 15, 0, tzinfo=TZ),
            acquired_at=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
        )
        for day in target_days
    ]
    refresh_started = asyncio.Event()
    release_refresh = asyncio.Event()
    refresh_calls = 0
    refresh_time = datetime(2026, 8, 4, 16, 0, tzinfo=TZ)
    refresh_times: list[datetime] = []
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        now_provider=lambda: refresh_time,
    )

    async def refresh_bars(market, code, period, range_name, adjustment, now):
        nonlocal refresh_calls
        refresh_calls += 1
        refresh_times.append(now)
        refresh_started.set()
        await release_refresh.wait()
        state = repository.commit_bars(
            BarSeriesKey(market, code, period, adjustment), refreshed_bars, now
        )
        return CachedBarSeries(tuple(refreshed_bars), state, cache_hit=True)

    async def direct_provider_fetch_is_forbidden(*args, **kwargs):
        raise AssertionError("ensure_daily_history 不得直接调用数据源抓取入口")

    monkeypatch.setattr(service, "refresh_bars", refresh_bars)
    monkeypatch.setattr(
        service, "_fetch_daily_provider", direct_provider_fetch_is_forbidden
    )
    stock = Stock("600519", Market.SH, "贵州茅台")
    first = asyncio.create_task(service.ensure_daily_history(stock, date(2026, 8, 4)))
    second = asyncio.create_task(service.ensure_daily_history(stock, date(2026, 8, 4)))
    await asyncio.wait_for(refresh_started.wait(), timeout=1)

    assert refresh_calls == 1

    release_refresh.set()
    first_bars, second_bars = await asyncio.gather(first, second)

    assert len(first_bars) == 60
    assert second_bars == first_bars
    assert refresh_times == [refresh_time]


async def test_daily_history_requests_sixty_trading_days(repository, fake_source):
    trading_days = _trading_days_ending(date(2026, 8, 4), 80)
    repository.replace_trading_days(set(trading_days))
    service = BarService(fake_source, repository, history_days=60)

    await service.ensure_daily_history(Stock("600519", Market.SH, "贵州茅台"), date(2026, 8, 4))

    request = fake_source.daily_requests[0]
    assert request.code == "600519"
    assert request.end == date(2026, 8, 4)
    assert request.start == trading_days[-60]


async def test_daily_history_only_saves_latest_sixty_bars(repository, fake_source):
    template = fake_source.bar_rows[1]
    trading_days = _trading_days_ending(date(2026, 8, 4), 80)
    repository.replace_trading_days(set(trading_days))
    fake_source.bar_rows = [
        replace(
            template,
            bar_time=datetime(day.year, day.month, day.day, 15, 0, tzinfo=TZ),
        )
        for day in trading_days[-65:]
    ]
    service = BarService(fake_source, repository, history_days=60)

    bars = await service.ensure_daily_history(
        Stock("600519", Market.SH, "贵州茅台"), date(2026, 8, 4)
    )

    assert len(bars) == 60
    saved = repository.get_bars(
        Market.SH,
        "600519",
        "1d",
        datetime(1990, 1, 1, tzinfo=TZ),
        datetime(2026, 8, 4, 23, 59, tzinfo=TZ),
        "qfq",
    )
    assert saved == bars


@pytest.mark.parametrize(
    ("period", "range_name", "adjustment", "message"),
    [
        ("2m", "today", "none", "周期"),
        ("1m", "unknown", "none", "时间范围"),
        ("1m", "today", "bad", "复权"),
        ("1d", "today", "none", "今日视图"),
        ("1m", "5d", "qfq", "一分钟 K"),
    ],
)
async def test_get_bars_rejects_invalid_parameter_combinations(
    repository, fake_source, period, range_name, adjustment, message
):
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    with pytest.raises(ValueError, match=message):
        await service.get_bars(Market.SH, "600519", period, range_name, adjustment, now)


async def test_get_bars_rejects_naive_now(repository, fake_source):
    service = BarService(fake_source, repository, history_days=60)

    with pytest.raises(ValueError, match="时区"):
        await service.get_bars(
            Market.SH,
            "600519",
            "1m",
            "today",
            "none",
            datetime(2026, 8, 4, 10, 31, tzinfo=TZ).replace(tzinfo=None),
        )


async def test_today_uses_native_one_minute_source_from_open_to_now(repository, fake_source):
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    result = await service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    bars = list(result.bars)

    request = fake_source.minute_requests[0]
    assert request.period == "1m"
    assert request.start == datetime(2026, 8, 4, 9, 30, tzinfo=TZ)
    assert request.end == now
    assert all(bar.period == "1m" for bar in bars)


async def test_today_normalizes_aware_now_to_shanghai(repository, fake_source):
    service = BarService(fake_source, repository, history_days=60)
    utc = ZoneInfo("UTC")

    await service.refresh_bars(
        Market.SH,
        "600519",
        "1m",
        "today",
        "none",
        datetime(2026, 8, 4, 2, 31, tzinfo=utc),
    )

    request = fake_source.minute_requests[0]
    assert request.start == datetime(2026, 8, 4, 9, 30, tzinfo=TZ)
    assert request.end == datetime(2026, 8, 4, 10, 31, tzinfo=TZ)


async def test_repository_operations_do_not_block_event_loop(monkeypatch, repository, fake_source):
    service = BarService(fake_source, repository, history_days=60)
    loop = asyncio.get_running_loop()
    event_loop_thread = get_ident()
    read_started = Event()
    heartbeat_seen = Event()
    release_read = Event()
    heartbeat_before_release: list[bool] = []
    operation_threads: list[tuple[str, int]] = []
    original_get_bars = repository.get_bars
    original_commit_bars = repository.commit_bars
    block_first_read = True

    def controlled_get_bars(*args, **kwargs):
        nonlocal block_first_read
        operation_threads.append(("get", get_ident()))
        if block_first_read:
            block_first_read = False
            read_started.set()
            release_read.wait()
        return original_get_bars(*args, **kwargs)

    def recording_commit_bars(*args, **kwargs):
        operation_threads.append(("commit", get_ident()))
        return original_commit_bars(*args, **kwargs)

    async def heartbeat():
        await asyncio.sleep(0)
        heartbeat_seen.set()

    def control_blocked_read():
        if not read_started.wait(timeout=2):
            heartbeat_before_release.append(False)
            release_read.set()
            return
        loop.call_soon_threadsafe(asyncio.create_task, heartbeat())
        heartbeat_before_release.append(heartbeat_seen.wait(timeout=1))
        release_read.set()

    monkeypatch.setattr(repository, "get_bars", controlled_get_bars)
    monkeypatch.setattr(repository, "commit_bars", recording_commit_bars)
    controller = Thread(target=control_blocked_read)
    controller.start()
    try:
        await service.refresh_bars(
            Market.SH,
            "600519",
            "1m",
            "today",
            "none",
            datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
        )
    finally:
        release_read.set()
        controller.join(timeout=2)

    assert heartbeat_before_release == [True]
    assert [name for name, _ in operation_threads] == [
        "get",
        "commit",
        "get",
        "commit",
    ]
    assert all(thread_id != event_loop_thread for _, thread_id in operation_threads)


async def test_cancellation_does_not_cancel_shared_repository_thread(
    monkeypatch, repository, fake_source
):
    read_started = Event()
    release_read = Event()
    original_get_snapshot = repository.get_bar_series_snapshot

    def blocking_get_snapshot(*args, **kwargs):
        read_started.set()
        release_read.wait()
        return original_get_snapshot(*args, **kwargs)

    monkeypatch.setattr(repository, "get_bar_series_snapshot", blocking_get_snapshot)
    service = BarService(fake_source, repository, history_days=60)
    task = asyncio.create_task(
        service.read_cached_bars(
            Market.SH,
            "600519",
            "1m",
            "today",
            "none",
            datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
        )
    )
    assert await asyncio.to_thread(read_started.wait, 2)

    task.cancel()
    await asyncio.sleep(0)

    assert not task.done()
    release_read.set()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_daily_history_write_runs_outside_event_loop(monkeypatch, repository, fake_source):
    repository.replace_trading_days(set(_trading_days_ending(date(2026, 8, 4), 80)))
    event_loop_thread = get_ident()
    write_threads: list[int] = []
    original_commit_bars = repository.commit_bars

    def recording_commit_bars(*args, **kwargs):
        write_threads.append(get_ident())
        return original_commit_bars(*args, **kwargs)

    monkeypatch.setattr(repository, "commit_bars", recording_commit_bars)
    service = BarService(fake_source, repository, history_days=60)

    await service.ensure_daily_history(Stock("600519", Market.SH, "贵州茅台"), date(2026, 8, 4))

    assert len(write_threads) == 2
    assert all(thread_id != event_loop_thread for thread_id in write_threads)


async def test_history_bootstrap_stock_list_runs_outside_event_loop(
    monkeypatch, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    event_loop_thread = get_ident()
    read_threads: list[int] = []
    original_list_all_stocks = repository.list_all_stocks

    def recording_list_all_stocks():
        read_threads.append(get_ident())
        return original_list_all_stocks()

    async def do_nothing(stock, end_date):
        return []

    monkeypatch.setattr(repository, "list_all_stocks", recording_list_all_stocks)
    service = BarService(fake_source, repository, history_days=60)
    monkeypatch.setattr(service, "ensure_daily_history", do_nothing)

    await HistoryBootstrapper(service, repository, delay_seconds=0).run()

    assert len(read_threads) == 1
    assert read_threads[0] != event_loop_thread


def test_query_validation_uses_dedicated_exception(repository, fake_source):
    from a_share_radar.services.bar_service import BarQueryValidationError

    service = BarService(fake_source, repository, history_days=60)

    with pytest.raises(BarQueryValidationError, match="今日视图"):
        service._validate("1d", "today", "none")


async def test_minute_source_failure_returns_saved_bars(repository, fake_source):
    repository.upsert_bars([fake_source.bar_rows[0]])
    fake_source.minute_error = RuntimeError("模拟分钟接口不可用")
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    result = await service.get_bars(Market.SH, "600519", "1m", "today", "none", now)
    await service.coordinator.join()

    assert result == [fake_source.bar_rows[0]]


async def test_minute_source_failure_without_cache_returns_empty_bars(repository, fake_source):
    fake_source.minute_error = RuntimeError("模拟分钟接口不可用")
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    bars = await service.get_bars(Market.SH, "600519", "1m", "today", "none", now)
    await service.coordinator.join()

    with repository.database.lock:
        audits = repository.database.connection.execute(
            "SELECT status, quality_status, raw_row_count FROM bar_range_check"
        ).fetchall()
    assert bars == []
    assert audits == [("failed", "error", 0)]


def test_history_range_keeps_period_bar_when_its_period_overlaps_request(fake_source):
    weekly_bar = replace(
        fake_source.bar_rows[0],
        period="1w",
        bar_time=datetime(2026, 8, 7, 15, 0, tzinfo=TZ),
    )

    selected = BarService._bars_in_requested_range(
        "history",
        [weekly_bar],
        date(2026, 8, 3),
        date(2026, 8, 6),
    )

    assert selected == [weekly_bar]


async def test_period_ingestion_audit_keeps_daily_provider_raw_row_count(
    repository, fake_source, monkeypatch
):
    weekly_bar = replace(
        fake_source.bar_rows[0],
        period="1w",
        bar_time=datetime(2026, 8, 7, 15, 0, tzinfo=TZ),
    )

    async def fetch_period(*args, **kwargs):
        return BarFetchBatch(
            bars=(weekly_bar,),
            acquired_at=weekly_bar.acquired_at,
            source="fixture-daily-aggregate",
            quality_status=QualityStatus.OK,
            raw_row_count=5,
            invalid_row_count=0,
        )

    monkeypatch.setattr(fake_source, "fetch_daily_bars", fetch_period)
    service = BarService(fake_source, repository, history_days=60)

    await service._fetch_daily_provider(
        Market.SH,
        "600519",
        date(2026, 8, 3),
        date(2026, 8, 7),
        "1w",
        "none",
    )

    audit = repository.latest_bar_ingestion(Market.SH, "600519", "1w", "none")
    assert audit is not None
    assert audit.raw_row_count == 5


async def test_daily_query_fills_lagged_today_bar_from_latest_quote(repository, fake_source):
    quote_time = datetime(2026, 8, 7, 15, 56, tzinfo=TZ)
    repository.commit_snapshot_success(
        [
            QuoteSnapshot(
                "600519",
                Market.SH,
                "贵州茅台",
                quote_time,
                1410.0,
                1.44,
                20.0,
                1390.0,
                1420.0,
                1388.0,
                1390.0,
                123456,
                172900000.0,
                0.38,
                1760000000000.0,
                "fixture-quote",
                QualityStatus.OK,
            )
        ],
        started_at=quote_time,
        source="fixture-quote",
        market_time=quote_time,
        expected_row_count=1,
        quality_status="ok",
    )
    repository.upsert_bars(
        [
            Bar(
                "600519",
                Market.SH,
                "1d",
                "qfq",
                datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
                1380.0,
                1392.0,
                1370.0,
                1390.0,
                100000,
                139000000.0,
                "fixture-history",
                True,
            )
        ]
    )
    fake_source.bar_rows = []
    service = BarService(fake_source, repository, history_days=60)

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "60d",
        "qfq",
        quote_time,
    )
    bars = list(result.bars)

    assert fake_source.daily_requests[-1].start == date(2026, 8, 7)
    assert bars[-1].bar_time == datetime(2026, 8, 7, 15, 0, tzinfo=TZ)
    assert bars[-1].open_price == 1390.0
    assert bars[-1].high_price == 1420.0
    assert bars[-1].low_price == 1388.0
    assert bars[-1].close_price == 1410.0
    assert bars[-1].volume == 123456
    assert bars[-1].amount == 172900000.0
    assert bars[-1].source == "fixture-quote"
    assert bars[-1].is_complete is True
    assert bars[-1].quality_status is QualityStatus.PARTIAL


async def test_daily_query_refetches_partial_tail_and_overwrites_flat_quote_bar(
    repository, fake_source
):
    repository.upsert_bars(
        [
            Bar(
                "600519",
                Market.SH,
                "1d",
                "qfq",
                datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
                38.0,
                40.0,
                37.0,
                39.0,
                50_000_000,
                1_950_000_000.0,
                "fixture-history",
                True,
                datetime(2026, 8, 6, 15, 20, tzinfo=TZ),
                QualityStatus.OK,
            ),
            Bar(
                "600519",
                Market.SH,
                "1d",
                "qfq",
                datetime(2026, 8, 7, 15, 0, tzinfo=TZ),
                42.09,
                42.09,
                42.09,
                42.09,
                77_441_700,
                3_195_898_000.0,
                "fixture-quote",
                True,
                datetime(2026, 8, 7, 15, 1, tzinfo=TZ),
                QualityStatus.PARTIAL,
            ),
        ]
    )
    fake_source.bar_rows = [
        Bar(
            "600519",
            Market.SH,
            "1d",
            "qfq",
            datetime(2026, 8, 7, 15, 0, tzinfo=TZ),
            41.02,
            42.09,
            40.20,
            42.09,
            77_441_700,
            3_195_898_000.0,
            "fixture-tencent",
            True,
            datetime(2026, 8, 7, 17, 0, tzinfo=TZ),
            QualityStatus.OK,
        )
    ]
    service = BarService(fake_source, repository, history_days=60, query_ttl_seconds=0)

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "60d",
        "qfq",
        datetime(2026, 8, 7, 17, 30, tzinfo=TZ),
    )
    bars = list(result.bars)

    assert fake_source.daily_requests[-1].start == date(2026, 8, 7)
    assert fake_source.daily_requests[-1].end == date(2026, 8, 7)
    assert bars[-1].open_price == 41.02
    assert bars[-1].high_price == 42.09
    assert bars[-1].low_price == 40.20
    assert bars[-1].close_price == 42.09
    assert bars[-1].source == "fixture-tencent"
    assert bars[-1].quality_status is QualityStatus.OK


async def test_daily_query_backfills_missing_history_before_fresh_cached_tail(
    repository, fake_source
):
    now = datetime(2026, 8, 4, 15, 30, tzinfo=TZ)
    requested_start = (now - timedelta(days=370)).date()
    first_historical_day = requested_start + timedelta(days=1)
    cached_tail = replace(
        fake_source.bar_rows[1],
        bar_time=datetime(2026, 8, 4, 15, 0, tzinfo=TZ),
        acquired_at=now,
    )
    historical_bar = replace(
        cached_tail,
        bar_time=datetime(
            first_historical_day.year,
            first_historical_day.month,
            first_historical_day.day,
            15,
            0,
            tzinfo=TZ,
        ),
    )
    fake_source.bar_rows = [historical_bar, cached_tail]
    service = BarService(fake_source, repository, history_days=60)

    initial = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "60d",
        "qfq",
        now,
    )
    initial_bars = list(initial.bars)
    assert [bar.bar_time.date() for bar in initial_bars] == [now.date()]
    fake_source.daily_requests.clear()

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "1y",
        "qfq",
        now,
    )
    bars = list(result.bars)

    assert fake_source.daily_requests[-1].start == requested_start
    assert bars[0].bar_time.date() == first_historical_day
    assert bars[-1].bar_time.date() == now.date()


async def test_daily_query_aggregates_today_from_thirty_minute_bars_when_quote_has_no_ohlc(
    repository, fake_source
):
    quote_time = datetime(2026, 8, 7, 15, 5, tzinfo=TZ)
    repository.commit_snapshot_success(
        [
            QuoteSnapshot(
                "600519",
                Market.SH,
                "贵州茅台",
                quote_time,
                42.09,
                1.23,
                0.51,
                None,
                None,
                None,
                41.58,
                3_600,
                151_524.0,
                0.1,
                1_000_000_000.0,
                "fixture-tencent-quote",
                QualityStatus.PARTIAL,
            )
        ],
        started_at=quote_time,
        source="fixture-tencent-quote",
        market_time=quote_time,
        expected_row_count=1,
        quality_status="partial",
    )
    repository.upsert_bars(
        [
            Bar(
                "600519",
                Market.SH,
                "1d",
                "qfq",
                datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
                40.0,
                41.0,
                39.0,
                40.8,
                10_000_000,
                408_000_000.0,
                "fixture-history",
                True,
                datetime(2026, 8, 6, 15, 20, tzinfo=TZ),
                QualityStatus.OK,
            )
        ]
    )
    fake_source.bar_rows = [
        Bar(
            "600519",
            Market.SH,
            "30m",
            "none",
            datetime(2026, 8, 7, 10, 0, tzinfo=TZ),
            41.02,
            41.39,
            40.20,
            41.06,
            25_245_724,
            1_025_000_000.0,
            "fixture-minute",
            True,
        ),
        Bar(
            "600519",
            Market.SH,
            "30m",
            "none",
            datetime(2026, 8, 7, 15, 0, tzinfo=TZ),
            41.69,
            42.09,
            41.62,
            42.09,
            7_244_110,
            305_000_000.0,
            "fixture-minute",
            True,
        ),
    ]
    service = BarService(fake_source, repository, history_days=60, query_ttl_seconds=0)

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "60d",
        "qfq",
        datetime(2026, 8, 7, 15, 30, tzinfo=TZ),
    )
    bars = list(result.bars)

    assert fake_source.daily_requests[-1].start == date(2026, 8, 7)
    assert fake_source.minute_requests[-1].period == "30m"
    assert fake_source.minute_requests[-1].adjustment == "none"
    assert bars[-1].bar_time == datetime(2026, 8, 7, 15, 0, tzinfo=TZ)
    assert bars[-1].open_price == 41.02
    assert bars[-1].high_price == 42.09
    assert bars[-1].low_price == 40.20
    assert bars[-1].close_price == 42.09
    assert bars[-1].volume == 32_489_834
    assert bars[-1].amount == 1_330_000_000.0
    assert bars[-1].source == "intraday-30m"
    assert bars[-1].quality_status is QualityStatus.PARTIAL


async def test_daily_query_repairs_confirmed_bars_with_suspicious_volume_unit(
    repository, fake_source
):
    fake_source.bar_rows = [
        Bar(
            "600519",
            Market.SH,
            "1d",
            "qfq",
            datetime(2026, 8, 5, 15, 0, tzinfo=TZ),
            5.30,
            5.33,
            5.21,
            5.26,
            130_713,
            68_735_600.0,
            "fixture-tencent",
            True,
            datetime(2026, 8, 5, 17, 0, tzinfo=TZ),
            QualityStatus.OK,
        ),
        Bar(
            "600519",
            Market.SH,
            "1d",
            "qfq",
            datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
            5.27,
            5.29,
            5.16,
            5.25,
            11_737_600,
            61_304_500.0,
            "fixture-tencent",
            True,
            datetime(2026, 8, 6, 17, 0, tzinfo=TZ),
            QualityStatus.OK,
        ),
    ]
    service = BarService(fake_source, repository, history_days=60, query_ttl_seconds=0)
    await service._fetch_daily_provider(
        Market.SH, "600519", date(2026, 8, 5), date(2026, 8, 6), "1d", "qfq"
    )
    fake_source.daily_requests.clear()
    fake_source.bar_rows = [
        replace(fake_source.bar_rows[0], volume=13_071_300),
        fake_source.bar_rows[1],
    ]

    result = await service.refresh_bars(
        Market.SH,
        "600519",
        "1d",
        "60d",
        "qfq",
        datetime(2026, 8, 6, 17, 30, tzinfo=TZ),
    )
    bars = list(result.bars)

    assert fake_source.daily_requests[-1].start == date(2026, 8, 5)
    assert fake_source.daily_requests[-1].end == date(2026, 8, 6)
    assert bars[-2].bar_time.date() == date(2026, 8, 5)
    assert bars[-2].volume == 13_071_300


async def test_same_key_concurrent_requests_access_source_serially(
    monkeypatch, repository, fake_source
):
    active = 0
    maximum_active = 0
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    async def controlled_fetch(code, start, end, period, adjustment):
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        if not first_started.is_set():
            first_started.set()
            await release_first.wait()
        await asyncio.sleep(0)
        active -= 1
        return [fake_source.bar_rows[0]]

    monkeypatch.setattr(fake_source, "fetch_minute_bars", controlled_fetch)
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    first = asyncio.create_task(
        service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    )
    await first_started.wait()
    second = asyncio.create_task(
        service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    )
    await asyncio.sleep(0)

    assert maximum_active == 1
    assert service.inflight_count == 1
    release_first.set()
    await asyncio.gather(first, second)
    assert maximum_active == 1
    assert service.inflight_count == 0


async def test_keyed_locks_are_reclaimed_after_multiple_keys(repository, fake_source):
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    await service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    await service.refresh_bars(Market.SZ, "000001", "1m", "today", "none", now)

    assert service.inflight_count == 0


async def test_keyed_lock_is_reclaimed_after_source_error(repository, fake_source):
    fake_source.minute_error = RuntimeError("模拟分钟接口不可用")
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)

    bars = await service.get_bars(Market.SH, "600519", "1m", "today", "none", now)

    await service.coordinator.join()
    assert bars == []
    assert service.inflight_count == 0


async def test_waiter_cancellation_keeps_lock_until_holder_exits(
    monkeypatch, repository, fake_source
):
    started = asyncio.Event()
    release = asyncio.Event()

    async def controlled_fetch(code, start, end, period, adjustment):
        started.set()
        await release.wait()
        return [fake_source.bar_rows[0]]

    monkeypatch.setattr(fake_source, "fetch_minute_bars", controlled_fetch)
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    holder = asyncio.create_task(
        service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    )
    await started.wait()
    waiter = asyncio.create_task(
        service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    )
    await asyncio.sleep(0)

    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert service.inflight_count == 1

    release.set()
    await holder
    assert service.inflight_count == 0


async def test_only_waiter_cancellation_leaves_shared_fetch_for_service_shutdown(
    monkeypatch, repository, fake_source
):
    started = asyncio.Event()

    async def wait_forever(code, start, end, period, adjustment):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(fake_source, "fetch_minute_bars", wait_forever)
    service = BarService(fake_source, repository, history_days=60)
    now = datetime(2026, 8, 4, 10, 31, tzinfo=TZ)
    holder = asyncio.create_task(
        service.refresh_bars(Market.SH, "600519", "1m", "today", "none", now)
    )
    await started.wait()

    holder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder

    assert service.inflight_count == 1
    await service.close()
    assert service.inflight_count == 0


async def test_history_bootstrapper_continues_after_one_stock_fails(
    monkeypatch, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    service = BarService(fake_source, repository, history_days=60)
    attempted: list[str] = []

    async def ensure(stock, end_date):
        attempted.append(stock.code)
        if stock.code == "600519":
            raise RuntimeError("模拟单股失败")
        return []

    monkeypatch.setattr(service, "ensure_daily_history", ensure)

    await HistoryBootstrapper(service, repository, delay_seconds=0).run()

    assert attempted == ["600519", "000001"]


async def test_history_bootstrapper_batches_with_cursor_and_skips_new_batch_when_open(
    monkeypatch, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    service = BarService(fake_source, repository, history_days=60)
    attempted: list[str] = []

    async def ensure(stock, end_date):
        attempted.append(stock.code)
        return []

    monkeypatch.setattr(service, "ensure_daily_history", ensure)
    bootstrapper = HistoryBootstrapper(
        service,
        repository,
        delay_seconds=0,
        batch_size=1,
    )

    await bootstrapper.run_batch(market_open=True)
    await bootstrapper.run_batch(market_open=False)
    await bootstrapper.run_batch(market_open=False)

    assert attempted == ["600519", "000001"]


async def test_history_bootstrapper_cursor_stops_at_safe_boundary_when_market_opens(
    monkeypatch, repository, fake_source
):
    repository.upsert_stocks(fake_source.stock_rows)
    service = BarService(fake_source, repository, history_days=60)
    attempted: list[str] = []

    async def ensure(stock, end_date):
        attempted.append(stock.code)
        return []

    checks = iter((False, False, True))
    monkeypatch.setattr(service, "ensure_daily_history", ensure)
    bootstrapper = HistoryBootstrapper(
        service,
        repository,
        delay_seconds=0,
        batch_size=2,
    )

    await bootstrapper.run_batch(market_open=lambda: next(checks))
    await bootstrapper.run_batch(market_open=False)

    assert attempted == ["600519", "000001", "600519"]


async def test_history_bootstrapper_exits_when_cancelled(repository, fake_source):
    repository.upsert_stocks(fake_source.stock_rows)
    service = BarService(fake_source, repository, history_days=60)
    started = asyncio.Event()

    async def wait_forever(stock, end_date):
        started.set()
        await asyncio.Event().wait()

    service.ensure_daily_history = wait_forever
    task = asyncio.create_task(HistoryBootstrapper(service, repository, delay_seconds=0).run())
    await started.wait()

    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task


async def test_bar_service_close_does_not_close_injected_shared_coordinator(
    repository, fake_source
):
    coordinator = RefreshCoordinator(worker_count=1)
    await coordinator.start()
    service = BarService(
        fake_source,
        repository,
        history_days=60,
        coordinator=coordinator,
    )

    await service.close()

    assert coordinator._closed is False
    await coordinator.close()


def test_create_app_exposes_injected_repository_and_bar_service_without_lifespan(
    repository, fake_source
):
    app = create_app(source=fake_source, database=repository.database)

    assert app.state.repository.database is repository.database
    assert app.state.bar_service.repository is app.state.repository
    assert app.state.bar_service.source is fake_source
