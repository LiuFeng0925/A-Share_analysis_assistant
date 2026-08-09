from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from math import sqrt
from typing import Any

from a_share_radar.domain.indicators import (
    BandPosition,
    BandQuality,
    BandRunState,
    BandVolatility,
    BbiBollCalculation,
    BbiBollPoint,
    BbiBollSummary,
    BbiBollTag,
    BbiBollTagType,
    BbiDirection,
    BbiStructure,
)
from a_share_radar.domain.models import Bar, QualityStatus
from a_share_radar.services.boll import _percentile, _position, _recent_days
from a_share_radar.services.macd import (
    SHANGHAI,
    _identity,
    _period_bars,
    _with_intraday_quote,
)

BBI_PERIODS = (3, 6, 12, 24)
BBIBOLL_STD_PERIOD = 11
MINIMUM_BBIBOLL_BARS = max(BBI_PERIODS) + BBIBOLL_STD_PERIOD - 1


def calculate_bbiboll_series(
    bars: Sequence[Bar],
    *,
    latest_quote: Any | None,
    trading_days: Sequence[date],
    now: datetime,
    market_open: bool,
    period: str = "1d",
) -> BbiBollCalculation:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("BBIBOLL 计算时间必须包含时区")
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
    quality = BandQuality.PARTIAL if has_partial_data else BandQuality.OK
    if len(calculation_bars) < MINIMUM_BBIBOLL_BARS:
        return _insufficient_calculation(
            market=market,
            code=code,
            period=period,
            calculated_at=now,
            market_time=calculation_bars[-1].bar_time if calculation_bars else None,
            is_intraday=has_intraday,
        )

    closes = [item.close_price for item in calculation_bars]
    bbi_values: list[float | None] = [None] * len(calculation_bars)
    for index in range(max(BBI_PERIODS) - 1, len(calculation_bars)):
        bbi_values[index] = _bbi(closes, index)

    points: list[BbiBollPoint] = []
    for index in range(MINIMUM_BBIBOLL_BARS - 1, len(calculation_bars)):
        item = calculation_bars[index]
        middle = bbi_values[index]
        std_window = bbi_values[index - BBIBOLL_STD_PERIOD + 1 : index + 1]
        assert middle is not None
        assert all(value is not None for value in std_window)
        valid_window = [float(value) for value in std_window if value is not None]
        deviation = _sample_std(valid_window)
        upper = middle + 6 * deviation
        lower = middle - 6 * deviation
        width = upper - lower
        percent_b = 0.5 if width == 0 else (item.close_price - lower) / width
        bandwidth = None if middle == 0 else width / middle
        direction = _middle_direction(bbi_values, index)
        points.append(
            BbiBollPoint(
                market=item.market,
                code=item.code,
                period=period,
                bar_time=item.bar_time,
                middle=middle,
                upper=upper,
                lower=lower,
                bandwidth=bandwidth,
                percent_b=percent_b,
                position=_position(item.close_price, middle, upper, lower),
                volatility=BandVolatility.NORMAL,
                run_state=BandRunState.NORMAL,
                middle_direction=direction,
                structure=_structure(direction, item.close_price, middle),
                is_intraday=has_intraday and index == len(calculation_bars) - 1,
                quality=quality,
            )
        )

    points = _apply_states(calculation_bars, points)
    tags = _calculate_tags(calculation_bars, points, trading_days)
    latest = points[-1]
    return BbiBollCalculation(
        summary=BbiBollSummary(
            market=latest.market,
            code=latest.code,
            period=period,
            calculated_at=now,
            market_time=latest.bar_time,
            middle=latest.middle,
            upper=latest.upper,
            lower=latest.lower,
            bandwidth=latest.bandwidth,
            percent_b=latest.percent_b,
            position=latest.position,
            volatility=latest.volatility,
            run_state=latest.run_state,
            middle_direction=latest.middle_direction,
            structure=latest.structure,
            status="ready",
            is_intraday=latest.is_intraday,
            quality=quality,
        ),
        points=tuple(points),
        tags=tuple(tags),
    )


def _bbi(closes: Sequence[float], index: int) -> float:
    averages = [
        sum(closes[index - period + 1 : index + 1]) / period for period in BBI_PERIODS
    ]
    return sum(averages) / len(averages)


