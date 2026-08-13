import asyncio
import logging
import math
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd
import requests

from a_share_radar.domain.bar_completion import bar_is_complete
from a_share_radar.domain.models import (
    Bar,
    BarFetchBatch,
    Market,
    QualityStatus,
    QuoteSnapshot,
    Stock,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
_PROVISIONAL_CAPTURED_AT = datetime(1970, 1, 1, tzinfo=SHANGHAI)
_EASTMONEY_SOURCE = "akshare-eastmoney"
_TENCENT_SOURCE = "akshare-tencent"
_SINA_SOURCE = "akshare-sina"
_PROVIDER_FALLBACK_ERRORS = (
    TimeoutError,
    requests.RequestException,
    ValueError,
    KeyError,
    TypeError,
    OSError,
    IndexError,
)
logger = logging.getLogger(__name__)


async def _run_provider_thread[Result](
    function: Callable[..., Result],
    *args: object,
    wait_on_cancel: bool = True,
    **kwargs: object,
) -> Result:
    if not wait_on_cancel:
        return await asyncio.to_thread(function, *args, **kwargs)
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.wait({worker})
        if error := worker.exception():
            logger.error("取消期间 AKShare 线程执行失败", exc_info=error)
        raise


def _number(value: object) -> float | None:
    if value is None or pd.isna(value) or value == "-":
        return None
    return float(value)


def _integer(value: object) -> int | None:
    number = _number(value)
    return None if number is None else int(number)


def _shares_from_lots(value: object) -> int | None:
    lots = _number(value)
    return None if lots is None else round(lots * 100)


def _shares_from_provider_volume(
    value: object,
    close_price: float,
    amount: float | None,
    volume_is_lots: bool,
) -> int | None:
    if volume_is_lots:
        return _shares_from_lots(value)
    volume = _integer(value)
    if volume is None:
        return None
    if amount is None or volume <= 0 or close_price <= 0:
        return volume
    turnover_ratio = amount / (close_price * volume)
    if 20 <= turnover_ratio <= 200:
        return volume * 100
    return volume


def _amount_from_ten_thousand_yuan(value: object) -> float | None:
    amount = _number(value)
    return None if amount is None else amount * 10_000


def _amount_from_hundred_million_yuan(value: object) -> float | None:
    amount = _number(value)
    return None if amount is None else amount * 100_000_000


def _field(row: dict[str, object], *names: str) -> object:
    for name in names:
        if name in row:
            return row[name]
    raise KeyError(names[0])


def _optional_field(row: dict[str, object], *names: str) -> object | None:
    for name in names:
        if name in row:
            return row[name]
    return None


def _valid_ohlc(open_price: float, high: float, low: float, close: float) -> bool:
    values = (open_price, high, low, close)
    return (
        all(math.isfinite(value) and value > 0 for value in values)
        and low <= open_price <= high
        and low <= close <= high
    )


def _restamp_bars(bars: list[Bar], acquired_at: datetime) -> list[Bar]:
    stamped: list[Bar] = []
    for bar in bars:
        complete = bar_is_complete(
            bar.period, bar.bar_time, acquired_at.astimezone(SHANGHAI)
        )
        stamped.append(
            replace(
                bar,
                acquired_at=acquired_at,
                is_complete=complete,
                quality_status=(QualityStatus.OK if complete else QualityStatus.PARTIAL),
            )
        )
    return stamped


def _bar_batch(
    bars: list[Bar],
    acquired_at: datetime,
    source: str,
    raw_row_count: int,
    invalid_bar_times: tuple[datetime, ...] = (),
) -> BarFetchBatch:
    invalid_row_count = max(0, raw_row_count - len(bars))
    quality_status = (
        QualityStatus.PARTIAL
        if invalid_row_count > 0
        or any(bar.quality_status is not QualityStatus.OK for bar in bars)
        else QualityStatus.OK
    )
    return BarFetchBatch(
        bars=tuple(bars),
        acquired_at=acquired_at,
        source=source,
        quality_status=quality_status,
        raw_row_count=raw_row_count,
        invalid_row_count=invalid_row_count,
        invalid_bar_times=invalid_bar_times,
    )


class AkshareSource:
    name = _EASTMONEY_SOURCE

    def __init__(
        self,
        provider_attempt_timeout_seconds: float = 8.0,
        provider_chain_timeout_seconds: float = 15.0,
    ) -> None:
        if provider_attempt_timeout_seconds <= 0:
            raise ValueError("数据源单次超时必须大于零")
        if provider_chain_timeout_seconds <= 0:
            raise ValueError("数据源备用链超时必须大于零")
        self.provider_attempt_timeout_seconds = provider_attempt_timeout_seconds
        self.provider_chain_timeout_seconds = provider_chain_timeout_seconds

    @staticmethod
    def market_for_code(code: str) -> Market:
        if code.startswith(("4", "8", "9")):
            return Market.BJ
        if code.startswith(("5", "6", "7")):
            return Market.SH
        return Market.SZ

    @classmethod
    def identity_for_symbol(cls, symbol: object) -> tuple[Market, str]:
        raw_symbol = str(symbol).strip().lower()
        if raw_symbol.startswith(("sh", "sz", "bj")) and len(raw_symbol) >= 8:
            prefix = raw_symbol[:2]
            code = raw_symbol[2:].zfill(6)
            market = {"sh": Market.SH, "sz": Market.SZ, "bj": Market.BJ}[prefix]
            return market, code
        code = raw_symbol.split(".", maxsplit=1)[0].zfill(6)
        return cls.market_for_code(code), code

    @classmethod
    def prefixed_symbol_for_code(cls, code: str) -> str:
        return f"{cls.market_for_code(code).value.lower()}{code}"

    @classmethod
    def normalize_snapshot(cls, frame: pd.DataFrame, captured_at: datetime) -> list[QuoteSnapshot]:
        result: list[QuoteSnapshot] = []
        for row in frame.to_dict("records"):
            market, code = cls.identity_for_symbol(row["代码"])
            latest = _number(row.get("最新价"))
            result.append(
                QuoteSnapshot(
                    code=code,
                    market=market,
                    name=str(row["名称"]),
                    captured_at=captured_at,
                    latest_price=latest,
                    change_percent=_number(row.get("涨跌幅")),
                    change_amount=_number(row.get("涨跌额")),
                    open_price=_number(row.get("今开")),
                    high_price=_number(row.get("最高")),
                    low_price=_number(row.get("最低")),
                    previous_close=_number(row.get("昨收")),
                    volume=_shares_from_lots(row.get("成交量")),
                    amount=_number(row.get("成交额")),
                    turnover_rate=_number(row.get("换手率")),
                    total_market_cap=_number(row.get("总市值")),
                    source=cls.name,
                    quality_status=(
                        QualityStatus.OK if latest is not None else QualityStatus.PARTIAL
                    ),
                )
            )
        return result

    @classmethod
    def normalize_tencent_snapshot(
        cls, frame: pd.DataFrame, captured_at: datetime
    ) -> list[QuoteSnapshot]:
        result: list[QuoteSnapshot] = []
        for row in frame.to_dict("records"):
            market, code = cls.identity_for_symbol(row["code"])
            latest = _number(row.get("zxj"))
            change_amount = _number(row.get("zd"))
            previous_close = (
                latest - change_amount
                if latest is not None and change_amount is not None
                else None
            )
            result.append(
                QuoteSnapshot(
                    code=code,
                    market=market,
                    name=str(row["name"]),
                    captured_at=captured_at,
                    latest_price=latest,
                    change_percent=_number(row.get("zdf")),
                    change_amount=change_amount,
                    open_price=None,
                    high_price=None,
                    low_price=None,
                    previous_close=previous_close,
                    volume=_shares_from_lots(row.get("volume")),
                    amount=_amount_from_ten_thousand_yuan(row.get("turnover")),
                    turnover_rate=_number(row.get("hsl")),
                    total_market_cap=_amount_from_hundred_million_yuan(row.get("zsz")),
                    source=_TENCENT_SOURCE,
                    quality_status=QualityStatus.PARTIAL,
                )
            )
        return result

    @classmethod
    def normalize_minute_bars(
        cls,
        code: str,
        frame: pd.DataFrame,
        period: str,
        adjustment: str,
        acquired_at: datetime | None = None,
        source: str | None = None,
        volume_is_lots: bool = True,
    ) -> list[Bar]:
        resolved_acquired_at = acquired_at or datetime.now(SHANGHAI)
        resolved_source = source or cls.name
        result: list[Bar] = []
        for row in frame.to_dict("records"):
            try:
                raw_time = _field(row, "时间", "day", "date", "datetime")
                bar_time = pd.Timestamp(raw_time).to_pydatetime().replace(tzinfo=SHANGHAI)
                open_price = float(_field(row, "开盘", "open"))
                high_price = float(_field(row, "最高", "high"))
                low_price = float(_field(row, "最低", "low"))
                close_price = float(_field(row, "收盘", "close"))
                raw_volume = _field(row, "成交量", "volume", "vol")
                amount = _number(_optional_field(row, "成交额", "amount"))
                volume = _shares_from_provider_volume(
                    raw_volume, close_price, amount, volume_is_lots
                )
                if amount is None and volume is not None:
                    amount = close_price * volume
                if (
                    volume is None
                    or volume < 0
                    or amount is None
                    or not math.isfinite(amount)
                    or amount < 0
                ):
                    raise ValueError("成交量或成交额不合法")
            except (KeyError, TypeError, ValueError, OverflowError):
                logger.warning("过滤分钟 K 线字段异常：%s %s", code, row.get("时间"))
                continue
            if not _valid_ohlc(open_price, high_price, low_price, close_price):
                logger.warning("过滤分钟 K 线坏柱：%s %s", code, bar_time.isoformat())
                continue
            is_complete = bar_is_complete(
                period, bar_time, resolved_acquired_at.astimezone(SHANGHAI)
            )
            result.append(
                Bar(
                    code=code,
                    market=cls.market_for_code(code),
                    period=period,
                    adjustment=adjustment,
                    bar_time=bar_time,
                    open_price=open_price,
                    high_price=high_price,
                    low_price=low_price,
                    close_price=close_price,
                    volume=volume,
                    amount=amount,
                    source=resolved_source,
                    is_complete=is_complete,
                    acquired_at=resolved_acquired_at,
                    quality_status=(QualityStatus.OK if is_complete else QualityStatus.PARTIAL),
                )
            )
        return result

    async def fetch_market_snapshot(
        self, timeout_seconds: float = 120.0
    ) -> list[QuoteSnapshot]:
        try:
            frame = await asyncio.wait_for(
                _run_provider_thread(ak.stock_zh_a_spot_em, wait_on_cancel=False),
                timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except (
            TimeoutError,
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
        ) as primary_error:
            logger.warning(
                "东方财富全市场行情快照失败，切换腾讯备用源：%s", primary_error
            )
            try:
                frame = await asyncio.wait_for(
                    _run_provider_thread(ak.stock_zh_a_spot_tx, wait_on_cancel=False),
                    timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                logger.exception("加载腾讯全市场行情快照超时")
                raise
            except (requests.RequestException, ValueError, KeyError, TypeError):
                logger.exception("加载腾讯全市场行情快照失败")
                raise
            normalized = self.normalize_tencent_snapshot(
                frame, _PROVISIONAL_CAPTURED_AT
            )
        else:
            normalized = self.normalize_snapshot(frame, _PROVISIONAL_CAPTURED_AT)
        captured_at = datetime.now(SHANGHAI)
        return [replace(quote, captured_at=captured_at) for quote in normalized]

    async def fetch_stock_master(self) -> list[Stock]:
        frames = await asyncio.gather(
            self._fetch_listing_frame(
                "上交所主板", ak.stock_info_sh_name_code, "主板A股"
            ),
            self._fetch_listing_frame(
                "上交所科创板", ak.stock_info_sh_name_code, "科创板"
            ),
            self._fetch_listing_frame(
                "深交所 A 股", ak.stock_info_sz_name_code, "A股列表"
            ),
            self._fetch_listing_frame("北交所", ak.stock_info_bj_name_code),
        )
        return self._stock_master(frames)

    @staticmethod
    async def _fetch_listing_frame(
        label: str,
        function: Callable[..., pd.DataFrame],
        *args: object,
        timeout_seconds: float = 20.0,
    ) -> pd.DataFrame:
        try:
            return await asyncio.wait_for(
                _run_provider_thread(function, *args, wait_on_cancel=False),
                timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            logger.exception("加载%s上市日期超时，保留仓储已有日期", label)
            return pd.DataFrame()
        except Exception:
            logger.exception("加载%s上市日期失败，保留仓储已有日期", label)
            return pd.DataFrame()

    @staticmethod
    def _stock_master(frames: list[pd.DataFrame]) -> list[Stock]:
        result: dict[tuple[Market, str], Stock] = {}
        specifications = (
            (frames[0], "证券代码", "证券简称", "上市日期"),
            (frames[1], "证券代码", "证券简称", "上市日期"),
            (frames[2], "A股代码", "A股简称", "A股上市日期"),
            (frames[3], "证券代码", "证券简称", "上市日期"),
        )
        for frame, code_column, name_column, date_column in specifications:
            required_columns = {code_column, name_column}
            if not required_columns <= set(frame.columns):
                continue
            selected_columns = [code_column, name_column]
            if date_column in frame:
                selected_columns.append(date_column)
            for row in frame[selected_columns].to_dict("records"):
                raw_code = row[code_column]
                raw_name = row[name_column]
                if pd.isna(raw_code) or pd.isna(raw_name):
                    continue
                code = str(raw_code).split(".", maxsplit=1)[0].zfill(6)
                if len(code) != 6 or not code.isascii() or not code.isdigit():
                    continue
                raw_date = row.get(date_column)
                list_date = (
                    None
                    if raw_date is None or pd.isna(raw_date)
                    else pd.Timestamp(raw_date).date()
                )
                market = AkshareSource.market_for_code(code)
                result[(market, code)] = Stock(
                    code=code,
                    market=market,
                    name=str(raw_name),
                    list_date=list_date,
                )
        return sorted(result.values(), key=lambda stock: (stock.market.value, stock.code))

    async def fetch_trading_days(
        self, start: date, end: date, timeout_seconds: float = 30.0
    ) -> set[date]:
        try:
            frame = await asyncio.wait_for(
                _run_provider_thread(ak.tool_trade_date_hist_sina, wait_on_cancel=False),
                timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            logger.exception("加载交易日历超时")
            raise
        values = pd.to_datetime(frame["trade_date"]).dt.date
        return {value for value in values if start <= value <= end}

    @classmethod
    def normalize_history_bars(
        cls,
        code: str,
        frame: pd.DataFrame,
        period: str,
        adjustment: str,
        acquired_at: datetime | None = None,
        source: str | None = None,
        volume_is_lots: bool = True,
        invalid_bar_times: list[datetime] | None = None,
    ) -> list[Bar]:
        resolved_acquired_at = acquired_at or datetime.now(SHANGHAI)
        resolved_source = source or cls.name
        result: list[Bar] = []
        for row in frame.to_dict("records"):
            try:
                raw_time = _field(row, "日期", "date")
                if pd.isna(raw_time):
                    raise ValueError("K 线日期为空")
                bar_time = datetime.combine(
                    pd.Timestamp(raw_time).date(),
                    time(15, 0),
                    tzinfo=SHANGHAI,
                )
                if bar_time.year < 1990:
                    raise ValueError("K 线日期不在有效范围")
                open_price = float(_field(row, "开盘", "open"))
                high_price = float(_field(row, "最高", "high"))
                low_price = float(_field(row, "最低", "low"))
                close_price = float(_field(row, "收盘", "close"))
                raw_volume = _field(row, "成交量", "volume", "vol")
                amount = _number(_optional_field(row, "成交额", "amount"))
                volume = _shares_from_provider_volume(
                    raw_volume, close_price, amount, volume_is_lots
                )
                if amount is None and volume is not None:
                    amount = close_price * volume
                if (
                    volume is None
                    or volume < 0
                    or amount is None
                    or not math.isfinite(amount)
                    or amount < 0
                ):
                    raise ValueError("成交量或成交额不合法")
            except (KeyError, TypeError, ValueError, OverflowError):
                logger.warning("过滤历史 K 线字段异常：%s %s", code, row.get("日期"))
                cls._record_invalid_history_time(row, invalid_bar_times)
                continue
            if not _valid_ohlc(open_price, high_price, low_price, close_price):
                logger.warning("过滤历史 K 线坏柱：%s %s", code, bar_time.date())
                if invalid_bar_times is not None:
                    invalid_bar_times.append(bar_time)
                continue
            is_complete = bar_is_complete(
                period, bar_time, resolved_acquired_at.astimezone(SHANGHAI)
            )
            result.append(
                Bar(
                    code=code,
                    market=cls.market_for_code(code),
                    period=period,
                    adjustment=adjustment,
                    bar_time=bar_time,
                    open_price=open_price,
                    high_price=high_price,
                    low_price=low_price,
                    close_price=close_price,
                    volume=volume,
                    amount=amount,
                    source=resolved_source,
                    is_complete=is_complete,
                    acquired_at=resolved_acquired_at,
                    quality_status=(QualityStatus.OK if is_complete else QualityStatus.PARTIAL),
                )
            )
        return result

    @staticmethod
    def _record_invalid_history_time(
        row: dict[str, object], invalid_bar_times: list[datetime] | None
    ) -> None:
        if invalid_bar_times is None:
            return
        raw_time = _optional_field(row, "日期", "date")
        try:
            if pd.isna(raw_time):
                return
            parsed = pd.Timestamp(raw_time)
            if pd.isna(parsed) or parsed.year < 1990:
                return
            invalid_bar_times.append(
                datetime.combine(parsed.date(), time(15, 0), tzinfo=SHANGHAI)
            )
        except (TypeError, ValueError, OverflowError):
            return

    async def fetch_daily_bars(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
    ) -> BarFetchBatch:
        try:
            async with asyncio.timeout(self.provider_chain_timeout_seconds):
                return await self._fetch_daily_bars_with_fallback(
                    code, start, end, period, adjustment
                )
        except TimeoutError as error:
            raise TimeoutError("日 K 备用链超时") from error

    async def _fetch_daily_bars_with_fallback(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
    ) -> BarFetchBatch:
        provider_adjustment = "" if adjustment == "none" else adjustment
        provider_start = self._aggregate_period_start(start, period)
        provider_end = self._aggregate_period_end(end, period)
        try:
            daily_batch = await asyncio.wait_for(
                self._fetch_tencent_daily_bars(
                    code,
                    provider_start,
                    provider_end,
                    "1d",
                    adjustment,
                    provider_adjustment,
                ),
                timeout=self.provider_attempt_timeout_seconds,
            )
            if not daily_batch.bars:
                raise ValueError("腾讯日 K 返回空数据或全部数据无效")
        except asyncio.CancelledError:
            raise
        except _PROVIDER_FALLBACK_ERRORS as error:
            logger.warning("腾讯日 K 失败，切换东方财富备用源：%s", error)
            daily_batch = await asyncio.wait_for(
                self._fetch_eastmoney_daily_bars(
                    code,
                    provider_start,
                    provider_end,
                    "1d",
                    adjustment,
                    "daily",
                    provider_adjustment,
                ),
                timeout=self.provider_attempt_timeout_seconds,
            )
        if period == "1d":
            return daily_batch
        return self._aggregate_daily_batch(daily_batch, period)

    @staticmethod
    def _aggregate_period_start(start: date, period: str) -> date:
        if period == "1w":
            return start - timedelta(days=start.weekday())
        if period == "1mo":
            return start.replace(day=1)
        return start

    @staticmethod
    def _aggregate_period_end(end: date, period: str) -> date:
        if period == "1w":
            return end + timedelta(days=6 - end.weekday())
        if period == "1mo":
            if end.month == 12:
                next_month = date(end.year + 1, 1, 1)
            else:
                next_month = date(end.year, end.month + 1, 1)
            return next_month - timedelta(days=1)
        return end

    @staticmethod
    def _aggregate_daily_batch(
        daily_batch: BarFetchBatch, period: str
    ) -> BarFetchBatch:
        if period not in {"1w", "1mo"}:
            raise ValueError(f"不支持由日 K 聚合的周期：{period}")
        grouped: dict[tuple[int, int], list[Bar]] = {}
        for bar in sorted(daily_batch.bars, key=lambda item: item.bar_time):
            localized = bar.bar_time.astimezone(SHANGHAI)
            if period == "1w":
                iso = localized.isocalendar()
                group_key = (iso.year, iso.week)
            else:
                group_key = (localized.year, localized.month)
            grouped.setdefault(group_key, []).append(bar)

        invalid_group_keys: set[tuple[int, int]] = set()
        for invalid_time in daily_batch.invalid_bar_times:
            localized = invalid_time.astimezone(SHANGHAI)
            if period == "1w":
                iso = localized.isocalendar()
                invalid_group_keys.add((iso.year, iso.week))
            else:
                invalid_group_keys.add((localized.year, localized.month))
        unknown_invalid_rows = max(
            0, daily_batch.invalid_row_count - len(daily_batch.invalid_bar_times)
        )

        aggregated: list[Bar] = []
        for group_key, bars in grouped.items():
            first, last = bars[0], bars[-1]
            localized_first = first.bar_time.astimezone(SHANGHAI)
            if period == "1w":
                period_start = localized_first.date() - timedelta(
                    days=localized_first.weekday()
                )
            else:
                period_start = localized_first.date().replace(day=1)
            aggregate_time = datetime.combine(
                period_start, time(15, 0), tzinfo=SHANGHAI
            )
            complete = bar_is_complete(period, last.bar_time, daily_batch.acquired_at)
            source_quality_ok = all(
                bar.quality_status is QualityStatus.OK for bar in bars
            )
            aggregated.append(
                Bar(
                    code=first.code,
                    market=first.market,
                    period=period,
                    adjustment=first.adjustment,
                    bar_time=aggregate_time,
                    open_price=first.open_price,
                    high_price=max(bar.high_price for bar in bars),
                    low_price=min(bar.low_price for bar in bars),
                    close_price=last.close_price,
                    volume=sum(bar.volume for bar in bars),
                    amount=sum(bar.amount for bar in bars),
                    source=daily_batch.source,
                    is_complete=complete,
                    acquired_at=daily_batch.acquired_at,
                    quality_status=(
                        QualityStatus.OK
                        if complete
                        and source_quality_ok
                        and group_key not in invalid_group_keys
                        and unknown_invalid_rows == 0
                        else QualityStatus.PARTIAL
                    ),
                )
            )
        quality_status = (
            QualityStatus.PARTIAL
            if daily_batch.invalid_row_count > 0
            or any(bar.quality_status is not QualityStatus.OK for bar in aggregated)
            else QualityStatus.OK
        )
        return BarFetchBatch(
            bars=tuple(aggregated),
            acquired_at=daily_batch.acquired_at,
            source=daily_batch.source,
            quality_status=quality_status,
            raw_row_count=daily_batch.raw_row_count,
            invalid_row_count=daily_batch.invalid_row_count,
            invalid_bar_times=daily_batch.invalid_bar_times,
        )

    async def _fetch_tencent_daily_bars(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
        provider_adjustment: str,
    ) -> BarFetchBatch:
        frame = await _run_provider_thread(
            ak.stock_zh_a_hist_tx,
            symbol=self.prefixed_symbol_for_code(code),
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust=provider_adjustment,
            timeout=self.provider_attempt_timeout_seconds,
            wait_on_cancel=False,
        )
        provisional_at = datetime.combine(end, time(23, 59, 59), tzinfo=SHANGHAI)
        invalid_bar_times: list[datetime] = []
        normalized = self.normalize_history_bars(
            code,
            frame,
            period,
            adjustment,
            acquired_at=provisional_at,
            source=_TENCENT_SOURCE,
            volume_is_lots=False,
            invalid_bar_times=invalid_bar_times,
        )
        acquired_at = datetime.now(SHANGHAI)
        return _bar_batch(
            _restamp_bars(normalized, acquired_at),
            acquired_at,
            _TENCENT_SOURCE,
            len(frame),
            tuple(invalid_bar_times),
        )

    async def _fetch_eastmoney_daily_bars(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
        provider_period: str,
        provider_adjustment: str,
    ) -> BarFetchBatch:
        frame = await _run_provider_thread(
            ak.stock_zh_a_hist,
            symbol=code,
            period=provider_period,
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust=provider_adjustment,
            timeout=self.provider_attempt_timeout_seconds,
            wait_on_cancel=False,
        )
        provisional_at = datetime.combine(end, time(23, 59, 59), tzinfo=SHANGHAI)
        invalid_bar_times: list[datetime] = []
        normalized = self.normalize_history_bars(
            code,
            frame,
            period,
            adjustment,
            acquired_at=provisional_at,
            invalid_bar_times=invalid_bar_times,
        )
        acquired_at = datetime.now(SHANGHAI)
        return _bar_batch(
            _restamp_bars(normalized, acquired_at),
            acquired_at,
            self.name,
            len(frame),
            tuple(invalid_bar_times),
        )

    async def fetch_minute_bars(
        self,
        code: str,
        start: datetime,
        end: datetime,
        period: str,
        adjustment: str,
    ) -> BarFetchBatch:
        try:
            async with asyncio.timeout(self.provider_chain_timeout_seconds):
                return await self._fetch_minute_bars_with_fallback(
                    code, start, end, period, adjustment
                )
        except TimeoutError as error:
            raise TimeoutError("分钟 K 备用链超时") from error

    async def _fetch_minute_bars_with_fallback(
        self,
        code: str,
        start: datetime,
        end: datetime,
        period: str,
        adjustment: str,
    ) -> BarFetchBatch:
        provider_adjustment = "" if adjustment == "none" else adjustment
        providers = (
            (
                self._fetch_eastmoney_minute_bars,
                self._fetch_sina_minute_bars,
                self._fetch_tencent_minute_bars,
            )
            if period == "1m"
            else (
                self._fetch_sina_minute_bars,
                self._fetch_tencent_minute_bars,
                self._fetch_eastmoney_minute_bars,
            )
        )
        last_error: Exception | None = None
        empty_batches: list[BarFetchBatch] = []
        for provider in providers:
            try:
                batch = await asyncio.wait_for(
                    provider(
                        code,
                        start,
                        end,
                        period,
                        adjustment,
                        provider_adjustment,
                    ),
                    timeout=self.provider_attempt_timeout_seconds,
                )
                if not batch.bars and period != "1m":
                    empty_batches.append(batch)
                    raise ValueError(f"分钟 K 源 {provider.__name__} 返回空数据")
                return batch
            except asyncio.CancelledError:
                raise
            except _PROVIDER_FALLBACK_ERRORS as error:
                last_error = error
                logger.warning("分钟 K 源 %s 失败，尝试下一个备用源：%s", provider.__name__, error)
        if empty_batches:
            return max(
                empty_batches,
                key=lambda batch: (
                    batch.raw_row_count,
                    batch.invalid_row_count,
                ),
            )
        if last_error is not None:
            raise last_error
        raise RuntimeError("没有可用的分钟 K 源")

    async def _fetch_sina_minute_bars(
        self,
        code: str,
        start: datetime,
        end: datetime,
        period: str,
        adjustment: str,
        provider_adjustment: str,
    ) -> BarFetchBatch:
        frame = await _run_provider_thread(
            ak.stock_zh_a_minute,
            symbol=self.prefixed_symbol_for_code(code),
            period=period.removesuffix("m"),
            adjust=provider_adjustment,
            wait_on_cancel=False,
        )
        normalized = self.normalize_minute_bars(
            code,
            frame,
            period,
            adjustment,
            acquired_at=end.astimezone(SHANGHAI),
            source=_SINA_SOURCE,
            volume_is_lots=False,
        )
        acquired_at = datetime.now(SHANGHAI)
        return _bar_batch(
            _restamp_bars(normalized, acquired_at),
            acquired_at,
            _SINA_SOURCE,
            len(frame),
        )

    async def _fetch_tencent_minute_bars(
        self,
        code: str,
        start: datetime,
        end: datetime,
        period: str,
        adjustment: str,
        provider_adjustment: str,
    ) -> BarFetchBatch:
        if adjustment != "none":
            raise ValueError("腾讯分钟 K 备用源只支持不复权")
        frame = await _run_provider_thread(
            self._tencent_minute_frame,
            self.prefixed_symbol_for_code(code),
            start,
            end,
            period,
            wait_on_cancel=False,
        )
        normalized = self.normalize_minute_bars(
            code,
            frame,
            period,
            adjustment,
            acquired_at=end.astimezone(SHANGHAI),
            source=_TENCENT_SOURCE,
            volume_is_lots=False,
        )
        acquired_at = datetime.now(SHANGHAI)
        return _bar_batch(
            _restamp_bars(normalized, acquired_at),
            acquired_at,
            _TENCENT_SOURCE,
            len(frame),
        )

    @staticmethod
    def _tencent_minute_frame(
        symbol: str, start: datetime, end: datetime, period: str
    ) -> pd.DataFrame:
        period_minutes = int(period.removesuffix("m"))
        span_minutes = max(1, int((end - start).total_seconds() // 60) + period_minutes)
        count = min(1970, max(10, math.ceil(span_minutes / period_minutes) + 10))
        key = f"m{period_minutes}"
        response = requests.get(
            "http://ifzq.gtimg.cn/appstock/app/kline/mkline",
            params={"param": f"{symbol},{key},,{count}"},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload["data"][symbol].get(key, [])
        records: list[dict[str, object]] = []
        for row in rows:
            raw_time, open_price, close_price, high_price, low_price, raw_volume = row[:6]
            bar_time = datetime.strptime(str(raw_time), "%Y%m%d%H%M").replace(
                tzinfo=SHANGHAI
            )
            volume = round(float(raw_volume) * 100)
            records.append(
                {
                    "day": bar_time,
                    "open": open_price,
                    "high": high_price,
                    "low": low_price,
                    "close": close_price,
                    "volume": volume,
                    "amount": float(close_price) * volume,
                }
            )
        return pd.DataFrame(records)

    async def _fetch_eastmoney_minute_bars(
        self,
        code: str,
        start: datetime,
        end: datetime,
        period: str,
        adjustment: str,
        provider_adjustment: str,
    ) -> BarFetchBatch:
        frame = await _run_provider_thread(
            ak.stock_zh_a_hist_min_em,
            symbol=code,
            start_date=start.strftime("%Y-%m-%d %H:%M:%S"),
            end_date=end.strftime("%Y-%m-%d %H:%M:%S"),
            period=period.removesuffix("m"),
            adjust=provider_adjustment,
            wait_on_cancel=False,
        )
        normalized = self.normalize_minute_bars(
            code, frame, period, adjustment, acquired_at=end.astimezone(SHANGHAI)
        )
        acquired_at = datetime.now(SHANGHAI)
        return _bar_batch(
            _restamp_bars(normalized, acquired_at),
            acquired_at,
            self.name,
            len(frame),
        )
