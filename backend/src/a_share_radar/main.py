import asyncio
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from a_share_radar.api.routes import router
from a_share_radar.config import Settings
from a_share_radar.data_sources.akshare_source import AkshareSource
from a_share_radar.data_sources.fixture_source import FixtureSource
from a_share_radar.data_sources.protocol import MarketDataSource
from a_share_radar.domain.cache_state import RefreshPriority
from a_share_radar.domain.models import Bar, BarFetchBatch, Stock
from a_share_radar.services.bar_service import BarService, HistoryBootstrapper
from a_share_radar.services.detail_service import DetailService
from a_share_radar.services.indicator_service import IndicatorService
from a_share_radar.services.market_clock import MarketClock
from a_share_radar.services.refresh_coordinator import (
    ActiveSeriesRegistry,
    RefreshCoordinator,
    RefreshKey,
)
from a_share_radar.services.scheduler import create_scheduler, shutdown_scheduler
from a_share_radar.services.snapshot_collector import (
    ActiveSnapshotUpdater,
    SnapshotCollector,
)
from a_share_radar.storage.archive import archive_pending_snapshots
from a_share_radar.storage.database import Database
from a_share_radar.storage.repository import MarketRepository

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_STOCK_MASTER_MINIMUM_COUNT = 4000


async def _run_blocking_safely(function, *args, **kwargs):
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await worker
        raise


def _batch_bars(result: list[Bar] | BarFetchBatch) -> list[Bar]:
    return list(result.bars) if isinstance(result, BarFetchBatch) else result


def _validated_stock_master(
    stocks: list[Stock], minimum_expected_count: int
) -> list[Stock]:
    if len(stocks) < minimum_expected_count:
        raise RuntimeError(
            f"股票主数据数量异常：实际 {len(stocks)}，低于 {minimum_expected_count}"
        )
    return stocks


async def _persist_fixture_data(
    source: MarketDataSource, repository: MarketRepository
) -> tuple[set[date], datetime]:
    stocks = await source.fetch_stock_master()
    snapshots = await source.fetch_market_snapshot()
    if not snapshots:
        raise RuntimeError("固定数据源必须提供至少一条行情快照")
    fixture_now = max(snapshot.captured_at for snapshot in snapshots)
    if fixture_now.tzinfo is None or fixture_now.utcoffset() is None:
        raise RuntimeError("固定数据源的行情快照时间必须包含时区")
    fixture_date = fixture_now.astimezone(SHANGHAI).date()
    await _run_blocking_safely(repository.upsert_stocks, stocks)
    await _run_blocking_safely(
        repository.commit_snapshot_success,
        snapshots,
        started_at=fixture_now,
        source=snapshots[0].source,
        market_time=fixture_now,
        expected_row_count=len(snapshots),
        quality_status=(
            "ok"
            if all(snapshot.quality_status.value == "ok" for snapshot in snapshots)
            else "partial"
        ),
    )

    trading_days = await source.fetch_trading_days(
        fixture_date - timedelta(days=370), fixture_date
    )
    for stock in stocks:
        daily_bars = await source.fetch_daily_bars(
            stock.code,
            fixture_date - timedelta(days=370),
            fixture_date,
            "1d",
            "qfq",
        )
        minute_bars = await source.fetch_minute_bars(
            stock.code,
            datetime.combine(fixture_date, time(9, 30), tzinfo=SHANGHAI),
            datetime.combine(fixture_date, time(15, 0), tzinfo=SHANGHAI),
            "1m",
            "none",
        )
        await _run_blocking_safely(
            repository.upsert_bars,
            [*_batch_bars(daily_bars), *_batch_bars(minute_bars)],
        )
    return trading_days, fixture_now