def _sample_std(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    return sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _middle_direction(values: Sequence[float | None], index: int) -> BbiDirection:
    current, previous, before_previous = values[index], values[index - 1], values[index - 2]
    assert current is not None and previous is not None and before_previous is not None
    if current > previous > before_previous:
        return BbiDirection.RISING
    if current < previous < before_previous:
        return BbiDirection.FALLING
    return BbiDirection.UNCLEAR


def _structure(direction: BbiDirection, close: float, middle: float) -> BbiStructure:
    if direction is BbiDirection.RISING:
        return BbiStructure.BULLISH if close > middle else BbiStructure.RISING_BELOW
    if direction is BbiDirection.FALLING:
        return BbiStructure.BEARISH if close < middle else BbiStructure.FALLING_ABOVE
    return BbiStructure.UNCLEAR


def _apply_states(bars: Sequence[Bar], points: Sequence[BbiBollPoint]) -> list[BbiBollPoint]:
    result: list[BbiBollPoint] = []
    offset = MINIMUM_BBIBOLL_BARS - 1
    for index, point in enumerate(points):
        close = bars[index + offset].close_price
        result.append(
            replace(
                point,
                volatility=_volatility(index, points, close),
                run_state=_run_state(index, points, close),
            )
        )
    return result


def _volatility(
    index: int, points: Sequence[BbiBollPoint], close: float
) -> BandVolatility:
    current = points[index]
    if index >= 3:
        widths = [points[position].bandwidth for position in range(index - 3, index + 1)]
        if all(width is not None for width in widths):
            before_three, before_two, before_one, current_width = [
                float(width) for width in widths if width is not None
            ]
            expands = (
                current_width > before_one > before_two
                and current_width >= 1.15 * before_three
            )
            if (
                expands
                and close > current.middle
                and current.middle > points[index - 1].middle
                and current.upper > points[index - 1].upper
            ):
                return BandVolatility.UPWARD_EXPANSION
            if (
                expands
                and close < current.middle
                and current.middle < points[index - 1].middle
                and current.lower < points[index - 1].lower
            ):
                return BandVolatility.DOWNWARD_EXPANSION
    if index < 120 or current.bandwidth is None or points[index - 1].bandwidth is None:
        return BandVolatility.NORMAL
    history = [
        point.bandwidth
        for point in points[index - 120 : index]
        if point.bandwidth is not None
    ]
    if len(history) < 120 or current.bandwidth > points[index - 1].bandwidth:
        return BandVolatility.NORMAL
    if current.bandwidth <= _percentile(history, 0.1):
        return BandVolatility.EXTREME_SQUEEZE
    if current.bandwidth <= _percentile(history, 0.2):
        return BandVolatility.LOW_SQUEEZE
    return BandVolatility.NORMAL


def _run_state(index: int, points: Sequence[BbiBollPoint], close: float) -> BandRunState:
    if index < 4:
        return BandRunState.NORMAL
    latest_five = points[index - 4 : index + 1]
    current = points[index]
    if (
        current.percent_b >= 0.8
        and sum(point.percent_b >= 0.8 for point in latest_five) >= 3
        and current.middle > points[index - 3].middle
        and close > current.middle
    ):
        return BandRunState.UPPER
    if (
        current.percent_b <= 0.2
        and sum(point.percent_b <= 0.2 for point in latest_five) >= 3
        and current.middle < points[index - 3].middle
        and close < current.middle
    ):
        return BandRunState.LOWER
    return BandRunState.NORMAL


def _calculate_tags(
    bars: Sequence[Bar],
    points: Sequence[BbiBollPoint],
    trading_days: Sequence[date],
) -> list[BbiBollTag]:
    tags: list[BbiBollTag] = []
    offset = MINIMUM_BBIBOLL_BARS - 1
    latest_date = points[-1].bar_time.date()
    observed_days = [bar.bar_time.date() for bar in bars]

    def add(point: BbiBollPoint, tag_type: BbiBollTagType) -> None:
        tags.append(
            BbiBollTag(
                market=point.market,
                code=point.code,
                period=point.period,
                tag_type=tag_type,
                tag_time=point.bar_time,
                is_intraday=point.is_intraday,
                recent_days=_recent_days(
                    point.bar_time.date(), latest_date, trading_days, observed_days
                ),
                quality=point.quality,
            )
        )

    for index, point in enumerate(points):
        bar_index = index + offset
        bar = bars[bar_index]
        state_tag = {
            BandVolatility.LOW_SQUEEZE: BbiBollTagType.LOW_SQUEEZE,
            BandVolatility.EXTREME_SQUEEZE: BbiBollTagType.EXTREME_SQUEEZE,
            BandVolatility.UPWARD_EXPANSION: BbiBollTagType.UPWARD_EXPANSION,
            BandVolatility.DOWNWARD_EXPANSION: BbiBollTagType.DOWNWARD_EXPANSION,
        }.get(point.volatility)
        if state_tag is not None:
            add(point, state_tag)
        if point.run_state is BandRunState.UPPER:
            add(point, BbiBollTagType.WALK_UPPER)
        elif point.run_state is BandRunState.LOWER:
            add(point, BbiBollTagType.WALK_LOWER)
        if bar.high_price >= point.upper and bar.close_price <= point.upper:
            add(point, BbiBollTagType.UPPER_TOUCH_REJECT)
        if bar.low_price <= point.lower and bar.close_price >= point.lower:
            add(point, BbiBollTagType.LOWER_TOUCH_RECLAIM)
        if point.volatility in {
            BandVolatility.LOW_SQUEEZE,
            BandVolatility.EXTREME_SQUEEZE,
        }:
            if bar.close_price > bar.open_price and min(bar.open_price, bar.close_price) > point.middle:
                add(point, BbiBollTagType.SQUEEZE_BULLISH_ABOVE)
            if bar.close_price < bar.open_price and max(bar.open_price, bar.close_price) < point.middle:
                add(point, BbiBollTagType.SQUEEZE_BEARISH_BELOW)
        if index == 0:
            continue
        previous = points[index - 1]
        previous_bar = bars[bar_index - 1]
        if (
            point.middle_direction is BbiDirection.RISING
            and bar.close_price > point.middle
            and previous_bar.close_price <= previous.upper
            and bar.close_price > point.upper
        ):
            add(point, BbiBollTagType.UPTREND_UPPER_BREAKOUT)
        if (
            point.middle_direction is BbiDirection.FALLING
            and bar.close_price < point.middle
            and previous_bar.close_price >= previous.lower
            and bar.close_price < point.lower
        ):
            add(point, BbiBollTagType.DOWNTREND_LOWER_BREAKDOWN)
        if bar.close_price <= point.upper and _awaiting_reentry(
            tags,
            points,
            index,
            BbiBollTagType.UPTREND_UPPER_BREAKOUT,
            BbiBollTagType.UPTREND_UPPER_REENTRY,
        ):
            add(point, BbiBollTagType.UPTREND_UPPER_REENTRY)
        if bar.close_price >= point.lower and _awaiting_reentry(
            tags,
            points,
            index,
            BbiBollTagType.DOWNTREND_LOWER_BREAKDOWN,
            BbiBollTagType.DOWNTREND_LOWER_RECLAIM,
        ):
            add(point, BbiBollTagType.DOWNTREND_LOWER_RECLAIM)
        if (
            bar.close_price > point.upper
            and previous_bar.close_price > previous.upper
            and _has_prior_breakout(tags, point.bar_time, upper=True)
        ):
            add(point, BbiBollTagType.CONTINUE_ABOVE_UPPER)
        if (
            bar.close_price < point.lower
            and previous_bar.close_price < previous.lower
            and _has_prior_breakout(tags, point.bar_time, upper=False)
        ):
            add(point, BbiBollTagType.CONTINUE_BELOW_LOWER)
    return tags


def _awaiting_reentry(
    tags: Sequence[BbiBollTag],
    points: Sequence[BbiBollPoint],
    index: int,
    origin_type: BbiBollTagType,
    reentry_type: BbiBollTagType,
) -> bool:
    earliest = max(0, index - 3)
    eligible_times = {points[position].bar_time for position in range(earliest, index)}
    origins = [
        tag.tag_time
        for tag in tags
        if tag.tag_type is origin_type and tag.tag_time in eligible_times
    ]
    if not origins:
        return False
    latest_origin = max(origins)
    return not any(
        tag.tag_type is reentry_type and tag.tag_time > latest_origin for tag in tags
    )


def _has_prior_breakout(
    tags: Sequence[BbiBollTag], current_time: datetime, *, upper: bool
) -> bool:
    origin_type = (
        BbiBollTagType.UPTREND_UPPER_BREAKOUT
        if upper
        else BbiBollTagType.DOWNTREND_LOWER_BREAKDOWN
    )
    return any(tag.tag_type is origin_type and tag.tag_time < current_time for tag in tags)


def _insufficient_calculation(
    *,
    market,
    code: str,
    period: str,
    calculated_at: datetime,
    market_time: datetime | None,
    is_intraday: bool,
) -> BbiBollCalculation:
    return BbiBollCalculation(
        summary=BbiBollSummary(
            market=market,
            code=code,
            period=period,
            calculated_at=calculated_at,
            market_time=market_time,
            middle=None,
            upper=None,
            lower=None,
            bandwidth=None,
            percent_b=None,
            position=BandPosition.UNKNOWN,
            volatility=BandVolatility.UNKNOWN,
            run_state=BandRunState.UNKNOWN,
            middle_direction=BbiDirection.UNKNOWN,
            structure=BbiStructure.UNKNOWN,
            status="insufficient",
            is_intraday=is_intraday,
            quality=BandQuality.INSUFFICIENT,
        ),
        points=(),
    )
