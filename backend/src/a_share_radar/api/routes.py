import asyncio
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from a_share_radar.api.schemas import (
    BarResponse,
    BarSeriesResponse,
    BbiBollIndicatorResponse,
    BollIndicatorResponse,
    DataStatusResponse,
    DetailBarUpdateResponse,
    DetailRefreshStatusResponse,
    DetailVersionsResponse,
    DmiIndicatorResponse,
    IndicatorBundleResponse,
    KdjIndicatorResponse,
    MacdIndicatorResponse,
    MarketSummaryResponse,
    PsyIndicatorResponse,
    StockDetailSnapshotResponse,
    StockDetailUpdateResponse,
    StockPageResponse,
    StockQuoteResponse,
)
from a_share_radar.domain.models import Market, QualityStatus
from a_share_radar.services.bar_service import (
    BarQueryValidationError,
    BarStockNotFoundError,
)
from a_share_radar.services.detail_service import (
    DetailQueryValidationError,
    DetailSnapshot,
    DetailStockNotFoundError,
    DetailUpdate,
)
from a_share_radar.services.indicator_service import IndicatorBundle

router = APIRouter(prefix="/api")
SortField = Literal[
    "code",
    "latest_price",
    "change_percent",
    "amount",
    "turnover_rate",
    "total_market_cap",
]
SortOrder = Literal["asc", "desc"]
Period = Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1mo"]
Range = Literal["today", "5d", "60d", "6mo", "ytd", "1y", "5y", "all"]
Adjustment = Literal["none", "qfq", "hfq"]
MacdSignalQuery = Literal["golden_cross", "death_cross"]
MacdZeroAxisQuery = Literal["above", "below"]
MacdRecentWindowQuery = Literal["today", "3d", "5d"]
KdjSignalQuery = Literal["golden_cross", "death_cross"]
KdjSignalZoneQuery = Literal["low", "middle", "high"]
KdjRecentWindowQuery = Literal["today", "3d", "5d"]
PsyFilterQuery = Literal["above_75", "below_25", "cross_up_50", "cross_down_50"]
PsyRecentWindowQuery = Literal["today", "3d", "5d"]
BandRecentWindowQuery = Literal["today", "3d", "5d"]
BandPositionQuery = Literal[
    "above_upper", "middle_to_upper", "lower_to_middle", "below_lower"
]
BollTagQuery = Literal[
    "low_squeeze",
    "extreme_squeeze",
    "upward_expansion",
    "downward_expansion",
    "upper_breakout",
    "lower_breakdown",
    "upper_reentry",
    "lower_reclaim",
    "walk_upper",
    "walk_lower",
]
BbiBollPatternQuery = Literal[
    "squeeze_bullish_above",
    "squeeze_bearish_below",
    "uptrend_upper_breakout",
    "downtrend_lower_breakdown",
    "uptrend_upper_reentry",
    "downtrend_lower_reclaim",
    "continue_above_upper",
    "continue_below_lower",
]
BbiStructureQuery = Literal[
    "bullish", "bearish", "rising_below", "falling_above", "unclear"
]
MacdDivergenceRecentWindowQuery = Literal["today", "3d", "5d", "10d", "20d"]
MacdDivergenceQuery = Literal[
    "bottom_forming",
    "bottom_confirmed",
    "top_forming",
    "top_confirmed",
]
MacdDivergenceCrossQuery = Literal["present", "absent"]
IndicatorPeriod = Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1mo"]
DetailIntent = Literal["active", "prefetch"]


def request_now(request: Request) -> datetime:
    return request.app.state.now_provider()


def _indicator_bundle_response(
    market: Market,
    code: str,
    period: str,
    bundle: IndicatorBundle | None,
) -> IndicatorBundleResponse:
    if bundle is None:
        return IndicatorBundleResponse(
            macd=None,
            kdj=None,
            boll=None,
            bbiboll=None,
            psy=None,
            dmi=None,
        )
    return IndicatorBundleResponse(
        macd=(
            MacdIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.macd.summary,
                items=list(bundle.macd.points),
                divergences=(
                    [event for event in bundle.macd.divergences if event.is_valid]
                    if period == "1d"
                    else []
                ),
            )
            if bundle.macd is not None
            else None
        ),
        kdj=(
            KdjIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.kdj.summary,
                items=list(bundle.kdj.points),
            )
            if bundle.kdj is not None
            else None
        ),
        boll=(
            BollIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.boll.summary,
                items=list(bundle.boll.points),
                tags=list(bundle.boll.tags),
            )
            if bundle.boll is not None
            else None
        ),
        bbiboll=(
            BbiBollIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.bbiboll.summary,
                items=list(bundle.bbiboll.points),
                tags=list(bundle.bbiboll.tags),
            )
            if bundle.bbiboll is not None
            else None
        ),
        psy=(
            PsyIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.psy.summary,
                items=list(bundle.psy.points),
            )
            if bundle.psy is not None
            else None
        ),
        dmi=(
            DmiIndicatorResponse(
                market=market,
                code=code,
                period=period,
                summary=bundle.dmi.summary,
                items=list(bundle.dmi.points),
            )
            if bundle.dmi is not None
            else None
        ),
    )