def create_app(
    settings: Settings | None = None,
    source: MarketDataSource | None = None,
    database: Database | None = None,
    now_provider: Callable[[], datetime] | None = None,
) -> FastAPI:
    resolved_settings = settings or Settings()
    resolved_source = source or (
        FixtureSource()
        if resolved_settings.fixture_source
        else AkshareSource(
            provider_attempt_timeout_seconds=(
                resolved_settings.bar_provider_attempt_timeout_seconds
            ),
            provider_chain_timeout_seconds=(
                resolved_settings.bar_provider_chain_timeout_seconds
            ),
        )
    )
    fixture_now = getattr(resolved_source, "captured_at", None)

    def system_now() -> datetime:
        return datetime.now(SHANGHAI)

    fixture_clock = [fixture_now if isinstance(fixture_now, datetime) else None]
    if resolved_settings.fixture_source:

        def resolved_now_provider() -> datetime:
            return fixture_clock[0] or (now_provider or system_now)()

    else:
        resolved_now_provider = now_provider or system_now

    refresh_coordinator = RefreshCoordinator(worker_count=2)
    active_series_registry = ActiveSeriesRegistry()
    injected_repository = MarketRepository(database) if database is not None else None
    injected_bar_service = (
        BarService(
            resolved_source,
            injected_repository,
            resolved_settings.history_days,
            coordinator=refresh_coordinator,
            provider_timeout_seconds=resolved_settings.bar_source_timeout_seconds,
        )
        if injected_repository is not None
        else None
    )
    injected_indicator_service = (
        IndicatorService(
            injected_repository,
            injected_bar_service,
            coordinator=refresh_coordinator,
        )
        if injected_repository is not None
        else None
    )
    injected_detail_service = (
        DetailService(
            injected_repository,
            injected_bar_service,
            injected_indicator_service,
            active_series_registry,
        )
        if injected_repository is not None
        and injected_bar_service is not None
        and injected_indicator_service is not None
        else None
    )
    stock_master_minimum_count = (
        1
        if source is not None or resolved_settings.fixture_source
        else DEFAULT_STOCK_MASTER_MINIMUM_COUNT
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        resolved_database = database or Database(resolved_settings.database_path)
        scheduler = None
        initial_snapshot_task = None
        history_task = None
        bar_service = injected_bar_service
        indicator_service = injected_indicator_service
        detail_service = injected_detail_service
        try:
            repository = injected_repository or MarketRepository(resolved_database)
            bar_service = bar_service or BarService(
                resolved_source,
                repository,
                resolved_settings.history_days,
                coordinator=refresh_coordinator,
                provider_timeout_seconds=resolved_settings.bar_source_timeout_seconds,
            )
            indicator_service = indicator_service or IndicatorService(
                repository,
                bar_service,
                coordinator=refresh_coordinator,
            )
            detail_service = detail_service or DetailService(
                repository,
                bar_service,
                indicator_service,
                active_series_registry,
            )
            app.state.repository = repository
            app.state.refresh_coordinator = refresh_coordinator
            app.state.active_series_registry = active_series_registry
            app.state.bar_service = bar_service
            app.state.indicator_service = indicator_service
            app.state.detail_service = detail_service
            await refresh_coordinator.start()

            if resolved_settings.fixture_source:
                trading_days, persisted_fixture_now = await _persist_fixture_data(
                    resolved_source, repository
                )
                fixture_clock[0] = persisted_fixture_now
                fixture_market_clock = MarketClock(trading_days)
                app.state.clock = fixture_market_clock
                await indicator_service.refresh_market_indicators(
                    persisted_fixture_now,
                    market_open=fixture_market_clock.is_open(persisted_fixture_now),
                )
                yield
                return

            try:
                stocks = await resolved_source.fetch_stock_master()
                stocks = _validated_stock_master(stocks, stock_master_minimum_count)
            except Exception:
                logger.exception("加载股票主数据失败，继续使用本地已有数据")
            else:
                await _run_blocking_safely(repository.upsert_stocks, stocks)

            bootstrapper = HistoryBootstrapper(
                bar_service,
                repository,
                resolved_settings.history_request_delay_seconds,
                now_provider=resolved_now_provider,
            )

            today = resolved_now_provider().date()
            cached_trading_days = await _run_blocking_safely(
                repository.list_trading_days
            )
            try:
                trading_days = await resolved_source.fetch_trading_days(
                    today - timedelta(days=370), today + timedelta(days=370)
                )
                if not trading_days:
                    raise RuntimeError("上游交易日历为空")
            except Exception:
                logger.exception("加载交易日失败，继续使用本地交易日历")
                trading_days = cached_trading_days
            else:
                await _run_blocking_safely(
                    repository.replace_trading_days, trading_days
                )

            clock = MarketClock(trading_days)
            minimum_expected_count = (
                1 if source is not None or resolved_settings.fixture_source else 4000
            )
            collector = SnapshotCollector(
                resolved_source,
                repository,
                minimum_expected_count=minimum_expected_count,
                learn_unknown_stocks=not resolved_settings.fixture_source,
                after_commit=ActiveSnapshotUpdater(
                    repository,
                    active_series_registry,
                    indicator_service,
                ),
            )
            app.state.clock = clock
            app.state.collector = collector

            now = resolved_now_provider()
            data_status = await _run_blocking_safely(repository.data_status)
            expected_quote_count = max(
                minimum_expected_count, data_status.stock_count
            )

            async def collect_initial_snapshot_later(snapshot_at: datetime) -> None:
                try:
                    await collector.collect_once(snapshot_at)
                    await indicator_service.submit_market_indicator_batch(
                        snapshot_at,
                        market_open=clock.is_open(snapshot_at),
                    )
                except Exception:
                    logger.exception("首次全市场行情采集失败，继续使用本地已有数据")

            if clock.is_open(now) or (
                clock.trading_days
                and data_status.latest_quote_count < expected_quote_count
            ):
                await refresh_coordinator.submit(
                    RefreshKey("market-snapshot", "ALL", "ALL", "quote", "none"),
                    RefreshPriority.MARKET_SNAPSHOT,
                    lambda: collect_initial_snapshot_later(now),
                )
                initial_snapshot_task = asyncio.create_task(
                    refresh_coordinator.join(),
                    name="initial-market-refresh-waiter",
                )
                app.state.initial_snapshot_task = initial_snapshot_task
            else:
                await refresh_coordinator.submit(
                    RefreshKey("market-indicators", "ALL", "ALL", "1d", "qfq"),
                    RefreshPriority.MARKET_INDICATOR,
                    lambda: indicator_service.submit_market_indicator_batch(
                        now,
                        market_open=False,
                    ),
                )

            async def bootstrap_history_later() -> None:
                run_batch = getattr(bootstrapper, "run_batch", None)
                if run_batch is None:
                    await bootstrapper.run()
                    return
                await run_batch(
                    market_open=lambda: clock.is_open(resolved_now_provider())
                )

            if not clock.is_open(now):
                await refresh_coordinator.submit(
                    RefreshKey("history-backfill", "ALL", "ALL", "1d", "qfq"),
                    RefreshPriority.HISTORY_BACKFILL,
                    bootstrap_history_later,
                )
                history_task = asyncio.create_task(
                    refresh_coordinator.join(),
                    name="initial-history-refresh-waiter",
                )
                app.state.history_task = history_task

            async def archive_at(at: datetime) -> None:
                failures = await _run_blocking_safely(
                    archive_pending_snapshots,
                    repository,
                    resolved_settings.data_dir,
                    at,
                )
                for trade_date, error in failures.items():
                    logger.error("归档 %s 失败，保留热数据等待重试：%s", trade_date, error)

            await archive_at(resolved_now_provider())

            async def archive_later() -> None:
                await archive_at(resolved_now_provider())

            async def maintenance_later() -> None:
                now = resolved_now_provider()
                try:
                    refreshed_stocks = await resolved_source.fetch_stock_master()
                    refreshed_stocks = _validated_stock_master(
                        refreshed_stocks, stock_master_minimum_count
                    )
                except Exception:
                    logger.exception("刷新股票主数据失败，继续使用本地已有数据")
                else:
                    await _run_blocking_safely(
                        repository.upsert_stocks, refreshed_stocks
                    )

                try:
                    refreshed_days = await resolved_source.fetch_trading_days(
                        now.date() - timedelta(days=370),
                        now.date() + timedelta(days=370),
                    )
                    if not refreshed_days:
                        raise RuntimeError("上游交易日历为空")
                except Exception:
                    logger.exception("刷新交易日历失败，继续使用最近有效值")
                else:
                    await _run_blocking_safely(
                        repository.replace_trading_days, refreshed_days
                    )
                    clock.replace_trading_days(refreshed_days)

                await archive_at(now)

            async def daily_history_later() -> None:
                await bootstrap_history_later()

            async def market_indicators_later(at: datetime) -> None:
                await indicator_service.submit_market_indicator_batch(
                    at,
                    market_open=clock.is_open(at),
                )

            scheduler = create_scheduler(
                clock,
                collector,
                archive_later,
                maintenance_later,
                daily_history_later,
                market_indicators_later,
                coordinator=refresh_coordinator,
            )
            app.state.scheduler = scheduler
            scheduler.start()
            yield
        finally:
            try:
                if scheduler is not None and scheduler.running:
                    await shutdown_scheduler(scheduler)
            finally:
                try:
                    if indicator_service is not None:
                        await indicator_service.close()
                finally:
                    try:
                        await refresh_coordinator.close()
                    finally:
                        try:
                            waiters = [
                                task
                                for task in (initial_snapshot_task, history_task)
                                if task is not None
                            ]
                            if waiters:
                                await asyncio.gather(*waiters, return_exceptions=True)
                        finally:
                            if database is None:
                                try:
                                    if bar_service is not None:
                                        await bar_service.close()
                                finally:
                                    resolved_database.close()
                            elif bar_service is not None:
                                await bar_service.close()

    app = FastAPI(title="A 股雷达", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            f"http://127.0.0.1:{resolved_settings.frontend_port}",
            f"http://localhost:{resolved_settings.frontend_port}",
        ],
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Content-Type"],
    )
    app.state.settings = resolved_settings
    app.state.repository = injected_repository
    app.state.refresh_coordinator = refresh_coordinator
    app.state.active_series_registry = active_series_registry
    app.state.bar_service = injected_bar_service
    app.state.source = resolved_source
    app.state.clock = None
    app.state.scheduler = None
    app.state.initial_snapshot_task = None
    app.state.history_task = None
    app.state.indicator_task = None
    app.state.indicator_service = injected_indicator_service
    app.state.detail_service = injected_detail_service
    app.state.now_provider = resolved_now_provider

    @app.exception_handler(RequestValidationError)
    async def request_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "location": list(error["loc"]),
                "message": (
                    "缺少必填参数" if error["type"] == "missing" else "参数值不合法"
                ),
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"detail": "请求参数校验失败", "errors": errors},
        )

    @app.exception_handler(Exception)
    async def internal_server_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("HTTP 请求处理失败", exc_info=exc)
        return JSONResponse(status_code=500, content={"detail": "系统内部错误"})

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(router)
    return app


app = create_app()
