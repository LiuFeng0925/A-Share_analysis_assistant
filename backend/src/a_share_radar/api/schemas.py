from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from a_share_radar.domain.cache_state import RefreshStatus
from a_share_radar.domain.models import Market, QualityStatus

MacdDivergenceLabel = Literal[
    "bottom_forming",
    "bottom_confirmed",
    "top_forming",
    "top_confirmed",
]


class AttributeModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MarketSummaryResponse(AttributeModel):
    total: int
    rising: int
    falling: int
    flat: int
    amount: float
    market_status: Literal["open", "closed"]
    last_updated_at: AwareDatetime | None
    stale: bool


class StockQuoteResponse(AttributeModel):
    market: Market
    code: str
    name: str
    latest_price: float | None
    change_percent: float | None
    change_amount: float | None
    open_price: float | None
    high_price: float | None
    low_price: float | None
    previous_close: float | None
    volume: int | None
    amount: float | None
    turnover_rate: float | None
    total_market_cap: float | None
    captured_at: AwareDatetime | None
    quality_status: QualityStatus | None
    macd_signal_type: str | None = None
    macd_signal_date: date | None = None
    macd_recent_signal_days: int | None = None
    macd_signal_label: str | None = None
    macd_zero_axis: str | None = None
    macd_quality: str | None = None
    kdj_signal_type: str | None = None
    kdj_signal_time: AwareDatetime | None = None
    kdj_recent_signal_days: int | None = None
    kdj_signal_label: str | None = None
    kdj_signal_zone: str | None = None
    kdj_current_zone: str | None = None
    kdj_quality: str | None = None
    psy_value: float | None = None
    psy_zone: str | None = None
    psy_signal_type: str | None = None
    psy_signal_time: AwareDatetime | None = None
    psy_recent_signal_days: int | None = None
    psy_signal_label: str | None = None
    psy_quality: str | None = None
    macd_divergence_labels: list[MacdDivergenceLabel] = Field(default_factory=list)
    boll_position: str | None = None
    boll_volatility: str | None = None
    boll_run_state: str | None = None
    boll_quality: str | None = None
    boll_tags: list[str] = Field(default_factory=list)
    bbiboll_position: str | None = None
    bbiboll_volatility: str | None = None
    bbiboll_run_state: str | None = None
    bbiboll_middle_direction: str | None = None
    bbiboll_structure: str | None = None
    bbiboll_quality: str | None = None
    bbiboll_tags: list[str] = Field(default_factory=list)


class StockPageResponse(AttributeModel):
    items: list[StockQuoteResponse]
    total: int
    page: int
    page_size: int


class BarResponse(AttributeModel):
    bar_time: AwareDatetime
    acquired_at: AwareDatetime
    open_price: float
    high_price: float
    low_price: float
    close_price: float
    volume: int
    amount: float
    is_complete: bool
    quality_status: QualityStatus


class BarSeriesResponse(AttributeModel):
    market: Market
    code: str
    period: str
    range: str
    adjustment: str
    source: str | None
    last_updated_at: AwareDatetime | None
    fetch_quality_status: QualityStatus | None
    last_fetch_at: AwareDatetime | None
    fetch_raw_row_count: int | None
    fetch_valid_row_count: int | None
    fetch_invalid_row_count: int | None
    items: list[BarResponse]


class MacdPointResponse(AttributeModel):
    bar_time: AwareDatetime
    diff: float | None
    dea: float | None
    histogram: float | None
    signal_type: str
    zero_axis: str
    is_intraday: bool
    quality: str


class MacdSummaryResponse(AttributeModel):
    calculated_at: AwareDatetime
    market_time: AwareDatetime | None
    diff: float | None
    dea: float | None
    histogram: float | None
    signal_type: str
    signal_date: date | None
    recent_signal_days: int | None
    recent_signal_label: str
    zero_axis: str
    status: str
    is_intraday: bool
    quality: str


class MacdDivergenceResponse(AttributeModel):
    direction: Literal["bottom", "top"]
    status: Literal["forming", "confirmed"]
    anchor_one_time: AwareDatetime
    anchor_one_price: float
    anchor_one_diff: float
    anchor_two_time: AwareDatetime
    anchor_two_price: float
    anchor_two_diff: float
    pivot_time: AwareDatetime
    pivot_price: float
    pivot_diff: float
    detected_at: AwareDatetime
    updated_at: AwareDatetime
    calculated_at: AwareDatetime
    quality: Literal["ok", "partial", "insufficient", "error"]
    confirmed_at: AwareDatetime | None
    corresponding_signal: Literal["none", "golden_cross", "death_cross"]
    corresponding_signal_time: AwareDatetime | None
    recent_days: int


class MacdIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: MacdSummaryResponse
    items: list[MacdPointResponse]
    divergences: list[MacdDivergenceResponse]


