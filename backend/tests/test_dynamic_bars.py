from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from a_share_radar.domain.models import Market, QualityStatus, QuoteSnapshot
from a_share_radar.services.dynamic_bars import (
    CumulativeBaseline,
    merge_snapshot_bar,
    session_bucket_end,
)

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def quote_factory():
    def create(
        *,
        captured_at: datetime,
        latest_price: float = 50.0,
        volume: int = 100,
        amount: float = 1_000.0,
    ) -> QuoteSnapshot:
        return QuoteSnapshot(
            code="600519",
            market=Market.SH,
            name="贵州茅台",
            captured_at=captured_at,
            latest_price=latest_price,
            change_percent=0.0,
            change_amount=0.0,
            open_price=latest_price,
            high_price=latest_price,
            low_price=latest_price,
            previous_close=latest_price,
            volume=volume,
            amount=amount,
            turnover_rate=0.0,
            total_market_cap=1.0,
            source="fixture",
            quality_status=QualityStatus.OK,
        )

    return create


@pytest.mark.parametrize(
    ("at", "period", "expected"),
    [
        (datetime(2026, 8, 11, 9, 30, tzinfo=TZ), "30m", datetime(2026, 8, 11, 10, 0, tzinfo=TZ)),
        (datetime(2026, 8, 11, 10, 0, tzinfo=TZ), "30m", datetime(2026, 8, 11, 10, 30, tzinfo=TZ)),
        (datetime(2026, 8, 11, 11, 30, tzinfo=TZ), "30m", datetime(2026, 8, 11, 11, 30, tzinfo=TZ)),
        (datetime(2026, 8, 11, 13, 0, tzinfo=TZ), "30m", datetime(2026, 8, 11, 13, 30, tzinfo=TZ)),
        (datetime(2026, 8, 11, 15, 0, tzinfo=TZ), "30m", datetime(2026, 8, 11, 15, 0, tzinfo=TZ)),
    ],
)
def test_session_bucket_end_respects_a_share_sessions(at, period, expected):
    assert session_bucket_end(at, period) == expected


def test_session_bucket_end_returns_none_during_lunch_and_rejects_naive_time():
    assert session_bucket_end(datetime(2026, 8, 11, 12, 0, tzinfo=TZ), "30m") is None

    with pytest.raises(ValueError, match="时区"):
        session_bucket_end(
            datetime(2026, 8, 11, 10, 0, tzinfo=TZ).replace(tzinfo=None), "30m"
        )


def test_first_snapshot_creates_partial_minute_bar(quote_factory):
    quote = quote_factory(
        captured_at=datetime(2026, 8, 11, 9, 30, tzinfo=TZ), latest_price=52.0
    )

    result = merge_snapshot_bar(None, quote, period="30m", adjustment="qfq", baseline=None)

    assert result is not None
    assert result.bar.bar_time == datetime(2026, 8, 11, 10, 0, tzinfo=TZ)
    assert result.bar.open_price == result.bar.close_price == 52.0
    assert result.bar.is_complete is False
    assert result.bar.quality_status is QualityStatus.PARTIAL
    assert result.bar.volume == 100
    assert result.baseline == CumulativeBaseline(volume=0, amount=0.0)


def test_snapshot_in_new_bucket_creates_new_partial_bar(quote_factory):
    first = merge_snapshot_bar(
        None,
        quote_factory(captured_at=datetime(2026, 8, 11, 9, 59, tzinfo=TZ), volume=100),
        period="30m",
        adjustment="qfq",
        baseline=None,
    )
    assert first is not None

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(captured_at=datetime(2026, 8, 11, 10, 0, 1, tzinfo=TZ), latest_price=52.0, volume=130),
        period="30m",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.bar_time == datetime(2026, 8, 11, 10, 30, tzinfo=TZ)
    assert result.bar.open_price == result.bar.close_price == 52.0
    assert result.bar.volume == 30
    assert result.bar.is_complete is False
    assert result.bar.quality_status is QualityStatus.PARTIAL


