from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from a_share_radar.domain.indicators import (
    DmiCalculation,
    DmiPoint,
    DmiQuality,
    DmiSummary,
)
from a_share_radar.domain.models import Market

TZ = ZoneInfo("Asia/Shanghai")


def dmi_calculation(code: str, *, period: str = "1d") -> DmiCalculation:
    market_time = datetime(2026, 8, 6, 15, 0, tzinfo=TZ)
    point = DmiPoint(
        market=Market.SH,
        code=code,
        period=period,
        bar_time=market_time,
        pdi=31.2,
        mdi=18.6,
        adx=24.4,
        adxr=22.8,
        is_intraday=False,
        quality=DmiQuality.OK,
    )
    return DmiCalculation(
        summary=DmiSummary(
            market=Market.SH,
            code=code,
            period=period,
            calculated_at=datetime(2026, 8, 6, 15, 5, tzinfo=TZ),
            market_time=market_time,
            pdi=point.pdi,
            mdi=point.mdi,
            adx=point.adx,
            adxr=point.adxr,
            status="ready",
            is_intraday=False,
            quality=DmiQuality.OK,
        ),
        points=(point,),
    )


def test_repository_saves_and_loads_dmi_calculation(repository):
    calculation = dmi_calculation("600519", period="30m")

    repository.upsert_dmi(calculation)

    assert repository.get_dmi(Market.SH, "600519", "30m") == calculation


def test_repository_replaces_one_dmi_period_without_touching_another(repository):
    minute = dmi_calculation("600519", period="30m")
    daily = dmi_calculation("600519", period="1d")
    repository.upsert_dmi(minute)
    repository.upsert_dmi(daily)
    shorter = replace(minute, points=())

    repository.upsert_dmi(shorter)

    assert repository.get_dmi(Market.SH, "600519", "30m") == shorter
    assert repository.get_dmi(Market.SH, "600519", "1d") == daily