class KdjPointResponse(AttributeModel):
    bar_time: AwareDatetime
    k_value: float | None
    d_value: float | None
    j_value: float | None
    signal_type: str
    signal_zone: str
    current_zone: str
    is_intraday: bool
    quality: str


class KdjSummaryResponse(AttributeModel):
    calculated_at: AwareDatetime
    market_time: AwareDatetime | None
    k_value: float | None
    d_value: float | None
    j_value: float | None
    current_zone: str
    signal_type: str
    signal_time: AwareDatetime | None
    signal_zone: str
    recent_signal_days: int | None
    recent_signal_label: str
    status: str
    is_intraday: bool
    quality: str


class KdjIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: KdjSummaryResponse
    items: list[KdjPointResponse]


class PsyPointResponse(AttributeModel):
    bar_time: AwareDatetime
    value: float | None
    ma_value: float | None
    zone: str
    signal_type: str
    ma_signal_type: str
    is_intraday: bool
    quality: str


class PsySummaryResponse(AttributeModel):
    calculated_at: AwareDatetime
    market_time: AwareDatetime | None
    value: float | None
    ma_value: float | None
    zone: str
    signal_type: str
    ma_signal_type: str
    signal_time: AwareDatetime | None
    recent_signal_days: int | None
    recent_signal_label: str
    status: str
    is_intraday: bool
    quality: str


class PsyIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: PsySummaryResponse
    items: list[PsyPointResponse]


class DmiPointResponse(AttributeModel):
    bar_time: AwareDatetime
    pdi: float | None
    mdi: float | None
    adx: float | None
    adxr: float | None
    is_intraday: bool
    quality: str


class DmiSummaryResponse(AttributeModel):
    calculated_at: AwareDatetime
    market_time: AwareDatetime | None
    pdi: float | None
    mdi: float | None
    adx: float | None
    adxr: float | None
    status: str
    is_intraday: bool
    quality: str


class DmiIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: DmiSummaryResponse
    items: list[DmiPointResponse]


class BandPointResponse(AttributeModel):
    bar_time: AwareDatetime
    middle: float
    upper: float
    lower: float
    bandwidth: float | None
    percent_b: float
    position: str
    volatility: str
    run_state: str
    is_intraday: bool
    quality: str


class BandTagResponse(AttributeModel):
    tag_type: str
    tag_time: AwareDatetime
    is_intraday: bool
    recent_days: int | None
    quality: str


class BollSummaryResponse(AttributeModel):
    calculated_at: AwareDatetime
    market_time: AwareDatetime | None
    middle: float | None
    upper: float | None
    lower: float | None
    bandwidth: float | None
    percent_b: float | None
    position: str
    volatility: str
    run_state: str
    status: str
    is_intraday: bool
    quality: str


class BollIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: BollSummaryResponse
    items: list[BandPointResponse]
    tags: list[BandTagResponse]


class BbiBollPointResponse(BandPointResponse):
    middle_direction: str
    structure: str


class BbiBollSummaryResponse(BollSummaryResponse):
    middle_direction: str
    structure: str


class BbiBollIndicatorResponse(AttributeModel):
    market: Market
    code: str
    period: str
    summary: BbiBollSummaryResponse
    items: list[BbiBollPointResponse]
    tags: list[BandTagResponse]


class IndicatorBundleResponse(AttributeModel):
    macd: MacdIndicatorResponse | None
    kdj: KdjIndicatorResponse | None
    boll: BollIndicatorResponse | None
    bbiboll: BbiBollIndicatorResponse | None
    psy: PsyIndicatorResponse | None
    dmi: DmiIndicatorResponse | None


class DetailVersionsResponse(AttributeModel):
    quote: str | None
    bar: int
    indicator: int
    indicator_source_bar: int


class DetailRefreshStatusResponse(AttributeModel):
    bars: RefreshStatus
    indicators: RefreshStatus


class StockDetailSnapshotResponse(AttributeModel):
    stock: StockQuoteResponse
    bars: BarSeriesResponse
    indicators: IndicatorBundleResponse
    versions: DetailVersionsResponse
    status: DetailRefreshStatusResponse


class DetailBarUpdateResponse(AttributeModel):
    replace_all: bool
    upsert: list[BarResponse]


class StockDetailUpdateResponse(AttributeModel):
    stock: StockQuoteResponse | None
    bars: DetailBarUpdateResponse | None
    indicators: IndicatorBundleResponse | None
    versions: DetailVersionsResponse
    status: DetailRefreshStatusResponse


class DataStatusResponse(AttributeModel):
    stock_count: int
    latest_quote_count: int
    snapshot_count: int
    bar_count: int
    latest_captured_at: AwareDatetime | None
    latest_success_at: AwareDatetime | None
    latest_failure_at: AwareDatetime | None
    latest_market_time: AwareDatetime | None
    snapshot_expected_count: int | None
    snapshot_actual_count: int | None
    snapshot_coverage_ratio: float | None
    snapshot_quality_status: str | None