def _detail_snapshot_response(snapshot: DetailSnapshot) -> StockDetailSnapshotResponse:
    market = snapshot.stock.market
    code = snapshot.stock.code
    period = snapshot.bars.period
    return StockDetailSnapshotResponse(
        stock=StockQuoteResponse.model_validate(snapshot.stock),
        bars=BarSeriesResponse.model_validate(snapshot.bars),
        indicators=_indicator_bundle_response(
            market, code, period, snapshot.indicators
        ),
        versions=DetailVersionsResponse.model_validate(snapshot.versions),
        status=DetailRefreshStatusResponse.model_validate(snapshot.status),
    )


def _detail_update_response(
    market: Market,
    code: str,
    period: str,
    update: DetailUpdate,
) -> StockDetailUpdateResponse:
    return StockDetailUpdateResponse(
        stock=(
            StockQuoteResponse.model_validate(update.stock)
            if update.stock is not None
            else None
        ),
        bars=(
            DetailBarUpdateResponse(
                replace_all=update.bars.replace_all,
                upsert=[BarResponse.model_validate(bar) for bar in update.bars.upsert],
            )
            if update.bars is not None
            else None
        ),
        indicators=(
            _indicator_bundle_response(market, code, period, update.indicators)
            if update.indicators is not None
            else None
        ),
        versions=DetailVersionsResponse.model_validate(update.versions),
        status=DetailRefreshStatusResponse.model_validate(update.status),
    )


@router.get("/market/summary", response_model=MarketSummaryResponse)
def market_summary(request: Request):
    now = request_now(request)
    summary = request.app.state.repository.market_summary(
        request.app.state.settings.stale_after_seconds, now
    )
    clock = getattr(request.app.state, "clock", None)
    if clock is not None:
        summary = replace(
            summary, market_status="open" if clock.is_open(now) else "closed"
        )
    return summary


@router.get("/market/stocks", response_model=StockPageResponse)
def stock_list(
    request: Request,
    query: str | None = None,
    market: Market | None = None,
    sort_by: SortField = "code",
    sort_order: SortOrder = "asc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=10, le=200)] = 50,
    macd_signal: MacdSignalQuery | None = None,
    macd_zero_axis: MacdZeroAxisQuery | None = None,
    macd_recent_window: MacdRecentWindowQuery | None = None,
    kdj_signal: KdjSignalQuery | None = None,
    kdj_signal_zone: KdjSignalZoneQuery | None = None,
    kdj_recent_window: KdjRecentWindowQuery | None = None,
    psy_filter: PsyFilterQuery | None = None,
    psy_recent_window: PsyRecentWindowQuery | None = None,
    macd_divergences: Annotated[list[MacdDivergenceQuery] | None, Query()] = None,
    macd_divergence_cross: MacdDivergenceCrossQuery | None = None,
    macd_divergence_recent_window: MacdDivergenceRecentWindowQuery | None = None,
    boll_tags: Annotated[list[BollTagQuery] | None, Query()] = None,
    boll_position: BandPositionQuery | None = None,
    boll_recent_window: BandRecentWindowQuery | None = None,
    bbiboll_patterns: Annotated[list[BbiBollPatternQuery] | None, Query()] = None,
    bbiboll_structure: BbiStructureQuery | None = None,
    bbiboll_recent_window: BandRecentWindowQuery | None = None,
):
    return request.app.state.repository.list_stocks(
        query,
        market,
        sort_by,
        sort_order,
        page,
        page_size,
        macd_signal=macd_signal,
        macd_zero_axis=macd_zero_axis,
        macd_recent_window=macd_recent_window,
        kdj_signal=kdj_signal,
        kdj_signal_zone=kdj_signal_zone,
        kdj_recent_window=kdj_recent_window,
        psy_filter=psy_filter,
        psy_recent_window=psy_recent_window,
        macd_divergences=macd_divergences,
        macd_divergence_cross=macd_divergence_cross,
        macd_divergence_recent_window=macd_divergence_recent_window,
        boll_tags=boll_tags,
        boll_position=boll_position,
        boll_recent_window=boll_recent_window,
        bbiboll_patterns=bbiboll_patterns,
        bbiboll_structure=bbiboll_structure,
        bbiboll_recent_window=bbiboll_recent_window,
    )


