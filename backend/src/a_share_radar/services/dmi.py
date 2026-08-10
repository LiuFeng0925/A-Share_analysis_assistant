from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from a_share_radar.domain.indicators import (
    DmiCalculation,
    DmiPoint,
    DmiQuality,
    DmiSummary,
)
from a_share_radar.domain.models import Bar, QualityStatus
from a_share_radar.services.macd import SHANGHAI, _identity, _period_bars, _with_intraday_quote

DMI_PERIOD = 14
MINIMUM_DMI_BARS = DMI_PERIOD + 1


def calculate_dmi_series(
    bars: Sequence[Bar],
    *,
    latest_quote: Any | None,
    trading_days: Sequence[date],
    now: datetime,
    market_open: bool,
    period: str = "1d",
) -> DmiCalculation:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("DMI 计算时间必须包含时区")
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
    quality = DmiQuality.PARTIAL if has_partial_data else DmiQuality.OK
    if len(calculation_bars) < MINIMUM_DMI_BARS:
        return _insufficient_calculation(
            market=market,
            code=code,
            period=period,
            calculated_at=now,
            market_time=calculation_bars[-1].bar_time if calculation_bars else None,
            is_intraday=has_intraday,
        )

    raw_tr: list[float] = [0.0]
    raw_pdm: list[float] = [0.0]
    raw_mdm: list[float] = [0.0]
    for index in range(1, len(calculation_bars)):
        current = calculation_bars[index]
        previous = calculation_bars[index - 1]
        high_move = current.high_price - previous.high_price
        low_move = previous.low_price - current.low_price
        raw_pdm.append(high_move if high_move > low_move and high_move > 0 else 0.0)
        raw_mdm.append(low_move if low_move > high_move and low_move > 0 else 0.0)
        raw_tr.append(
            max(
                current.high_price - current.low_price,
                abs(current.high_price - previous.close_price),
                abs(current.low_price - previous.close_price),
            )
        )

    smoothed_tr = sum(raw_tr[1 : DMI_PERIOD + 1])
    smoothed_pdm = sum(raw_pdm[1 : DMI_PERIOD + 1])
    smoothed_mdm = sum(raw_mdm[1 : DMI_PERIOD + 1])
    points: list[DmiPoint] = []
    dx_values: list[float] = []
    adx_by_index: dict[int, float] = {}
    previous_adx: float | None = None

    for index in range(DMI_PERIOD, len(calculation_bars)):
        if index > DMI_PERIOD:
            smoothed_tr = _wilder_smooth(smoothed_tr, raw_tr[index])
            smoothed_pdm = _wilder_smooth(smoothed_pdm, raw_pdm[index])
            smoothed_mdm = _wilder_smooth(smoothed_mdm, raw_mdm[index])
        pdi = 0.0 if smoothed_tr == 0 else 100 * smoothed_pdm / smoothed_tr
        mdi = 0.0 if smoothed_tr == 0 else 100 * smoothed_mdm / smoothed_tr
        dx = 0.0 if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi)
        dx_values.append(dx)
        adx = None
        if len(dx_values) == DMI_PERIOD:
            adx = sum(dx_values) / DMI_PERIOD
        elif len(dx_values) > DMI_PERIOD and previous_adx is not None:
            adx = (previous_adx * (DMI_PERIOD - 1) + dx) / DMI_PERIOD
        if adx is not None:
            adx_by_index[index] = adx
            previous_adx = adx
        previous_period_adx = adx_by_index.get(index - DMI_PERIOD)
        adxr = (adx + previous_period_adx) / 2 if adx is not None and previous_period_adx is not None else None
        item = calculation_bars[index]
        points.append(
            DmiPoint(
                market=item.market,
                code=item.code,
                period=period,
                bar_time=item.bar_time,
                pdi=pdi,
                mdi=mdi,
                adx=adx,
                adxr=adxr,
                is_intraday=has_intraday and index == len(calculation_bars) - 1,
                quality=quality,
            )
        )

    latest = points[-1]
    return DmiCalculation(
        summary=DmiSummary(
            market=latest.market,
            code=latest.code,
            period=period,
            calculated_at=now,
            market_time=latest.bar_time,
            pdi=latest.pdi,
            mdi=latest.mdi,
            adx=latest.adx,
            adxr=latest.adxr,
            status="ready",
            is_intraday=latest.is_intraday,
            quality=quality,
        ),
        points=tuple(points),
    )


def _wilder_smooth(previous: float, current: float) -> float:
    return previous - previous / DMI_PERIOD + current


def _insufficient_calculation(
    *,
    market,
    code: str,
    period: str,
    calculated_at: datetime,
    market_time: datetime | None,
    is_intraday: bool,
) -> DmiCalculation:
    return DmiCalculation(
        summary=DmiSummary(
            market=market,
            code=code,
            period=period,
            calculated_at=calculated_at,
            market_time=market_time,
            pdi=None,
            mdi=None,
            adx=None,
            adxr=None,
            status="insufficient",
            is_intraday=is_intraday,
            quality=DmiQuality.INSUFFICIENT,
        ),
        points=(),
    )
