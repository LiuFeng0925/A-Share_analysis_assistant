import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from a_share_radar.domain.cache_state import (
    BarSeriesKey,
    BarSeriesState,
    IndicatorBundleState,
    RefreshPriority,
    RefreshStatus,
)
from a_share_radar.domain.models import Bar, Market, QualityStatus
from a_share_radar.services.bar_service import (
    BarQueryValidationError,
    BarService,
    BarStockNotFoundError,
    CachedBarSeries,
)
from a_share_radar.services.indicator_service import IndicatorBundle, IndicatorService
from a_share_radar.services.refresh_coordinator import ActiveSeriesRegistry
from a_share_radar.storage.repository import (
    BarIngestionAudit,
    MarketRepository,
    StockQuoteRow,
)

logger = logging.getLogger(__name__)
DetailIntent = Literal["active", "prefetch"]


class DetailQueryValidationError(ValueError):
    """详情查询参数不合法。"""


class DetailStockNotFoundError(LookupError):
    """详情查询指定的股票不存在。"""


@dataclass(frozen=True, slots=True)
class DetailBarSeries:
    market: Market
    code: str
    period: str
    range: str
    adjustment: str
    source: str | None
    last_updated_at: datetime | None
    fetch_quality_status: QualityStatus | None
    last_fetch_at: datetime | None
    fetch_raw_row_count: int | None
    fetch_valid_row_count: int | None
    fetch_invalid_row_count: int | None
    items: tuple[Bar, ...]


@dataclass(frozen=True, slots=True)
class DetailVersions:
    quote: str | None
    bar: int
    indicator: int
    indicator_source_bar: int


@dataclass(frozen=True, slots=True)
class DetailStatus:
    bars: RefreshStatus
    indicators: RefreshStatus


@dataclass(frozen=True, slots=True)
class DetailSnapshot:
    stock: StockQuoteRow
    bars: DetailBarSeries
    indicators: IndicatorBundle | None
    versions: DetailVersions
    status: DetailStatus


@dataclass(frozen=True, slots=True)
class DetailBarUpdate:
    replace_all: bool
    upsert: tuple[Bar, ...]


@dataclass(frozen=True, slots=True)
class DetailUpdate:
    stock: StockQuoteRow | None
    bars: DetailBarUpdate | None
    indicators: IndicatorBundle | None
    versions: DetailVersions
    status: DetailStatus


async def _repository_call[Result](
    function: Callable[..., Result], *args: object
) -> Result:
    return await asyncio.to_thread(function, *args)