def test_same_bucket_updates_high_low_close_and_cumulative_values(quote_factory):
    first = merge_snapshot_bar(
        None,
        quote_factory(captured_at=datetime(2026, 8, 11, 10, 1, tzinfo=TZ), latest_price=50.0, volume=100, amount=1_000.0),
        period="30m",
        adjustment="qfq",
        baseline=None,
    )
    assert first is not None

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(captured_at=datetime(2026, 8, 11, 10, 20, tzinfo=TZ), latest_price=48.0, volume=140, amount=1_400.0),
        period="30m",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.open_price == 50.0
    assert result.bar.high_price == 50.0
    assert result.bar.low_price == 48.0
    assert result.bar.close_price == 48.0
    assert result.bar.volume == 140
    assert result.bar.amount == 1_400.0


def test_lunch_does_not_create_bar_and_close_does_not_create_future_bar(quote_factory):
    previous = merge_snapshot_bar(
        None,
        quote_factory(captured_at=datetime(2026, 8, 11, 11, 30, tzinfo=TZ)),
        period="30m",
        adjustment="qfq",
        baseline=None,
    )
    assert previous is not None

    assert merge_snapshot_bar(
        previous.bar,
        quote_factory(captured_at=datetime(2026, 8, 11, 12, 0, tzinfo=TZ)),
        period="30m",
        adjustment="qfq",
        baseline=previous.baseline,
    ) is None
    closing = merge_snapshot_bar(
        previous.bar,
        quote_factory(captured_at=datetime(2026, 8, 11, 15, 0, tzinfo=TZ)),
        period="30m",
        adjustment="qfq",
        baseline=previous.baseline,
    )
    assert closing is not None
    assert closing.bar.bar_time == datetime(2026, 8, 11, 15, 0, tzinfo=TZ)


def test_new_trading_day_creates_new_daily_bar(quote_factory):
    first = merge_snapshot_bar(
        None,
        quote_factory(captured_at=datetime(2026, 8, 11, 14, 0, tzinfo=TZ), latest_price=50.0),
        period="1d",
        adjustment="qfq",
        baseline=None,
    )
    assert first is not None

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(captured_at=datetime(2026, 8, 12, 9, 30, tzinfo=TZ), latest_price=52.0),
        period="1d",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.bar_time == datetime(2026, 8, 12, 15, 0, tzinfo=TZ)
    assert result.bar.open_price == result.bar.close_price == 52.0
    assert result.bar.volume == 100


def test_daily_bar_uses_snapshot_ohlc_on_first_and_later_updates(quote_factory):
    first_quote = replace(
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 0, tzinfo=TZ),
            latest_price=11.0,
            volume=100,
            amount=1_100.0,
        ),
        open_price=10.0,
        high_price=12.0,
        low_price=9.0,
    )

    first = merge_snapshot_bar(
        None,
        first_quote,
        period="1d",
        adjustment="qfq",
        baseline=None,
    )

    assert first is not None
    assert (
        first.bar.open_price,
        first.bar.high_price,
        first.bar.low_price,
        first.bar.close_price,
    ) == (10.0, 12.0, 9.0, 11.0)

    later = merge_snapshot_bar(
        first.bar,
        replace(
            first_quote,
            captured_at=datetime(2026, 8, 11, 14, 0, tzinfo=TZ),
            latest_price=11.5,
            high_price=13.0,
            low_price=8.5,
            volume=150,
            amount=1_700.0,
        ),
        period="1d",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert later is not None
    assert (
        later.bar.open_price,
        later.bar.high_price,
        later.bar.low_price,
        later.bar.close_price,
    ) == (10.0, 13.0, 8.5, 11.5)


def test_daily_bar_falls_back_safely_when_snapshot_ohlc_is_missing(quote_factory):
    quote = replace(
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 0, tzinfo=TZ),
            latest_price=11.0,
        ),
        open_price=None,
        high_price=None,
        low_price=None,
    )

    result = merge_snapshot_bar(
        None,
        quote,
        period="1d",
        adjustment="qfq",
        baseline=None,
    )

    assert result is not None
    assert (
        result.bar.open_price,
        result.bar.high_price,
        result.bar.low_price,
        result.bar.close_price,
    ) == (11.0, 11.0, 11.0, 11.0)


def test_cumulative_regression_keeps_previous_values_partial(quote_factory):
    first = merge_snapshot_bar(
        None,
        quote_factory(captured_at=datetime(2026, 8, 11, 10, 1, tzinfo=TZ), volume=100, amount=1_000.0),
        period="30m",
        adjustment="qfq",
        baseline=CumulativeBaseline(volume=50, amount=500.0),
    )
    assert first is not None
    assert first.bar.volume == 50

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(captured_at=datetime(2026, 8, 11, 10, 2, tzinfo=TZ), latest_price=51.0, volume=40, amount=400.0),
        period="30m",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.volume == 50
    assert result.bar.amount == 500.0
    assert result.bar.quality_status is QualityStatus.PARTIAL


