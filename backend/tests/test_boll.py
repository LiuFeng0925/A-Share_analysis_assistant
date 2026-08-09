from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.indicators import (
    BandPosition,
    BandQuality,
    BandRunState,
    BandVolatility,
    BollTagType,
)
from a_share_radar.domain.models import Bar, Market, QualityStatus
from a_share_radar.services.boll import calculate_boll_series

SHANGHAI = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 9, 16, 0, tzinfo=SHANGHAI)


def make_bar(
    index: int,
    close: float,
    *,
    open_price: float | None = None,
    high_price: float | None = None,
    low_price: float | None = None,
    period: str = "1d",
) -> Bar:
    bar_time = datetime.combine(
        date(2025, 1, 1) + timedelta(days=index), time(15, 0), tzinfo=SHANGHAI
    )
    return Bar(
        code="600000",
        market=Market.SH,
        period=period,
        adjustment="qfq",
        bar_time=bar_time,
        open_price=close if open_price is None else open_price,
        high_price=close if high_price is None else high_price,
        low_price=close if low_price is None else low_price,
        close_price=close,
        volume=1_000_000,
        amount=close * 1_000_000,
        source="fixture",
    )


def calculate(closes: list[float], *, period: str = "1d"):
    bars = [make_bar(index, close, period=period) for index, close in enumerate(closes)]
    return calculate_boll_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period=period,
    )


def test_boll_使用20周期总体标准差():
    result = calculate([float(value) for value in range(1, 21)])

    assert len(result.points) == 1
    point = result.points[-1]
    assert point.middle == pytest.approx(10.5)
    assert point.upper == pytest.approx(22.0325625947)
    assert point.lower == pytest.approx(-1.0325625947)
    assert point.percent_b == pytest.approx((20 - point.lower) / (point.upper - point.lower))


def test_boll_少于20根时明确返回数据不足():
    result = calculate([10.0] * 19)

    assert result.points == ()
    assert result.summary.quality is BandQuality.INSUFFICIENT
    assert result.summary.position is BandPosition.UNKNOWN


def test_boll_零宽度时百分比位置取中性值():
    result = calculate([10.0] * 20)

    assert result.points[-1].percent_b == pytest.approx(0.5)
    assert result.points[-1].bandwidth == pytest.approx(0.0)
    assert result.points[-1].position is BandPosition.MIDDLE_TO_UPPER


@pytest.mark.parametrize(
    ("latest_close", "expected"),
    [
        (30.0, BandPosition.ABOVE_UPPER),
        (15.0, BandPosition.MIDDLE_TO_UPPER),
        (5.0, BandPosition.LOWER_TO_MIDDLE),
        (-10.0, BandPosition.BELOW_LOWER),
    ],
)
def test_boll_当前位置只根据当前收盘价分类(latest_close: float, expected: BandPosition):
    result = calculate([float(value) for value in range(1, 21)] + [latest_close])

    assert result.summary.position is expected


def test_boll_只计算请求周期并把未完成尾柱标记为盘中动态():
    daily = [make_bar(index, 99.0, period="1d") for index in range(25)]
    minute = [make_bar(index, float(index + 1), period="30m") for index in range(20)]
    minute[-1] = replace(
        minute[-1], is_complete=False, quality_status=QualityStatus.PARTIAL
    )

    result = calculate_boll_series(
        [*daily, *minute],
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in minute],
        now=NOW,
        market_open=True,
        period="30m",
    )

    assert result.summary.period == "30m"
    assert result.summary.is_intraday is True
    assert result.summary.quality is BandQuality.PARTIAL
    assert result.points[-1].is_intraday is True
    assert all(point.period == "30m" for point in result.points)


def test_boll_当前宽度进入历史10分位时只标记极度收口():
    closes = [10.0 + (index % 7) for index in range(145)] + [10.0] * 25
    result = calculate(closes)
    latest_tags = {tag.tag_type for tag in result.tags if tag.tag_time == result.summary.market_time}

    assert result.summary.volatility is BandVolatility.EXTREME_SQUEEZE
    assert BollTagType.EXTREME_SQUEEZE in latest_tags
    assert BollTagType.LOW_SQUEEZE not in latest_tags


def test_boll_收盘从轨内突破上轨并在三根内回轨分别记录事件():
    breakout = calculate([10.0] * 30 + [20.0])
    breakout_tags = {
        tag.tag_type for tag in breakout.tags if tag.tag_time == breakout.summary.market_time
    }
    assert BollTagType.UPPER_BREAKOUT in breakout_tags

    reentry = calculate([10.0] * 30 + [20.0, 10.0])
    reentry_tags = {
        tag.tag_type for tag in reentry.tags if tag.tag_time == reentry.summary.market_time
    }
    assert BollTagType.UPPER_REENTRY in reentry_tags


def test_boll_上涨序列满足沿上轨运行():
    result = calculate([float(value) for value in range(1, 60)])
    latest_tags = {tag.tag_type for tag in result.tags if tag.tag_time == result.summary.market_time}

    assert result.summary.run_state is BandRunState.UPPER
    assert BollTagType.WALK_UPPER in latest_tags


def test_boll_最高价触及上轨但收盘收回使用最高价单独标记():
    bars = [make_bar(index, 10.0) for index in range(20)]
    bars.append(make_bar(20, 10.0, high_price=20.0, low_price=9.0))
    result = calculate_boll_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
    )
    latest_tags = {tag.tag_type for tag in result.tags if tag.tag_time == result.summary.market_time}

    assert result.summary.position is BandPosition.MIDDLE_TO_UPPER
    assert BollTagType.UPPER_TOUCH_REJECT in latest_tags
