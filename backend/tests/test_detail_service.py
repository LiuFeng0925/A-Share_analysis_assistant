import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.cache_state import (
    BarSeriesKey,
    BarSeriesState,
    IndicatorBundleState,
    RefreshPriority,
    RefreshStatus,
)
from a_share_radar.domain.models import Bar, Market, QualityStatus
from a_share_radar.services.bar_service import CachedBarSeries
from a_share_radar.services.detail_service import DetailService
from a_share_radar.services.indicator_service import IndicatorBundle
from a_share_radar.services.refresh_coordinator import ActiveSeriesRegistry
from a_share_radar.storage.repository import StockQuoteRow

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 11, 14, 31, tzinfo=TZ)
KEY = BarSeriesKey(Market.SH, "600519", "30m", "qfq")


def stock(*, captured_at: datetime | None = NOW) -> StockQuoteRow:
    return StockQuoteRow(
        code="600519",
        market=Market.SH,
        name="贵州茅台",
        list_status="L",
        list_date=None,
        captured_at=captured_at,
        latest_price=1500.0,
        change_percent=1.0,
        change_amount=15.0,
        open_price=1480.0,
        high_price=1510.0,
        low_price=1475.0,
        previous_close=1485.0,
        volume=100,
        amount=150_000.0,
        turnover_rate=0.1,
        total_market_cap=1_000_000.0,
        source="fixture",
        quality_status=QualityStatus.OK,
    )


def bar(
    minute: int,
    *,
    close_price: float = 1500.0,
    is_complete: bool = True,
) -> Bar:
    return Bar(
        code="600519",
        market=Market.SH,
        period="30m",
        adjustment="qfq",
        bar_time=datetime(2026, 8, 11, 14, minute, tzinfo=TZ),
        open_price=1490.0,
        high_price=1510.0,
        low_price=1480.0,
        close_price=close_price,
        volume=100,
        amount=150_000.0,
        source="fixture",
        is_complete=is_complete,
    )


def bar_state(
    version: int = 7,
    *,
    status: RefreshStatus = RefreshStatus.FRESH,
) -> BarSeriesState:
    return BarSeriesState(
        key=KEY,
        bar_version=version,
        last_completed_bar_time=datetime(2026, 8, 11, 14, 0, tzinfo=TZ),
        current_bar_time=datetime(2026, 8, 11, 14, 30, tzinfo=TZ),
        last_success_at=NOW,
        quality_status=QualityStatus.OK,
        refresh_status=status,
        last_error=None,
    )


def indicator_bundle(
    version: int = 4,
    *,
    source_bar_version: int = 7,
    status: RefreshStatus = RefreshStatus.FRESH,
) -> IndicatorBundle:
    return IndicatorBundle(
        macd=None,
        kdj=None,
        boll=None,
        bbiboll=None,
        psy=None,
        dmi=None,
        state=IndicatorBundleState(
            key=KEY,
            indicator_version=version,
            source_bar_version=source_bar_version,
            calculated_at=NOW,
            refresh_status=status,
            last_error=None,
        ),
    )


class FakeRepository:
    def __init__(self, current_stock: StockQuoteRow | None, state: BarSeriesState):
        self.current_stock = current_stock
        self.state = state
        self.changes: list[Bar] = []
        self.change_calls = 0
        self.indicator_state: IndicatorBundleState | None = None
        self.next_state: BarSeriesState | None = None
        self.state_reads = 0
        self.requires_replace_all = False

    def get_stock(self, market: Market, code: str) -> StockQuoteRow | None:
        assert (market, code) == (Market.SH, "600519")
        return self.current_stock

    def get_bar_series_state(self, key: BarSeriesKey) -> BarSeriesState | None:
        assert key == KEY
        self.state_reads += 1
        if self.next_state is not None and self.state_reads > 1:
            return self.next_state
        return self.state

    def get_bar_changes_since_version(self, key, version, start, end):
        assert key == KEY
        assert start <= end
        self.change_calls += 1
        return [item for item in self.changes if start <= item.bar_time <= end]

    def bar_updates_require_replace_all(self, key, version):
        assert key == KEY
        return self.requires_replace_all

    def get_indicator_bundle_state(self, key):
        assert key == KEY
        return self.indicator_state


class FakeBarService:
    def __init__(self, cached: CachedBarSeries):
        self.cached = cached
        self.next_cached: CachedBarSeries | None = None
        self.read_calls = 0
        self.refresh_calls: list[tuple[RefreshPriority, str]] = []

    async def read_cached_bars(
        self, market, code, period, range_name, adjustment, now
    ) -> CachedBarSeries:
        assert (market, code, period, adjustment) == (
            Market.SH,
            "600519",
            "30m",
            "qfq",
        )
        assert range_name == "60d"
        assert now == NOW
        self.read_calls += 1
        if self.next_cached is not None and self.read_calls > 1:
            return self.next_cached
        return self.cached

    async def latest_ingestion(self, market, code, period, adjustment):
        return None

    async def request_refresh(
        self, market, code, period, range_name, adjustment, now, priority
    ) -> bool:
        self.refresh_calls.append((priority, range_name))
        return True


