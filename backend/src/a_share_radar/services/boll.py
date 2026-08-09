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
    BollCalculation,
    BollPoint,
    BollSummary,
    BollTag,
    BollTagType,
)
from a_share_radar.domain.models import Bar, QualityStatus
from a_share_radar.services.macd import SHANGHAI, _identity, _period_bars, _with_intraday_quote

BOLL_PERIOD = 20


def calculate_boll_series(
    bars: Sequence[Bar],
    *,
    latest_quote: Any | None,
    trading_days: Sequence[date],
    now: datetime,
    market_open: bool,
    period: str = "1d",
) -> BollCalculation:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("BOLL 计算时间必须包含时区")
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
    if len(calculation_bars) < BOLL_PERIOD:
        return _insufficient_calculation(
            market=market,
            code=code,
            period=period,
            calculated_at=now,
            market_time=calculation_bars[-1].bar_time if calculation_bars else None,
            is_intraday=has_intraday,
        )

    closes = [item.close_price for item in calculation_bars]
    points: list[BollPoint] = []
    for index in range(BOLL_PERIOD - 1, len(calculation_bars)):
        item = calculation_bars[index]
        window = closes[index - BOLL_PERIOD + 1 : index + 1]
        middle = sum(window) / BOLL_PERIOD
        deviation = _population_std(window, middle)
        upper = middle + 2 * deviation
        lower = middle - 2 * deviation
        width = upper - lower
        percent_b = 0.5 if width == 0 else (item.close_price - lower) / width
        bandwidth = None if middle == 0 else width / middle
        points.append(
            BollPoint(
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
                is_intraday=has_intraday and index == len(calculation_bars) - 1,
                quality=quality,
            )
        )

    points = _apply_states(calculation_bars, points)
    tags = _calculate_tags(calculation_bars, points, trading_days)
    latest = points[-1]
    return BollCalculation(
        summary=BollSummary(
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
            status="ready",
            is_intraday=latest.is_intraday,
            quality=quality,
        ),
        points=tuple(points),
        tags=tuple(tags),
    )


def _population_std(values: Sequence[float], mean: float) -> float:
    return sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _position(close: float, middle: float, upper: float, lower: float) -> BandPosition:
    if close > upper:
        return BandPosition.ABOVE_UPPER
    if close >= middle:
        return BandPosition.MIDDLE_TO_UPPER
    if close >= lower:
        return BandPosition.LOWER_TO_MIDDLE
    return BandPosition.BELOW_LOWER


def _apply_states(bars: Sequence[Bar], points: Sequence[BollPoint]) -> list[BollPoint]:
    result: list[BollPoint] = []
    for index, point in enumerate(points):
        bar = bars[index + BOLL_PERIOD - 1]
        result.append(
            replace(
                point,
                volatility=_volatility(index, points, bar.close_price),
                run_state=_run_state(index, points, bar.close_price),
            )
        )
    return result


