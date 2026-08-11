from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from httpx import ASGITransport, AsyncClient

from a_share_radar.domain.indicators import (
    DmiCalculation,
    DmiPoint,
    DmiQuality,
    DmiSummary,
    KdjCalculation,
    KdjPoint,
    KdjQuality,
    KdjSignal,
    KdjSignalZone,
    KdjSummary,
    KdjZone,
    MacdCalculation,
    MacdDivergenceDirection,
    MacdDivergenceEvent,
    MacdDivergenceStatus,
    MacdPoint,
    MacdQuality,
    MacdSignal,
    MacdSummary,
    PsyCalculation,
    PsyMaSignal,
    PsyPoint,
    PsyQuality,
    PsySignal,
    PsySummary,
    PsyZone,
    ZeroAxisPosition,
)
from a_share_radar.domain.models import Bar, Market
from a_share_radar.services.bbiboll import calculate_bbiboll_series
from a_share_radar.services.boll import calculate_boll_series

TZ = ZoneInfo("Asia/Shanghai")


async def get(app, path, *, params=None):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.get(path, params=params)


def macd_divergence(
    *,
    period: str = "1d",
    is_valid: bool = True,
    detected_at: datetime | None = None,
) -> MacdDivergenceEvent:
    detected_at = detected_at or datetime(2026, 8, 4, 15, 0, tzinfo=TZ)
    return MacdDivergenceEvent(
        market=Market.SH,
        code="600519",
        period=period,
        direction=MacdDivergenceDirection.BOTTOM,
        status=MacdDivergenceStatus.CONFIRMED,
        anchor_one_time=datetime(2026, 7, 28, 15, 0, tzinfo=TZ),
        anchor_one_price=100.0,
        anchor_one_diff=-1.2,
        anchor_two_time=datetime(2026, 8, 1, 15, 0, tzinfo=TZ),
        anchor_two_price=98.0,
        anchor_two_diff=-1.0,
        pivot_time=detected_at,
        pivot_price=95.0,
        pivot_diff=-0.8,
        detected_at=detected_at,
        updated_at=detected_at,
        calculated_at=datetime(2026, 8, 4, 15, 5, tzinfo=TZ),
        quality=MacdQuality.OK,
        confirmed_at=datetime(2026, 8, 5, 15, 0, tzinfo=TZ),
        invalidated_at=None if is_valid else datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
        is_valid=is_valid,
        corresponding_signal=MacdSignal.GOLDEN_CROSS,
        corresponding_signal_time=datetime(2026, 8, 5, 15, 0, tzinfo=TZ),
        recent_days=2,
    )


def seed_macd(
    app, code: str = "600519", period: str = "1d", divergences=()
) -> None:
    market_time = datetime(2026, 8, 4, 15, 0, tzinfo=TZ)
    app.state.repository.upsert_macd(
        MacdCalculation(
            summary=MacdSummary(
                market=Market.SH,
                code=code,
                period=period,
                calculated_at=datetime(2026, 8, 4, 15, 5, tzinfo=TZ),
                market_time=market_time,
                diff=0.18,
                dea=0.11,
                histogram=0.14,
                signal_type=MacdSignal.GOLDEN_CROSS,
                signal_date=date(2026, 8, 2),
                recent_signal_days=2,
                recent_signal_label="近 3 日金叉",
                zero_axis=ZeroAxisPosition.ABOVE,
                status="golden_after",
                is_intraday=False,
                quality=MacdQuality.OK,
            ),
            points=(
                MacdPoint(
                    market=Market.SH,
                    code=code,
                    period=period,
                    bar_time=market_time,
                    diff=0.18,
                    dea=0.11,
                    histogram=0.14,
                    signal_type=MacdSignal.GOLDEN_CROSS,
                    zero_axis=ZeroAxisPosition.ABOVE,
                    is_intraday=False,
                    quality=MacdQuality.OK,
                ),
            ),
            divergences=divergences,
        )
    )


def seed_kdj(app, code: str = "600519", period: str = "1d") -> None:
    market_time = datetime(2026, 8, 4, 10, 30, tzinfo=TZ)
    point = KdjPoint(
        market=Market.SH,
        code=code,
        period=period,
        bar_time=market_time,
        k_value=18.2,
        d_value=17.1,
        j_value=20.4,
        signal_type=KdjSignal.GOLDEN_CROSS,
        signal_zone=KdjSignalZone.LOW,
        current_zone=KdjZone.OVERSOLD,
        is_intraday=True,
        quality=KdjQuality.PARTIAL,
    )
    app.state.repository.upsert_kdj(
        KdjCalculation(
            summary=KdjSummary(
                market=Market.SH,
                code=code,
                period=period,
                calculated_at=datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
                market_time=market_time,
                k_value=point.k_value,
                d_value=point.d_value,
                j_value=point.j_value,
                current_zone=point.current_zone,
                signal_type=point.signal_type,
                signal_time=market_time,
                signal_zone=point.signal_zone,
                recent_signal_days=0,
                recent_signal_label="盘中金叉",
                status="golden_after",
                is_intraday=True,
                quality=KdjQuality.PARTIAL,
            ),
            points=(point,),
        )
    )