def test_new_bucket_after_cumulative_regression_uses_new_observation_baseline(
    quote_factory,
):
    previous = merge_snapshot_bar(
        None,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 9, 59, tzinfo=TZ),
            latest_price=50.0,
            volume=1_200,
            amount=12_000.0,
        ),
        period="30m",
        adjustment="qfq",
        baseline=CumulativeBaseline(volume=1_000, amount=10_000.0),
    )
    assert previous is not None

    reset = merge_snapshot_bar(
        previous.bar,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 0, 1, tzinfo=TZ),
            latest_price=52.0,
            volume=900,
            amount=9_000.0,
        ),
        period="30m",
        adjustment="qfq",
        baseline=previous.baseline,
    )

    assert reset is not None
    assert reset.bar.bar_time == datetime(2026, 8, 11, 10, 30, tzinfo=TZ)
    assert reset.bar.open_price == reset.bar.high_price == reset.bar.low_price == 52.0
    assert reset.bar.close_price == 52.0
    assert reset.bar.volume == 0
    assert reset.bar.amount == 0.0
    assert reset.baseline == CumulativeBaseline(volume=900, amount=9_000.0)

    resumed = merge_snapshot_bar(
        reset.bar,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 5, tzinfo=TZ),
            latest_price=53.0,
            volume=950,
            amount=9_500.0,
        ),
        period="30m",
        adjustment="qfq",
        baseline=reset.baseline,
    )

    assert resumed is not None
    assert resumed.bar.volume == 50
    assert resumed.bar.amount == 500.0


@pytest.mark.parametrize(
    ("volume", "amount", "expected_volume", "expected_amount"),
    [
        (90, 1_200.0, 100, 1_200.0),
        (120, 900.0, 120, 1_000.0),
    ],
)
def test_same_day_daily_bar_freezes_only_regressed_cumulative_dimension(
    quote_factory, volume, amount, expected_volume, expected_amount
):
    first = merge_snapshot_bar(
        None,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 0, tzinfo=TZ),
            latest_price=50.0,
            volume=100,
            amount=1_000.0,
        ),
        period="1d",
        adjustment="qfq",
        baseline=None,
    )
    assert first is not None

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 11, 0, tzinfo=TZ),
            latest_price=52.0,
            volume=volume,
            amount=amount,
        ),
        period="1d",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.volume == expected_volume
    assert result.bar.amount == expected_amount
    assert result.bar.high_price == result.bar.close_price == 52.0
    assert result.bar.quality_status is QualityStatus.PARTIAL


@pytest.mark.parametrize(
    ("volume", "amount", "expected_volume", "expected_amount"),
    [
        (40, 600.0, 50, 100.0),
        (110, 400.0, 60, 500.0),
    ],
)
def test_same_minute_bucket_freezes_only_regressed_cumulative_dimension(
    quote_factory, volume, amount, expected_volume, expected_amount
):
    baseline = CumulativeBaseline(volume=50, amount=500.0)
    first = merge_snapshot_bar(
        None,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 1, tzinfo=TZ),
            volume=100,
            amount=1_000.0,
        ),
        period="30m",
        adjustment="qfq",
        baseline=baseline,
    )
    assert first is not None

    result = merge_snapshot_bar(
        first.bar,
        quote_factory(
            captured_at=datetime(2026, 8, 11, 10, 2, tzinfo=TZ),
            volume=volume,
            amount=amount,
        ),
        period="30m",
        adjustment="qfq",
        baseline=first.baseline,
    )

    assert result is not None
    assert result.bar.volume == expected_volume
    assert result.bar.amount == expected_amount


def test_merge_rejects_naive_quote_time_before_skipping_missing_price(quote_factory):
    quote = quote_factory(
        captured_at=datetime(2026, 8, 11, 10, 0, tzinfo=TZ).replace(tzinfo=None),
        latest_price=None,
    )

    with pytest.raises(ValueError, match="时区"):
        merge_snapshot_bar(
            None, quote, period="30m", adjustment="qfq", baseline=None
        )
