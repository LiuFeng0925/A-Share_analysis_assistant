import asyncio
from datetime import date, datetime
from threading import Event
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

import a_share_radar.data_sources.akshare_source as source_module
from a_share_radar.data_sources.akshare_source import AkshareSource, _number
from a_share_radar.domain.models import BarFetchBatch, Market, QualityStatus
from a_share_radar.services.bar_service import BarService

TZ = ZoneInfo("Asia/Shanghai")


async def test_minute_provider_timeout_falls_back_to_next_source(monkeypatch):
    source = AkshareSource(
        provider_attempt_timeout_seconds=0.01,
        provider_chain_timeout_seconds=0.1,
    )
    first_started = asyncio.Event()

    async def hangs(*args, **kwargs):
        first_started.set()
        await asyncio.Event().wait()

    async def succeeds(*args, **kwargs):
        bars = AkshareSource.normalize_minute_bars(
            "600519",
            pd.DataFrame(
                [
                    {
                        "day": "2026-08-04 10:30:00",
                        "open": 10.0,
                        "high": 10.2,
                        "low": 9.9,
                        "close": 10.1,
                        "volume": 1000,
                        "amount": 10_100.0,
                    }
                ]
            ),
            "5m",
            "none",
            acquired_at=datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
            volume_is_lots=False,
        )
        return BarFetchBatch(tuple(bars), datetime.now(TZ), "备用源", QualityStatus.OK, 1, 0)

    monkeypatch.setattr(source, "_fetch_sina_minute_bars", hangs)
    monkeypatch.setattr(source, "_fetch_tencent_minute_bars", succeeds)

    batch = await source.fetch_minute_bars(
        "600519",
        datetime(2026, 8, 4, 9, 30, tzinfo=TZ),
        datetime(2026, 8, 4, 10, 30, tzinfo=TZ),
        "5m",
        "none",
    )

    assert first_started.is_set()
    assert batch.source == "备用源"


async def test_minute_empty_batch_falls_back_to_next_source(monkeypatch):
    source = AkshareSource()
    calls: list[str] = []

    async def empty(*args, **kwargs):
        calls.append("sina")
        return BarFetchBatch((), datetime.now(TZ), "新浪", QualityStatus.OK, 0, 0)

    async def succeeds(*args, **kwargs):
        calls.append("tencent")
        return BarFetchBatch(
            (
                source.normalize_minute_bars(
                    "600519",
                    pd.DataFrame(
                        [
                            {
                                "day": "2026-08-04 10:30:00",
                                "open": 10.0,
                                "high": 10.2,
                                "low": 9.9,
                                "close": 10.1,
                                "volume": 1000,
                                "amount": 10_100.0,
                            }
                        ]
                    ),
                    "15m",
                    "none",
                    acquired_at=datetime(2026, 8, 4, 10, 31, tzinfo=TZ),
                    volume_is_lots=False,
                )[0],
            ),
            datetime.now(TZ),
            "腾讯",
            QualityStatus.OK,
            1,
            0,
        )

    monkeypatch.setattr(source, "_fetch_sina_minute_bars", empty)
    monkeypatch.setattr(source, "_fetch_tencent_minute_bars", succeeds)

    batch = await source.fetch_minute_bars(
        "600519",
        datetime(2026, 8, 4, 9, 30, tzinfo=TZ),
        datetime(2026, 8, 4, 10, 30, tzinfo=TZ),
        "15m",
        "none",
    )

    assert calls == ["sina", "tencent"]
    assert len(batch.bars) == 1