def seed_psy(
    app,
    code: str = "600519",
    period: str = "1d",
    *,
    value: float = 83.33,
    zone: PsyZone = PsyZone.ABOVE_75,
    signal: PsySignal = PsySignal.CROSS_UP_50,
    ma_signal: PsyMaSignal = PsyMaSignal.NONE,
    days: int | None = 0,
) -> None:
    market_time = datetime(2026, 8, 4, 15, 0, tzinfo=TZ)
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
    app.state.repository.upsert_psy(
        PsyCalculation(
            summary=PsySummary(
                market=Market.SH,
                code=code,
                period=period,
                calculated_at=datetime(2026, 8, 4, 15, 5, tzinfo=TZ),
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
    )


def seed_dmi(app, code: str = "600519", period: str = "1d") -> None:
    market_time = datetime(2026, 8, 4, 15, 0, tzinfo=TZ)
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
    app.state.repository.upsert_dmi(
        DmiCalculation(
            summary=DmiSummary(
                market=Market.SH,
                code=code,
                period=period,
                calculated_at=datetime(2026, 8, 4, 15, 5, tzinfo=TZ),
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
    )


def seed_band_indicators(app, code: str = "600519", period: str = "1d") -> None:
    bars = [
        Bar(
            code=code,
            market=Market.SH,
            period=period,
            adjustment="qfq",
            bar_time=datetime.combine(
                date(2025, 1, 1) + timedelta(days=index), time(15, 0), tzinfo=TZ
            ),
            open_price=float(index + 1),
            high_price=float(index + 1),
            low_price=float(index + 1),
            close_price=float(index + 1),
            volume=1_000_000,
            amount=float(index + 1) * 1_000_000,
            source="fixture",
        )
        for index in range(180)
    ]
    arguments = {
        "latest_quote": None,
        "trading_days": [item.bar_time.date() for item in bars],
        "now": datetime(2026, 8, 8, 15, 5, tzinfo=TZ),
        "market_open": False,
        "period": period,
    }
    app.state.repository.upsert_boll(calculate_boll_series(bars, **arguments))
    app.state.repository.upsert_bbiboll(calculate_bbiboll_series(bars, **arguments))


async def test_stock_list_accepts_macd_filters_and_returns_signal_fields(app_with_fixture_data):
    seed_macd(app_with_fixture_data)
    seed_kdj(app_with_fixture_data)
    seed_psy(app_with_fixture_data)

    response = await get(
        app_with_fixture_data,
        "/api/market/stocks",
        params={
            "macd_signal": "golden_cross",
            "macd_zero_axis": "above",
            "macd_recent_window": "3d",
            "kdj_signal": "golden_cross",
            "kdj_signal_zone": "low",
            "kdj_recent_window": "today",
            "psy_filter": "cross_up_50",
            "psy_recent_window": "today",
            "page_size": 10,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["code"] == "600519"
    assert body["items"][0]["macd_signal_type"] == "golden_cross"
    assert body["items"][0]["macd_signal_label"] == "近 3 日金叉"
    assert body["items"][0]["macd_zero_axis"] == "above"
    assert body["items"][0]["macd_quality"] == "ok"
    assert body["items"][0]["kdj_signal_type"] == "golden_cross"
    assert body["items"][0]["kdj_signal_time"].endswith("+08:00")
    assert body["items"][0]["kdj_signal_zone"] == "low"
    assert body["items"][0]["kdj_current_zone"] == "oversold"
    assert body["items"][0]["kdj_quality"] == "partial"
    assert body["items"][0]["psy_value"] == 83.33
    assert body["items"][0]["psy_zone"] == "above_75"
    assert body["items"][0]["psy_signal_type"] == "cross_up_50"
    assert body["items"][0]["psy_signal_label"] == "今日上穿50"
    assert body["items"][0]["psy_quality"] == "ok"


async def test_stock_list_accepts_grouped_boll_filters_and_returns_daily_states(
    app_with_fixture_data,
):
    seed_band_indicators(app_with_fixture_data, period="1d")

    response = await get(
        app_with_fixture_data,
        "/api/market/stocks",
        params={
            "boll_tags": "walk_upper",
            "boll_position": "middle_to_upper",
            "boll_recent_window": "5d",
            "bbiboll_structure": "bullish",
            "page_size": 10,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["boll_position"] == "middle_to_upper"
    assert body["items"][0]["boll_quality"] == "ok"
    assert "walk_upper" in body["items"][0]["boll_tags"]
    assert body["items"][0]["bbiboll_structure"] == "bullish"


async def test_stock_macd_indicator_endpoint_returns_summary_and_series(app_with_fixture_data):
    seed_macd(
        app_with_fixture_data,
        divergences=(
            macd_divergence(),
            macd_divergence(
                is_valid=False,
                detected_at=datetime(2026, 8, 4, 14, 0, tzinfo=TZ),
            ),
        ),
    )

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/macd",
        params={"period": "1d"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["market"] == "SH"
    assert body["code"] == "600519"
    assert body["period"] == "1d"
    assert body["summary"]["recent_signal_label"] == "近 3 日金叉"
    assert body["summary"]["zero_axis"] == "above"
    assert body["items"][0]["histogram"] == 0.14
    assert body["divergences"] == [
        {
            "direction": "bottom",
            "status": "confirmed",
            "anchor_one_time": "2026-07-28T15:00:00+08:00",
            "anchor_one_price": 100.0,
            "anchor_one_diff": -1.2,
            "anchor_two_time": "2026-08-01T15:00:00+08:00",
            "anchor_two_price": 98.0,
            "anchor_two_diff": -1.0,
            "pivot_time": "2026-08-04T15:00:00+08:00",
            "pivot_price": 95.0,
            "pivot_diff": -0.8,
            "detected_at": "2026-08-04T15:00:00+08:00",
            "updated_at": "2026-08-04T15:00:00+08:00",
            "calculated_at": "2026-08-04T15:05:00+08:00",
            "quality": "ok",
            "confirmed_at": "2026-08-05T15:00:00+08:00",
            "corresponding_signal": "golden_cross",
            "corresponding_signal_time": "2026-08-05T15:00:00+08:00",
            "recent_days": 2,
        }
    ]


async def test_stock_boll_and_bbiboll_endpoints_return_independent_series_and_tags(
    app_with_fixture_data,
):
    seed_band_indicators(app_with_fixture_data, period="30m")

    boll_response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/boll",
        params={"period": "30m"},
    )
    bbiboll_response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/bbiboll",
        params={"period": "30m"},
    )

    assert boll_response.status_code == 200
    assert bbiboll_response.status_code == 200
    boll_body = boll_response.json()
    bbiboll_body = bbiboll_response.json()
    assert boll_body["period"] == "30m"
    assert boll_body["summary"]["position"] == "middle_to_upper"
    assert boll_body["items"][-1]["middle"] == 170.5
    assert bbiboll_body["period"] == "30m"
    assert bbiboll_body["summary"]["middle_direction"] == "rising"
    assert bbiboll_body["summary"]["structure"] == "bullish"
    assert bbiboll_body["items"][-1]["middle"] != boll_body["items"][-1]["middle"]


async def test_stock_macd_indicator_endpoint_only_reads_cache_when_missing(
    app_with_fixture_data,
):
    class FakeIndicatorService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str]] = []

        async def refresh_stock_macd(
            self,
            stock,
            now: datetime,
            *,
            market_open: bool,
            period: str = "1d",
        ) -> None:
            self.calls.append((stock.code, market_open, period))
            raise AssertionError("HTTP 读取不得现场刷新指标")

    indicator_service = FakeIndicatorService()
    app_with_fixture_data.state.indicator_service = indicator_service
    app_with_fixture_data.state.clock = type(
        "ClosedClock",
        (),
        {"is_open": lambda self, at: False},
    )()

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/macd",
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "指标正在准备"}
    assert indicator_service.calls == []


async def test_stock_macd_indicator_endpoint_accepts_missing_minute_cache_without_refresh(
    app_with_fixture_data,
):
    class FakeIndicatorService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str]] = []

        async def refresh_stock_macd(
            self,
            stock,
            now: datetime,
            *,
            market_open: bool,
            period: str = "1d",
        ) -> None:
            self.calls.append((stock.code, market_open, period))
            raise AssertionError("HTTP 读取不得现场刷新指标")

    indicator_service = FakeIndicatorService()
    app_with_fixture_data.state.indicator_service = indicator_service
    app_with_fixture_data.state.clock = type(
        "OpenClock",
        (),
        {"is_open": lambda self, at: True},
    )()

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/macd",
        params={"period": "5m"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "指标正在准备"}
    assert indicator_service.calls == []


async def test_非日线macd详情不返回背离(app_with_fixture_data):
    seed_macd(
        app_with_fixture_data,
        period="5m",
        divergences=(macd_divergence(period="5m"),),
    )

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/macd",
        params={"period": "5m"},
    )

    assert response.status_code == 200
    assert response.json()["divergences"] == []


async def test_stock_macd_indicator_returns_404_for_unknown_stock(app_with_fixture_data):
    response = await get(app_with_fixture_data, "/api/stocks/SH/999999/indicators/macd")

    assert response.status_code == 404
    assert response.json() == {"detail": "未找到该股票"}


async def test_stock_kdj_indicator_endpoint_returns_summary_and_series(app_with_fixture_data):
    seed_kdj(app_with_fixture_data, period="30m")

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/kdj",
        params={"period": "30m"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "30m"
    assert body["summary"]["signal_time"].endswith("+08:00")
    assert body["summary"]["signal_zone"] == "low"
    assert body["items"][0]["j_value"] == 20.4


async def test_stock_kdj_indicator_endpoint_only_reads_missing_period_cache(app_with_fixture_data):
    class FakeIndicatorService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str]] = []

        async def refresh_stock_kdj(
            self, stock, now, *, market_open: bool, period: str = "1d"
        ) -> None:
            self.calls.append((stock.code, market_open, period))
            raise AssertionError("HTTP 读取不得现场刷新指标")

    service = FakeIndicatorService()
    app_with_fixture_data.state.indicator_service = service
    app_with_fixture_data.state.clock = type(
        "OpenClock", (), {"is_open": lambda self, at: True}
    )()

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/kdj",
        params={"period": "60m"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "指标正在准备"}
    assert service.calls == []


