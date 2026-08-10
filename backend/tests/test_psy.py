from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.indicators import PsyMaSignal, PsyQuality, PsySignal, PsyZone
from a_share_radar.domain.models import Bar, Market, QualityStatus
from a_share_radar.services.psy import calculate_psy_series
from a_share_radar.storage.repository import StockQuoteRow

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 10, 10, 30, tzinfo=TZ)


def bar(index: int, close_price: float, *, period: str = "1d") -> Bar:
    bar_time = datetime.combine(
        date(2026, 7, 1) + timedelta(days=index), time(15, 0), tzinfo=TZ
    )
    return Bar(
        code="600519",
        market=Market.SH,
        period=period,
        adjustment="qfq",
        bar_time=bar_time,
        open_price=close_price,
        high_price=close_price,
        low_price=close_price,
        close_price=close_price,
        volume=1_000_000,
        amount=close_price * 1_000_000,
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


def closes_from_flags(flags: list[str], start: float = 10.0) -> list[float]:
    closes = [start]
    current = start
    for flag in flags:
        current += 1 if flag == "U" else -1
        closes.append(current)
    return closes


def calculate(closes: list[float], *, period: str = "1d"):
    bars = [bar(index, close, period=period) for index, close in enumerate(closes)]
    return calculate_psy_series(
        bars,
        latest_quote=None,
        trading_days=[item.bar_time.date() for item in bars],
        now=NOW,
        market_open=False,
        period=period,
    )


def test_psy_returns_insufficient_without_thirteen_matching_bars():
    result = calculate([10.0] * 12)

    assert result.points == ()
    assert result.summary.quality is PsyQuality.INSUFFICIENT
    assert result.summary.value is None
    assert result.summary.zone is PsyZone.UNKNOWN
    assert result.summary.recent_signal_label == "数据不足"


def test_psy_calculates_twelve_period_win_ratio_and_zone():
    result = calculate([float(index) for index in range(13)])

    assert len(result.points) == 1
    assert result.points[0].value == pytest.approx(100.0)
    assert result.points[0].ma_value is None
    assert result.points[0].zone is PsyZone.ABOVE_75
    assert result.summary.value == pytest.approx(100.0)
    assert result.summary.zone is PsyZone.ABOVE_75
    assert result.summary.signal_type is PsySignal.NONE


def test_psy_records_cross_up_50_and_recent_label():
    closes = closes_from_flags(["D", "D", "U", "U", "U", "U", "U", "U", "D", "D", "D", "D", "U"])

    result = calculate(closes)

    assert result.points[-2].value == pytest.approx(50.0)
    assert result.points[-1].value == pytest.approx(58.333333)
    assert result.points[-1].signal_type is PsySignal.CROSS_UP_50
    assert result.summary.signal_type is PsySignal.CROSS_UP_50
    assert result.summary.signal_time == result.points[-1].bar_time
    assert result.summary.recent_signal_days == 0
    assert result.summary.recent_signal_label == "今日上穿50"


def test_psy_records_cross_down_50_and_below_25_zone():
    closes = closes_from_flags(["U", "U", "D", "D", "D", "D", "D", "D", "U", "U", "U", "U", "D"])

    result = calculate(closes)

    assert result.points[-2].value == pytest.approx(50.0)
    assert result.points[-1].value == pytest.approx(41.666667)
    assert result.points[-1].signal_type is PsySignal.CROSS_DOWN_50
    assert result.summary.signal_type is PsySignal.CROSS_DOWN_50
    assert result.summary.recent_signal_label == "今日下穿50"

    cold = calculate(closes_from_flags(["D"] * 12))
    assert cold.summary.value == pytest.approx(0.0)
    assert cold.summary.zone is PsyZone.BELOW_25
    assert cold.summary.signal_type is PsySignal.NONE


def test_psy_threshold_events_require_psy_ma_cross():
    raw_hot = calculate(closes_from_flags(["U"] * 18))

    assert raw_hot.summary.value == pytest.approx(100.0)
    assert raw_hot.summary.zone is PsyZone.ABOVE_75
    assert raw_hot.summary.ma_signal_type is PsyMaSignal.NONE
    assert raw_hot.summary.signal_type is PsySignal.NONE

    hot_cross = calculate(closes_from_flags(["U"] * 17 + ["D"]))

    assert hot_cross.points[-1].value == pytest.approx(91.666667)
    assert hot_cross.points[-1].ma_value == pytest.approx(98.611111)
    assert hot_cross.points[-1].ma_signal_type is PsyMaSignal.DEATH_CROSS
    assert hot_cross.points[-1].signal_type is PsySignal.ABOVE_75
    assert hot_cross.summary.signal_type is PsySignal.ABOVE_75
    assert hot_cross.summary.recent_signal_label == "今日PSY≥75"

    cold_cross = calculate(closes_from_flags(["D"] * 17 + ["U"]))

    assert cold_cross.points[-1].value == pytest.approx(8.333333)
    assert cold_cross.points[-1].ma_value == pytest.approx(1.388889)
    assert cold_cross.points[-1].ma_signal_type is PsyMaSignal.GOLDEN_CROSS
    assert cold_cross.points[-1].signal_type is PsySignal.BELOW_25
    assert cold_cross.summary.signal_type is PsySignal.BELOW_25
    assert cold_cross.summary.recent_signal_label == "今日PSY≤25"


def test_psy_daily_view_uses_latest_quote_as_provisional_bar():
    historical = [bar(index, 10.0 + index) for index in range(13)]
    current_quote = quote(25.0, NOW)

    result = calculate_psy_series(
        historical,
        latest_quote=current_quote,
        trading_days=[*[item.bar_time.date() for item in historical], NOW.date()],
        now=NOW,
        market_open=True,
        period="1d",
    )

    assert result.summary.market_time == datetime(2026, 8, 10, 15, 0, tzinfo=TZ)
    assert result.summary.is_intraday is True
    assert result.summary.quality is PsyQuality.PARTIAL
    assert result.points[-1].is_intraday is True


def test_psy_calculates_only_requested_period_and_marks_dynamic_tail_partial():
    daily = [bar(index, 10.0, period="1d") for index in range(13)]
    minute = [bar(index, 20.0 + index, period="30m") for index in range(13)]
    minute[-1] = replace(
        minute[-1], is_complete=False, quality_status=QualityStatus.PARTIAL
    )

    result = calculate_psy_series(
        [*daily, *minute],
        latest_quote=quote(1.0, NOW),
        trading_days=[NOW.date()],
        now=NOW,
        market_open=True,
        period="30m",
    )

    assert result.summary.period == "30m"
    assert result.summary.market_time == minute[-1].bar_time
    assert result.summary.is_intraday is True
    assert result.summary.quality is PsyQuality.PARTIAL
    assert all(point.period == "30m" for point in result.points)
