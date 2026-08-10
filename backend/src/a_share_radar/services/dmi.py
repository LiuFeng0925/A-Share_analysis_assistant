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

DMI_DIRECTION_PERIOD = 14
DMI_ADX_PERIOD = 6
MINIMUM_DMI_BARS = DMI_DIRECTION_PERIOD + 1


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

    points: list[DmiPoint] = []
    dx_by_index: dict[int, float] = {}
    adx_by_index: dict[int, float] = {}

    for index in range(DMI_DIRECTION_PERIOD, len(calculation_bars)):
        window_start = index - DMI_DIRECTION_PERIOD + 1
        tr_sum = sum(raw_tr[window_start : index + 1])
        pdm_sum = sum(raw_pdm[window_start : index + 1])
        mdm_sum = sum(raw_mdm[window_start : index + 1])
        pdi = 0.0 if tr_sum == 0 else 100 * pdm_sum / tr_sum
        mdi = 0.0 if tr_sum == 0 else 100 * mdm_sum / tr_sum
        dx = 0.0 if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi)
        dx_by_index[index] = dx
        adx = None
        adx_window = [
            dx_by_index.get(dx_index)
            for dx_index in range(index - DMI_ADX_PERIOD + 1, index + 1)
        ]
        if all(value is not None for value in adx_window):
            adx = sum(value for value in adx_window if value is not None) / DMI_ADX_PERIOD
        if adx is not None:
            adx_by_index[index] = adx
        previous_period_adx = adx_by_index.get(index - DMI_ADX_PERIOD)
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