async def test_stock_kdj_indicator_returns_404_for_unknown_stock(app_with_fixture_data):
    response = await get(app_with_fixture_data, "/api/stocks/SH/999999/indicators/kdj")

    assert response.status_code == 404


async def test_stock_psy_indicator_endpoint_returns_summary_and_series(app_with_fixture_data):
    seed_psy(app_with_fixture_data, period="30m")

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/psy",
        params={"period": "30m"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "30m"
    assert body["summary"]["value"] == 83.33
    assert body["summary"]["ma_value"] == 78.0
    assert body["summary"]["zone"] == "above_75"
    assert body["summary"]["signal_type"] == "cross_up_50"
    assert body["summary"]["ma_signal_type"] == "none"
    assert body["summary"]["recent_signal_label"] == "今日上穿50"
    assert body["items"][0]["value"] == 83.33
    assert body["items"][0]["ma_value"] == 78.0
    assert body["items"][0]["ma_signal_type"] == "none"


async def test_stock_psy_indicator_endpoint_only_reads_missing_period_cache(app_with_fixture_data):
    class FakeIndicatorService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str]] = []

        async def refresh_stock_psy(
            self, stock, now, *, market_open: bool, period: str = "1d"
        ) -> None:
            self.calls.append((stock.code, market_open, period))
            raise AssertionError("HTTP 读取不得现场刷新指标")

    service = FakeIndicatorService()
    app_with_fixture_data.state.indicator_service = service
    app_with_fixture_data.state.clock = type(
        "OpenClock", (), {"is_open": lambda self, at: True}
    )()

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/psy",
        params={"period": "60m"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "指标正在准备"}
    assert service.calls == []