async def test_minute_fallback_chain_has_independent_total_timeout(monkeypatch):
    source = AkshareSource(
        provider_attempt_timeout_seconds=1,
        provider_chain_timeout_seconds=0.01,
    )

    async def hangs(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(source, "_fetch_sina_minute_bars", hangs)
    monkeypatch.setattr(source, "_fetch_tencent_minute_bars", hangs)
    monkeypatch.setattr(source, "_fetch_eastmoney_minute_bars", hangs)

    with pytest.raises(TimeoutError, match="分钟 K 备用链超时"):
        await source.fetch_minute_bars(
            "600519",
            datetime(2026, 8, 4, 9, 30, tzinfo=TZ),
            datetime(2026, 8, 4, 10, 30, tzinfo=TZ),
            "5m",
            "none",
        )


async def test_daily_thread_timeout_falls_back_without_waiting_for_blocked_thread(
    monkeypatch,
):
    blocked = Event()
    release = Event()

    def hangs(**kwargs):
        blocked.set()
        release.wait()
        return pd.DataFrame()

    def succeeds(**kwargs):
        return pd.DataFrame()

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", hangs)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist", succeeds)
    source = AkshareSource(
        provider_attempt_timeout_seconds=0.01,
        provider_chain_timeout_seconds=0.1,
    )
    try:
        batch = await asyncio.wait_for(
            source.fetch_daily_bars(
                "600519",
                date(2026, 8, 4),
                date(2026, 8, 4),
                "1d",
                "qfq",
            ),
            timeout=0.1,
        )
    finally:
        release.set()

    assert blocked.is_set()
    assert batch.source == "akshare-eastmoney"


async def test_cancelled_daily_fetch_releases_all_internal_asyncio_tasks_before_thread(
    monkeypatch,
):
    blocked = Event()
    release = Event()
    leaked_tasks: list[asyncio.Task] = []

    def hangs(**kwargs):
        blocked.set()
        release.wait()
        return pd.DataFrame()

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", hangs)
    source = AkshareSource(
        provider_attempt_timeout_seconds=1,
        provider_chain_timeout_seconds=2,
    )
    query = asyncio.create_task(
        source.fetch_daily_bars(
            "600519",
            date(2026, 8, 4),
            date(2026, 8, 4),
            "1d",
            "qfq",
        )
    )
    try:
        assert await asyncio.to_thread(blocked.wait, 1)
        query.cancel()
        with pytest.raises(asyncio.CancelledError):
            await query

        current = asyncio.current_task()
        leaked_tasks = [
            task
            for task in asyncio.all_tasks()
            if task is not current
            and any(
                name in task.get_coro().__qualname__
                for name in ("_run_provider_thread", "to_thread")
            )
        ]
        assert leaked_tasks == []
    finally:
        release.set()
        if leaked_tasks:
            await asyncio.gather(*leaked_tasks, return_exceptions=True)


