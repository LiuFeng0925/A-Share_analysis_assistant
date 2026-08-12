import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any

from a_share_radar.data_sources.protocol import MarketDataSource
from a_share_radar.domain.cache_state import BarSeriesKey, RefreshPriority
from a_share_radar.domain.models import Bar, QuoteSnapshot, Stock
from a_share_radar.services.dynamic_bars import (
    CumulativeBaseline,
    merge_snapshot_bar,
    session_bucket_end,
)
from a_share_radar.services.refresh_coordinator import ActiveSeriesRegistry
from a_share_radar.storage.repository import MarketRepository

logger = logging.getLogger(__name__)

AfterSnapshotCommit = Callable[[Sequence[QuoteSnapshot], datetime], Awaitable[None]]


class SnapshotValidationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CollectionResult:
    captured_at: datetime
    row_count: int
    source: str
    expected_row_count: int
    coverage_ratio: float
    quality_status: str


class ActiveSnapshotUpdater:
    """把已入库的全市场快照合并到近期活跃的动态 K 线。"""

    SUPPORTED_PERIODS = frozenset({"1m", "5m", "15m", "30m", "60m", "1d"})
    DAILY_BATCH_SIZE = 100

    def __init__(
        self,
        repository: MarketRepository,
        active_series: ActiveSeriesRegistry,
        indicator_service,
    ) -> None:
        self.repository = repository
        self.active_series = active_series
        self.indicator_service = indicator_service
        self._baselines: dict[BarSeriesKey, CumulativeBaseline] = {}

    async def __call__(
        self,
        quotes: Sequence[QuoteSnapshot],
        market_time: datetime,
    ) -> None:
        quote_by_stock = {(quote.market, quote.code): quote for quote in quotes}
        grouped: dict[tuple, list[BarSeriesKey]] = {}
        for key in self.active_series.list_active(market_time):
            if key.period not in self.SUPPORTED_PERIODS:
                continue
            if key.period == "1d":
                continue
            if (key.market, key.code) not in quote_by_stock:
                continue
            grouped.setdefault((key.market, key.code), []).append(key)

        for identity, keys in grouped.items():
            quote = quote_by_stock[identity]
            stock = Stock(quote.code, quote.market, quote.name)
            prepared = await asyncio.gather(
                *(self._prepare_update(key, quote, market_time) for key in keys)
            )
            for key, previous_version, update in prepared:
                if update is None:
                    continue
                state = await self._run_blocking(
                    self.repository.commit_bars,
                    key,
                    [update.bar],
                    market_time,
                )
                self._baselines[key] = update.baseline
                if state.bar_version <= previous_version:
                    continue
                await self.indicator_service.request_bundle_refresh(
                    stock,
                    market_time,
                    key,
                    state.bar_version,
                    RefreshPriority.ACTIVE_DETAIL,
                )
        await self._update_market_daily_bars(tuple(quotes), market_time)

    async def _update_market_daily_bars(
        self,
        quotes: tuple[QuoteSnapshot, ...],
        market_time: datetime,
    ) -> None:
        day_start = market_time.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = market_time.replace(
            hour=23, minute=59, second=59, microsecond=999999
        )
        for offset in range(0, len(quotes), self.DAILY_BATCH_SIZE):
            quote_batch = quotes[offset : offset + self.DAILY_BATCH_SIZE]
            keys = tuple(
                BarSeriesKey(quote.market, quote.code, "1d", "qfq")
                for quote in quote_batch
            )
            snapshots = await self._run_blocking(
                self.repository.get_bar_series_snapshots,
                keys,
                day_start,
                day_end,
            )
            prepared: list[tuple[BarSeriesKey, list[Bar], datetime]] = []
            previous_versions: dict[BarSeriesKey, int] = {}
            stocks: dict[BarSeriesKey, Stock] = {}
            for key, quote in zip(keys, quote_batch, strict=True):
                snapshot = snapshots[key]
                previous = snapshot.bars[-1] if snapshot.bars else None
                update = merge_snapshot_bar(
                    previous,
                    quote,
                    period="1d",
                    adjustment="qfq",
                    baseline=None,
                )
                if update is None:
                    continue
                previous_versions[key] = (
                    snapshot.state.bar_version if snapshot.state is not None else 0
                )
                stocks[key] = Stock(quote.code, quote.market, quote.name)
                prepared.append((key, [update.bar], market_time))
            if not prepared:
                continue
            states = await self._run_blocking(
                self.repository.commit_bar_batches,
                prepared,
            )
            indicator_targets = []
            for key, state in states.items():
                if state.bar_version <= previous_versions[key]:
                    continue
                indicator_targets.append(
                    (stocks[key], key, state.bar_version)
                )
            if indicator_targets:
                await self.indicator_service.queue_market_indicator_refreshes(
                    indicator_targets,
                    market_time,
                    market_open=True,
                )
            await asyncio.sleep(0)

    async def _prepare_update(
        self,
        key: BarSeriesKey,
        quote: QuoteSnapshot,
        market_time: datetime,
    ):
        day_start = market_time.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = market_time.replace(hour=23, minute=59, second=59, microsecond=999999)
        snapshot = await self._run_blocking(
            self.repository.get_bar_series_snapshot,
            key,
            day_start,
            day_end,
        )
        previous: Bar | None = snapshot.bars[-1] if snapshot.bars else None
        previous_version = snapshot.state.bar_version if snapshot.state is not None else 0
        baseline = self._baselines.get(key)
        if baseline is None:
            baseline = self._recover_baseline(previous, quote, key.period)
        update = merge_snapshot_bar(
            previous,
            quote,
            period=key.period,
            adjustment=key.adjustment,
            baseline=baseline,
        )
        return key, previous_version, update

    @staticmethod
    def _recover_baseline(
        previous: Bar | None,
        quote: QuoteSnapshot,
        period: str,
    ) -> CumulativeBaseline:
        current_bar_time = session_bucket_end(quote.captured_at, period)
        if previous is None or previous.bar_time != current_bar_time:
            return CumulativeBaseline(quote.volume, quote.amount)
        return CumulativeBaseline(
            None
            if quote.volume is None
            else max(0, quote.volume - previous.volume),
            None
            if quote.amount is None
            else max(0.0, quote.amount - previous.amount),
        )

    @staticmethod
    async def _run_blocking(function, *args, **kwargs):
        worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            await worker
            raise