async def test_stock_dmi_indicator_endpoint_returns_summary_and_series(app_with_fixture_data):
    seed_dmi(app_with_fixture_data, period="30m")

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/dmi",
        params={"period": "30m"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "30m"
    assert body["summary"]["pdi"] == 31.2
    assert body["summary"]["mdi"] == 18.6
    assert body["summary"]["adx"] == 24.4
    assert body["summary"]["adxr"] == 22.8
    assert body["summary"]["status"] == "ready"
    assert body["items"][0]["pdi"] == 31.2
    assert body["items"][0]["mdi"] == 18.6
    assert body["items"][0]["adx"] == 24.4
    assert body["items"][0]["adxr"] == 22.8


async def test_stock_dmi_indicator_endpoint_only_reads_missing_period_cache(app_with_fixture_data):
    class FakeIndicatorService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str]] = []

        async def refresh_stock_dmi(
            self, stock, now, *, market_open: bool, period: str = "1d"
        ) -> None:
            self.calls.append((stock.code, market_open, period))
            raise AssertionError("HTTP 读取不得现场刷新指标")

    service = FakeIndicatorService()
    app_with_fixture_data.state.indicator_service = service
    app_with_fixture_data.state.clock = type(
        "OpenClock", (), {"is_open": lambda self, at: True}
    )()

    response = await get(
        app_with_fixture_data,
        "/api/stocks/SH/600519/indicators/dmi",
        params={"period": "60m"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "指标正在准备"}
    assert service.calls == []