@pytest.mark.parametrize("period", ["1w", "1mo"])
async def test_weekly_and_monthly_provider_chain_timeout_is_bounded(
    monkeypatch, period
):
    source = AkshareSource(
        provider_attempt_timeout_seconds=1,
        provider_chain_timeout_seconds=0.01,
    )

    async def fail_tencent(*args, **kwargs):
        raise ValueError("腾讯源临时失败")

    async def hangs(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(source, "_fetch_tencent_daily_bars", fail_tencent)
    monkeypatch.setattr(source, "_fetch_eastmoney_daily_bars", hangs)

    with pytest.raises(TimeoutError, match="日 K 备用链超时"):
        await source.fetch_daily_bars(
            "600519",
            date(2026, 8, 1),
            date(2026, 8, 31),
            period,
            "qfq",
        )


def test_normalize_snapshot_maps_chinese_columns():
    frame = pd.DataFrame(
        [
            {
                "代码": "600519",
                "名称": "贵州茅台",
                "最新价": 1330.06,
                "涨跌幅": -2.13,
                "涨跌额": -28.92,
                "今开": 1350.06,
                "最高": 1350.94,
                "最低": 1330.04,
                "昨收": 1358.98,
                "成交量": 33455,
                "成交额": 4472998836.0,
                "换手率": 0.27,
                "总市值": 1670000000000.0,
            }
        ]
    )
    captured_at = datetime(2026, 8, 4, 10, 31, tzinfo=ZoneInfo("Asia/Shanghai"))

    quotes = AkshareSource.normalize_snapshot(frame, captured_at)

    assert len(quotes) == 1
    assert quotes[0].market is Market.SH
    assert quotes[0].code == "600519"
    assert quotes[0].latest_price == 1330.06
    assert quotes[0].volume == 3_345_500
    assert quotes[0].quality_status is QualityStatus.OK


def test_normalize_snapshot_turns_dash_into_none():
    frame = pd.DataFrame([{"代码": "000001", "名称": "平安银行", "最新价": "-"}])

    quotes = AkshareSource.normalize_snapshot(
        frame, datetime(2026, 8, 4, 10, 31, tzinfo=ZoneInfo("Asia/Shanghai"))
    )

    assert quotes[0].latest_price is None
    assert quotes[0].quality_status is QualityStatus.PARTIAL


def test_number_turns_pandas_missing_value_into_none():
    assert _number(pd.NA) is None


def test_market_mapping_supports_beijing_exchange():
    assert AkshareSource.market_for_code("920092") is Market.BJ


def test_normalize_tencent_snapshot_maps_prefixed_stock_codes_and_core_fields():
    frame = pd.DataFrame(
        [
            {
                "code": "sh600519",
                "name": "贵州茅台",
                "zxj": "1300.60",
                "zdf": "-0.45",
                "zd": "-5.85",
                "volume": "8257.00",
                "turnover": "107725",
                "hsl": "0.07",
                "zsz": "16258.56",
            }
        ]
    )
    captured_at = datetime(2026, 8, 6, 10, 8, tzinfo=TZ)

    quotes = AkshareSource.normalize_tencent_snapshot(frame, captured_at)

    assert len(quotes) == 1
    assert quotes[0].market is Market.SH
    assert quotes[0].code == "600519"
    assert quotes[0].name == "贵州茅台"
    assert quotes[0].latest_price == 1300.60
    assert quotes[0].change_percent == -0.45
    assert quotes[0].change_amount == -5.85
    assert quotes[0].volume == 825_700
    assert quotes[0].amount == 1_077_250_000
    assert quotes[0].turnover_rate == 0.07
    assert quotes[0].total_market_cap == 1_625_856_000_000
    assert quotes[0].source == "akshare-tencent"
    assert quotes[0].quality_status is QualityStatus.PARTIAL


async def test_fetch_market_snapshot_falls_back_to_tencent_when_eastmoney_disconnects(
    monkeypatch,
):
    def fail_eastmoney():
        raise requests.ConnectionError("东方财富临时断连")

    def fetch_tencent():
        return pd.DataFrame(
            [
                {
                    "code": "sz000001",
                    "name": "平安银行",
                    "zxj": "11.30",
                    "zdf": "0.44",
                    "zd": "0.05",
                    "volume": "1510000",
                    "turnover": "170400",
                    "hsl": "0.78",
                    "zsz": "2183.17",
                }
            ]
        )

    monkeypatch.setattr(source_module.ak, "stock_zh_a_spot_em", fail_eastmoney)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_spot_tx", fetch_tencent)

    quotes = await AkshareSource().fetch_market_snapshot(timeout_seconds=3)

    assert len(quotes) == 1
    assert quotes[0].market is Market.SZ
    assert quotes[0].code == "000001"
    assert quotes[0].source == "akshare-tencent"


async def test_fetch_daily_bars_uses_tencent_daily_source(monkeypatch):
    calls: list[tuple[str, dict[str, object]]] = []

    def fetch_tencent(**kwargs):
        calls.append(("tencent", kwargs))
        return pd.DataFrame(
            [
                {
                    "date": "2026-08-06",
                    "open": 43.53,
                    "close": 41.30,
                    "high": 43.60,
                    "low": 41.08,
                    "volume": 88_290_100.0,
                    "turnover": 0.0531,
                    "amount": 3_721_211_700.0,
                }
            ]
        )

    def fail_eastmoney(**kwargs):
        calls.append(("eastmoney", kwargs))
        raise AssertionError("日 K 应优先使用腾讯源")

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fetch_tencent)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist", fail_eastmoney)

    batch = await AkshareSource().fetch_daily_bars(
        "600988", date(2026, 8, 5), date(2026, 8, 6), "1d", "qfq"
    )

    assert [name for name, _ in calls] == ["tencent"]
    assert calls[0][1]["timeout"] == 8.0
    assert batch.source == "akshare-tencent"
    assert batch.bars[0].bar_time.date() == date(2026, 8, 6)
    assert batch.bars[0].volume == 88_290_100
    assert batch.bars[0].amount == 3_721_211_700.0


