from dataclasses import replace
from datetime import date, datetime, time, timedelta
from math import sqrt
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.indicators import (
    BandPosition,
    BandQuality,
    BbiDirection,
    BbiStructure,
)
from a_share_radar.domain.models import Bar, Market
from a_share_radar.services.bbiboll import calculate_bbiboll_series

SHANGHAI = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 9, 16, 0, tzinfo=SHANGHAI)


def make_bar(index: int, close: float) -> Bar:
    return Bar(
        code="600000",
        market=Market.SH,
        period="1d",
        adjustment="qfq",
        bar_time=datetime.combine(
            date(2025, 1, 1) + timedelta(days=index), time(15, 0), tzinfo=SHANGHAI
        ),
        open_price=close,
        high_price=close,
        low_price=close,
        close_price=close,
        volume=1_000_000,
        amount=close * 1_000_000,
        source="fixture",
    )


def calculate(closes: list[float]):
    bars = [make_bar(index, close) for index, close in enumerate(closes)]
    return calculate_bbiboll_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period="1d",
    )


def test_bbiboll_使用多周期BBI与11周期样本标准差():
    result = calculate([float(value) for value in range(1, 35)])

    assert len(result.points) == 1
    point = result.points[-1]
    expected_middle = 28.875
    expected_sample_std = sqrt(11.0)
    assert point.middle == pytest.approx(expected_middle)
    assert point.upper == pytest.approx(expected_middle + 6 * expected_sample_std)
    assert point.lower == pytest.approx(expected_middle - 6 * expected_sample_std)


def test_bbiboll_少于34根时完整轨道数据不足():
    result = calculate([float(value) for value in range(1, 34)])

    assert result.points == ()
    assert result.summary.quality is BandQuality.INSUFFICIENT
    assert result.summary.position is BandPosition.UNKNOWN


def test_bbiboll_中轨连续上行且收盘在中轨上方形成偏多结构():
    result = calculate([float(value) for value in range(1, 45)])

    assert result.summary.middle_direction is BbiDirection.RISING
    assert result.summary.structure is BbiStructure.BULLISH


def test_bbiboll_中轨连续下行且收盘在中轨下方形成偏空结构():
    result = calculate([float(value) for value in range(100, 50, -1)])

    assert result.summary.middle_direction is BbiDirection.FALLING
    assert result.summary.structure is BbiStructure.BEARISH


def test_bbiboll_阳线实体必须整体位于中轨上方才命中收口形态():
    narrowing_tail = [
        10.0 + ((-1) ** index) * 0.2 * (40 - index) / 40 for index in range(40)
    ]
    closes = [10.0 + (index % 7) for index in range(145)] + narrowing_tail + [10.01]
    bars = [make_bar(index, close) for index, close in enumerate(closes)]
    bars[-1] = replace(
        bars[-1],
        open_price=10.005,
        close_price=10.01,
        high_price=10.01,
        low_price=10.005,
    )
    result = calculate_bbiboll_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period="1d",
    )

    assert result.summary.structure in {BbiStructure.BULLISH, BbiStructure.UNCLEAR}
    assert any(tag.tag_type.value == "squeeze_bullish_above" for tag in result.tags)


def test_bbiboll_收口时阴线实体整体位于中轨下方才命中形态():
    narrowing_tail = [
        10.0 + ((-1) ** index) * 0.2 * (40 - index) / 40 for index in range(40)
    ]
    closes = [10.0 + (index % 7) for index in range(145)] + narrowing_tail + [9.99]
    bars = [make_bar(index, close) for index, close in enumerate(closes)]
    bars[-1] = replace(
        bars[-1],
        open_price=9.995,
        close_price=9.99,
        high_price=9.995,
        low_price=9.99,
    )
    result = calculate_bbiboll_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period="1d",
    )

    assert any(tag.tag_type.value == "squeeze_bearish_below" for tag in result.tags)


def test_bbiboll_上涨趋势突破后区分回轨与轨外继续运行():
    rising = [float(value) for value in range(1, 40)]

    breakout = calculate([*rising, 80.0])
    assert any(tag.tag_type.value == "uptrend_upper_breakout" for tag in breakout.tags)

    reentry = calculate([*rising, 80.0, 40.0])
    assert any(tag.tag_type.value == "uptrend_upper_reentry" for tag in reentry.tags)

    continuation = calculate([*rising, 80.0, 100.0])
    assert any(tag.tag_type.value == "continue_above_upper" for tag in continuation.tags)


def test_bbiboll_下跌趋势跌破后区分收回与轨外继续运行():
    falling = [float(value) for value in range(100, 61, -1)]

    breakdown = calculate([*falling, 20.0])
    assert any(tag.tag_type.value == "downtrend_lower_breakdown" for tag in breakdown.tags)

    reclaim = calculate([*falling, 20.0, 60.0])
    assert any(tag.tag_type.value == "downtrend_lower_reclaim" for tag in reclaim.tags)

    continuation = calculate([*falling, 20.0, 0.0])
    assert any(tag.tag_type.value == "continue_below_lower" for tag in continuation.tags)