class FakeIndicatorService:
    def __init__(self, bundle: IndicatorBundle | None):
        self.bundle = bundle
        self.refresh_calls: list[tuple[int, RefreshPriority]] = []

    async def get_cached_bundle(self, key: BarSeriesKey) -> IndicatorBundle | None:
        assert key == KEY
        return self.bundle

    async def request_bundle_refresh(
        self, current_stock, now, key, source_bar_version, priority
    ) -> bool:
        assert current_stock.code == "600519"
        assert now == NOW
        assert key == KEY
        self.refresh_calls.append((source_bar_version, priority))
        return True


def make_service(
    *,
    state: BarSeriesState | None = None,
    bars: tuple[Bar, ...] | None = None,
    bundle: IndicatorBundle | None = None,
    current_stock: StockQuoteRow | None = None,
):
    resolved_state = state or bar_state()
    repository = FakeRepository(current_stock or stock(), resolved_state)
    bar_service = FakeBarService(
        CachedBarSeries(
            bars=bars if bars is not None else (bar(0), bar(30, is_complete=False)),
            state=resolved_state,
            cache_hit=bool(bars is None or bars),
        )
    )
    indicator_service = FakeIndicatorService(
        bundle if bundle is not None else indicator_bundle()
    )
    repository.indicator_state = (
        indicator_service.bundle.state if indicator_service.bundle is not None else None
    )
    registry = ActiveSeriesRegistry()
    service = DetailService(
        repository,
        bar_service,
        indicator_service,
        registry,
    )
    return service, repository, bar_service, indicator_service, registry


async def test_snapshot_immediately_returns_cache_and_submits_active_refreshes():
    service, _, bars, indicators, registry = make_service()

    result = await asyncio.wait_for(
        service.get_snapshot(
            Market.SH, "600519", "30m", "60d", "qfq", NOW
        ),
        timeout=0.2,
    )

    assert len(result.bars.items) == 2
    assert result.versions.quote == NOW.isoformat()
    assert result.versions.bar == 7
    assert result.versions.indicator == 4
    assert result.versions.indicator_source_bar == 7
    assert result.status.bars is RefreshStatus.FRESH
    assert result.status.indicators is RefreshStatus.FRESH
    assert bars.refresh_calls == [(RefreshPriority.ACTIVE_DETAIL, "60d")]
    assert indicators.refresh_calls == [(7, RefreshPriority.ACTIVE_DETAIL)]
    assert registry.list_active(NOW) == (KEY,)


async def test_prefetch_uses_lower_priority_without_registering_active_series():
    service, _, bars, indicators, registry = make_service()

    await service.get_snapshot(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        intent="prefetch",
    )

    assert bars.refresh_calls == [(RefreshPriority.DETAIL_PREFETCH, "60d")]
    assert indicators.refresh_calls == [(7, RefreshPriority.DETAIL_PREFETCH)]
    assert registry.list_active(NOW) == ()


async def test_snapshot_without_bars_returns_preparing_and_only_requests_bars():
    state = bar_state(0, status=RefreshStatus.PREPARING)
    service, _, bars, indicators, _ = make_service(
        state=state,
        bars=(),
        bundle=IndicatorBundle(
            None,
            None,
            None,
            None,
            None,
            None,
            IndicatorBundleState(
                KEY,
                0,
                0,
                None,
                RefreshStatus.PREPARING,
                None,
            ),
        ),
    )
    indicators.bundle = None

    result = await service.get_snapshot(
        Market.SH, "600519", "30m", "60d", "qfq", NOW
    )

    assert result.bars.items == ()
    assert result.status.bars is RefreshStatus.PREPARING
    assert result.status.indicators is RefreshStatus.PREPARING
    assert bars.refresh_calls == [(RefreshPriority.ACTIVE_DETAIL, "60d")]
    assert indicators.refresh_calls == []


async def test_updates_with_unchanged_versions_omit_large_payloads():
    service, repository, _, _, _ = make_service()

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.stock is None
    assert result.bars is None
    assert result.indicators is None
    assert repository.change_calls == 0


async def test_updates_do_not_miss_a_bar_version_committed_during_version_check():
    service, repository, _, _, _ = make_service(state=bar_state(7))
    repository.next_state = bar_state(8)
    repository.changes = [bar(30, close_price=1501.0, is_complete=False)]

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.versions.bar == 8
    assert result.bars is not None
    assert result.bars.replace_all is False
    assert len(result.bars.upsert) == 1


async def test_updates_upsert_only_the_changed_dynamic_bar():
    service, repository, _, _, _ = make_service(state=bar_state(8))
    repository.changes = [bar(30, close_price=1501.0, is_complete=False)]

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is False
    assert len(result.bars.upsert) == 1
    assert result.bars.upsert[0].is_complete is False


