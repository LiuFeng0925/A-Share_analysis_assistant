import asyncio
import importlib.util
import sys
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from httpx import ASGITransport, AsyncClient

from a_share_radar.domain.cache_state import BarSeriesKey, RefreshStatus
from a_share_radar.domain.models import Bar, Market, QualityStatus

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 4, 14, 31, tzinfo=TZ)
PROVIDER_METHODS = (
    "fetch_stock_master",
    "fetch_trading_days",
    "fetch_market_snapshot",
    "fetch_daily_bars",
    "fetch_minute_bars",
)
PROJECT_DIR = Path(__file__).resolve().parents[2]
BENCHMARK_PATH = PROJECT_DIR / "scripts" / "benchmark_detail.py"


def _thirty_minute_bars() -> list[Bar]:
    start = datetime(2026, 7, 24, 10, 0, tzinfo=TZ)
    return [
        Bar(
            code="600519",
            market=Market.SH,
            period="30m",
            adjustment="qfq",
            bar_time=start + timedelta(minutes=30 * index),
            open_price=1500.0 + index,
            high_price=1502.0 + index,
            low_price=1498.0 + index,
            close_price=1501.0 + index,
            volume=100_000 + index,
            amount=(1501.0 + index) * (100_000 + index),
            source="fixture",
            is_complete=True,
            acquired_at=start + timedelta(minutes=30 * index),
            quality_status=QualityStatus.OK,
        )
        for index in range(60)
    ]


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(len(ordered) * percentile) - 1))
    return ordered[index]


async def test_cached_detail_returns_before_real_provider_failure_and_retains_cache(
    app_with_fixture_data,
    fake_source,
    monkeypatch,
):
    repository = app_with_fixture_data.state.repository
    repository.upsert_bars(_thirty_minute_bars())
    key = BarSeriesKey(Market.SH, "600519", "30m", "qfq")
    state = repository.get_bar_series_state(key)
    assert state is not None
    stock = repository.get_stock(Market.SH, "600519")
    assert stock is not None
    await app_with_fixture_data.state.indicator_service.refresh_bundle(
        stock,
        NOW,
        key,
        source_bar_version=state.bar_version,
    )
    bundle = repository.get_indicator_bundle_snapshot(key)
    assert bundle is not None
    assert all(
        value is not None
        for value in (
            bundle.macd,
            bundle.kdj,
            bundle.boll,
            bundle.bbiboll,
            bundle.psy,
            bundle.dmi,
        )
    )

    provider_started = asyncio.Event()
    provider_release = asyncio.Event()

    async def blocked_failed_minute_fetch(*_args, **_kwargs):
        provider_started.set()
        await provider_release.wait()
        raise RuntimeError("模拟上游分钟 K 刷新失败")

    for method_name in PROVIDER_METHODS:
        side_effect = (
            blocked_failed_minute_fetch
            if method_name == "fetch_minute_bars"
            else AssertionError("详情刷新不应访问其他上游方法")
        )
        monkeypatch.setattr(
            fake_source,
            method_name,
            AsyncMock(side_effect=side_effect),
        )

    assert (
        app_with_fixture_data.state.detail_service.bar_service
        is app_with_fixture_data.state.bar_service
    ), "性能验收必须经过真实 BarService"
    assert (
        app_with_fixture_data.state.detail_service.indicator_service
        is app_with_fixture_data.state.indicator_service
    ), "性能验收必须经过真实 IndicatorService"
    coordinator = app_with_fixture_data.state.refresh_coordinator
    durations: list[float] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_with_fixture_data),
            base_url="http://test",
        ) as client:
            for _ in range(20):
                started = perf_counter()
                response = await asyncio.wait_for(
                    client.get(
                        "/api/stocks/SH/600519/detail",
                        params={
                            "period": "30m",
                            "range": "60d",
                            "adjustment": "qfq",
                        },
                    ),
                    timeout=0.2,
                )
                durations.append(perf_counter() - started)
                assert response.status_code == 200
                assert len(response.json()["bars"]["items"]) == 60

            await asyncio.wait_for(provider_started.wait(), timeout=1)
            assert not provider_release.is_set()
            assert fake_source.fetch_minute_bars.await_count == 1

            provider_release.set()
            await asyncio.wait_for(coordinator.join(), timeout=2)
            failed_state = repository.get_bar_series_state(key)
            assert failed_state is not None
            assert failed_state.refresh_status is RefreshStatus.FAILED
            assert "模拟上游分钟 K 刷新失败" in (failed_state.last_error or "")

            cached_after_failure = await asyncio.wait_for(
                client.get(
                    "/api/stocks/SH/600519/detail",
                    params={
                        "period": "30m",
                        "range": "60d",
                        "adjustment": "qfq",
                    },
                ),
                timeout=0.2,
            )
            assert cached_after_failure.status_code == 200
            assert len(cached_after_failure.json()["bars"]["items"]) == 60
            assert cached_after_failure.json()["status"]["bars"] == "failed"
            await asyncio.wait_for(coordinator.join(), timeout=2)
    finally:
        provider_release.set()
        await asyncio.wait_for(coordinator.close(), timeout=2)

    for method_name in PROVIDER_METHODS:
        if method_name != "fetch_minute_bars":
            getattr(fake_source, method_name).assert_not_awaited()
    p50 = median(durations)
    p95 = _percentile(durations, 0.95)
    print(f"缓存详情20轮：p50={p50 * 1000:.2f}ms，p95={p95 * 1000:.2f}ms")
    assert p95 < 0.2


