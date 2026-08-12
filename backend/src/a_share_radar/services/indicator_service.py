import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from a_share_radar.domain.cache_state import (
    BarSeriesKey,
    IndicatorBundleState,
    RefreshPriority,
    RefreshStatus,
)
from a_share_radar.domain.indicators import (
    BbiBollCalculation,
    BollCalculation,
    DmiCalculation,
    KdjCalculation,
    MacdCalculation,
    PsyCalculation,
)
from a_share_radar.domain.models import Stock
from a_share_radar.services.bbiboll import calculate_bbiboll_series
from a_share_radar.services.boll import calculate_boll_series
from a_share_radar.services.dmi import calculate_dmi_series
from a_share_radar.services.kdj import calculate_kdj_series
from a_share_radar.services.macd import calculate_macd_series
from a_share_radar.services.psy import calculate_psy_series
from a_share_radar.services.refresh_coordinator import RefreshCoordinator, RefreshKey
from a_share_radar.storage.repository import (
    MarketRepository,
    StaleBarVersionError,
    StockQuoteRow,
)

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
_MARKET_OPEN_OVERRIDE: ContextVar[bool | None] = ContextVar(
    "indicator_market_open_override", default=None
)
MACD_DIVERGENCE_ALGORITHM_VERSION = datetime(2026, 8, 7, 23, 55, tzinfo=SHANGHAI)
DMI_ALGORITHM_VERSION = datetime(2026, 8, 10, 23, 35, tzinfo=SHANGHAI)
MACD_LOOKBACK_DAYS = 220
SUPPORTED_MACD_PERIODS = {"1m", "5m", "15m", "30m", "60m", "1d", "1w", "1mo"}
MACD_LOOKBACK_DAYS_BY_PERIOD = {
    "1m": 7,
    "5m": 90,
    "15m": 90,
    "30m": 90,
    "60m": 90,
    "1d": MACD_LOOKBACK_DAYS,
    "1w": 1830,
    "1mo": 3650,
}
MACD_BAR_RANGE_BY_PERIOD = {
    "1m": "today",
    "5m": "60d",
    "15m": "60d",
    "30m": "60d",
    "60m": "60d",
    "1d": "1y",
    "1w": "5y",
    "1mo": "all",
}
SUPPORTED_INDICATOR_PERIODS = SUPPORTED_MACD_PERIODS
INDICATOR_LOOKBACK_DAYS_BY_PERIOD = MACD_LOOKBACK_DAYS_BY_PERIOD
INDICATOR_BAR_RANGE_BY_PERIOD = MACD_BAR_RANGE_BY_PERIOD
BAND_LOOKBACK_DAYS_BY_PERIOD = {
    **INDICATOR_LOOKBACK_DAYS_BY_PERIOD,
    "1d": 400,
}


@dataclass(frozen=True, slots=True)
class IndicatorBundle:
    macd: MacdCalculation | None
    kdj: KdjCalculation | None
    boll: BollCalculation | None
    bbiboll: BbiBollCalculation | None
    psy: PsyCalculation | None
    dmi: DmiCalculation | None
    state: IndicatorBundleState


@dataclass(frozen=True, slots=True)
class _CalculatedBundle:
    macd: MacdCalculation | None
    kdj: KdjCalculation | None
    boll: BollCalculation | None
    bbiboll: BbiBollCalculation | None
    psy: PsyCalculation | None
    dmi: DmiCalculation | None


@dataclass(slots=True)
class _SharedBundleRefresh:
    stock: Stock | StockQuoteRow
    now: datetime
    target_version: int
    market_open: bool | None
    priority: RefreshPriority
    completed: asyncio.Event
    operation: Callable[[], Awaitable[None]] | None = None
    result: IndicatorBundle | None = None
    error: BaseException | None = None


@dataclass(slots=True)
class _MarketIndicatorTarget:
    stock: Stock | StockQuoteRow
    key: BarSeriesKey
    source_bar_version: int
    now: datetime
    market_open: bool
    attempt_count: int = 0
    next_retry_at: float = 0.0


async def _run_repository_call[Result](
    function: Callable[..., Result], *args: object, **kwargs: object
) -> Result:
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.wait({worker})
        if error := worker.exception():
            logger.error("取消期间指标仓储线程执行失败", exc_info=error)
        raise