async def test_updates_return_all_new_bars_after_client_was_offline():
    service, repository, _, _, _ = make_service(state=bar_state(9))
    repository.changes = [bar(0), bar(30, is_complete=False)]

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is False
    assert [item.bar_time.minute for item in result.bars.upsert] == [0, 30]


@pytest.mark.parametrize("client_version", [0, 10])
async def test_updates_replace_all_for_zero_or_future_client_version(client_version):
    service, repository, bars, _, _ = make_service(state=bar_state(7))

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=client_version,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is True
    assert result.bars.upsert == bars.cached.bars
    assert repository.change_calls == 0


async def test_updates_replace_all_when_changed_version_cannot_be_traced_in_range():
    service, repository, bars, _, _ = make_service(state=bar_state(8))
    repository.changes = []

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is True
    assert result.bars.upsert == bars.cached.bars


async def test_updates_replace_all_when_version_contains_change_outside_current_range():
    service, repository, bars, _, _ = make_service(state=bar_state(9))
    repository.changes = [
        replace(bar(0), bar_time=datetime(2026, 1, 5, 15, 0, tzinfo=TZ)),
        bar(30, is_complete=False),
    ]

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is True
    assert result.bars.upsert == bars.cached.bars


async def test_updates_replace_all_when_repository_removed_legacy_period_key():
    service, repository, bars, _, _ = make_service(state=bar_state(8))
    repository.changes = [bar(30, is_complete=False)]
    repository.requires_replace_all = True

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.bars is not None
    assert result.bars.replace_all is True
    assert result.bars.upsert == bars.cached.bars


async def test_lagging_indicators_return_previous_bundle_as_refreshing():
    old_bundle = indicator_bundle(source_bar_version=6)
    service, _, _, indicators, _ = make_service(bundle=old_bundle)

    result = await service.get_snapshot(
        Market.SH, "600519", "30m", "60d", "qfq", NOW
    )

    assert result.indicators is old_bundle
    assert result.status.indicators is RefreshStatus.REFRESHING
    assert indicators.refresh_calls == [(7, RefreshPriority.ACTIVE_DETAIL)]


async def test_snapshot_rereads_atomic_bars_when_indicator_source_is_ahead():
    ahead_bundle = indicator_bundle(source_bar_version=8)
    service, _, bars, indicators, _ = make_service(bundle=ahead_bundle)
    bars.next_cached = CachedBarSeries(
        bars=(bar(0), bar(30, close_price=1501.0, is_complete=False)),
        state=bar_state(8),
        cache_hit=True,
    )

    result = await service.get_snapshot(
        Market.SH, "600519", "30m", "60d", "qfq", NOW
    )

    assert bars.read_calls == 2
    assert result.versions.bar == 8
    assert result.versions.indicator_source_bar == 8
    assert result.status.indicators is RefreshStatus.FRESH
    assert indicators.refresh_calls == [(8, RefreshPriority.ACTIVE_DETAIL)]


async def test_snapshot_never_marks_indicator_ahead_of_bars_as_fresh():
    ahead_bundle = indicator_bundle(source_bar_version=8)
    service, _, bars, _, _ = make_service(bundle=ahead_bundle)

    result = await service.get_snapshot(
        Market.SH, "600519", "30m", "60d", "qfq", NOW
    )

    assert bars.read_calls == 2
    assert result.versions.bar == 7
    assert result.versions.indicator_source_bar == 8
    assert result.status.indicators is RefreshStatus.REFRESHING


async def test_updates_return_changed_old_bundle_while_latest_version_is_calculating():
    old_bundle = indicator_bundle(version=4, source_bar_version=6)
    service, _, _, indicators, _ = make_service(bundle=old_bundle)

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=3,
    )

    assert result.indicators is old_bundle
    assert result.status.indicators is RefreshStatus.REFRESHING
    assert indicators.refresh_calls[-1] == (7, RefreshPriority.ACTIVE_DETAIL)


async def test_updates_keep_returning_old_bundle_when_source_version_is_lagging():
    old_bundle = indicator_bundle(version=4, source_bar_version=6)
    service, _, _, indicators, _ = make_service(bundle=old_bundle)

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.indicators is old_bundle
    assert result.status.indicators is RefreshStatus.REFRESHING
    assert indicators.refresh_calls[-1] == (7, RefreshPriority.ACTIVE_DETAIL)


async def test_quote_change_returns_stock_without_forcing_other_payloads():
    changed_at = NOW + timedelta(minutes=1)
    service, repository, _, _, _ = make_service(
        current_stock=stock(captured_at=changed_at)
    )
    repository.current_stock = stock(captured_at=changed_at)

    result = await service.get_updates(
        Market.SH,
        "600519",
        "30m",
        "60d",
        "qfq",
        NOW,
        quote_version=NOW.isoformat(),
        bar_version=7,
        indicator_version=4,
    )

    assert result.stock is not None
    assert result.stock.captured_at == changed_at
    assert result.bars is None
    assert result.indicators is None