def _volatility(
    index: int, points: Sequence[BollPoint], close: float
) -> BandVolatility:
    current = points[index]
    widths = [point.bandwidth for point in points]
    if index >= 3 and all(widths[position] is not None for position in range(index - 3, index + 1)):
        current_width = widths[index]
        previous_one = widths[index - 1]
        previous_two = widths[index - 2]
        previous_three = widths[index - 3]
        assert current_width is not None
        assert previous_one is not None
        assert previous_two is not None
        assert previous_three is not None
        expands = (
            current_width > previous_one > previous_two
            and current_width >= 1.15 * previous_three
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


def _run_state(index: int, points: Sequence[BollPoint], close: float) -> BandRunState:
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


def _percentile(values: Sequence[float], quantile: float) -> float:
    ordered = sorted(values)
    rank = (len(ordered) - 1) * quantile
    lower_index = int(rank)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    weight = rank - lower_index
    return ordered[lower_index] * (1 - weight) + ordered[upper_index] * weight


def _calculate_tags(
    bars: Sequence[Bar],
    points: Sequence[BollPoint],
    trading_days: Sequence[date],
) -> list[BollTag]:
    tags: list[BollTag] = []
    latest_date = points[-1].bar_time.date()
    observed_days = [bar.bar_time.date() for bar in bars]

    def add(point: BollPoint, tag_type: BollTagType) -> None:
        tags.append(
            BollTag(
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
        bar_index = index + BOLL_PERIOD - 1
        bar = bars[bar_index]
        state_tag = {
            BandVolatility.LOW_SQUEEZE: BollTagType.LOW_SQUEEZE,
            BandVolatility.EXTREME_SQUEEZE: BollTagType.EXTREME_SQUEEZE,
            BandVolatility.UPWARD_EXPANSION: BollTagType.UPWARD_EXPANSION,
            BandVolatility.DOWNWARD_EXPANSION: BollTagType.DOWNWARD_EXPANSION,
        }.get(point.volatility)
        if state_tag is not None:
            add(point, state_tag)
        if point.run_state is BandRunState.UPPER:
            add(point, BollTagType.WALK_UPPER)
        elif point.run_state is BandRunState.LOWER:
            add(point, BollTagType.WALK_LOWER)

        if bar.high_price >= point.upper and bar.close_price <= point.upper:
            add(point, BollTagType.UPPER_TOUCH_REJECT)
        if bar.low_price <= point.lower and bar.close_price >= point.lower:
            add(point, BollTagType.LOWER_TOUCH_RECLAIM)
        if index == 0:
            continue

        previous = points[index - 1]
        previous_bar = bars[bar_index - 1]
        if previous_bar.close_price <= previous.upper and bar.close_price > point.upper:
            add(point, BollTagType.UPPER_BREAKOUT)
        if previous_bar.close_price >= previous.lower and bar.close_price < point.lower:
            add(point, BollTagType.LOWER_BREAKDOWN)
        if bar.close_price <= point.upper and _awaiting_reentry(
            tags,
            points,
            index,
            BollTagType.UPPER_BREAKOUT,
            BollTagType.UPPER_REENTRY,
        ):
            add(point, BollTagType.UPPER_REENTRY)
        if bar.close_price >= point.lower and _awaiting_reentry(
            tags,
            points,
            index,
            BollTagType.LOWER_BREAKDOWN,
            BollTagType.LOWER_RECLAIM,
        ):
            add(point, BollTagType.LOWER_RECLAIM)
    return tags


def _awaiting_reentry(
    tags: Sequence[BollTag],
    points: Sequence[BollPoint],
    index: int,
    origin_type: BollTagType,
    reentry_type: BollTagType,
) -> bool:
    earliest = max(0, index - 3)
    origin_times = {
        points[position].bar_time
        for position in range(earliest, index)
        if any(
            tag.tag_time == points[position].bar_time and tag.tag_type is origin_type
            for tag in tags
        )
    }
    if not origin_times:
        return False
    latest_origin = max(origin_times)
    return not any(
        tag.tag_type is reentry_type and latest_origin < tag.tag_time
        for tag in tags
    )


def _recent_days(
    tag_date: date,
    latest_date: date,
    trading_days: Sequence[date],
    observed_days: Sequence[date],
) -> int | None:
    if tag_date == latest_date:
        return 0
    known_days = set(trading_days)
    if tag_date not in known_days or latest_date not in known_days:
        return None
    observed_interval = {
        observed_day
        for observed_day in observed_days
        if tag_date <= observed_day <= latest_date
    }
    if not observed_interval.issubset(known_days):
        return None
    ordered_days = sorted(known_days)
    positions = {trading_day: position for position, trading_day in enumerate(ordered_days)}
    distance = positions[latest_date] - positions[tag_date]
    return distance if distance >= 0 else None


def _insufficient_calculation(
    *,
    market,
    code: str,
    period: str,
    calculated_at: datetime,
    market_time: datetime | None,
    is_intraday: bool,
) -> BollCalculation:
    return BollCalculation(
        summary=BollSummary(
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
            status="insufficient",
            is_intraday=is_intraday,
            quality=BandQuality.INSUFFICIENT,
        ),
        points=(),
    )
