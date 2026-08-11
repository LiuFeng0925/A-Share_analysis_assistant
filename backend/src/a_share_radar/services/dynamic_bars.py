from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

from a_share_radar.domain.models import Bar, QualityStatus, QuoteSnapshot

SHANGHAI = ZoneInfo("Asia/Shanghai")
_MORNING_START = time(9, 30)
_MORNING_END = time(11, 30)
_AFTERNOON_START = time(13, 0)
_AFTERNOON_END = time(15, 0)


@dataclass(frozen=True, slots=True)
class CumulativeBaseline:
    volume: int | None
    amount: float | None


@dataclass(frozen=True, slots=True)
class DynamicBarUpdate:
    bar: Bar
    baseline: CumulativeBaseline


def session_bucket_end(at: datetime, period: str) -> datetime | None:
    """返回行情所在 A 股会话桶的结束时间，午休和收盘后返回 ``None``。"""
    shanghai_at = _as_shanghai(at)
    current = shanghai_at.time()
    if period == "1d":
        if _is_in_session(current):
            return datetime.combine(shanghai_at.date(), _AFTERNOON_END, tzinfo=SHANGHAI)
        return None

    minutes = _minute_period(period)
    session = _session_for(current)
    if session is None:
        return None
    start, end = session
    session_start = datetime.combine(shanghai_at.date(), start, tzinfo=SHANGHAI)
    session_end = datetime.combine(shanghai_at.date(), end, tzinfo=SHANGHAI)
    elapsed = (shanghai_at - session_start).total_seconds()
    bucket_seconds = minutes * 60
    bucket_end = session_start + timedelta(
        seconds=(int(elapsed // bucket_seconds) + 1) * bucket_seconds
    )
    return min(bucket_end, session_end)


def merge_snapshot_bar(
    previous: Bar | None,
    quote: QuoteSnapshot,
    *,
    period: str,
    adjustment: str,
    baseline: CumulativeBaseline | None,
) -> DynamicBarUpdate | None:
    """将一条累计行情合并为当前会话的临时分钟柱或日柱。"""
    captured_at = _as_shanghai(quote.captured_at)
    if quote.latest_price is None:
        return None
    bar_time = session_bucket_end(captured_at, period)
    if bar_time is None:
        return None

    current_baseline = baseline or CumulativeBaseline(volume=0, amount=0.0)
    same_bucket = previous is not None and previous.bar_time == bar_time
    if period == "1d":
        volume = _nonnegative(quote.volume)
        amount = _nonnegative(quote.amount)
        if same_bucket:
            volume = _current_cumulative(quote.volume, previous.volume)
            amount = _current_cumulative(quote.amount, previous.amount)
        return DynamicBarUpdate(
            bar=_make_daily_bar(
                previous if same_bucket else None,
                quote,
                adjustment=adjustment,
                bar_time=bar_time,
                volume=volume,
                amount=amount,
            ),
            baseline=current_baseline,
        )

    if previous is not None and previous.bar_time.date() != bar_time.date():
        current_baseline = CumulativeBaseline(volume=0, amount=0.0)
        same_bucket = False

    if same_bucket:
        volume, amount, volume_regressed, amount_regressed = _bucket_totals(
            quote, current_baseline
        )
        if volume_regressed or quote.volume is None:
            volume = previous.volume
        if amount_regressed or quote.amount is None:
            amount = previous.amount
        return DynamicBarUpdate(
            bar=_make_bar(
                previous,
                quote,
                period=period,
                adjustment=adjustment,
                bar_time=bar_time,
                volume=volume,
                amount=amount,
            ),
            baseline=current_baseline,
        )

    if previous is not None:
        current_baseline = _next_bucket_baseline(current_baseline, previous)
    volume, amount, volume_regressed, amount_regressed = _bucket_totals(
        quote, current_baseline
    )
    if volume_regressed or amount_regressed:
        current_baseline = CumulativeBaseline(quote.volume, quote.amount)
        volume = 0
        amount = 0.0
    return DynamicBarUpdate(
        bar=_make_bar(
            None,
            quote,
            period=period,
            adjustment=adjustment,
            bar_time=bar_time,
            volume=volume,
            amount=amount,
        ),
        baseline=current_baseline,
    )


def _as_shanghai(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("市场时间必须包含时区信息")
    return at.astimezone(SHANGHAI)


def _is_in_session(current: time) -> bool:
    return _session_for(current) is not None


def _session_for(current: time) -> tuple[time, time] | None:
    if _MORNING_START <= current <= _MORNING_END:
        return _MORNING_START, _MORNING_END
    if _AFTERNOON_START <= current <= _AFTERNOON_END:
        return _AFTERNOON_START, _AFTERNOON_END
    return None


def _minute_period(period: str) -> int:
    if not period.endswith("m"):
        raise ValueError(f"不支持的动态分钟周期：{period}")
    try:
        minutes = int(period[:-1])
    except ValueError as exc:
        raise ValueError(f"不支持的动态分钟周期：{period}") from exc
    if minutes <= 0:
        raise ValueError(f"不支持的动态分钟周期：{period}")
    return minutes


def _bucket_totals(
    quote: QuoteSnapshot,
    baseline: CumulativeBaseline,
) -> tuple[int, float, bool, bool]:
    volume = _delta(quote.volume, baseline.volume)
    amount = _delta(quote.amount, baseline.amount)
    return int(volume[0]), amount[0], volume[1], amount[1]


def _delta(value: float | None, baseline: float | None) -> tuple[float, bool]:
    if value is None:
        return 0, False
    if baseline is None:
        return _nonnegative(value), False
    delta = value - baseline
    if delta < 0:
        return 0, True
    return delta, False


def _current_cumulative(value: float | None, previous: float) -> float:
    if value is None or value < previous:
        return previous
    return value


def _next_bucket_baseline(
    baseline: CumulativeBaseline, previous: Bar
) -> CumulativeBaseline:
    return CumulativeBaseline(
        volume=None if baseline.volume is None else baseline.volume + previous.volume,
        amount=None if baseline.amount is None else baseline.amount + previous.amount,
    )


def _make_bar(
    previous: Bar | None,
    quote: QuoteSnapshot,
    *,
    period: str,
    adjustment: str,
    bar_time: datetime,
    volume: float,
    amount: float,
) -> Bar:
    price = float(quote.latest_price)
    return Bar(
        code=quote.code,
        market=quote.market,
        period=period,
        adjustment=adjustment,
        bar_time=bar_time,
        open_price=price if previous is None else previous.open_price,
        high_price=price if previous is None else max(previous.high_price, price),
        low_price=price if previous is None else min(previous.low_price, price),
        close_price=price,
        volume=int(volume),
        amount=float(amount),
        source=quote.source,
        is_complete=False,
        acquired_at=_as_shanghai(quote.captured_at),
        quality_status=QualityStatus.PARTIAL,
    )


def _make_daily_bar(
    previous: Bar | None,
    quote: QuoteSnapshot,
    *,
    adjustment: str,
    bar_time: datetime,
    volume: float,
    amount: float,
) -> Bar:
    close_price = float(quote.latest_price)
    if previous is None:
        open_price = _valid_price(quote.open_price) or close_price
        high_price = max(
            open_price,
            close_price,
            _valid_price(quote.high_price) or close_price,
        )
        low_price = min(
            open_price,
            close_price,
            _valid_price(quote.low_price) or close_price,
        )
    else:
        open_price = previous.open_price
        high_price = max(
            previous.high_price,
            open_price,
            close_price,
            _valid_price(quote.high_price) or close_price,
        )
        low_price = min(
            previous.low_price,
            open_price,
            close_price,
            _valid_price(quote.low_price) or close_price,
        )

    return Bar(
        code=quote.code,
        market=quote.market,
        period="1d",
        adjustment=adjustment,
        bar_time=bar_time,
        open_price=open_price,
        high_price=high_price,
        low_price=low_price,
        close_price=close_price,
        volume=int(volume),
        amount=float(amount),
        source=quote.source,
        is_complete=False,
        acquired_at=_as_shanghai(quote.captured_at),
        quality_status=QualityStatus.PARTIAL,
    )


def _valid_price(value: float | None) -> float | None:
    if value is None:
        return None
    price = float(value)
    if not isfinite(price) or price <= 0:
        return None
    return price


def _nonnegative(value: float | None) -> float:
    return 0 if value is None else max(value, 0)