class SnapshotCollector:
    def __init__(
        self,
        source: MarketDataSource,
        repository: MarketRepository,
        minimum_expected_count: int = 4000,
        minimum_coverage_ratio: float = 0.9,
        retry_delays: tuple[float, ...] = (1.0, 2.0),
        maximum_market_time_skew: timedelta = timedelta(minutes=10),
        learn_unknown_stocks: bool = False,
        after_commit: AfterSnapshotCommit | None = None,
    ):
        self.source = source
        self.repository = repository
        self.minimum_expected_count = minimum_expected_count
        self.minimum_coverage_ratio = minimum_coverage_ratio
        self.retry_delays = retry_delays
        self.maximum_market_time_skew = maximum_market_time_skew
        self.learn_unknown_stocks = learn_unknown_stocks
        self.after_commit = after_commit

    async def _fetch_quotes(self):
        for attempt in range(len(self.retry_delays) + 1):
            try:
                return await self.source.fetch_market_snapshot()
            except Exception:
                if attempt == len(self.retry_delays):
                    raise
                await asyncio.sleep(self.retry_delays[attempt])
        raise AssertionError("重试循环不应运行到此处")

    async def collect_once(self, at: datetime | None = None) -> CollectionResult:
        started_at = at or datetime.now(UTC)
        expected_count = self.minimum_expected_count
        source_name = type(self.source).__name__
        quotes = []
        market_time = None
        stage = "preflight"
        try:
            expected_count = await self._run_blocking(
                self.repository.snapshot_expectation, self.minimum_expected_count
            )
            stage = "fetch"
            quotes = await self._fetch_quotes()
            source_name = quotes[0].source if quotes else source_name
            market_time = self._candidate_market_time(quotes)
            stage = "validate"
            market_time, quality_status = await self._validate_batch(
                quotes, started_at, expected_count
            )
            stage = "commit_success"
            await self._run_blocking(
                self.repository.commit_snapshot_success,
                quotes,
                started_at=started_at,
                source=source_name,
                market_time=market_time,
                expected_row_count=expected_count,
                quality_status=quality_status,
            )
        except asyncio.CancelledError:
            if stage == "commit_success":
                raise
            await self._record_failure(
                started_at,
                source_name,
                market_time,
                expected_count,
                len(quotes),
                "行情采集任务已取消",
            )
            raise
        except Exception as exc:
            await self._record_failure(
                started_at,
                source_name,
                market_time,
                expected_count,
                len(quotes),
                self._safe_error_message(stage, exc),
            )
            raise

        if self.after_commit is not None:
            try:
                await self.after_commit(quotes, market_time)
            except Exception:
                logger.exception("行情提交后通知失败")

        return CollectionResult(
            market_time,
            len(quotes),
            source_name,
            expected_count,
            len(quotes) / expected_count,
            quality_status,
        )

    async def _validate_batch(
        self, quotes: list, at: datetime, expected_count: int
    ) -> tuple[datetime, str]:
        if not quotes:
            raise SnapshotValidationError("行情数量异常：未取得任何行情")
        identities = {(quote.market, quote.code) for quote in quotes}
        if len(quotes) < self.minimum_expected_count:
            raise SnapshotValidationError(f"行情数量异常：仅取得 {len(quotes)} 条")
        coverage_ratio = len(quotes) / expected_count
        if coverage_ratio < self.minimum_coverage_ratio:
            raise SnapshotValidationError(
                f"行情覆盖率异常：实际 {len(quotes)} 条，预期 {expected_count} 条"
            )
        if len(identities) != len(quotes):
            raise SnapshotValidationError("行情批次包含重复股票代码")
        known_identities = await self._run_blocking(self.repository.stock_identities)
        unknown = identities - known_identities
        if at.tzinfo is None or at.utcoffset() is None:
            raise SnapshotValidationError("采集触发时间必须包含时区信息")

        normalized_times = set()
        quality_status = "ok"
        critical_fields = (
            "latest_price",
            "open_price",
            "high_price",
            "low_price",
            "previous_close",
            "volume",
            "amount",
        )
        nonnegative_fields = (*critical_fields, "turnover_rate", "total_market_cap")
        finite_fields = (*nonnegative_fields, "change_percent", "change_amount")
        for quote in quotes:
            captured_at = quote.captured_at
            if captured_at.tzinfo is None or captured_at.utcoffset() is None:
                raise SnapshotValidationError("行情市场时间必须包含时区信息")
            normalized_times.add(captured_at.astimezone(UTC))
            for field in finite_fields:
                value = getattr(quote, field)
                if value is not None and not isfinite(float(value)):
                    raise SnapshotValidationError(f"行情字段 {field} 必须是有限数值")
            for field in nonnegative_fields:
                value = getattr(quote, field)
                if value is not None and value < 0:
                    raise SnapshotValidationError(f"行情字段 {field} 必须非负")
            if not self._ohlc_is_valid(quote):
                raise SnapshotValidationError("行情 OHLC 关系异常")
            if quote.quality_status.value != "ok" or any(
                getattr(quote, field) is None for field in critical_fields
            ):
                quality_status = "partial"

        if len(normalized_times) != 1:
            raise SnapshotValidationError("行情批次市场时间不统一")
        market_time = normalized_times.pop()
        if abs(market_time - at.astimezone(UTC)) > self.maximum_market_time_skew:
            raise SnapshotValidationError("行情市场时间异常，偏离采集时间过大")
        if unknown and self.learn_unknown_stocks:
            await self._run_blocking(
                self.repository.upsert_stocks,
                sorted(
                    (
                        Stock(quote.code, quote.market, quote.name)
                        for quote in quotes
                        if (quote.market, quote.code) in unknown
                    ),
                    key=lambda stock: (stock.market.value, stock.code),
                ),
            )
            known_identities = await self._run_blocking(
                self.repository.stock_identities
            )
            unknown = identities - known_identities
        if unknown:
            raise SnapshotValidationError("行情批次包含未知股票代码或市场")
        return market_time, quality_status

    @staticmethod
    def _ohlc_is_valid(quote: Any) -> bool:
        if quote.high_price is not None and quote.low_price is not None:
            if quote.high_price < quote.low_price:
                return False
            for value in (quote.open_price, quote.latest_price):
                if value is not None and not quote.low_price <= value <= quote.high_price:
                    return False
        return True

    @staticmethod
    def _candidate_market_time(quotes: list) -> datetime | None:
        normalized_times = {
            quote.captured_at.astimezone(UTC)
            for quote in quotes
            if quote.captured_at.tzinfo is not None
            and quote.captured_at.utcoffset() is not None
        }
        if len(normalized_times) == 1:
            return normalized_times.pop()
        return None

    async def _record_failure(
        self,
        started_at: datetime,
        source: str,
        market_time: datetime | None,
        expected_count: int,
        actual_count: int,
        error_message: str,
    ) -> None:
        await self._run_blocking(
            self.repository.record_ingestion_run,
            kind="snapshot",
            started_at=started_at,
            finished_at=datetime.now(UTC),
            source=source,
            market_time=market_time,
            expected_row_count=expected_count,
            actual_row_count=actual_count,
            status="failed",
            quality_status="error",
            error_message=error_message,
        )

    @staticmethod
    def _safe_error_message(stage: str, exc: Exception) -> str:
        if isinstance(exc, SnapshotValidationError):
            return str(exc)
        if stage == "preflight":
            return "行情采集预检失败"
        if stage == "fetch":
            return "上游行情获取失败"
        if stage == "commit_success":
            return "行情存储失败"
        return "行情采集失败"

    @staticmethod
    async def _run_blocking(function, *args, **kwargs):
        worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            await worker
            raise