@pytest.mark.parametrize(
    ("period", "expected_count", "expected_provider_start"),
    [("1w", 2, "20260803"), ("1mo", 1, "20260801")],
)
async def test_weekly_and_monthly_bars_are_aggregated_from_tencent_daily_rows(
    monkeypatch, period, expected_count, expected_provider_start
):
    frame = pd.DataFrame(
        [
            {
                "date": "2026-08-06",
                "open": 10.0,
                "close": 10.5,
                "high": 10.8,
                "low": 9.8,
                "volume": 1000,
                "amount": 10_300.0,
            },
            {
                "date": "2026-08-07",
                "open": 10.5,
                "close": 11.0,
                "high": 11.2,
                "low": 10.4,
                "volume": 2000,
                "amount": 21_600.0,
            },
            {
                "date": "2026-08-10",
                "open": 11.1,
                "close": 11.4,
                "high": 11.6,
                "low": 10.9,
                "volume": 3000,
                "amount": 33_900.0,
            },
        ]
    )
    calls: list[tuple[str, dict[str, object]]] = []

    def fetch_tencent(**kwargs):
        calls.append(("tencent", kwargs))
        return frame

    def fail_eastmoney(**kwargs):
        calls.append(("eastmoney", kwargs))
        raise AssertionError("周/月 K 应由腾讯日 K 聚合，不应调用独立周期接口")

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fetch_tencent)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist", fail_eastmoney)

    batch = await AkshareSource().fetch_daily_bars(
        "603198", date(2026, 8, 6), date(2026, 8, 13), period, "qfq"
    )

    assert [name for name, _ in calls] == ["tencent"]
    assert calls[0][1]["start_date"] == expected_provider_start
    assert len(batch.bars) == expected_count
    assert all(bar.period == period for bar in batch.bars)
    assert batch.bars[0].open_price == 10.0
    assert batch.bars[0].low_price == 9.8
    if period == "1w":
        assert batch.bars[0].high_price == 11.2
        assert batch.bars[0].close_price == 11.0
        assert batch.bars[0].volume == 3000
        assert batch.bars[1].close_price == 11.4
    else:
        assert batch.bars[0].high_price == 11.6
        assert batch.bars[0].close_price == 11.4
        assert batch.bars[0].volume == 6000


async def test_weekly_bar_falls_back_to_eastmoney_daily_rows(monkeypatch):
    frame = pd.DataFrame(
        [
            {
                "日期": "2026-08-10",
                "开盘": 12.0,
                "收盘": 12.4,
                "最高": 12.6,
                "最低": 11.8,
                "成交量": 100,
                "成交额": 123_000.0,
            }
        ]
    )
    eastmoney_periods: list[str] = []

    def fail_tencent(**kwargs):
        raise requests.ConnectionError("腾讯临时断连")

    def fetch_eastmoney(**kwargs):
        eastmoney_periods.append(str(kwargs["period"]))
        return frame

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fail_tencent)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist", fetch_eastmoney)

    batch = await AkshareSource().fetch_daily_bars(
        "603198", date(2026, 8, 1), date(2026, 8, 13), "1w", "qfq"
    )

    assert eastmoney_periods == ["daily"]
    assert len(batch.bars) == 1
    assert batch.bars[0].period == "1w"


@pytest.mark.parametrize(
    ("period", "requested_end", "expected_provider_end", "expected_bar_date"),
    [
        ("1w", date(2026, 8, 6), "20260809", date(2026, 8, 3)),
        ("1mo", date(2026, 8, 13), "20260831", date(2026, 8, 1)),
    ],
)
async def test_period_aggregation_fetches_through_the_period_end(
    monkeypatch, period, requested_end, expected_provider_end, expected_bar_date
):
    calls: list[dict[str, object]] = []

    def fetch_tencent(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame(
            [
                {
                    "date": "2026-08-07" if period == "1w" else "2026-08-31",
                    "open": 10.0,
                    "close": 10.5,
                    "high": 10.8,
                    "low": 9.8,
                    "volume": 1000,
                    "amount": 10_300.0,
                }
            ]
        )

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fetch_tencent)

    batch = await AkshareSource().fetch_daily_bars(
        "603198", date(2026, 8, 3), requested_end, period, "qfq"
    )

    assert calls[0]["end_date"] == expected_provider_end
    assert batch.bars[0].bar_time.date() == expected_bar_date


