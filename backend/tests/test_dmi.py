from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.indicators import DmiQuality
from a_share_radar.domain.models import Bar, Market, QualityStatus
from a_share_radar.services.dmi import calculate_dmi_series
from a_share_radar.storage.repository import StockQuoteRow

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 10, 10, 30, tzinfo=TZ)


def bar(
    index: int,
    price: float,
    *,
    period: str = "1d",
    high_price: float | None = None,
    low_price: float | None = None,
) -> Bar:
    bar_time = datetime.combine(
        date(2026, 7, 1) + timedelta(days=index), time(15, 0), tzinfo=TZ
    )
    high = price if high_price is None else high_price
    low = price if low_price is None else low_price
    return Bar(
        code="600519",
        market=Market.SH,
        period=period,
        adjustment="qfq",
        bar_time=bar_time,
        open_price=price,
        high_price=high,
        low_price=low,
        close_price=price,
        volume=1_000_000,
        amount=price * 1_000_000,
        source="fixture",
    )


def quote(latest_price: float, captured_at: datetime) -> StockQuoteRow:
    return StockQuoteRow(
        code="600519",
        market=Market.SH,
        name="贵州茅台",
        list_status="L",
        list_date=None,
        captured_at=captured_at,
        latest_price=latest_price,
        change_percent=1.0,
        change_amount=latest_price - 10.0,
        open_price=10.0,
        high_price=max(10.0, latest_price),
        low_price=min(10.0, latest_price),
        previous_close=10.0,
        volume=2_000_000,
        amount=latest_price * 2_000_000,
        turnover_rate=1.0,
        total_market_cap=100_000_000,
        source="fixture",
        quality_status=QualityStatus.PARTIAL,
    )


def calculate(prices: list[float], *, period: str = "1d"):
    bars = [bar(index, price, period=period) for index, price in enumerate(prices)]
    return calculate_dmi_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period=period,
    )


def test_dmi_returns_insufficient_without_fifteen_matching_bars():
    result = calculate([10.0] * 14)

    assert result.points == ()
    assert result.summary.quality is DmiQuality.INSUFFICIENT
    assert result.summary.pdi is None
    assert result.summary.mdi is None
    assert result.summary.adx is None
    assert result.summary.adxr is None
    assert result.summary.status == "insufficient"


def test_dmi_calculates_pdi_mdi_adx_and_adxr_for_steady_uptrend():
    result = calculate([float(index + 1) for index in range(43)])

    assert result.summary.quality is DmiQuality.OK
    assert result.summary.status == "ready"
    assert result.summary.pdi == pytest.approx(100.0)
    assert result.summary.mdi == pytest.approx(0.0)
    assert result.summary.adx == pytest.approx(100.0)
    assert result.summary.adxr == pytest.approx(100.0)
    assert result.points[-1].pdi == pytest.approx(100.0)
    assert result.points[-1].mdi == pytest.approx(0.0)
    assert result.points[-1].adx == pytest.approx(100.0)
    assert result.points[-1].adxr == pytest.approx(100.0)


def test_dmi_uses_qianlong_14_6_parameters_for_adx_and_adxr():
    prices = [
        10.0, 10.7, 11.4, 10.9, 11.8, 12.3, 11.6, 12.8, 13.5, 12.9,
        13.8, 14.6, 14.0, 13.4, 14.2, 15.0, 14.4, 13.8, 13.1, 13.7,
        14.5, 15.2, 14.8, 15.6, 16.4, 15.9, 15.1, 14.3, 13.7, 14.1,
        14.9, 15.8, 16.7, 16.2, 15.5, 16.1, 17.0, 17.8, 17.1, 16.5,
        17.4, 18.2, 17.6,
    ]
    bars = [
        bar(
            index,
            price,
            high_price=price + (0.35 if index % 3 else 0.62),
            low_price=price - (0.28 if index % 4 else 0.55),
        )
        for index, price in enumerate(prices)
    ]

    result = calculate_dmi_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period="1d",
    )

    assert result.summary.pdi == pytest.approx(43.843648, rel=1e-6)
    assert result.summary.mdi == pytest.approx(18.436482, rel=1e-6)
    assert result.summary.adx == pytest.approx(23.641085, rel=1e-6)
    assert result.summary.adxr == pytest.approx(24.940086, rel=1e-6)


def test_dmi_calculates_only_requested_period_and_marks_dynamic_tail_partial():
    daily = [bar(index, 10.0, period="1d") for index in range(43)]
    minute = [bar(index, 20.0 + index, period="30m") for index in range(43)]
    minute[-1] = replace(
        minute[-1], is_complete=False, quality_status=QualityStatus.PARTIAL
    )

    result = calculate_dmi_series(
        [*daily, *minute],
        latest_quote=quote(99.0, NOW),
        trading_days=[NOW.date()],
        now=NOW,
        market_open=True,
        period="30m",
    )

    assert result.summary.period == "30m"
    assert result.summary.market_time == minute[-1].bar_time
    assert result.summary.is_intraday is True
    assert result.summary.quality is DmiQuality.PARTIAL
    assert all(point.period == "30m" for point in result.points)
    assert result.points[-1].is_intraday is True


def test_dmi_daily_view_uses_latest_quote_as_provisional_bar():
    historical = [bar(index, 10.0 + index) for index in range(42)]
    current_quote = quote(65.0, NOW)

    result = calculate_dmi_series(
        historical,
        latest_quote=current_quote,
        trading_days=[*[item.bar_time.date() for item in historical], NOW.date()],
        now=NOW,
        market_open=True,
        period="1d",
    )

    assert result.summary.market_time == datetime(2026, 8, 10, 15, 0, tzinfo=TZ)
    assert result.summary.is_intraday is True
    assert result.summary.quality is DmiQuality.PARTIAL
    assert result.points[-1].is_intraday is True