async def test_missing_cache_returns_preparing_without_touching_failed_provider(
    app_with_fixture_data,
    fake_source,
    monkeypatch,
):
    provider_started = asyncio.Event()
    provider_release = asyncio.Event()

    async def blocked_failed_minute_fetch(*_args, **_kwargs):
        provider_started.set()
        await provider_release.wait()
        raise RuntimeError("模拟冷缓存上游失败")

    for method_name in PROVIDER_METHODS:
        side_effect = (
            blocked_failed_minute_fetch
            if method_name == "fetch_minute_bars"
            else AssertionError("冷缓存详情不应访问其他上游方法")
        )
        monkeypatch.setattr(
            fake_source,
            method_name,
            AsyncMock(side_effect=side_effect),
        )

    coordinator = app_with_fixture_data.state.refresh_coordinator
    try:
        started = perf_counter()
        async with AsyncClient(
            transport=ASGITransport(app=app_with_fixture_data),
            base_url="http://test",
        ) as client:
            response = await asyncio.wait_for(
                client.get(
                    "/api/stocks/SH/600519/detail",
                    params={
                        "period": "15m",
                        "range": "60d",
                        "adjustment": "qfq",
                    },
                ),
                timeout=0.2,
            )
        duration = perf_counter() - started
        await asyncio.wait_for(provider_started.wait(), timeout=1)
        assert not provider_release.is_set()
        provider_release.set()
        await asyncio.wait_for(coordinator.join(), timeout=2)
        failed_state = app_with_fixture_data.state.repository.get_bar_series_state(
            BarSeriesKey(Market.SH, "600519", "15m", "qfq")
        )
        assert failed_state is not None
        assert failed_state.refresh_status is RefreshStatus.FAILED
    finally:
        provider_release.set()
        await asyncio.wait_for(coordinator.close(), timeout=2)

    assert response.status_code == 200
    assert response.json()["bars"]["items"] == []
    assert response.json()["status"]["bars"] == "preparing"
    assert duration < 0.2
    assert fake_source.fetch_minute_bars.await_count == 1
    for method_name in PROVIDER_METHODS:
        if method_name != "fetch_minute_bars":
            getattr(fake_source, method_name).assert_not_awaited()