@pytest.mark.parametrize("tencent_rows", [[], [{"date": "2026-08-10", "open": 0}]])
async def test_weekly_bar_falls_back_when_tencent_daily_rows_are_empty_or_invalid(
    monkeypatch, tencent_rows
):
    calls: list[str] = []

    def fetch_tencent(**kwargs):
        calls.append("tencent")
        return pd.DataFrame(tencent_rows)

    def fetch_eastmoney(**kwargs):
        calls.append("eastmoney")
        return pd.DataFrame(
            [
                {
                    "日期": "2026-08-10",
                    "开盘": 12.0,
                    "收盘": 12.4,
                    "最高": 12.6,
                    "最低": 11.8,
                    "成交量": 100,
                    "成交额": 123_000.0,
                }
            ]
        )

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fetch_tencent)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist", fetch_eastmoney)

    batch = await AkshareSource().fetch_daily_bars(
        "603198", date(2026, 8, 1), date(2026, 8, 13), "1w", "qfq"
    )

    assert calls == ["tencent", "eastmoney"]
    assert len(batch.bars) == 1
    assert batch.source == "akshare-eastmoney"


def _mixed_history_frame(
    valid_date: str = "2020-01-01", bad_date: str = "2020-01-02"
) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": valid_date,
                "open": 10.1,
                "close": 10.2,
                "high": 10.3,
                "low": 10.0,
                "volume": 100_000.0,
                "amount": 1_020_000.0,
            },
            {
                "date": bad_date,
                "open": 0,
                "close": 10.2,
                "high": 10.3,
                "low": 10.0,
                "volume": 100_000.0,
                "amount": 1_020_000.0,
            },
        ]
    )


async def test_mixed_history_batch_keeps_valid_complete_bar_quality_ok(monkeypatch):
    monkeypatch.setattr(
        source_module.ak,
        "stock_zh_a_hist_tx",
        lambda **kwargs: _mixed_history_frame(),
    )

    batch = await AkshareSource().fetch_daily_bars(
        "600519", date(2020, 1, 1), date(2020, 1, 2), "1d", "qfq"
    )

    assert batch.quality_status is QualityStatus.PARTIAL
    assert batch.invalid_row_count == 1
    assert len(batch.bars) == 1
    assert batch.bars[0].is_complete is True
    assert batch.bars[0].quality_status is QualityStatus.OK


@pytest.mark.parametrize(
    ("period", "end", "valid_date", "bad_date"),
    [
        ("1w", date(2020, 1, 5), "2020-01-03", "2020-01-04"),
        ("1mo", date(2020, 1, 31), "2020-01-31", "2020-01-30"),
    ],
)
async def test_mixed_weekly_and_monthly_batches_keep_aggregate_partial(
    monkeypatch, period, end, valid_date, bad_date
):
    monkeypatch.setattr(
        source_module.ak,
        "stock_zh_a_hist_tx",
        lambda **kwargs: (_ for _ in ()).throw(
            requests.ConnectionError("腾讯源临时失败")
        ),
    )
    monkeypatch.setattr(
        source_module.ak,
        "stock_zh_a_hist",
        lambda **kwargs: _mixed_history_frame(valid_date, bad_date),
    )

    batch = await AkshareSource().fetch_daily_bars("600519", date(2020, 1, 1), end, period, "qfq")

    assert batch.quality_status is QualityStatus.PARTIAL
    assert batch.invalid_row_count == 1
    assert len(batch.bars) == 1
    assert batch.bars[0].is_complete is True
    assert batch.bars[0].quality_status is QualityStatus.PARTIAL


