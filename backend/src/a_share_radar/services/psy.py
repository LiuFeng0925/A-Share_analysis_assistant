from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from a_share_radar.domain.indicators import (
    PsyCalculation,
    PsyMaSignal,
    PsyPoint,
    PsyQuality,
    PsySignal,
    PsySummary,
    PsyZone,
)
from a_share_radar.domain.models import Bar, QualityStatus
from a_share_radar.services.kdj import _recent_signal_days as _trading_day_distance
from a_share_radar.services.macd import SHANGHAI, _identity, _period_bars, _with_intraday_quote

PSY_PERIOD = 12
PSY_MA_PERIOD = 6
MINIMUM_PSY_BARS = PSY_PERIOD + 1


def calculate_psy_series(
    bars: Sequence[Bar],
    *,
    latest_quote: Any | None,
    trading_days: Sequence[date],
    now: datetime,
    market_open: bool,
    period: str = "1d",
) -> PsyCalculation:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("PSY 计算时间必须包含时区")
    selected_bars = _period_bars(bars, period)
    market, code = _identity(selected_bars, latest_quote)
    if period == "1d":
        calculation_bars, has_intraday = _with_intraday_quote(
            selected_bars, latest_quote, now.astimezone(SHANGHAI), market_open
        )
    else:
        calculation_bars = selected_bars
        has_intraday = bool(
            calculation_bars
            and (
                not calculation_bars[-1].is_complete
                or calculation_bars[-1].quality_status is QualityStatus.PARTIAL
            )
        )

    has_partial_data = any(
        not item.is_complete or item.quality_status is not QualityStatus.OK
        for item in calculation_bars
    )
    quality = PsyQuality.PARTIAL if has_partial_data else PsyQuality.OK
    if len(calculation_bars) < MINIMUM_PSY_BARS:
        return _insufficient_calculation(
            market=market,
            code=code,
            period=period,
            calculated_at=now,
            market_time=calculation_bars[-1].bar_time if calculation_bars else None,
            is_intraday=has_intraday,
        )

    closes = [bar.close_price for bar in calculation_bars]
    points: list[PsyPoint] = []
    for index in range(PSY_PERIOD, len(calculation_bars)):
        item = calculation_bars[index]
        up_days = sum(
            1
            for comparison_index in range(index - PSY_PERIOD + 1, index + 1)
            if closes[comparison_index] > closes[comparison_index - 1]
        )
        value = up_days / PSY_PERIOD * 100
        recent_values = [point.value for point in points[-(PSY_MA_PERIOD - 1):]]
        ma_value = (
            (sum(recent_values) + value) / PSY_MA_PERIOD
            if len(recent_values) == PSY_MA_PERIOD - 1
            else None
        )
        previous_point = points[-1] if points else None
        ma_signal = _ma_signal(previous_point, value, ma_value)
        point = PsyPoint(
            market=item.market,
            code=item.code,
            period=period,
            bar_time=item.bar_time,
            value=value,
            ma_value=ma_value,
            zone=_classify_zone(value),
            signal_type=_signal(previous_point, value, ma_signal),
            ma_signal_type=ma_signal,
            is_intraday=has_intraday and index == len(calculation_bars) - 1,
            quality=quality,
        )
        points.append(point)

    latest = points[-1]
    recent_signal = next(
        (point for point in reversed(points) if point.signal_type is not PsySignal.NONE),
        None,
    )
    recent_signal_days = _trading_day_distance(
        recent_signal,
        trading_days,
        latest.bar_time.date(),
        [item.bar_time.date() for item in calculation_bars],
    )
    summary_quality = (
        PsyQuality.PARTIAL
        if recent_signal is not None
        and recent_signal.bar_time.date() != latest.bar_time.date()
        and recent_signal_days is None
        else quality
    )
    return PsyCalculation(
        summary=PsySummary(
            market=latest.market,
            code=latest.code,
            period=period,
            calculated_at=now,
            market_time=latest.bar_time,
            value=latest.value,
            ma_value=latest.ma_value,
            zone=latest.zone,
            signal_type=(PsySignal.NONE if recent_signal is None else recent_signal.signal_type),
            ma_signal_type=latest.ma_signal_type,
            signal_time=None if recent_signal is None else recent_signal.bar_time,
            recent_signal_days=recent_signal_days,
            recent_signal_label=_signal_label(recent_signal, recent_signal_days, market_open),
            status=_status(latest),
            is_intraday=latest.is_intraday,
            quality=summary_quality,
        ),
        points=tuple(points),
    )