def test_benchmark_reports_stable_fields_and_returns_nonzero_for_failures(capsys):
    assert BENCHMARK_PATH.is_file(), "缺少详情基准脚本"
    specification = importlib.util.spec_from_file_location(
        "benchmark_detail", BENCHMARK_PATH
    )
    assert specification is not None and specification.loader is not None
    benchmark = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = benchmark
    specification.loader.exec_module(benchmark)
    assert benchmark._percentile([7.5], 0.50) == 7.5
    assert benchmark._percentile(list(range(1, 21)), 0.95) == 19

    responses = {
        "/api/stocks/SH/600519/detail": {
            "stock": {"code": "600519"},
            "bars": {"items": [{"bar_time": "2026-08-04T15:00:00+08:00"}]},
            "indicators": {},
            "versions": {
                "quote": "2026-08-04T15:00:00+08:00",
                "bar": 1,
                "indicator": 1,
                "indicator_source_bar": 1,
            },
            "status": {"bars": "fresh", "indicators": "fresh"},
        },
        "/api/stocks/SH/600519/detail/updates": {
            "stock": None,
            "bars": None,
            "indicators": None,
            "versions": {
                "quote": "2026-08-04T15:00:00+08:00",
                "bar": 1,
                "indicator": 1,
                "indicator_source_bar": 1,
            },
            "status": {"bars": "fresh", "indicators": "fresh"},
        },
    }

    def successful_request(url: str, timeout: float):
        del timeout
        path = "/" + url.split("/", 3)[3].split("?", 1)[0]
        return 200, responses[path]

    result = benchmark.main(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--market",
            "SH",
            "--code",
            "600519",
            "--rounds",
            "2",
        ],
        request_json=successful_request,
    )

    assert result == 0
    output = capsys.readouterr().out
    for label in ("首次1d", "30m聚合", "15m聚合", "5m聚合", "60m聚合", "热缓存", "无变化updates"):
        assert label in output
    assert "p50=" in output
    assert "p95=" in output
    assert "最大响应体=" in output
    assert "失败数=0" in output

    def http_failure(url: str, timeout: float):
        del url, timeout
        return 503, {"detail": "模拟 HTTP 失败"}

    def parse_failure(url: str, timeout: float):
        del url, timeout
        raise ValueError("模拟 JSON 解析失败")

    def business_failure(url: str, timeout: float):
        del url, timeout
        return 200, {"detail": "模拟缺少详情字段"}

    arguments = [
        "--base-url",
        "http://127.0.0.1:8000",
        "--market",
        "SH",
        "--code",
        "600519",
        "--rounds",
        "1",
    ]
    for failing_request in (http_failure, parse_failure, business_failure):
        assert benchmark.main(arguments, request_json=failing_request) != 0
        assert "失败数=" in capsys.readouterr().out


def test_benchmark_rejects_http_200_business_failures(capsys):
    specification = importlib.util.spec_from_file_location(
        "benchmark_detail_business_failures", BENCHMARK_PATH
    )
    assert specification is not None and specification.loader is not None
    benchmark = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = benchmark
    specification.loader.exec_module(benchmark)

    valid_detail = {
        "stock": {"market": "SH", "code": "600519"},
        "bars": {"items": [{"bar_time": "2026-08-04T15:00:00+08:00"}]},
        "indicators": {},
        "versions": {
            "quote": "2026-08-04T15:00:00+08:00",
            "bar": 1,
            "indicator": 1,
            "indicator_source_bar": 1,
        },
        "status": {"bars": "fresh", "indicators": "fresh"},
    }
    valid_update = {
        "stock": None,
        "bars": None,
        "indicators": None,
        "versions": valid_detail["versions"],
        "status": valid_detail["status"],
    }
    invalid_responses = [
        ({**valid_detail, "stock": None}, valid_update),
        ({**valid_detail, "bars": {"items": "非列表"}}, valid_update),
        ({**valid_detail, "bars": {"items": []}}, valid_update),
        (
            {
                **valid_detail,
                "status": {"bars": "failed", "indicators": "fresh"},
            },
            valid_update,
        ),
        (
            {
                **valid_detail,
                "status": {"bars": "fresh", "indicators": "failed"},
            },
            valid_update,
        ),
        (
            valid_detail,
            {
                **valid_update,
                "status": {"bars": "failed", "indicators": "fresh"},
            },
        ),
    ]
    arguments = [
        "--base-url",
        "http://127.0.0.1:8000",
        "--market",
        "SH",
        "--code",
        "600519",
        "--rounds",
        "1",
    ]

    for invalid_detail, invalid_update in invalid_responses:
        def request_with_business_failure(
            url: str,
            timeout: float,
            detail=invalid_detail,
            update=invalid_update,
        ):
            del timeout
            return 200, update if "/updates?" in url else detail

        assert (
            benchmark.main(arguments, request_json=request_with_business_failure) != 0
        )
        assert "失败数=" in capsys.readouterr().out