async def test_invalid_daily_row_only_marks_its_own_week_partial(monkeypatch):
    frame = pd.DataFrame(
        [
            {
                "date": "2020-01-03",
                "open": 10.0,
                "close": 10.2,
                "high": 10.3,
                "low": 9.9,
                "volume": 100_000.0,
                "amount": 1_020_000.0,
            },
            {
                "date": "2020-01-06",
                "open": 0,
                "close": 10.4,
                "high": 10.5,
                "low": 10.1,
                "volume": 100_000.0,
                "amount": 1_040_000.0,
            },
            {
                "date": "2020-01-07",
                "open": 10.4,
                "close": 10.5,
                "high": 10.6,
                "low": 10.2,
                "volume": 100_000.0,
                "amount": 1_050_000.0,
            },
        ]
    )
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", lambda **kwargs: frame)

    batch = await AkshareSource().fetch_daily_bars(
        "600519", date(2019, 12, 30), date(2020, 1, 12), "1w", "qfq"
    )

    assert batch.invalid_row_count == 1
    assert [bar.quality_status for bar in batch.bars] == [
        QualityStatus.OK,
        QualityStatus.PARTIAL,
    ]


@pytest.mark.parametrize("missing_date", [None, pd.NaT, float("nan")])
async def test_unidentifiable_invalid_daily_date_marks_all_aggregates_partial(
    monkeypatch, missing_date
):
    frame = pd.DataFrame(
        [
            {
                "date": "2020-01-03",
                "open": 10.0,
                "close": 10.2,
                "high": 10.3,
                "low": 9.9,
                "volume": 100_000.0,
                "amount": 1_020_000.0,
            },
            {
                "date": "2020-01-07",
                "open": 10.2,
                "close": 10.4,
                "high": 10.5,
                "low": 10.1,
                "volume": 100_000.0,
                "amount": 1_040_000.0,
            },
            {
                "date": missing_date,
                "open": 0,
                "close": 10.4,
                "high": 10.5,
                "low": 10.1,
                "volume": 100_000.0,
                "amount": 1_040_000.0,
            },
        ]
    )
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", lambda **kwargs: frame)

    batch = await AkshareSource().fetch_daily_bars(
        "600519", date(2019, 12, 30), date(2020, 1, 12), "1w", "qfq"
    )

    assert batch.invalid_row_count == 1
    assert batch.invalid_bar_times == ()
    assert all(bar.quality_status is QualityStatus.PARTIAL for bar in batch.bars)


async def test_bar_service_reuses_valid_period_from_real_mixed_history_batch(
    repository, monkeypatch
):
    requests: list[tuple[str, str]] = []

    def fetch_tencent(**kwargs):
        requests.append((kwargs["start_date"], kwargs["end_date"]))
        return _mixed_history_frame()

    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_tx", fetch_tencent)
    service = BarService(AkshareSource(), repository, history_days=60)
    request = (
        Market.SH,
        "600519",
        date(2020, 1, 1),
        date(2020, 1, 2),
        "1d",
        "qfq",
    )

    await service._fetch_daily_provider(*request)
    await service._fetch_daily_provider(*request)
    audit = repository.latest_bar_ingestion(Market.SH, "600519", "1d", "qfq")

    assert requests == [("20200101", "20200102"), ("20200102", "20200102")]
    assert audit is not None
    assert audit.quality_status == "partial"


async def test_fetch_minute_bars_uses_sina_minute_source(monkeypatch):
    calls: list[tuple[str, dict[str, object]]] = []

    def fetch_sina(**kwargs):
        calls.append(("sina", kwargs))
        return pd.DataFrame(
            [
                {
                    "day": "2026-08-06 15:00:00",
                    "open": 41.40,
                    "high": 41.49,
                    "low": 41.21,
                    "close": 41.30,
                    "volume": 1_136_000.0,
                    "amount": 46_920_000.0,
                }
            ]
        )

    def fail_eastmoney(**kwargs):
        calls.append(("eastmoney", kwargs))
        raise AssertionError("分钟 K 应优先使用新浪源")

    monkeypatch.setattr(source_module.ak, "stock_zh_a_minute", fetch_sina)
    monkeypatch.setattr(source_module.ak, "stock_zh_a_hist_min_em", fail_eastmoney)

    batch = await AkshareSource().fetch_minute_bars(
        "600988",
        datetime(2026, 8, 6, 9, 30, tzinfo=TZ),
        datetime(2026, 8, 6, 15, 0, tzinfo=TZ),
        "15m",
        "none",
    )

    assert [name for name, _ in calls] == ["sina"]
    assert batch.source == "akshare-sina"
    assert batch.bars[0].bar_time == datetime(2026, 8, 6, 15, 0, tzinfo=TZ)
    assert batch.bars[0].source == "akshare-sina"
    assert batch.bars[0].volume == 1_136_000