@router.get("/stocks/{market}/{code}", response_model=StockQuoteResponse)
def stock_detail(request: Request, market: Market, code: str):
    stock = request.app.state.repository.get_stock(market, code)
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    return stock


@router.get(
    "/stocks/{market}/{code}/indicators/macd",
    response_model=MacdIndicatorResponse,
)
async def stock_macd_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    stock = await asyncio.to_thread(
        request.app.state.repository.get_stock, market, code
    )
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    indicator_service = getattr(request.app.state, "indicator_service", None)
    at = request_now(request)
    clock = getattr(request.app.state, "clock", None)
    market_open = bool(clock is not None and clock.is_open(at))
    if indicator_service is not None and hasattr(indicator_service, "get_stock_macd"):
        calculation = await indicator_service.get_stock_macd(
            stock,
            at,
            market_open=market_open,
            period=period,
        )
    else:
        calculation = await asyncio.to_thread(
            request.app.state.repository.get_macd, market, code, period
        )
    if calculation is None:
        raise HTTPException(status_code=404, detail="指标正在准备")
    return MacdIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
        divergences=(
            [event for event in calculation.divergences if event.is_valid]
            if period == "1d"
            else []
        ),
    )


@router.get(
    "/stocks/{market}/{code}/indicators/kdj",
    response_model=KdjIndicatorResponse,
)
async def stock_kdj_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    stock = await asyncio.to_thread(
        request.app.state.repository.get_stock, market, code
    )
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    indicator_service = getattr(request.app.state, "indicator_service", None)
    at = request_now(request)
    clock = getattr(request.app.state, "clock", None)
    market_open = bool(clock is not None and clock.is_open(at))
    if indicator_service is not None and hasattr(indicator_service, "get_stock_kdj"):
        calculation = await indicator_service.get_stock_kdj(
            stock,
            at,
            market_open=market_open,
            period=period,
        )
    else:
        calculation = await asyncio.to_thread(
            request.app.state.repository.get_kdj, market, code, period
        )
    if calculation is None:
        raise HTTPException(status_code=404, detail="指标正在准备")
    return KdjIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
    )


@router.get(
    "/stocks/{market}/{code}/indicators/psy",
    response_model=PsyIndicatorResponse,
)
async def stock_psy_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    stock = await asyncio.to_thread(
        request.app.state.repository.get_stock, market, code
    )
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    indicator_service = getattr(request.app.state, "indicator_service", None)
    at = request_now(request)
    clock = getattr(request.app.state, "clock", None)
    market_open = bool(clock is not None and clock.is_open(at))
    if indicator_service is not None and hasattr(indicator_service, "get_stock_psy"):
        calculation = await indicator_service.get_stock_psy(
            stock,
            at,
            market_open=market_open,
            period=period,
        )
    else:
        calculation = await asyncio.to_thread(
            request.app.state.repository.get_psy, market, code, period
        )
    if calculation is None:
        raise HTTPException(status_code=404, detail="指标正在准备")
    return PsyIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
    )


@router.get(
    "/stocks/{market}/{code}/indicators/dmi",
    response_model=DmiIndicatorResponse,
)
async def stock_dmi_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    stock = await asyncio.to_thread(
        request.app.state.repository.get_stock, market, code
    )
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    indicator_service = getattr(request.app.state, "indicator_service", None)
    at = request_now(request)
    clock = getattr(request.app.state, "clock", None)
    market_open = bool(clock is not None and clock.is_open(at))
    if indicator_service is not None and hasattr(indicator_service, "get_stock_dmi"):
        calculation = await indicator_service.get_stock_dmi(
            stock,
            at,
            market_open=market_open,
            period=period,
        )
    else:
        calculation = await asyncio.to_thread(
            request.app.state.repository.get_dmi, market, code, period
        )
    if calculation is None:
        raise HTTPException(status_code=404, detail="指标正在准备")
    return DmiIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
    )


async def _stock_band_calculation(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod,
    indicator_name: Literal["boll", "bbiboll"],
):
    stock = await asyncio.to_thread(request.app.state.repository.get_stock, market, code)
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    indicator_service = getattr(request.app.state, "indicator_service", None)
    at = request_now(request)
    clock = getattr(request.app.state, "clock", None)
    market_open = bool(clock is not None and clock.is_open(at))
    get_method = getattr(indicator_service, f"get_stock_{indicator_name}", None)
    if get_method is not None:
        calculation = await get_method(stock, at, market_open=market_open, period=period)
    else:
        repository_get = getattr(request.app.state.repository, f"get_{indicator_name}")
        calculation = await asyncio.to_thread(repository_get, market, code, period)
    if calculation is None:
        raise HTTPException(status_code=404, detail="指标正在准备")
    return calculation


