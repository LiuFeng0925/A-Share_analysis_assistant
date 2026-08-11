from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum, StrEnum

from a_share_radar.domain.models import Market, QualityStatus


class RefreshStatus(StrEnum):
    PREPARING = "preparing"
    FRESH = "fresh"
    STALE = "stale"
    REFRESHING = "refreshing"
    FAILED = "failed"


class RefreshPriority(IntEnum):
    ACTIVE_DETAIL = 0
    DETAIL_PREFETCH = 5
    MARKET_SNAPSHOT = 10
    MARKET_INDICATOR = 20
    HISTORY_BACKFILL = 30


@dataclass(frozen=True, slots=True)
class BarSeriesKey:
    market: Market
    code: str
    period: str
    adjustment: str


@dataclass(frozen=True, slots=True)
class BarSeriesState:
    key: BarSeriesKey
    bar_version: int
    last_completed_bar_time: datetime | None
    current_bar_time: datetime | None
    last_success_at: datetime | None
    quality_status: QualityStatus
    refresh_status: RefreshStatus
    last_error: str | None


@dataclass(frozen=True, slots=True)
class IndicatorBundleState:
    key: BarSeriesKey
    indicator_version: int
    source_bar_version: int
    calculated_at: datetime | None
    refresh_status: RefreshStatus
    last_error: str | None