class IndicatorService:
    def __init__(
        self,
        repository: MarketRepository,
        bar_service=None,
        coordinator: RefreshCoordinator | None = None,
        market_batch_size: int = 50,
        market_pump_budget_seconds: float = 0.1,
        market_retry_delays: tuple[float, ...] = (1.0, 5.0, 30.0, 60.0),
        monotonic_provider: Callable[[], float] = monotonic,
        retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        if market_batch_size < 1:
            raise ValueError("全市场指标批量必须大于零")
        if market_pump_budget_seconds <= 0:
            raise ValueError("全市场指标单轮时间预算必须大于零")
        if not market_retry_delays or any(delay <= 0 for delay in market_retry_delays):
            raise ValueError("全市场指标重试间隔必须全部大于零")
        self.repository = repository
        self.bar_service = bar_service
        self.coordinator = coordinator or RefreshCoordinator(worker_count=2)
        self.market_batch_size = market_batch_size
        self.market_pump_budget_seconds = market_pump_budget_seconds
        self.market_retry_delays = market_retry_delays
        self._monotonic = monotonic_provider
        self._retry_sleep = retry_sleep
        self._market_cursor = 0
        self._bundle_refreshes: dict[BarSeriesKey, _SharedBundleRefresh] = {}
        self._market_targets: dict[BarSeriesKey, _MarketIndicatorTarget] = {}
        self._market_queue: deque[BarSeriesKey] = deque()
        self._market_queued: set[BarSeriesKey] = set()
        self._market_pump_task: asyncio.Task[None] | None = None
        self._market_retry_task: asyncio.Task[None] | None = None
        self._market_idle = asyncio.Event()
        self._market_idle.set()
        self._closed = False

    @property
    def market_cursor(self) -> int:
        return self._market_cursor

    async def queue_market_indicator_refreshes(
        self,
        targets: list[tuple[Stock | StockQuoteRow, BarSeriesKey, int]],
        now: datetime,
        *,
        market_open: bool,
    ) -> int:
        """追加全市场日 K 指标目标，由低优先级 pump 持续追赶。"""
        if self._closed:
            return 0
        added = 0
        for stock, key, source_bar_version in targets:
            current = self._market_targets.get(key)
            if current is None:
                added += 1
            elif source_bar_version <= current.source_bar_version:
                continue
            self._market_targets[key] = _MarketIndicatorTarget(
                stock,
                key,
                source_bar_version,
                now,
                market_open,
            )
            self._enqueue_market_indicator(key)
        if self._market_queue:
            self._start_market_indicator_pump()
        return added

    def _enqueue_market_indicator(self, key: BarSeriesKey) -> None:
        if key in self._market_queued:
            return
        self._market_queue.append(key)
        self._market_queued.add(key)

    def _start_market_indicator_pump(self) -> None:
        if self._closed or not self._market_queue:
            return
        retry_task = self._market_retry_task
        if retry_task is not None and not retry_task.done():
            retry_task.cancel()
        self._market_retry_task = None
        if self._market_pump_task is not None and not self._market_pump_task.done():
            return
        self._market_idle.clear()
        self._market_pump_task = asyncio.create_task(
            self._pump_market_indicators(),
            name="market-indicator-pump",
        )
        self._market_pump_task.add_done_callback(
            self._market_indicator_pump_finished
        )

    def _market_indicator_pump_finished(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("全市场指标后台调度异常", exc_info=error)
        if self._market_pump_task is not task:
            return
        if self._closed:
            self._market_idle.set()
            return
        if self._has_ready_market_indicator(self._monotonic()):
            self._market_pump_task = None
            self._start_market_indicator_pump()
            return
        self._schedule_market_indicator_retry()
        self._market_idle.set()

    def _has_ready_market_indicator(self, now: float) -> bool:
        return any(
            (target := self._market_targets.get(key)) is not None
            and target.next_retry_at <= now
            for key in self._market_queue
        )

    def _schedule_market_indicator_retry(self) -> None:
        if self._closed or not self._market_targets:
            return
        earliest_retry_at = min(
            target.next_retry_at for target in self._market_targets.values()
        )
        delay = max(0.0, earliest_retry_at - self._monotonic())
        current = self._market_retry_task
        if current is not None and not current.done():
            current.cancel()
        self._market_retry_task = asyncio.create_task(
            self._wait_for_market_indicator_retry(delay),
            name="market-indicator-retry",
        )

    async def _wait_for_market_indicator_retry(self, delay: float) -> None:
        await self._retry_sleep(delay)
        if self._closed:
            return
        self._market_retry_task = None
        self._market_pump_task = None
        self._start_market_indicator_pump()

    async def _pump_market_indicators(self) -> None:
        round_started_at = self._monotonic()
        round_queue_size = len(self._market_queue)
        attempted_keys: set[BarSeriesKey] = set()
        scanned = 0
        processed = 0
        while (
            self._market_queue
            and scanned < round_queue_size
            and processed < self.market_batch_size
            and self._monotonic() - round_started_at
            < self.market_pump_budget_seconds
            and not self._closed
        ):
            key = self._market_queue.popleft()
            self._market_queued.discard(key)
            scanned += 1
            target = self._market_targets.get(key)
            if target is None:
                continue
            if key in attempted_keys or target.next_retry_at > self._monotonic():
                self._enqueue_market_indicator(key)
                continue
            attempted_keys.add(key)
            processed += 1
            try:
                _, shared = await self._request_bundle_refresh_shared(
                    target.stock,
                    target.now,
                    target.key,
                    target.source_bar_version,
                    priority=RefreshPriority.MARKET_INDICATOR,
                    market_open=target.market_open,
                )
                await self._wait_for_bundle_refresh(shared)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "全市场指标后台追赶失败：%s.%s",
                    target.key.market.value,
                    target.key.code,
                )
                latest = self._market_targets.get(key)
                if latest is target:
                    target.attempt_count += 1
                    retry_index = min(
                        target.attempt_count - 1,
                        len(self.market_retry_delays) - 1,
                    )
                    target.next_retry_at = (
                        self._monotonic() + self.market_retry_delays[retry_index]
                    )
                    self._enqueue_market_indicator(key)
            else:
                latest = self._market_targets.get(key)
                if latest is target:
                    self._market_targets.pop(key, None)
            await asyncio.sleep(0)

    async def wait_market_indicator_idle(self) -> None:
        await self._market_idle.wait()

    async def close(self) -> None:
        self._closed = True
        tasks = [
            task
            for task in (self._market_pump_task, self._market_retry_task)
            if task is not None and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._market_queue.clear()
        self._market_queued.clear()
        self._market_targets.clear()
        self._market_idle.set()

    async def get_cached_bundle(self, key: BarSeriesKey) -> IndicatorBundle | None:
        snapshot = await _run_repository_call(
            self.repository.get_indicator_bundle_snapshot, key
        )
        if snapshot is None:
            return None
        return IndicatorBundle(
            snapshot.macd,
            snapshot.kdj,
            snapshot.boll,
            snapshot.bbiboll,
            snapshot.psy,
            snapshot.dmi,
            snapshot.state,
        )

    async def request_bundle_refresh(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        key: BarSeriesKey,
        source_bar_version: int,
        priority: RefreshPriority = RefreshPriority.ACTIVE_DETAIL,
    ) -> bool:
        submitted, _ = await self._request_bundle_refresh_shared(
            stock,
            now,
            key,
            source_bar_version,
            priority=priority,
            market_open=None,
        )
        return submitted

    async def _request_bundle_refresh_shared(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        key: BarSeriesKey,
        source_bar_version: int,
        *,
        priority: RefreshPriority,
        market_open: bool | None,
    ) -> tuple[bool, _SharedBundleRefresh]:
        self._validate_bundle_request(stock, now, key)
        shared = self._bundle_refreshes.get(key)
        if shared is None:
            shared = _SharedBundleRefresh(
                stock=stock,
                now=now,
                target_version=source_bar_version,
                market_open=market_open,
                priority=priority,
                completed=asyncio.Event(),
            )
            self._bundle_refreshes[key] = shared
        else:
            if source_bar_version > shared.target_version:
                shared.stock = stock
                shared.now = now
                shared.target_version = source_bar_version
                shared.market_open = market_open
            previous_priority = shared.priority
            shared.priority = min(shared.priority, priority)
            if shared.priority < previous_priority and shared.operation is not None:
                await self.coordinator.submit(
                    self._refresh_key(key),
                    shared.priority,
                    shared.operation,
                )
            return False, shared

        try:
            current = await _run_repository_call(
                self.repository.get_indicator_bundle_state, key
            )
            checked_target_version = shared.target_version
            if (
                current is not None
                and current.source_bar_version == checked_target_version
                and current.refresh_status is RefreshStatus.FRESH
            ):
                cached = await self.get_cached_bundle(key)
                if (
                    shared.target_version == checked_target_version
                    and cached is not None
                    and cached.state.source_bar_version == checked_target_version
                    and cached.state.refresh_status is RefreshStatus.FRESH
                ):
                    shared.result = cached
                    self._bundle_refreshes.pop(key, None)
                    shared.completed.set()
                    return False, shared
            await self.coordinator.start()
        except BaseException as error:
            if self._bundle_refreshes.get(key) is shared:
                self._bundle_refreshes.pop(key, None)
            shared.error = error
            shared.completed.set()
            raise

        refresh_key = self._refresh_key(key)

        async def operation() -> None:
            target_version = source_bar_version
            try:
                while True:
                    target_version = max(target_version, shared.target_version)
                    token = _MARKET_OPEN_OVERRIDE.set(shared.market_open)
                    try:
                        shared.result = await self.refresh_bundle(
                            shared.stock,
                            shared.now,
                            key,
                            source_bar_version=target_version,
                        )
                    finally:
                        _MARKET_OPEN_OVERRIDE.reset(token)
                    bar_state = await _run_repository_call(
                        self.repository.get_bar_series_state, key
                    )
                    latest_version = max(
                        target_version,
                        shared.target_version,
                        bar_state.bar_version if bar_state is not None else target_version,
                    )
                    if latest_version <= target_version:
                        return
                    target_version = latest_version
            except BaseException as error:
                shared.error = error
                raise
            finally:
                if self._bundle_refreshes.get(key) is shared:
                    self._bundle_refreshes.pop(key, None)
                shared.completed.set()

        shared.operation = operation
        try:
            submitted = await self.coordinator.submit(
                refresh_key,
                shared.priority,
                operation,
            )
            if not submitted:
                raise RuntimeError("指标集合刷新任务未能关联共享状态")
        except BaseException as error:
            if self._bundle_refreshes.get(key) is shared:
                self._bundle_refreshes.pop(key, None)
            shared.error = error
            shared.completed.set()
            raise
        return submitted, shared

    @staticmethod
    def _refresh_key(key: BarSeriesKey) -> RefreshKey:
        return RefreshKey(
            "indicators",
            key.market.value,
            key.code,
            key.period,
            key.adjustment,
        )

    @staticmethod
    async def _wait_for_bundle_refresh(shared: _SharedBundleRefresh) -> None:
        await asyncio.shield(shared.completed.wait())
        if shared.error is not None:
            raise shared.error

    async def refresh_bundle(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        key: BarSeriesKey,
        source_bar_version: int,
    ) -> IndicatorBundle:
        self._validate_bundle_request(stock, now, key)
        before = await _run_repository_call(
            self.repository.get_bar_series_state, key
        )
        if before is None or before.bar_version != source_bar_version:
            if before is not None:
                await self.request_bundle_refresh(
                    stock,
                    now,
                    key,
                    before.bar_version,
                )
            return await self._cached_bundle_with_state(key, source_bar_version)

        await _run_repository_call(
            self.repository.mark_indicator_refreshing,
            key,
            source_bar_version,
        )
        lookback_days = BAND_LOOKBACK_DAYS_BY_PERIOD[key.period]
        start = datetime.combine(
            now.date() - timedelta(days=lookback_days),
            time.min,
            tzinfo=SHANGHAI,
        )
        end = datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI)
        bars, latest_quote, trading_days = await asyncio.gather(
            _run_repository_call(
                self.repository.get_bars,
                key.market,
                key.code,
                key.period,
                start,
                end,
                key.adjustment,
            ),
            self._latest_quote(stock),
            _run_repository_call(self.repository.list_trading_days),
        )
        market_open_override = _MARKET_OPEN_OVERRIDE.get()
        market_open = (
            self._market_is_open(now, trading_days)
            if market_open_override is None
            else market_open_override
        )
        calculated = await asyncio.to_thread(
            self._calculate_bundle,
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=key.period,
        )
        after = await _run_repository_call(
            self.repository.get_bar_series_state, key
        )
        if after is None or after.bar_version != source_bar_version:
            await _run_repository_call(
                self.repository.mark_indicator_refresh_failed,
                key,
                source_bar_version,
                "K 线版本已更新，等待最新版指标重算",
            )
            if after is not None:
                await self.request_bundle_refresh(
                    stock,
                    now,
                    key,
                    after.bar_version,
                )
            return await self._cached_bundle_with_state(key, source_bar_version)

        try:
            await _run_repository_call(
                self.repository.commit_indicator_bundle,
                key,
                source_bar_version=source_bar_version,
                calculated_at=now,
                macd=calculated.macd,
                kdj=calculated.kdj,
                boll=calculated.boll,
                bbiboll=calculated.bbiboll,
                psy=calculated.psy,
                dmi=calculated.dmi,
            )
        except StaleBarVersionError:
            latest = await _run_repository_call(
                self.repository.get_bar_series_state, key
            )
            if latest is not None:
                await self.request_bundle_refresh(
                    stock,
                    now,
                    key,
                    latest.bar_version,
                )
            return await self._cached_bundle_with_state(key, source_bar_version)
        return await self._cached_bundle_with_state(key, source_bar_version)

    async def _cached_bundle_with_state(
        self, key: BarSeriesKey, source_bar_version: int
    ) -> IndicatorBundle:
        bundle = await self.get_cached_bundle(key)
        if bundle is not None:
            return bundle
        state = await _run_repository_call(
            self.repository.mark_indicator_refresh_failed,
            key,
            source_bar_version,
            "缺少可用的 K 线版本",
        )
        return IndicatorBundle(None, None, None, None, None, None, state)

    @staticmethod
    def _validate_bundle_request(
        stock: Stock | StockQuoteRow,
        now: datetime,
        key: BarSeriesKey,
    ) -> None:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("指标集合刷新时间必须包含时区")
        if key.period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的指标周期：{key.period}")
        expected_adjustment = "none" if key.period == "1m" else "qfq"
        if (
            (stock.market, stock.code) != (key.market, key.code)
            or key.adjustment != expected_adjustment
        ):
            raise ValueError("股票、周期与 K 线序列键不一致")

    @staticmethod
    def _market_is_open(now: datetime, trading_days: set) -> bool:
        local_now = now.astimezone(SHANGHAI)
        current_time = local_now.time()
        return bool(
            local_now.date() in trading_days
            and (
                time(9, 30) <= current_time <= time(11, 30)
                or time(13, 0) <= current_time <= time(15, 0)
            )
        )

    @staticmethod
    def _calculate_bundle(
        bars,
        *,
        latest_quote,
        trading_days,
        now: datetime,
        market_open: bool,
        period: str,
    ) -> _CalculatedBundle:
        arguments = {
            "latest_quote": latest_quote,
            "trading_days": trading_days,
            "now": now,
            "market_open": market_open,
            "period": period,
        }
        results: dict[str, object | None] = {}
        for name, calculate in (
            ("macd", calculate_macd_series),
            ("kdj", calculate_kdj_series),
            ("boll", calculate_boll_series),
            ("bbiboll", calculate_bbiboll_series),
            ("psy", calculate_psy_series),
            ("dmi", calculate_dmi_series),
        ):
            try:
                results[name] = calculate(bars, **arguments)
            except Exception:
                results[name] = None
                logger.exception("计算 %s 指标失败", name.upper())
        return _CalculatedBundle(
            macd=results["macd"],
            kdj=results["kdj"],
            boll=results["boll"],
            bbiboll=results["bbiboll"],
            psy=results["psy"],
            dmi=results["dmi"],
        )

    async def get_stock_macd(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> MacdCalculation | None:
        if period not in SUPPORTED_MACD_PERIODS:
            raise ValueError(f"不支持的 MACD 周期：{period}")
        return await _run_repository_call(
            self.repository.get_macd, stock.market, stock.code, period
        )

    async def get_stock_kdj(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> KdjCalculation | None:
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 KDJ 周期：{period}")
        return await _run_repository_call(
            self.repository.get_kdj, stock.market, stock.code, period
        )

    async def get_stock_boll(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> BollCalculation | None:
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 BOLL 周期：{period}")
        return await _run_repository_call(
            self.repository.get_boll, stock.market, stock.code, period
        )

    async def get_stock_bbiboll(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> BbiBollCalculation | None:
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 BBIBOLL 周期：{period}")
        return await _run_repository_call(
            self.repository.get_bbiboll, stock.market, stock.code, period
        )

    async def get_stock_psy(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> PsyCalculation | None:
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 PSY 周期：{period}")
        return await _run_repository_call(
            self.repository.get_psy, stock.market, stock.code, period
        )

    async def get_stock_dmi(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> DmiCalculation | None:
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 DMI 周期：{period}")
        return await _run_repository_call(
            self.repository.get_dmi, stock.market, stock.code, period
        )

    async def refresh_stock_macd(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="MACD"
        )

    async def refresh_stock_kdj(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="KDJ"
        )

    async def refresh_stock_psy(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="PSY"
        )

    async def refresh_stock_dmi(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="DMI"
        )

    async def refresh_stock_boll(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="BOLL"
        )

    async def refresh_stock_bbiboll(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str = "1d",
    ) -> None:
        await self._refresh_stock_bundle_compat(
            stock, now, market_open=market_open, period=period, label="BBIBOLL"
        )

    async def _refresh_stock_bundle_compat(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str,
        label: str,
    ) -> None:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError(f"{label} 刷新时间必须包含时区")
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 {label} 周期：{period}")
        key = BarSeriesKey(
            stock.market,
            stock.code,
            period,
            "none" if period == "1m" else "qfq",
        )
        bar_state = await _run_repository_call(
            self.repository.get_bar_series_state, key
        )
        if bar_state is None:
            return
        indicator_state = await _run_repository_call(
            self.repository.get_indicator_bundle_state, key
        )
        if (
            indicator_state is not None
            and indicator_state.source_bar_version == bar_state.bar_version
            and indicator_state.refresh_status is RefreshStatus.FRESH
        ):
            return
        _, shared = await self._request_bundle_refresh_shared(
            stock,
            now,
            key,
            bar_state.bar_version,
            priority=RefreshPriority.ACTIVE_DETAIL,
            market_open=market_open,
        )
        await self._wait_for_bundle_refresh(shared)

    async def refresh_market_macd(self, now: datetime, *, market_open: bool) -> None:
        await self.refresh_market_indicators(now, market_open=market_open)

    async def submit_market_indicator_batch(
        self,
        now: datetime,
        *,
        market_open: bool,
    ) -> int:
        """从上次游标继续提交有 K 线版本变化的日 K 指标。"""
        stocks = await _run_repository_call(self.repository.list_all_stocks)
        if not stocks:
            self._market_cursor = 0
            return 0
        start = self._market_cursor % len(stocks)
        scanned = 0
        submitted = 0
        targets: list[tuple[Stock | StockQuoteRow, BarSeriesKey, int]] = []
        while scanned < len(stocks) and submitted < self.market_batch_size:
            stock = stocks[(start + scanned) % len(stocks)]
            scanned += 1
            key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
            bar_state, indicator_state = await asyncio.gather(
                _run_repository_call(self.repository.get_bar_series_state, key),
                _run_repository_call(self.repository.get_indicator_bundle_state, key),
            )
            if bar_state is None or bar_state.bar_version <= 0:
                continue
            if (
                indicator_state is not None
                and indicator_state.source_bar_version == bar_state.bar_version
                and indicator_state.refresh_status is RefreshStatus.FRESH
            ):
                continue
            targets.append((stock, key, bar_state.bar_version))
            submitted += 1
        self._market_cursor = (start + scanned) % len(stocks)
        await self.queue_market_indicator_refreshes(
            targets,
            now,
            market_open=market_open,
        )
        return submitted

    async def refresh_market_indicators(self, now: datetime, *, market_open: bool) -> None:
        stocks = await _run_repository_call(self.repository.list_all_stocks)
        for stock in stocks:
            key = BarSeriesKey(stock.market, stock.code, "1d", "qfq")
            bar_state = await _run_repository_call(
                self.repository.get_bar_series_state, key
            )
            if bar_state is None:
                continue
            try:
                _, shared = await self._request_bundle_refresh_shared(
                    stock,
                    now,
                    key,
                    bar_state.bar_version,
                    priority=RefreshPriority.MARKET_INDICATOR,
                    market_open=market_open,
                )
                await self._wait_for_bundle_refresh(shared)
            except Exception:
                logger.exception(
                    "刷新指标集合失败：%s.%s",
                    stock.market.value,
                    stock.code,
                )

    async def _latest_quote(self, stock: Stock | StockQuoteRow) -> StockQuoteRow | None:
        latest = await _run_repository_call(
            self.repository.get_stock, stock.market, stock.code
        )
        if latest is not None:
            return latest
        if isinstance(stock, StockQuoteRow):
            return stock
        return None