def test_minute_bar_keeps_provider_time():
    frame = pd.DataFrame(
        [
            {
                "时间": "2026-08-04 10:31:00",
                "开盘": 10.1,
                "收盘": 10.2,
                "最高": 10.3,
                "最低": 10.0,
                "成交量": 1000,
                "成交额": 10200.0,
            }
        ]
    )

    acquired_at = datetime(2026, 8, 4, 10, 31, 30, tzinfo=TZ)
    bars = AkshareSource.normalize_minute_bars(
        "000001", frame, "1m", "none", acquired_at=acquired_at
    )

    assert bars[0].bar_time.isoformat() == "2026-08-04T10:31:00+08:00"
    assert bars[0].volume == 100_000
    assert bars[0].acquired_at == acquired_at
    assert bars[0].quality_status is QualityStatus.OK
    assert bars[0].is_complete is True


def test_history_bar_converts_lots_to_shares_and_records_acquisition_time():
    frame = pd.DataFrame(
        [
            {
                "日期": "2026-08-03",
                "开盘": 10.1,
                "收盘": 10.2,
                "最高": 10.3,
                "最低": 10.0,
                "成交量": 1_000,
                "成交额": 1_020_000.0,
            }
        ]
    )
    acquired_at = datetime(2026, 8, 4, 15, 10, tzinfo=TZ)

    bars = AkshareSource.normalize_history_bars(
        "000001", frame, "1d", "qfq", acquired_at=acquired_at
    )

    assert bars[0].volume == 100_000
    assert bars[0].acquired_at == acquired_at
    assert bars[0].quality_status is QualityStatus.OK


def test_tencent_daily_history_infers_lot_volume_from_amount_when_needed():
    frame = pd.DataFrame(
        [
            {
                "date": "2026-08-07",
                "open": 5.23,
                "close": 5.40,
                "high": 5.40,
                "low": 5.21,
                "volume": 235_371.0,
                "turnover": 0.0395,
                "amount": 125_377_300.0,
            },
            {
                "date": "2026-08-07",
                "open": 41.02,
                "close": 42.09,
                "high": 42.09,
                "low": 40.20,
                "volume": 77_441_700.0,
                "turnover": 0.0465,
                "amount": 3_195_898_000.0,
            },
        ]
    )

    bars = AkshareSource.normalize_history_bars(
        "000788",
        frame,
        "1d",
        "qfq",
        acquired_at=datetime(2026, 8, 7, 17, 0, tzinfo=TZ),
        source="akshare-tencent",
        volume_is_lots=False,
    )

    assert bars[0].volume == 23_537_100
    assert bars[1].volume == 77_441_700


def test_minute_normalization_filters_zero_ohlc_bad_bar():
    frame = pd.DataFrame(
        [
            {
                "时间": "2026-08-04 10:30:00",
                "开盘": 0,
                "收盘": 10.2,
                "最高": 10.3,
                "最低": 10.0,
                "成交量": 1_000,
                "成交额": 1_020_000.0,
            },
            {
                "时间": "2026-08-04 10:31:00",
                "开盘": 10.1,
                "收盘": 10.2,
                "最高": 10.3,
                "最低": 10.0,
                "成交量": 1_000,
                "成交额": 1_020_000.0,
            },
            {
                "时间": "2026-08-04 10:33:00",
                "开盘": 10.2,
                "收盘": 10.25,
                "最高": 10.3,
                "最低": 10.1,
                "成交量": 1_000,
                "成交额": 1_025_000.0,
            },
        ]
    )

    bars = AkshareSource.normalize_minute_bars(
        "000001",
        frame,
        "1m",
        "none",
        acquired_at=datetime(2026, 8, 4, 10, 33, tzinfo=TZ),
    )

    assert [bar.bar_time.minute for bar in bars] == [31, 33]
    assert [bar.quality_status for bar in bars] == [
        QualityStatus.OK,
        QualityStatus.PARTIAL,
    ]