class DetailService:
    def __init__(
        self,
        repository: MarketRepository,
        bar_service: BarService,
        indicator_service: IndicatorService,
        active_series: ActiveSeriesRegistry,
    ) -> None:
        self.repository = repository
        self.bar_service = bar_service
        self.indicator_service = indicator_service
        self.active_series = active_series

    async def get_snapshot(
        self,
        market: Market,
        code: str,
        period: str,
        range_name: str,
        adjustment: str,
        now: datetime,
        *,
        intent: DetailIntent = "active",
    ) -> DetailSnapshot:
        priority = self._priority(intent)
        key = BarSeriesKey(market, code, period, adjustment)
        try:
            stock, cached, bundle, ingestion = await asyncio.gather(
                _repository_call(self.repository.get_stock, market, code),
                self.bar_service.read_cached_bars(
                    market, code, period, range_name, adjustment, now
                ),
                self.indicator_service.get_cached_bundle(key),
                self.bar_service.latest_ingestion(market, code, period, adjustment),
            )
        except BarQueryValidationError as error:
            raise DetailQueryValidationError(str(error)) from error
        except BarStockNotFoundError as error:
            raise DetailStockNotFoundError(str(error)) from error
        if stock is None:
            raise DetailStockNotFoundError("未找到该股票")

        if (
            bundle is not None
            and bundle.state.source_bar_version > cached.state.bar_version
        ):
            cached = await self.bar_service.read_cached_bars(
                market,
                code,
                period,
                range_name,
                adjustment,
                now,
            )

        if intent == "active":
            self.active_series.touch(key, now)
        indicator_status = self._indicator_status(bundle, cached.state)
        await self._submit_refreshes(
            stock,
            key,
            range_name,
            now,
            cached.state.bar_version,
            priority,
        )
        return DetailSnapshot(
            stock=stock,
            bars=self._detail_bars(cached, ingestion, range_name),
            indicators=bundle,
            versions=self._versions(stock, cached.state, self._bundle_state(bundle)),
            status=DetailStatus(
                bars=(
                    cached.state.refresh_status
                    if cached.bars
                    else RefreshStatus.PREPARING
                ),
                indicators=indicator_status,
            ),
        )

    async def get_updates(
        self,
        market: Market,
        code: str,
        period: str,
        range_name: str,
        adjustment: str,
        now: datetime,
        *,
        quote_version: str | None,
        bar_version: int,
        indicator_version: int,
    ) -> DetailUpdate:
        key = BarSeriesKey(market, code, period, adjustment)
        self._validate_update_versions(bar_version, indicator_version)
        try:
            stock, state, indicator_state = await asyncio.gather(
                _repository_call(self.repository.get_stock, market, code),
                _repository_call(self.repository.get_bar_series_state, key),
                _repository_call(self.repository.get_indicator_bundle_state, key),
            )
            # 复用 BarService 的唯一参数口径，但不读取整段 K 线。
            BarService._validate(period, range_name, adjustment)
            BarService._range(now, range_name)
        except BarQueryValidationError as error:
            raise DetailQueryValidationError(str(error)) from error
        except BarStockNotFoundError as error:
            raise DetailStockNotFoundError(str(error)) from error
        if stock is None:
            raise DetailStockNotFoundError("未找到该股票")

        resolved_state = state or self._empty_bar_state(key)
        self.active_series.touch(key, now)
        bars, resolved_state = await self._bar_updates(
            key,
            range_name,
            now,
            client_version=bar_version,
            state=resolved_state,
        )

        indicators = None
        if (
            indicator_state is not None
            and (
                indicator_state.indicator_version != indicator_version
                or indicator_state.source_bar_version < resolved_state.bar_version
            )
        ):
            indicators = await self.indicator_service.get_cached_bundle(key)
            if indicators is not None:
                indicator_state = indicators.state

        indicator_status = self._indicator_state_status(
            indicator_state, resolved_state
        )
        await self._submit_refreshes(
            stock,
            key,
            range_name,
            now,
            resolved_state.bar_version,
            RefreshPriority.ACTIVE_DETAIL,
        )
        return DetailUpdate(
            stock=(stock if self._quote_version(stock) != quote_version else None),
            bars=bars,
            indicators=indicators,
            versions=self._versions(stock, resolved_state, indicator_state),
            status=DetailStatus(
                bars=resolved_state.refresh_status,
                indicators=indicator_status,
            ),
        )

    async def _bar_updates(
        self,
        key: BarSeriesKey,
        range_name: str,
        now: datetime,
        *,
        client_version: int,
        state: BarSeriesState,
    ) -> tuple[DetailBarUpdate | None, BarSeriesState]:
        latest_before_read = await _repository_call(
            self.repository.get_bar_series_state, key
        )
        if latest_before_read is not None:
            state = latest_before_read
        if client_version == state.bar_version and client_version != 0:
            return None, state
        if client_version <= 0 or client_version > state.bar_version:
            return await self._replace_all_bars(key, range_name, now)

        requires_replace_all = await _repository_call(
            self.repository.bar_updates_require_replace_all, key, client_version
        )
        if requires_replace_all:
            return await self._replace_all_bars(key, range_name, now)

        start, end = BarService._range(now, range_name)
        storage_end = BarService._storage_end(key.period, end)
        trace_start, _ = BarService._range(now, "all")
        traced_changes = await _repository_call(
            self.repository.get_bar_changes_since_version,
            key,
            client_version,
            trace_start,
            storage_end,
        )
        latest_state = await _repository_call(
            self.repository.get_bar_series_state, key
        )
        if (
            latest_state is None
            or latest_state.bar_version != state.bar_version
            or not traced_changes
            or any(item.bar_time < start for item in traced_changes)
        ):
            return await self._replace_all_bars(key, range_name, now)
        return (
            DetailBarUpdate(
                False,
                tuple(item for item in traced_changes if item.bar_time >= start),
            ),
            state,
        )

    async def _replace_all_bars(
        self,
        key: BarSeriesKey,
        range_name: str,
        now: datetime,
    ) -> tuple[DetailBarUpdate, BarSeriesState]:
        cached = await self.bar_service.read_cached_bars(
            key.market,
            key.code,
            key.period,
            range_name,
            key.adjustment,
            now,
        )
        return DetailBarUpdate(True, cached.bars), cached.state

    async def _submit_refreshes(
        self,
        stock: StockQuoteRow,
        key: BarSeriesKey,
        range_name: str,
        now: datetime,
        bar_version: int,
        priority: RefreshPriority,
    ) -> None:
        requests = [
            self.bar_service.request_refresh(
                key.market,
                key.code,
                key.period,
                range_name,
                key.adjustment,
                now,
                priority,
            )
        ]
        if bar_version > 0:
            requests.append(
                self.indicator_service.request_bundle_refresh(
                    stock,
                    now,
                    key,
                    bar_version,
                    priority,
                )
            )
        results = await asyncio.gather(*requests, return_exceptions=True)
        for error in (item for item in results if isinstance(item, BaseException)):
            logger.warning("详情后台刷新任务提交失败：%s", error)

    @staticmethod
    def _detail_bars(
        cached: CachedBarSeries,
        ingestion: BarIngestionAudit | None,
        range_name: str,
    ) -> DetailBarSeries:
        bars = cached.bars
        return DetailBarSeries(
            market=cached.state.key.market,
            code=cached.state.key.code,
            period=cached.state.key.period,
            range=range_name,
            adjustment=cached.state.key.adjustment,
            source=(bars[-1].source if bars else ingestion.source if ingestion else None),
            last_updated_at=(bars[-1].acquired_at if bars else None),
            fetch_quality_status=(
                QualityStatus(ingestion.quality_status) if ingestion else None
            ),
            last_fetch_at=ingestion.acquired_at if ingestion else None,
            fetch_raw_row_count=ingestion.raw_row_count if ingestion else None,
            fetch_valid_row_count=ingestion.valid_row_count if ingestion else None,
            fetch_invalid_row_count=ingestion.invalid_row_count if ingestion else None,
            items=bars,
        )

    @staticmethod
    def _empty_bar_state(key: BarSeriesKey) -> BarSeriesState:
        return BarSeriesState(
            key=key,
            bar_version=0,
            last_completed_bar_time=None,
            current_bar_time=None,
            last_success_at=None,
            quality_status=QualityStatus.PARTIAL,
            refresh_status=RefreshStatus.PREPARING,
            last_error=None,
        )

    @staticmethod
    def _bundle_state(bundle: IndicatorBundle | None) -> IndicatorBundleState | None:
        return bundle.state if bundle is not None else None

    @classmethod
    def _indicator_status(
        cls, bundle: IndicatorBundle | None, bar_state: BarSeriesState
    ) -> RefreshStatus:
        return cls._indicator_state_status(cls._bundle_state(bundle), bar_state)

    @staticmethod
    def _indicator_state_status(
        state: IndicatorBundleState | None, bar_state: BarSeriesState
    ) -> RefreshStatus:
        if state is None:
            return RefreshStatus.PREPARING
        if state.source_bar_version != bar_state.bar_version:
            return RefreshStatus.REFRESHING
        return state.refresh_status

    @classmethod
    def _versions(
        cls,
        stock: StockQuoteRow,
        bar_state: BarSeriesState,
        indicator_state: IndicatorBundleState | None,
    ) -> DetailVersions:
        return DetailVersions(
            quote=cls._quote_version(stock),
            bar=bar_state.bar_version,
            indicator=(indicator_state.indicator_version if indicator_state else 0),
            indicator_source_bar=(
                indicator_state.source_bar_version if indicator_state else 0
            ),
        )

    @staticmethod
    def _quote_version(stock: StockQuoteRow) -> str | None:
        return stock.captured_at.isoformat() if stock.captured_at is not None else None

    @staticmethod
    def _priority(intent: str) -> RefreshPriority:
        if intent == "active":
            return RefreshPriority.ACTIVE_DETAIL
        if intent == "prefetch":
            return RefreshPriority.DETAIL_PREFETCH
        raise DetailQueryValidationError(f"不支持的详情请求意图：{intent}")

    @staticmethod
    def _validate_update_versions(bar_version: int, indicator_version: int) -> None:
        if bar_version < 0 or indicator_version < 0:
            raise DetailQueryValidationError("版本号不能为负数")
