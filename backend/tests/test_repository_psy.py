from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from a_share_radar.domain.indicators import (
    PsyCalculation,
    PsyMaSignal,
    PsyPoint,
    PsyQuality,
    PsySignal,
    PsySummary,
    PsyZone,
)
from a_share_radar.domain.models import Market, Stock

TZ = ZoneInfo("Asia/Shanghai")


def psy_calculation(
    code: str,
    *,
    period: str = "1d",
    value: float = 83.33,
    zone: PsyZone = PsyZone.ABOVE_75,
    signal: PsySignal = PsySignal.ABOVE_75,
    ma_signal: PsyMaSignal = PsyMaSignal.DEATH_CROSS,
    days: int | None = 0,
) -> PsyCalculation:
    market_time = datetime(2026, 8, 6, 15, 0, tzinfo=TZ)
    point = PsyPoint(
        market=Market.SH,
        code=code,
        period=period,
        bar_time=market_time,
        value=value,
        ma_value=78.0,
        zone=zone,
        signal_type=signal,
        ma_signal_type=ma_signal,
        is_intraday=False,
        quality=PsyQuality.OK,
    )
    return PsyCalculation(
        summary=PsySummary(
            market=Market.SH,
            code=code,
            period=period,
            calculated_at=datetime(2026, 8, 6, 15, 5, tzinfo=TZ),
            market_time=market_time,
            value=value,
            ma_value=78.0,
            zone=zone,
            signal_type=signal,
            ma_signal_type=ma_signal,
            signal_time=market_time if signal is not PsySignal.NONE else None,
            recent_signal_days=days,
            recent_signal_label=(
                "今日上穿50"
                if signal is PsySignal.CROSS_UP_50
                else "今日下穿50"
                if signal is PsySignal.CROSS_DOWN_50
                else "今日PSY≥75"
                if signal is PsySignal.ABOVE_75
                else "今日PSY≤25"
                if signal is PsySignal.BELOW_25
                else "暂无"
            ),
            status="warming" if zone is PsyZone.ABOVE_75 else "cooling",
            is_intraday=False,
            quality=PsyQuality.OK,
        ),
        points=(point,),
    )


def test_repository_saves_and_loads_psy_calculation(repository):
    calculation = psy_calculation("600519", period="30m")

    repository.upsert_psy(calculation)

    assert repository.get_psy(Market.SH, "600519", "30m") == calculation


def test_repository_replaces_one_psy_period_without_touching_another(repository):
    minute = psy_calculation("600519", period="30m")
    daily = psy_calculation("600519", period="1d")
    repository.upsert_psy(minute)
    repository.upsert_psy(daily)
    shorter = replace(minute, points=())

    repository.upsert_psy(shorter)

    assert repository.get_psy(Market.SH, "600519", "30m") == shorter
    assert repository.get_psy(Market.SH, "600519", "1d") == daily


def test_stock_row_returns_daily_psy_but_ignores_minute_psy(repository):
    repository.upsert_stocks(
        [
            Stock("600519", Market.SH, "贵州茅台"),
            Stock("601318", Market.SH, "中国平安"),
        ]
    )
    repository.upsert_psy(psy_calculation("600519", period="1d"))
    repository.upsert_psy(psy_calculation("601318", period="30m"))

    page = repository.list_stocks(None, None, "code", "asc", 1, 50)

    assert page.items[0].psy_value == 83.33
    assert page.items[0].psy_zone is PsyZone.ABOVE_75
    assert page.items[0].psy_signal_type is PsySignal.ABOVE_75
    assert page.items[0].psy_signal_label == "今日PSY≥75"
    assert page.items[0].psy_quality is PsyQuality.OK
    assert page.items[1].psy_value is None


def test_list_stocks_filters_daily_psy_state_and_recent_cross(repository):
    repository.upsert_stocks(
        [Stock("600519", Market.SH, "贵州茅台"), Stock("601318", Market.SH, "中国平安")]
    )
    repository.upsert_psy(psy_calculation("600519", days=0))
    repository.upsert_psy(
        psy_calculation(
            "601318",
            value=16.67,
            zone=PsyZone.BELOW_25,
            signal=PsySignal.CROSS_DOWN_50,
            ma_signal=PsyMaSignal.NONE,
            days=4,
        )
    )
    repository.upsert_stocks([Stock("601988", Market.SH, "中国银行")])
    repository.upsert_psy(
        psy_calculation(
            "601988",
            value=83.33,
            zone=PsyZone.ABOVE_75,
            signal=PsySignal.NONE,
            ma_signal=PsyMaSignal.NONE,
            days=None,
        )
    )

    hot_page = repository.list_stocks(
        None,
        None,
        "code",
        "asc",
        1,
        50,
        psy_filter="above_75",
    )
    weak_page = repository.list_stocks(
        None,
        None,
        "code",
        "asc",
        1,
        50,
        psy_filter="cross_down_50",
        psy_recent_window="5d",
    )

    assert [item.code for item in hot_page.items] == ["600519"]
    assert [item.code for item in weak_page.items] == ["601318"]


def test_psy_recent_window_never_matches_negative_trading_day_distance(repository):
    repository.upsert_stocks([Stock("600519", Market.SH, "贵州茅台")])
    repository.upsert_psy(psy_calculation("600519", days=-1))

    page = repository.list_stocks(
        None,
        None,
        "code",
        "asc",
        1,
        50,
        psy_filter="cross_up_50",
        psy_recent_window="today",
    )

    assert page.total == 0
