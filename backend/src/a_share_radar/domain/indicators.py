from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from a_share_radar.domain.models import Market


class MacdSignal(StrEnum):
    NONE = "none"
    GOLDEN_CROSS = "golden_cross"
    DEATH_CROSS = "death_cross"


class ZeroAxisPosition(StrEnum):
    ABOVE = "above"
    BELOW = "below"
    UNKNOWN = "unknown"


class MacdQuality(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    ERROR = "error"


class KdjSignal(StrEnum):
    NONE = "none"
    GOLDEN_CROSS = "golden_cross"
    DEATH_CROSS = "death_cross"


class KdjZone(StrEnum):
    OVERSOLD = "oversold"
    NEUTRAL = "neutral"
    OVERBOUGHT = "overbought"
    UNKNOWN = "unknown"


class KdjSignalZone(StrEnum):
    LOW = "low"
    MIDDLE = "middle"
    HIGH = "high"
    UNKNOWN = "unknown"


class KdjQuality(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    ERROR = "error"


class PsySignal(StrEnum):
    NONE = "none"
    ABOVE_75 = "above_75"
    BELOW_25 = "below_25"
    CROSS_UP_50 = "cross_up_50"
    CROSS_DOWN_50 = "cross_down_50"


class PsyMaSignal(StrEnum):
    NONE = "none"
    GOLDEN_CROSS = "golden_cross"
    DEATH_CROSS = "death_cross"


class PsyZone(StrEnum):
    ABOVE_75 = "above_75"
    BELOW_25 = "below_25"
    NEUTRAL = "neutral"
    UNKNOWN = "unknown"


class PsyQuality(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    ERROR = "error"


class DmiQuality(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    ERROR = "error"


class BandQuality(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    ERROR = "error"


class BandPosition(StrEnum):
    ABOVE_UPPER = "above_upper"
    MIDDLE_TO_UPPER = "middle_to_upper"
    LOWER_TO_MIDDLE = "lower_to_middle"
    BELOW_LOWER = "below_lower"
    UNKNOWN = "unknown"


class BandVolatility(StrEnum):
    NORMAL = "normal"
    LOW_SQUEEZE = "low_squeeze"
    EXTREME_SQUEEZE = "extreme_squeeze"
    UPWARD_EXPANSION = "upward_expansion"
    DOWNWARD_EXPANSION = "downward_expansion"
    UNKNOWN = "unknown"


class BandRunState(StrEnum):
    NORMAL = "normal"
    UPPER = "upper"
    LOWER = "lower"
    UNKNOWN = "unknown"


class BollTagType(StrEnum):
    LOW_SQUEEZE = "low_squeeze"
    EXTREME_SQUEEZE = "extreme_squeeze"
    UPWARD_EXPANSION = "upward_expansion"
    DOWNWARD_EXPANSION = "downward_expansion"
    UPPER_BREAKOUT = "upper_breakout"
    LOWER_BREAKDOWN = "lower_breakdown"
    UPPER_REENTRY = "upper_reentry"
    LOWER_RECLAIM = "lower_reclaim"
    WALK_UPPER = "walk_upper"
    WALK_LOWER = "walk_lower"
    UPPER_TOUCH_REJECT = "upper_touch_reject"
    LOWER_TOUCH_RECLAIM = "lower_touch_reclaim"


class BbiDirection(StrEnum):
    RISING = "rising"
    FALLING = "falling"
    UNCLEAR = "unclear"
    UNKNOWN = "unknown"


class BbiStructure(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    RISING_BELOW = "rising_below"
    FALLING_ABOVE = "falling_above"
    UNCLEAR = "unclear"
    UNKNOWN = "unknown"


class BbiBollTagType(StrEnum):
    LOW_SQUEEZE = "low_squeeze"
    EXTREME_SQUEEZE = "extreme_squeeze"
    UPWARD_EXPANSION = "upward_expansion"
    DOWNWARD_EXPANSION = "downward_expansion"
    WALK_UPPER = "walk_upper"
    WALK_LOWER = "walk_lower"
    UPPER_TOUCH_REJECT = "upper_touch_reject"
    LOWER_TOUCH_RECLAIM = "lower_touch_reclaim"
    SQUEEZE_BULLISH_ABOVE = "squeeze_bullish_above"
    SQUEEZE_BEARISH_BELOW = "squeeze_bearish_below"
    UPTREND_UPPER_BREAKOUT = "uptrend_upper_breakout"
    DOWNTREND_LOWER_BREAKDOWN = "downtrend_lower_breakdown"
    UPTREND_UPPER_REENTRY = "uptrend_upper_reentry"
    DOWNTREND_LOWER_RECLAIM = "downtrend_lower_reclaim"
    CONTINUE_ABOVE_UPPER = "continue_above_upper"
    CONTINUE_BELOW_LOWER = "continue_below_lower"


class MacdDivergenceDirection(StrEnum):
    BOTTOM = "bottom"
    TOP = "top"


class MacdDivergenceStatus(StrEnum):
    FORMING = "forming"
    CONFIRMED = "confirmed"


@dataclass(frozen=True, slots=True)
class MacdPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    diff: float | None
    dea: float | None
    histogram: float | None
    signal_type: MacdSignal
    zero_axis: ZeroAxisPosition
    is_intraday: bool
    quality: MacdQuality


@dataclass(frozen=True, slots=True)
class MacdSummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    diff: float | None
    dea: float | None
    histogram: float | None
    signal_type: MacdSignal
    signal_date: date | None
    recent_signal_days: int | None
    recent_signal_label: str
    zero_axis: ZeroAxisPosition
    status: str
    is_intraday: bool
    quality: MacdQuality


@dataclass(frozen=True, slots=True)
class MacdDivergenceEvent:
    market: Market
    code: str
    period: str
    direction: MacdDivergenceDirection
    status: MacdDivergenceStatus
    anchor_one_time: datetime
    anchor_one_price: float
    anchor_one_diff: float
    anchor_two_time: datetime
    anchor_two_price: float
    anchor_two_diff: float
    pivot_time: datetime
    pivot_price: float
    pivot_diff: float
    detected_at: datetime
    updated_at: datetime
    calculated_at: datetime
    quality: MacdQuality
    confirmed_at: datetime | None
    invalidated_at: datetime | None
    is_valid: bool
    corresponding_signal: MacdSignal
    corresponding_signal_time: datetime | None
    recent_days: int


@dataclass(frozen=True, slots=True)
class MacdCalculation:
    summary: MacdSummary
    points: tuple[MacdPoint, ...]
    divergences: tuple[MacdDivergenceEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class KdjPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    k_value: float | None
    d_value: float | None
    j_value: float | None
    signal_type: KdjSignal
    signal_zone: KdjSignalZone
    current_zone: KdjZone
    is_intraday: bool
    quality: KdjQuality


@dataclass(frozen=True, slots=True)
class KdjSummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    k_value: float | None
    d_value: float | None
    j_value: float | None
    current_zone: KdjZone
    signal_type: KdjSignal
    signal_time: datetime | None
    signal_zone: KdjSignalZone
    recent_signal_days: int | None
    recent_signal_label: str
    status: str
    is_intraday: bool
    quality: KdjQuality


@dataclass(frozen=True, slots=True)
class KdjCalculation:
    summary: KdjSummary
    points: tuple[KdjPoint, ...]


@dataclass(frozen=True, slots=True)
class PsyPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    value: float | None
    ma_value: float | None
    zone: PsyZone
    signal_type: PsySignal
    ma_signal_type: PsyMaSignal
    is_intraday: bool
    quality: PsyQuality


@dataclass(frozen=True, slots=True)
class PsySummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    value: float | None
    ma_value: float | None
    zone: PsyZone
    signal_type: PsySignal
    ma_signal_type: PsyMaSignal
    signal_time: datetime | None
    recent_signal_days: int | None
    recent_signal_label: str
    status: str
    is_intraday: bool
    quality: PsyQuality


@dataclass(frozen=True, slots=True)
class PsyCalculation:
    summary: PsySummary
    points: tuple[PsyPoint, ...]


@dataclass(frozen=True, slots=True)
class DmiPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    pdi: float | None
    mdi: float | None
    adx: float | None
    adxr: float | None
    is_intraday: bool
    quality: DmiQuality


@dataclass(frozen=True, slots=True)
class DmiSummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    pdi: float | None
    mdi: float | None
    adx: float | None
    adxr: float | None
    status: str
    is_intraday: bool
    quality: DmiQuality


@dataclass(frozen=True, slots=True)
class DmiCalculation:
    summary: DmiSummary
    points: tuple[DmiPoint, ...]


@dataclass(frozen=True, slots=True)
class BollPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    middle: float
    upper: float
    lower: float
    bandwidth: float | None
    percent_b: float
    position: BandPosition
    volatility: BandVolatility
    run_state: BandRunState
    is_intraday: bool
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BollTag:
    market: Market
    code: str
    period: str
    tag_type: BollTagType
    tag_time: datetime
    is_intraday: bool
    recent_days: int | None
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BollSummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    middle: float | None
    upper: float | None
    lower: float | None
    bandwidth: float | None
    percent_b: float | None
    position: BandPosition
    volatility: BandVolatility
    run_state: BandRunState
    status: str
    is_intraday: bool
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BollCalculation:
    summary: BollSummary
    points: tuple[BollPoint, ...]
    tags: tuple[BollTag, ...] = ()


@dataclass(frozen=True, slots=True)
class BbiBollPoint:
    market: Market
    code: str
    period: str
    bar_time: datetime
    middle: float
    upper: float
    lower: float
    bandwidth: float | None
    percent_b: float
    position: BandPosition
    volatility: BandVolatility
    run_state: BandRunState
    middle_direction: BbiDirection
    structure: BbiStructure
    is_intraday: bool
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BbiBollTag:
    market: Market
    code: str
    period: str
    tag_type: BbiBollTagType
    tag_time: datetime
    is_intraday: bool
    recent_days: int | None
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BbiBollSummary:
    market: Market
    code: str
    period: str
    calculated_at: datetime
    market_time: datetime | None
    middle: float | None
    upper: float | None
    lower: float | None
    bandwidth: float | None
    percent_b: float | None
    position: BandPosition
    volatility: BandVolatility
    run_state: BandRunState
    middle_direction: BbiDirection
    structure: BbiStructure
    status: str
    is_intraday: bool
    quality: BandQuality


@dataclass(frozen=True, slots=True)
class BbiBollCalculation:
    summary: BbiBollSummary
    points: tuple[BbiBollPoint, ...]
    tags: tuple[BbiBollTag, ...] = ()
