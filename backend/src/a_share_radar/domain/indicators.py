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