@router.get(
    "/stocks/{market}/{code}/indicators/boll",
    response_model=BollIndicatorResponse,
)
async def stock_boll_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    calculation = await _stock_band_calculation(
        request, market, code, period, "boll"
    )
    return BollIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
        tags=list(calculation.tags),
    )


@router.get(
    "/stocks/{market}/{code}/indicators/bbiboll",
    response_model=BbiBollIndicatorResponse,
)
async def stock_bbiboll_indicator(
    request: Request,
    market: Market,
    code: str,
    period: IndicatorPeriod = "1d",
):
    calculation = await _stock_band_calculation(
        request, market, code, period, "bbiboll"
    )
    return BbiBollIndicatorResponse(
        market=market,
        code=code,
        period=period,
        summary=calculation.summary,
        items=list(calculation.points),
        tags=list(calculation.tags),
    )


@router.get(
    "/stocks/{market}/{code}/detail",
    response_model=StockDetailSnapshotResponse,
)
async def stock_detail_snapshot(
    request: Request,
    market: Market,
    code: str,
    period: Period,
    range_name: Annotated[Range, Query(alias="range")],
    adjustment: Adjustment | None = None,
    intent: DetailIntent = "active",
):
    resolved_adjustment: Adjustment = (
        adjustment if adjustment is not None else "none" if period == "1m" else "qfq"
    )
    try:
        snapshot = await request.app.state.detail_service.get_snapshot(
            market,
            code,
            period,
            range_name,
            resolved_adjustment,
            request_now(request),
            intent=intent,
        )
    except DetailQueryValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except DetailStockNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _detail_snapshot_response(snapshot)


@router.get(
    "/stocks/{market}/{code}/detail/updates",
    response_model=StockDetailUpdateResponse,
)
async def stock_detail_updates(
    request: Request,
    market: Market,
    code: str,
    period: Period,
    range_name: Annotated[Range, Query(alias="range")],
    bar_version: Annotated[int, Query(ge=0)],
    indicator_version: Annotated[int, Query(ge=0)],
    adjustment: Adjustment | None = None,
    quote_version: str | None = None,
):
    resolved_adjustment: Adjustment = (
        adjustment if adjustment is not None else "none" if period == "1m" else "qfq"
    )
    try:
        update = await request.app.state.detail_service.get_updates(
            market,
            code,
            period,
            range_name,
            resolved_adjustment,
            request_now(request),
            quote_version=quote_version,
            bar_version=bar_version,
            indicator_version=indicator_version,
        )
    except DetailQueryValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except DetailStockNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _detail_update_response(market, code, period, update)


@router.get("/stocks/{market}/{code}/bars", response_model=BarSeriesResponse)
async def stock_bars(
    request: Request,
    market: Market,
    code: str,
    period: Period,
    range_name: Annotated[Range, Query(alias="range")],
    adjustment: Adjustment | None = None,
):
    stock = await asyncio.to_thread(
        request.app.state.repository.get_stock, market, code
    )
    if stock is None:
        raise HTTPException(status_code=404, detail="未找到该股票")
    if adjustment is None:
        resolved_adjustment: Adjustment = "none" if period == "1m" else "qfq"
    else:
        resolved_adjustment = adjustment
    try:
        cached = await request.app.state.bar_service.read_cached_bars(
            market,
            code,
            period,
            range_name,
            resolved_adjustment,
            request_now(request),
        )
        bars = list(cached.bars)
    except BarQueryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BarStockNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    ingestion = await request.app.state.bar_service.latest_ingestion(
        market, code, period, resolved_adjustment
    )
    return BarSeriesResponse(
        market=market,
        code=code,
        period=period,
        range=range_name,
        adjustment=resolved_adjustment,
        source=bars[-1].source if bars else ingestion.source if ingestion else None,
        last_updated_at=bars[-1].acquired_at if bars else None,
        fetch_quality_status=(
            QualityStatus(ingestion.quality_status) if ingestion else None
        ),
        last_fetch_at=ingestion.acquired_at if ingestion else None,
        fetch_raw_row_count=ingestion.raw_row_count if ingestion else None,
        fetch_valid_row_count=ingestion.valid_row_count if ingestion else None,
        fetch_invalid_row_count=ingestion.invalid_row_count if ingestion else None,
        items=[BarResponse.model_validate(bar) for bar in bars],
    )


@router.get("/system/data-status", response_model=DataStatusResponse)
def data_status(request: Request):
    return request.app.state.repository.data_status()
