import asyncio
import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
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
    DmiQuality,
    KdjCalculation,
    KdjQuality,
    MacdCalculation,
    PsyCalculation,
    PsyQuality,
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
    ):
        self.repository = repository
        self.bar_service = bar_service
        self.coordinator = coordinator or RefreshCoordinator(worker_count=2)
        self._latest_requested_versions: dict[BarSeriesKey, int] = {}

    async def get_cached_bundle(self, key: BarSeriesKey) -> IndicatorBundle | None:
        state = await _run_repository_call(
            self.repository.get_indicator_bundle_state, key
        )
        if state is None:
            return None
        macd, kdj, boll, bbiboll, psy, dmi = await asyncio.gather(
            _run_repository_call(
                self.repository.get_macd, key.market, key.code, key.period
            ),
            _run_repository_call(
                self.repository.get_kdj, key.market, key.code, key.period
            ),
            _run_repository_call(
                self.repository.get_boll, key.market, key.code, key.period
            ),
            _run_repository_call(
                self.repository.get_bbiboll, key.market, key.code, key.period
            ),
            _run_repository_call(
                self.repository.get_psy, key.market, key.code, key.period
            ),
            _run_repository_call(
                self.repository.get_dmi, key.market, key.code, key.period
            ),
        )
        return IndicatorBundle(macd, kdj, boll, bbiboll, psy, dmi, state)

    async def request_bundle_refresh(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        key: BarSeriesKey,
        source_bar_version: int,
        priority: RefreshPriority = RefreshPriority.ACTIVE_DETAIL,
    ) -> bool:
        self._validate_bundle_request(stock, now, key)
        self._latest_requested_versions[key] = max(
            source_bar_version,
            self._latest_requested_versions.get(key, source_bar_version),
        )
        current = await _run_repository_call(
            self.repository.get_indicator_bundle_state, key
        )
        if (
            current is not None
            and current.source_bar_version == source_bar_version
            and current.refresh_status is RefreshStatus.FRESH
        ):
            self._latest_requested_versions.pop(key, None)
            return False
        await self.coordinator.start()
        refresh_key = RefreshKey(
            "indicators",
            key.market.value,
            key.code,
            key.period,
            key.adjustment,
        )

        async def operation() -> None:
            target_version = source_bar_version
            try:
                while True:
                    await self.refresh_bundle(
                        stock,
                        now,
                        key,
                        source_bar_version=target_version,
                    )
                    bar_state = await _run_repository_call(
                        self.repository.get_bar_series_state, key
                    )
                    latest_version = max(
                        target_version,
                        self._latest_requested_versions.get(key, target_version),
                        bar_state.bar_version if bar_state is not None else target_version,
                    )
                    if latest_version <= target_version:
                        return
                    target_version = latest_version
            finally:
                if self._latest_requested_versions.get(key, 0) <= target_version:
                    self._latest_requested_versions.pop(key, None)

        return await self.coordinator.submit(refresh_key, priority, operation)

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

    async def _get_stock_band(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str,
        repository_get,
        refresh,
        label: str,
    ):
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 {label} 周期：{period}")
        await self._ensure_period_bars(stock, now, period)
        calculation = await _run_repository_call(
            repository_get, stock.market, stock.code, period
        )
        if calculation is None or await self._indicator_is_stale(
            calculation, stock, now, market_open=market_open
        ):
            await refresh(stock, now, market_open=market_open, period=period)
            calculation = await _run_repository_call(
                repository_get, stock.market, stock.code, period
            )
        return calculation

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
        return
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("MACD 刷新时间必须包含时区")
        if period not in SUPPORTED_MACD_PERIODS:
            raise ValueError(f"不支持的 MACD 周期：{period}")
        market = stock.market
        code = stock.code
        lookback_days = MACD_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        latest_quote = await self._latest_quote(stock)
        bars = await _run_repository_call(
            self.repository.get_bars,
            market,
            code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        trading_days = await _run_repository_call(self.repository.list_trading_days)
        calculation = calculate_macd_series(
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=period,
        )
        await _run_repository_call(self.repository.upsert_macd, calculation)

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
        return
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("KDJ 刷新时间必须包含时区")
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 KDJ 周期：{period}")
        lookback_days = INDICATOR_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        latest_quote = await self._latest_quote(stock)
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        trading_days = await _run_repository_call(self.repository.list_trading_days)
        calculation = calculate_kdj_series(
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=period,
        )
        await _run_repository_call(self.repository.upsert_kdj, calculation)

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
        return
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("PSY 刷新时间必须包含时区")
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 PSY 周期：{period}")
        lookback_days = INDICATOR_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        latest_quote = await self._latest_quote(stock)
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        trading_days = await _run_repository_call(self.repository.list_trading_days)
        calculation = calculate_psy_series(
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=period,
        )
        await _run_repository_call(self.repository.upsert_psy, calculation)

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
        return
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("DMI 刷新时间必须包含时区")
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 DMI 周期：{period}")
        lookback_days = INDICATOR_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        latest_quote = await self._latest_quote(stock)
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        trading_days = await _run_repository_call(self.repository.list_trading_days)
        calculation = calculate_dmi_series(
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=period,
        )
        await _run_repository_call(self.repository.upsert_dmi, calculation)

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
        token = _MARKET_OPEN_OVERRIDE.set(market_open)
        try:
            await self.refresh_bundle(
                stock,
                now,
                key,
                source_bar_version=bar_state.bar_version,
            )
        finally:
            _MARKET_OPEN_OVERRIDE.reset(token)

    async def _refresh_stock_band(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
        period: str,
        calculate,
        repository_upsert,
        label: str,
    ) -> None:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError(f"{label} 刷新时间必须包含时区")
        if period not in SUPPORTED_INDICATOR_PERIODS:
            raise ValueError(f"不支持的 {label} 周期：{period}")
        lookback_days = BAND_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        latest_quote = await self._latest_quote(stock)
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        trading_days = await _run_repository_call(self.repository.list_trading_days)
        calculation = calculate(
            bars,
            latest_quote=latest_quote,
            trading_days=sorted(trading_days),
            now=now,
            market_open=market_open,
            period=period,
        )
        await _run_repository_call(repository_upsert, calculation)

    async def refresh_market_macd(self, now: datetime, *, market_open: bool) -> None:
        await self.refresh_market_indicators(now, market_open=market_open)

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
                token = _MARKET_OPEN_OVERRIDE.set(market_open)
                try:
                    await self.refresh_bundle(
                        stock,
                        now,
                        key,
                        source_bar_version=bar_state.bar_version,
                    )
                finally:
                    _MARKET_OPEN_OVERRIDE.reset(token)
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

    async def _ensure_period_bars(
        self,
        stock: Stock | StockQuoteRow,
        now: datetime,
        period: str,
    ) -> None:
        if self.bar_service is None:
            return
        adjustment = "none" if period == "1m" else "qfq"
        await self.bar_service.get_bars(
            stock.market,
            stock.code,
            period,
            INDICATOR_BAR_RANGE_BY_PERIOD[period],
            adjustment,
            now,
        )

    async def _latest_bar_fetch_failed(
        self,
        stock: Stock | StockQuoteRow,
        period: str,
    ) -> bool:
        latest_ingestion = getattr(self.bar_service, "latest_ingestion", None)
        if latest_ingestion is None:
            return False
        adjustment = "none" if period == "1m" else "qfq"
        audit = await latest_ingestion(stock.market, stock.code, period, adjustment)
        return bool(
            audit is not None
            and (audit.status == "failed" or audit.quality_status == "error")
        )

    async def _macd_is_stale(
        self,
        calculation: MacdCalculation,
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
    ) -> bool:
        if calculation.summary.market_time is None:
            return True
        if calculation.summary.quality.value == "insufficient":
            return True

        period = calculation.summary.period
        if (
            period == "1d"
            and now >= MACD_DIVERGENCE_ALGORITHM_VERSION
            and calculation.summary.calculated_at < MACD_DIVERGENCE_ALGORITHM_VERSION
        ):
            return True
        lookback_days = MACD_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        if bars:
            latest_bar = bars[-1]
            if latest_bar.bar_time > calculation.summary.market_time:
                return True
            if max(bar.acquired_at for bar in bars) > calculation.summary.calculated_at:
                return True

        latest_quote = await self._latest_quote(stock)
        return bool(
            period == "1d"
            and market_open
            and latest_quote is not None
            and latest_quote.captured_at > calculation.summary.calculated_at
        )

    async def _indicator_is_stale(
        self,
        calculation: (
            BbiBollCalculation
            | BollCalculation
            | DmiCalculation
            | KdjCalculation
            | PsyCalculation
        ),
        stock: Stock | StockQuoteRow,
        now: datetime,
        *,
        market_open: bool,
    ) -> bool:
        if calculation.summary.market_time is None:
            return True
        if calculation.summary.quality.value == "insufficient":
            return True
        if (
            isinstance(calculation, DmiCalculation)
            and now >= DMI_ALGORITHM_VERSION
            and calculation.summary.calculated_at < DMI_ALGORITHM_VERSION
        ):
            return True
        period = calculation.summary.period
        lookback_days = INDICATOR_LOOKBACK_DAYS_BY_PERIOD[period]
        adjustment = "none" if period == "1m" else "qfq"
        bars = await _run_repository_call(
            self.repository.get_bars,
            stock.market,
            stock.code,
            period,
            datetime.combine(
                now.date() - timedelta(days=lookback_days),
                time.min,
                tzinfo=SHANGHAI,
            ),
            datetime.combine(now.date(), time(23, 59, 59), tzinfo=SHANGHAI),
            adjustment,
        )
        if bars:
            latest_bar = bars[-1]
            if latest_bar.bar_time > calculation.summary.market_time:
                return True
            if max(bar.acquired_at for bar in bars) > calculation.summary.calculated_at:
                return True
        latest_quote = await self._latest_quote(stock)
        return bool(
            period == "1d"
            and market_open
            and latest_quote is not None
            and latest_quote.captured_at > calculation.summary.calculated_at
        )


def _with_kdj_quality(
    calculation: KdjCalculation,
    quality: KdjQuality,
) -> KdjCalculation:
    return replace(
        calculation,
        summary=replace(calculation.summary, quality=quality),
        points=tuple(replace(point, quality=quality) for point in calculation.points),
    )


def _with_psy_quality(
    calculation: PsyCalculation,
    quality: PsyQuality,
) -> PsyCalculation:
    return replace(
        calculation,
        summary=replace(calculation.summary, quality=quality),
        points=tuple(replace(point, quality=quality) for point in calculation.points),
    )


def _with_dmi_quality(
    calculation: DmiCalculation,
    quality: DmiQuality,
) -> DmiCalculation:
    return replace(
        calculation,
        summary=replace(calculation.summary, quality=quality),
        points=tuple(replace(point, quality=quality) for point in calculation.points),
    )
