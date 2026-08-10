from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from a_share_radar.domain.indicators import BandQuality, KdjQuality, KdjSignal, MacdQuality
from a_share_radar.domain.models import Bar, Market, QualityStatus, QuoteSnapshot, Stock
from a_share_radar.services.indicator_service import (
    DMI_ALGORITHM_VERSION,
    MACD_DIVERGENCE_ALGORITHM_VERSION,
    IndicatorService,
)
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


async def test_indicator_service_get_stock_macd_fetches_period_bars_before_calculating(
    repository,
):
    now = datetime(2026, 7, 11, 11, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(40)]
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)

    calculation = await IndicatorService(repository, bar_service).get_stock_macd(
        stock,
        now,
        market_open=True,
        period="5m",
    )

    assert bar_service.calls == [(Market.SH, "600519", "5m", "60d", "qfq")]
    assert calculation is not None
    assert calculation.summary.period == "5m"
    assert calculation.summary.quality is not MacdQuality.INSUFFICIENT
    assert calculation.summary.market_time == bars[-1].bar_time


async def test_indicator_service_get_stock_macd_refreshes_stale_cached_minute_result(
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
    assert calculation.summary.calculated_at == second_now
    assert calculation.summary.market_time == refreshed_tail.bar_time


async def test_indicator_service_get_stock_macd_refreshes_daily_when_intraday_quote_updates(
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

    await service.get_stock_macd(stock, first_now, market_open=True, period="1d")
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
    assert calculation.summary.calculated_at == second_now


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
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)

    calculation = await IndicatorService(repository, bar_service).get_stock_kdj(
        stock,
        now,
        market_open=True,
        period="5m",
    )

    assert bar_service.calls == [(Market.SH, "600519", "5m", "60d", "qfq")]
    assert calculation is not None
    assert calculation.summary.period == "5m"
    assert calculation.summary.quality is KdjQuality.PARTIAL
    assert calculation.summary.market_time == bars[-1].bar_time


async def test_indicator_service_按需准备同一周期K线并刷新两类布林指标(repository):
    now = datetime(2026, 7, 11, 15, 0, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({now.date()})
    bars = [five_minute_bar(index, 10.0 + index * 0.02) for index in range(180)]
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    service = IndicatorService(repository, bar_service)

    boll = await service.get_stock_boll(stock, now, market_open=True, period="5m")
    bbiboll = await service.get_stock_bbiboll(stock, now, market_open=True, period="5m")

    assert boll is not None
    assert bbiboll is not None
    assert boll.summary.quality is not BandQuality.INSUFFICIENT
    assert bbiboll.summary.quality is not BandQuality.INSUFFICIENT
    assert boll.summary.period == bbiboll.summary.period == "5m"
    assert bar_service.calls == [
        (Market.SH, "600519", "5m", "60d", "qfq"),
        (Market.SH, "600519", "5m", "60d", "qfq"),
    ]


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


async def test_indicator_service_recalculates_kdj_after_fetching_new_30m_bar(repository):
    first_now = datetime(2026, 7, 10, 10, 35, tzinfo=TZ)
    second_now = datetime(2026, 7, 10, 11, 5, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.replace_trading_days({date(2026, 7, 9), first_now.date()})
    bars = [thirty_minute_bar(index, 10.0 + index * 0.02) for index in range(10)]
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    bar_service = RecordingBarService(repository, bars)
    service = IndicatorService(repository, bar_service)

    first = await service.get_stock_kdj(
        stock,
        first_now,
        market_open=True,
        period="30m",
    )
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
    assert refreshed.summary.calculated_at == second_now
    assert refreshed.summary.market_time == next_bar.bar_time
    assert len(refreshed.points) == len(first.points) + 1
    assert (
        refreshed.summary.k_value,
        refreshed.summary.d_value,
        refreshed.summary.j_value,
    ) != (
        first.summary.k_value,
        first.summary.d_value,
        first.summary.j_value,
    )
    assert bar_service.calls == [
        (Market.SH, "600519", "30m", "60d", "qfq"),
        (Market.SH, "600519", "30m", "60d", "qfq"),
    ]


async def test_indicator_service_recalculates_bbiboll_after_older_bars_are_backfilled(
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
    assert refreshed.summary.calculated_at == second_now
    assert len(refreshed.points) == 128


async def test_indicator_service_marks_cached_kdj_error_when_bar_refresh_fails(repository):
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

    result = await IndicatorService(
        repository,
        RecordingBarService(repository, bars, audit),
    ).get_stock_kdj(stock, retry_now, market_open=True, period="5m")

    assert result is not None
    assert result.summary.quality is KdjQuality.ERROR
    assert result.summary.calculated_at == first_now
    stored = repository.get_kdj(Market.SH, "600519", "5m")
    assert stored is not None
    assert stored.summary.quality is KdjQuality.OK


async def test_market_indicator_refresh_isolates_macd_and_kdj_failures(
    repository, monkeypatch
):
    now = datetime(2026, 7, 11, 15, 30, tzinfo=TZ)
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    service = IndicatorService(repository)
    calls: list[str] = []

    async def fail_macd(*args, **kwargs):
        calls.append("macd")
        raise RuntimeError("MACD 失败")

    async def succeed_kdj(*args, **kwargs):
        calls.append("kdj")

    monkeypatch.setattr(service, "refresh_stock_macd", fail_macd)
    monkeypatch.setattr(service, "refresh_stock_kdj", succeed_kdj)

    await service.refresh_market_indicators(now, market_open=False)

    assert calls == ["macd", "kdj"]


async def test_indicator_service_get_stock_macd_refreshes_daily_when_divergence_algorithm_updates(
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
    assert calculation.summary.calculated_at == second_now


async def test_indicator_service_get_stock_dmi_refreshes_when_algorithm_updates(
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
    assert calculation.summary.calculated_at == second_now