def _insufficient_calculation(
    *, market, code: str, period: str, calculated_at: datetime,
    market_time: datetime | None, is_intraday: bool,
) -> PsyCalculation:
    return PsyCalculation(
        summary=PsySummary(
            market=market,
            code=code,
            period=period,
            calculated_at=calculated_at,
            market_time=market_time,
            value=None,
            ma_value=None,
            zone=PsyZone.UNKNOWN,
            signal_type=PsySignal.NONE,
            ma_signal_type=PsyMaSignal.NONE,
            signal_time=None,
            recent_signal_days=None,
            recent_signal_label="数据不足",
            status="insufficient",
            is_intraday=is_intraday,
            quality=PsyQuality.INSUFFICIENT,
        ),
        points=(),
    )


def _classify_zone(value: float | None) -> PsyZone:
    if value is None:
        return PsyZone.UNKNOWN
    if value >= 75:
        return PsyZone.ABOVE_75
    if value <= 25:
        return PsyZone.BELOW_25
    return PsyZone.NEUTRAL


def _ma_signal(
    previous: PsyPoint | None,
    value: float,
    ma_value: float | None,
) -> PsyMaSignal:
    if previous is None or previous.value is None or previous.ma_value is None or ma_value is None:
        return PsyMaSignal.NONE
    if previous.value <= previous.ma_value and value > ma_value:
        return PsyMaSignal.GOLDEN_CROSS
    if previous.value >= previous.ma_value and value < ma_value:
        return PsyMaSignal.DEATH_CROSS
    return PsyMaSignal.NONE


def _signal(previous: PsyPoint | None, value: float, ma_signal: PsyMaSignal) -> PsySignal:
    if value >= 75 and ma_signal is PsyMaSignal.DEATH_CROSS:
        return PsySignal.ABOVE_75
    if value <= 25 and ma_signal is PsyMaSignal.GOLDEN_CROSS:
        return PsySignal.BELOW_25
    if previous is None or previous.value is None:
        return PsySignal.NONE
    if previous.value <= 50 < value:
        return PsySignal.CROSS_UP_50
    if previous.value >= 50 > value:
        return PsySignal.CROSS_DOWN_50
    return PsySignal.NONE


def _signal_label(
    point: PsyPoint | None, recent_signal_days: int | None, market_open: bool
) -> str:
    if point is None:
        return "暂无"
    signal_names = {
        PsySignal.ABOVE_75: "PSY≥75",
        PsySignal.BELOW_25: "PSY≤25",
        PsySignal.CROSS_UP_50: "上穿50",
        PsySignal.CROSS_DOWN_50: "下穿50",
    }
    signal_name = signal_names.get(point.signal_type, "无信号")
    if recent_signal_days == 0:
        return f"盘中{signal_name}" if point.is_intraday and market_open else f"今日{signal_name}"
    if recent_signal_days is not None and recent_signal_days <= 2:
        return f"近 3 日{signal_name}"
    if recent_signal_days is not None and recent_signal_days <= 4:
        return f"近 5 日{signal_name}"
    return f"{point.bar_time.astimezone(SHANGHAI):%Y-%m-%d} {signal_name}"


def _status(point: PsyPoint) -> str:
    if point.zone is PsyZone.ABOVE_75:
        return "hot"
    if point.zone is PsyZone.BELOW_25:
        return "cold"
    if point.value is not None and point.value > 50:
        return "warming"
    if point.value is not None and point.value < 50:
        return "cooling"
    return "neutral"
