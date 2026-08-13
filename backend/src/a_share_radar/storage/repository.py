from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

from a_share_radar.domain.cache_state import (
    BarSeriesKey,
    BarSeriesState,
    IndicatorBundleState,
    RefreshStatus,
)
from a_share_radar.domain.indicators import (
    BandPosition,
    BandQuality,
    BandRunState,
    BandVolatility,
    BbiBollCalculation,
    BbiBollPoint,
    BbiBollSummary,
    BbiBollTag,
    BbiBollTagType,
    BbiDirection,
    BbiStructure,
    BollCalculation,
    BollPoint,
    BollSummary,
    BollTag,
    BollTagType,
    DmiCalculation,
    DmiPoint,
    DmiQuality,
    DmiSummary,
    KdjCalculation,
    KdjPoint,
    KdjQuality,
    KdjSignal,
    KdjSignalZone,
    KdjSummary,
    KdjZone,
    MacdCalculation,
    MacdDivergenceDirection,
    MacdDivergenceEvent,
    MacdDivergenceStatus,
    MacdPoint,
    MacdQuality,
    MacdSignal,
    MacdSummary,
    PsyCalculation,
    PsyMaSignal,
    PsyPoint,
    PsyQuality,
    PsySignal,
    PsySummary,
    PsyZone,
    ZeroAxisPosition,
)
from a_share_radar.domain.models import Bar, Market, QualityStatus, QuoteSnapshot, Stock
from a_share_radar.storage.database import Database


@dataclass(frozen=True, slots=True)
class StockQuoteRow:
    code: str
    market: Market
    name: str
    list_status: str
    list_date: date | None
    captured_at: datetime | None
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
    source: str | None
    quality_status: QualityStatus | None
    macd_signal_type: MacdSignal | None = None
    macd_signal_date: date | None = None
    macd_recent_signal_days: int | None = None
    macd_signal_label: str | None = None
    macd_zero_axis: ZeroAxisPosition | None = None
    macd_quality: MacdQuality | None = None
    kdj_signal_type: KdjSignal | None = None
    kdj_signal_time: datetime | None = None
    kdj_recent_signal_days: int | None = None
    kdj_signal_label: str | None = None
    kdj_signal_zone: KdjSignalZone | None = None
    kdj_current_zone: KdjZone | None = None
    kdj_quality: KdjQuality | None = None
    psy_value: float | None = None
    psy_zone: PsyZone | None = None
    psy_signal_type: PsySignal | None = None
    psy_signal_time: datetime | None = None
    psy_recent_signal_days: int | None = None
    psy_signal_label: str | None = None
    psy_quality: PsyQuality | None = None
    macd_divergence_labels: tuple[str, ...] = ()
    boll_position: BandPosition | None = None
    boll_volatility: BandVolatility | None = None
    boll_run_state: BandRunState | None = None
    boll_quality: BandQuality | None = None
    boll_tags: tuple[str, ...] = ()
    bbiboll_position: BandPosition | None = None
    bbiboll_volatility: BandVolatility | None = None
    bbiboll_run_state: BandRunState | None = None
    bbiboll_middle_direction: BbiDirection | None = None
    bbiboll_structure: BbiStructure | None = None
    bbiboll_quality: BandQuality | None = None
    bbiboll_tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StockPage:
    items: list[StockQuoteRow]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True, slots=True)
class MarketSummary:
    total: int
    rising: int
    falling: int
    flat: int
    amount: float
    market_status: Literal["open", "closed"]
    last_updated_at: datetime | None
    stale: bool


@dataclass(frozen=True, slots=True)
class DataStatus:
    stock_count: int
    latest_quote_count: int
    snapshot_count: int
    bar_count: int
    latest_captured_at: datetime | None
    latest_success_at: datetime | None
    latest_failure_at: datetime | None
    latest_market_time: datetime | None
    snapshot_expected_count: int | None
    snapshot_actual_count: int | None
    snapshot_coverage_ratio: float | None
    snapshot_quality_status: str | None


@dataclass(frozen=True, slots=True)
class SnapshotCommitResult:
    run_id: UUID
    finished_at: datetime


@dataclass(frozen=True, slots=True)
class BarIngestionAudit:
    acquired_at: datetime
    source: str
    quality_status: str
    raw_row_count: int
    valid_row_count: int
    invalid_row_count: int
    status: str


@dataclass(frozen=True, slots=True)
class BarSeriesSnapshot:
    bars: tuple[Bar, ...]
    state: BarSeriesState | None


class StaleBarVersionError(RuntimeError):
    def __init__(self, expected_version: int, current_version: int | None) -> None:
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"K 线版本已变更：期望 {expected_version}，当前 {current_version}"
        )


@dataclass(frozen=True, slots=True)
class IndicatorBundleSnapshot:
    macd: MacdCalculation | None
    kdj: KdjCalculation | None
    boll: BollCalculation | None
    bbiboll: BbiBollCalculation | None
    psy: PsyCalculation | None
    dmi: DmiCalculation | None
    state: IndicatorBundleState


@dataclass(frozen=True, slots=True)
class _PreparedBar:
    bar_time: datetime
    is_complete: bool
    content_values: tuple[object, ...]
    write_values: tuple[object, ...]
    acquisition_update_values: tuple[object, ...]


def _indicator_business_content(value: object) -> object:
    if value is None:
        return None
    if is_dataclass(value) and not isinstance(value, type):
        return tuple(
            (field.name, _indicator_business_content(getattr(value, field.name)))
            for field in fields(value)
            if field.name != "calculated_at"
        )
    if isinstance(value, (tuple, list)):
        return tuple(_indicator_business_content(item) for item in value)
    if isinstance(value, dict):
        return tuple(
            sorted(
                (key, _indicator_business_content(item))
                for key, item in value.items()
                if key != "calculated_at"
            )
        )
    return value


SORT_COLUMNS = {
    "code": "s.code",
    "latest_price": "q.latest_price",
    "change_percent": "q.change_percent",
    "amount": "q.amount",
    "turnover_rate": "q.turnover_rate",
    "total_market_cap": "q.total_market_cap",
}

_QUOTE_COLUMNS = """
    s.code, s.market, s.name, s.list_status, s.list_date,
    CAST(q.captured_at AS VARCHAR), q.latest_price, q.change_percent, q.change_amount,
    q.open_price, q.high_price, q.low_price, q.previous_close,
    q.volume, q.amount, q.turnover_rate, q.total_market_cap,
    q.source, q.quality_status,
    m.signal_type, CAST(m.signal_date AS VARCHAR), m.recent_signal_days,
    m.recent_signal_label, m.zero_axis, m.quality,
    kdj.signal_type, CAST(kdj.signal_time AS VARCHAR), kdj.recent_signal_days,
    kdj.recent_signal_label, kdj.signal_zone, kdj.current_zone, kdj.quality,
    psy.value, psy.zone, psy.signal_type, CAST(psy.signal_time AS VARCHAR),
    psy.recent_signal_days, psy.recent_signal_label, psy.quality,
    (
      SELECT string_agg(DISTINCT d.direction || '_' || d.status, ',' ORDER BY d.direction || '_' || d.status)
      FROM indicator_macd_divergence d
      WHERE d.market = s.market
        AND d.code = s.code
        AND d.period = '1d'
        AND d.adjustment = 'qfq'
        AND d.is_valid = TRUE
    ),
    boll.position, boll.volatility, boll.run_state, boll.quality,
    (
      SELECT string_agg(DISTINCT bt.tag_type, ',' ORDER BY bt.tag_type)
      FROM indicator_boll_tag bt
      WHERE bt.market = s.market AND bt.code = s.code AND bt.period = '1d'
        AND bt.adjustment = 'qfq'
        AND bt.quality NOT IN ('error', 'insufficient')
        AND bt.recent_days BETWEEN 0 AND 4
    ),
    bbiboll.position, bbiboll.volatility, bbiboll.run_state,
    bbiboll.middle_direction, bbiboll.structure, bbiboll.quality,
    (
      SELECT string_agg(DISTINCT bbt.tag_type, ',' ORDER BY bbt.tag_type)
      FROM indicator_bbiboll_tag bbt
      WHERE bbt.market = s.market AND bbt.code = s.code AND bbt.period = '1d'
        AND bbt.adjustment = 'qfq'
        AND bbt.quality NOT IN ('error', 'insufficient')
        AND bbt.recent_days BETWEEN 0 AND 4
    )
"""
_MACD_JOIN = """
    LEFT JOIN indicator_macd_latest m
      ON m.market = s.market AND m.code = s.code AND m.period = '1d'
      AND m.adjustment = 'qfq'
"""
_KDJ_JOIN = """
    LEFT JOIN indicator_kdj_latest kdj
      ON kdj.market = s.market AND kdj.code = s.code AND kdj.period = '1d'
      AND kdj.adjustment = 'qfq'
"""
_PSY_JOIN = """
    LEFT JOIN indicator_psy_latest psy
      ON psy.market = s.market AND psy.code = s.code AND psy.period = '1d'
      AND psy.adjustment = 'qfq'
"""
_BOLL_JOIN = """
    LEFT JOIN indicator_boll_latest boll
      ON boll.market = s.market AND boll.code = s.code AND boll.period = '1d'
      AND boll.adjustment = 'qfq'
"""
_BBIBOLL_JOIN = """
    LEFT JOIN indicator_bbiboll_latest bbiboll
      ON bbiboll.market = s.market AND bbiboll.code = s.code AND bbiboll.period = '1d'
      AND bbiboll.adjustment = 'qfq'
"""
_KDJ_RECENT_WINDOWS = {"today": 0, "3d": 2, "5d": 4}
_PSY_RECENT_WINDOWS = _KDJ_RECENT_WINDOWS
_BAND_RECENT_WINDOWS = _KDJ_RECENT_WINDOWS
_MACD_RECENT_WINDOWS = {"today": 0, "3d": 2, "5d": 4, "10d": 9, "20d": 19}
_PSY_FILTERS = {
    PsySignal.ABOVE_75.value,
    PsySignal.BELOW_25.value,
    PsySignal.CROSS_UP_50.value,
    PsySignal.CROSS_DOWN_50.value,
}
_MACD_DIVERGENCE_KEYS = {
    "bottom_forming": ("bottom", "forming"),
    "bottom_confirmed": ("bottom", "confirmed"),
    "top_forming": ("top", "forming"),
    "top_confirmed": ("top", "confirmed"),
}
_MACD_DIVERGENCE_CROSS = {"present", "absent"}

_SNAPSHOT_BATCH_RELATION = "snapshot_batch_input"
_ARCHIVE_EXISTING_RELATION = "archive_existing_input"
_ARCHIVE_HOT_RELATION = "archive_hot_input"
_SNAPSHOT_SCHEMA = pa.schema(
    [
        ("market", pa.string()),
        ("code", pa.string()),
        ("name", pa.string()),
        ("captured_at", pa.timestamp("us", tz="UTC")),
        ("latest_price", pa.float64()),
        ("change_percent", pa.float64()),
        ("change_amount", pa.float64()),
        ("open_price", pa.float64()),
        ("high_price", pa.float64()),
        ("low_price", pa.float64()),
        ("previous_close", pa.float64()),
        ("volume", pa.int64()),
        ("amount", pa.float64()),
        ("turnover_rate", pa.float64()),
        ("total_market_cap", pa.float64()),
        ("source", pa.string()),
        ("quality_status", pa.string()),
    ]
)


class MarketRepository:
    def __init__(self, database: Database):
        self.database = database

    def upsert_stocks(self, stocks: Iterable[Stock]) -> None:
        rows = [
            (
                stock.market.value,
                stock.code,
                stock.name,
                stock.list_status,
                stock.list_date,
                datetime.now(UTC),
            )
            for stock in stocks
        ]
        if not rows:
            return
        with self.database.lock:
            self._transactional_executemany(
                """
                INSERT INTO stock_master
                (market, code, name, list_status, list_date, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (market, code) DO UPDATE SET
                  name = EXCLUDED.name,
                  list_status = EXCLUDED.list_status,
                  list_date = COALESCE(EXCLUDED.list_date, stock_master.list_date),
                  updated_at = EXCLUDED.updated_at
                """,
                rows,
            )

    def save_snapshot(self, quotes: Iterable[QuoteSnapshot]) -> None:
        rows = [self._quote_values(quote) for quote in quotes]
        if not rows:
            return
        batch = self._snapshot_batch(rows)
        with self.database.lock:
            connection = self.database.connection
            registered = False
            transaction_started = False
            try:
                connection.register(_SNAPSHOT_BATCH_RELATION, batch)
                registered = True
                connection.execute("BEGIN TRANSACTION")
                transaction_started = True
                self._insert_snapshot_history(connection)
                self._advance_latest_quotes(connection)
                connection.execute("COMMIT")
                transaction_started = False
            except Exception:
                if transaction_started:
                    connection.execute("ROLLBACK")
                raise
            finally:
                if registered:
                    connection.unregister(_SNAPSHOT_BATCH_RELATION)

    def commit_snapshot_success(
        self,
        quotes: Iterable[QuoteSnapshot],
        *,
        started_at: datetime,
        source: str,
        market_time: datetime,
        expected_row_count: int,
        quality_status: str,
    ) -> SnapshotCommitResult:
        rows = [self._quote_values(quote) for quote in quotes]
        if not rows:
            raise ValueError("成功快照批次不能为空")
        batch = self._snapshot_batch(rows)
        run_id = uuid4()
        with self.database.lock:
            connection = self.database.connection
            registered = False
            transaction_started = False
            try:
                connection.register(_SNAPSHOT_BATCH_RELATION, batch)
                registered = True
                connection.execute("BEGIN TRANSACTION")
                transaction_started = True
                self._insert_snapshot_history(connection)
                self._advance_latest_quotes(connection)
                stock_updated_at = datetime.now(UTC)
                connection.execute(
                    f"""
                    UPDATE stock_master AS stock
                    SET name = batch.name, updated_at = ?
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY market, code
                            ORDER BY captured_at DESC
                        ) AS batch_row
                        FROM {_SNAPSHOT_BATCH_RELATION}
                    ) AS batch
                    WHERE batch.batch_row = 1
                      AND stock.market = batch.market
                      AND stock.code = batch.code
                      AND stock.name <> batch.name
                    """,
                    [stock_updated_at],
                )
                finished_at = datetime.now(UTC)
                connection.execute(
                    """
                    INSERT INTO ingestion_run (
                      run_id, kind, started_at, finished_at, source, market_time,
                      expected_row_count, actual_row_count, row_count, status,
                      quality_status, error_message
                    ) VALUES (?, 'snapshot', ?, ?, ?, ?, ?, ?, ?, 'success', ?, NULL)
                    """,
                    (
                        str(run_id),
                        started_at,
                        finished_at,
                        source,
                        market_time,
                        expected_row_count,
                        len(rows),
                        len(rows),
                        quality_status,
                    ),
                )
                connection.execute(
                    f"""
                    INSERT INTO market_summary_batch
                    SELECT
                      ?, ?, COUNT(*),
                      COUNT(*) FILTER (WHERE change_percent > 0),
                      COUNT(*) FILTER (WHERE change_percent < 0),
                      COUNT(*) FILTER (WHERE change_percent = 0),
                      COALESCE(SUM(amount), 0.0), ?, ?, ?
                    FROM {_SNAPSHOT_BATCH_RELATION}
                    """,
                    (
                        str(run_id),
                        market_time,
                        source,
                        quality_status,
                        finished_at,
                    ),
                )
                connection.execute("COMMIT")
                transaction_started = False
            except Exception:
                if transaction_started:
                    connection.execute("ROLLBACK")
                raise
            finally:
                if registered:
                    connection.unregister(_SNAPSHOT_BATCH_RELATION)
        return SnapshotCommitResult(run_id=run_id, finished_at=finished_at)

    @staticmethod
    def _insert_snapshot_history(connection) -> None:
        connection.execute(
            f"""
            INSERT OR REPLACE INTO quote_snapshot_hot
            SELECT
              market, code, captured_at, latest_price, change_percent,
              change_amount, open_price, high_price, low_price,
              previous_close, volume, amount, turnover_rate,
              total_market_cap, source, quality_status
            FROM (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY market, code, captured_at
                    ORDER BY captured_at DESC
                ) AS batch_row
                FROM {_SNAPSHOT_BATCH_RELATION}
            )
            WHERE batch_row = 1
            """
        )

    @staticmethod
    def _advance_latest_quotes(connection) -> None:
        connection.execute(
            f"""
            INSERT OR REPLACE INTO latest_quote
            SELECT
              batch.market, batch.code, batch.captured_at,
              batch.latest_price, batch.change_percent, batch.change_amount,
              batch.open_price, batch.high_price, batch.low_price,
              batch.previous_close, batch.volume, batch.amount,
              batch.turnover_rate, batch.total_market_cap,
              batch.source, batch.quality_status
            FROM (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY market, code
                    ORDER BY captured_at DESC
                ) AS batch_row
                FROM {_SNAPSHOT_BATCH_RELATION}
            ) AS batch
            LEFT JOIN latest_quote AS current
              ON current.market = batch.market AND current.code = batch.code
            WHERE batch.batch_row = 1
              AND batch.latest_price IS NOT NULL
              AND batch.volume IS NOT NULL
              AND batch.amount IS NOT NULL
              AND batch.latest_price >= 0
              AND (batch.open_price IS NULL OR batch.open_price >= 0)
              AND (batch.high_price IS NULL OR batch.high_price >= 0)
              AND (batch.low_price IS NULL OR batch.low_price >= 0)
              AND (batch.previous_close IS NULL OR batch.previous_close >= 0)
              AND batch.volume >= 0
              AND batch.amount >= 0
              AND (
                batch.high_price IS NULL
                OR batch.low_price IS NULL
                OR batch.high_price >= batch.low_price
              )
              AND (
                batch.open_price IS NULL
                OR batch.high_price IS NULL
                OR batch.low_price IS NULL
                OR batch.open_price BETWEEN batch.low_price AND batch.high_price
              )
              AND (
                batch.high_price IS NULL
                OR batch.low_price IS NULL
                OR batch.latest_price BETWEEN batch.low_price AND batch.high_price
              )
              AND (
                current.captured_at IS NULL
                OR batch.captured_at >= current.captured_at
              )
            """
        )

    def snapshot_expectation(self, minimum_expected_count: int) -> int:
        with self.database.lock:
            row = self.database.connection.execute(
                """
                SELECT
                  (SELECT COUNT(*) FROM stock_master),
                  COALESCE((
                    SELECT actual_row_count
                    FROM ingestion_run
                    WHERE kind = 'snapshot' AND status = 'success'
                    ORDER BY finished_at DESC NULLS LAST, started_at DESC, run_id DESC
                    LIMIT 1
                  ), 0)
                """
            ).fetchone()
        return max(minimum_expected_count, int(row[0]), int(row[1]))

    def stock_identities(self) -> set[tuple[Market, str]]:
        with self.database.lock:
            rows = self.database.connection.execute(
                "SELECT market, code FROM stock_master"
            ).fetchall()
        return {(Market(row[0]), row[1]) for row in rows}

    def refresh_stock_names(self, quotes: Iterable[QuoteSnapshot]) -> None:
        rows = [(quote.name, datetime.now(UTC), quote.market.value, quote.code) for quote in quotes]
        if not rows:
            return
        with self.database.lock:
            self._transactional_executemany(
                """
                UPDATE stock_master SET name = ?, updated_at = ?
                WHERE market = ? AND code = ? AND name <> ?
                """,
                [(*row, row[0]) for row in rows],
            )

    def record_ingestion_run(
        self,
        *,
        kind: str,
        started_at: datetime,
        finished_at: datetime,
        source: str,
        market_time: datetime | None,
        expected_row_count: int,
        actual_row_count: int,
        status: str,
        quality_status: str,
        error_message: str | None = None,
    ) -> None:
        with self.database.lock:
            self.database.connection.execute(
                """
                INSERT INTO ingestion_run (
                  run_id, kind, started_at, finished_at, source, market_time,
                  expected_row_count, actual_row_count, row_count, status,
                  quality_status, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    kind,
                    started_at,
                    finished_at,
                    source,
                    market_time,
                    expected_row_count,
                    actual_row_count,
                    actual_row_count,
                    status,
                    quality_status,
                    error_message,
                ),
            )

    def record_bar_ingestion(
        self,
        *,
        market: Market,
        code: str,
        period: str,
        adjustment: str,
        started_at: datetime,
        acquired_at: datetime,
        source: str,
        market_time: datetime | None,
        raw_row_count: int,
        valid_row_count: int,
        invalid_row_count: int,
        status: str,
        quality_status: str,
        error_message: str | None = None,
        range_start: datetime | None = None,
        range_end: datetime | None = None,
        expires_at: datetime | None = None,
        confirmed_ranges: Iterable[
            tuple[datetime, datetime] | tuple[datetime, datetime, datetime]
        ]
        | None = None,
    ) -> None:
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT INTO ingestion_run (
                      run_id, kind, started_at, finished_at, source, market_time,
                      expected_row_count, actual_row_count, row_count, status,
                      quality_status, error_message, market, code, period,
                      adjustment, invalid_row_count
                    ) VALUES (?, 'bar', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        started_at,
                        acquired_at,
                        source,
                        market_time,
                        raw_row_count,
                        valid_row_count,
                        valid_row_count,
                        status,
                        quality_status,
                        error_message,
                        market.value,
                        code,
                        period,
                        adjustment,
                        invalid_row_count,
                    ),
                )
                if confirmed_ranges is None:
                    range_rows = (
                        []
                        if range_start is None or range_end is None
                        else [
                            (
                                range_start,
                                range_end,
                                expires_at or acquired_at,
                                self._bar_range_status(
                                    status, quality_status, valid_row_count
                                ),
                                raw_row_count,
                                valid_row_count,
                                invalid_row_count,
                                quality_status,
                            )
                        ]
                    )
                else:
                    range_rows = []
                    for confirmed_range in confirmed_ranges:
                        confirmed_start, confirmed_end, *expiry_values = confirmed_range
                        confirmed_expires_at = (
                            expiry_values[0]
                            if expiry_values
                            else expires_at or acquired_at
                        )
                        range_rows.append(
                            (
                                confirmed_start,
                                confirmed_end,
                                confirmed_expires_at,
                                "success",
                                1,
                                1,
                                0,
                                QualityStatus.OK.value,
                            )
                        )
                if range_rows:
                    connection.executemany(
                        """
                        INSERT INTO bar_range_check (
                          market, code, period, adjustment, range_start,
                          range_end, checked_at, expires_at, source, status,
                          quality_status, raw_row_count, valid_row_count,
                          invalid_row_count
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (
                          market, code, period, adjustment, range_start, range_end
                        ) DO UPDATE SET
                          checked_at = EXCLUDED.checked_at,
                          expires_at = EXCLUDED.expires_at,
                          source = EXCLUDED.source,
                          status = EXCLUDED.status,
                          quality_status = EXCLUDED.quality_status,
                          raw_row_count = EXCLUDED.raw_row_count,
                          valid_row_count = EXCLUDED.valid_row_count,
                          invalid_row_count = EXCLUDED.invalid_row_count
                        """,
                        [
                            (
                                market.value,
                                code,
                                period,
                                adjustment,
                                confirmed_start,
                                confirmed_end,
                                acquired_at,
                                confirmed_expires_at,
                                source,
                                range_status,
                                confirmed_quality_status,
                                confirmed_raw_count,
                                confirmed_valid_count,
                                confirmed_invalid_count,
                            )
                            for (
                                confirmed_start,
                                confirmed_end,
                                confirmed_expires_at,
                                range_status,
                                confirmed_raw_count,
                                confirmed_valid_count,
                                confirmed_invalid_count,
                                confirmed_quality_status,
                            ) in range_rows
                        ],
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _bar_range_status(
        ingestion_status: str, quality_status: str, valid_row_count: int
    ) -> str:
        if ingestion_status == "failed" or quality_status == "error":
            return "failed"
        if quality_status != "ok":
            return "partial"
        return "success_empty" if valid_row_count == 0 else "success"

    def list_confirmed_bar_ranges(
        self,
        market: Market,
        code: str,
        period: str,
        adjustment: str,
        range_start: datetime,
        range_end: datetime,
        at: datetime,
    ) -> list[tuple[datetime, datetime]]:
        with self.database.lock:
            rows = self.database.connection.execute(
                """
                SELECT CAST(range_start AS VARCHAR), CAST(range_end AS VARCHAR)
                FROM bar_range_check
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                  AND status IN ('success', 'success_empty')
                  AND quality_status = 'ok' AND expires_at > ?
                  AND range_end >= ? AND range_start <= ?
                ORDER BY range_start, range_end
                """,
                (
                    market.value,
                    code,
                    period,
                    adjustment,
                    at,
                    range_start,
                    range_end,
                ),
            ).fetchall()
        return [
            (datetime.fromisoformat(row[0]), datetime.fromisoformat(row[1]))
            for row in rows
        ]

    def latest_bar_ingestion(
        self, market: Market, code: str, period: str, adjustment: str
    ) -> BarIngestionAudit | None:
        with self.database.lock:
            row = self.database.connection.execute(
                """
                SELECT CAST(finished_at AS VARCHAR), source, quality_status,
                       expected_row_count, actual_row_count,
                       COALESCE(invalid_row_count, 0), status
                FROM ingestion_run
                WHERE kind = 'bar' AND market = ? AND code = ?
                  AND period = ? AND adjustment = ?
                ORDER BY finished_at DESC NULLS LAST, started_at DESC, run_id DESC
                LIMIT 1
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
        if row is None:
            return None
        return BarIngestionAudit(
            acquired_at=datetime.fromisoformat(row[0]),
            source=row[1],
            quality_status=row[2],
            raw_row_count=row[3],
            valid_row_count=row[4],
            invalid_row_count=row[5],
            status=row[6],
        )

    def replace_trading_days(self, trading_days: set[date]) -> None:
        rows = [(trade_date, datetime.now(UTC)) for trade_date in sorted(trading_days)]
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute("DELETE FROM trading_calendar")
                if rows:
                    connection.executemany(
                        "INSERT INTO trading_calendar VALUES (?, ?)", rows
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def list_trading_days(self) -> set[date]:
        with self.database.lock:
            rows = self.database.connection.execute(
                "SELECT trade_date FROM trading_calendar"
            ).fetchall()
        return {row[0] for row in rows}

    def get_bar_series_state(self, key: BarSeriesKey) -> BarSeriesState | None:
        with self.database.lock:
            return self._load_bar_series_state(self.database.connection, key)

    def get_bar_series_snapshot(
        self,
        key: BarSeriesKey,
        start: datetime,
        end: datetime,
    ) -> BarSeriesSnapshot:
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                rows = connection.execute(
                    """
                    SELECT code, market, period, adjustment, CAST(bar_time AS VARCHAR),
                           open_price, high_price, low_price, close_price,
                           volume, amount, source, is_complete,
                           CAST(acquired_at AS VARCHAR), quality_status
                    FROM bar_hot
                    WHERE market = ? AND code = ? AND period = ?
                      AND adjustment = ? AND bar_time BETWEEN ? AND ?
                    ORDER BY bar_time ASC
                    """,
                    (*self._key_values(key), start, end),
                ).fetchall()
                state = self._load_bar_series_state(connection, key)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return BarSeriesSnapshot(
            tuple(self._bar_from_row(row) for row in rows),
            state,
        )

    def get_bar_series_snapshots(
        self,
        keys: Sequence[BarSeriesKey],
        start: datetime,
        end: datetime,
    ) -> dict[BarSeriesKey, BarSeriesSnapshot]:
        """在一个短读事务中取得多个 K 线序列的当前柱与版本。"""
        snapshots: dict[BarSeriesKey, BarSeriesSnapshot] = {}
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                for key in keys:
                    rows = connection.execute(
                        """
                        SELECT code, market, period, adjustment,
                               CAST(bar_time AS VARCHAR), open_price, high_price,
                               low_price, close_price, volume, amount, source,
                               is_complete, CAST(acquired_at AS VARCHAR), quality_status
                        FROM bar_hot
                        WHERE market = ? AND code = ? AND period = ?
                          AND adjustment = ? AND bar_time BETWEEN ? AND ?
                        ORDER BY bar_time ASC
                        """,
                        (*self._key_values(key), start, end),
                    ).fetchall()
                    snapshots[key] = BarSeriesSnapshot(
                        tuple(self._bar_from_row(row) for row in rows),
                        self._load_bar_series_state(connection, key),
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return snapshots

    def mark_bar_refreshing(self, key: BarSeriesKey, at: datetime) -> BarSeriesState:
        del at
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT INTO bar_series_state (
                      market, code, period, adjustment, refresh_status, last_error
                    ) VALUES (?, ?, ?, ?, ?, NULL)
                    ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
                      refresh_status = EXCLUDED.refresh_status,
                      last_error = NULL
                    """,
                    (*self._key_values(key), RefreshStatus.REFRESHING.value),
                )
                state = self._load_bar_series_state(connection, key)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        assert state is not None
        return state

    def mark_bar_refresh_failed(
        self, key: BarSeriesKey, at: datetime, message: str
    ) -> BarSeriesState:
        del at
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT INTO bar_series_state (
                      market, code, period, adjustment, refresh_status, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
                      refresh_status = EXCLUDED.refresh_status,
                      last_error = EXCLUDED.last_error
                    """,
                    (*self._key_values(key), RefreshStatus.FAILED.value, message),
                )
                state = self._load_bar_series_state(connection, key)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        assert state is not None
        return state

    def commit_bars(
        self, key: BarSeriesKey, bars: Sequence[Bar], refreshed_at: datetime
    ) -> BarSeriesState:
        serialized = self._serialize_bar_commit(key, bars)
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                state = self._commit_serialized_bars(
                    connection, key, serialized, refreshed_at
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        assert state is not None
        return state

    def commit_bar_batches(
        self,
        batches: Sequence[tuple[BarSeriesKey, Sequence[Bar], datetime]],
    ) -> dict[BarSeriesKey, BarSeriesState]:
        """在一个有界短事务中提交多个小 K 线序列。"""
        prepared = [
            (key, self._serialize_bar_commit(key, bars), refreshed_at)
            for key, bars, refreshed_at in batches
        ]
        states: dict[BarSeriesKey, BarSeriesState] = {}
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                for key, serialized, refreshed_at in prepared:
                    states[key] = self._commit_serialized_bars(
                        connection,
                        key,
                        serialized,
                        refreshed_at,
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return states

    def _commit_serialized_bars(
        self,
        connection,
        key: BarSeriesKey,
        serialized: dict[datetime, _PreparedBar],
        refreshed_at: datetime,
        *,
        update_unchanged_acquired_at: bool = False,
    ) -> BarSeriesState:
        previous = self._load_bar_series_state(connection, key)
        serialized, removed_legacy_rows = self._normalize_legacy_period_bar_keys(
            connection, key, serialized
        )
        existing_by_time = self._load_existing_bar_values(connection, key, list(serialized))
        protected_times = {
            bar_time
            for bar_time, prepared in serialized.items()
            if (existing := existing_by_time.get(bar_time)) is not None
            and existing[7]
            and not prepared.is_complete
        }
        changed = [
            prepared
            for bar_time, prepared in serialized.items()
            if bar_time not in protected_times
            and prepared.content_values != existing_by_time.get(bar_time)
        ]
        unchanged = [
            prepared
            for bar_time, prepared in serialized.items()
            if bar_time not in protected_times
            and bar_time in existing_by_time
            and prepared.content_values == existing_by_time[bar_time]
        ]
        version = (previous.bar_version if previous is not None else 0) + bool(
            changed or removed_legacy_rows
        )
        if removed_legacy_rows:
            connection.execute(
                """
                INSERT INTO bar_replace_all_version (
                  market, code, period, adjustment, replace_all_version
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
                  replace_all_version = GREATEST(
                    bar_replace_all_version.replace_all_version,
                    EXCLUDED.replace_all_version
                  )
                """,
                (*self._key_values(key), version),
            )
        if changed:
            connection.executemany(
                """
                INSERT INTO bar_hot (
                  market, code, period, adjustment, bar_time,
                  open_price, high_price, low_price, close_price,
                  volume, amount, source, is_complete, acquired_at,
                  quality_status, updated_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (market, code, period, adjustment, bar_time) DO UPDATE SET
                  open_price = EXCLUDED.open_price,
                  high_price = EXCLUDED.high_price,
                  low_price = EXCLUDED.low_price,
                  close_price = EXCLUDED.close_price,
                  volume = EXCLUDED.volume,
                  amount = EXCLUDED.amount,
                  source = EXCLUDED.source,
                  is_complete = EXCLUDED.is_complete,
                  acquired_at = EXCLUDED.acquired_at,
                  quality_status = EXCLUDED.quality_status,
                  updated_version = EXCLUDED.updated_version
                """,
                [prepared.write_values + (version,) for prepared in changed],
            )
        if update_unchanged_acquired_at and unchanged:
            connection.executemany(
                """
                UPDATE bar_hot SET acquired_at = ?
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                  AND bar_time = ?
                """,
                [prepared.acquisition_update_values for prepared in unchanged],
            )
        completed_at, current_at, quality_status = self._bar_series_summary(connection, key)
        connection.execute(
            """
            INSERT INTO bar_series_state (
              market, code, period, adjustment, bar_version,
              last_completed_bar_time, current_bar_time, last_success_at,
              quality_status, refresh_status, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
              bar_version = EXCLUDED.bar_version,
              last_completed_bar_time = EXCLUDED.last_completed_bar_time,
              current_bar_time = EXCLUDED.current_bar_time,
              last_success_at = EXCLUDED.last_success_at,
              quality_status = EXCLUDED.quality_status,
              refresh_status = EXCLUDED.refresh_status,
              last_error = NULL
            """,
            (
                *self._key_values(key),
                version,
                completed_at,
                current_at,
                refreshed_at,
                quality_status.value,
                RefreshStatus.FRESH.value,
            ),
        )
        state = self._load_bar_series_state(connection, key)
        assert state is not None
        return state

    def _normalize_legacy_period_bar_keys(
        self,
        connection,
        key: BarSeriesKey,
        serialized: dict[datetime, _PreparedBar],
    ) -> tuple[dict[datetime, _PreparedBar], bool]:
        """把旧版周期末主键迁移为稳定的周一/月初主键。"""
        if key.period not in {"1w", "1mo"} or not serialized:
            return serialized, False
        canonical_times = {
            bar_time
            for bar_time in serialized
            if bar_time == self._canonical_period_bar_time(key.period, bar_time)
        }
        if not canonical_times:
            return serialized, False
        rows = connection.execute(
            """
            SELECT code, market, period, adjustment, CAST(bar_time AS VARCHAR),
                   open_price, high_price, low_price, close_price,
                   volume, amount, source, is_complete,
                   CAST(acquired_at AS VARCHAR), quality_status
            FROM bar_hot
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            """,
            self._key_values(key),
        ).fetchall()
        existing_bars = [self._bar_from_row(row) for row in rows]
        existing_by_time = {bar.bar_time: bar for bar in existing_bars}
        normalized = dict(serialized)
        removed_times: list[datetime] = []
        for canonical_time in canonical_times:
            logical_period = self._logical_period_key(key.period, canonical_time)
            legacy_candidates = [
                bar
                for bar in existing_bars
                if bar.bar_time != canonical_time
                and self._logical_period_key(key.period, bar.bar_time) == logical_period
            ]
            if not legacy_candidates:
                continue
            incoming = normalized[canonical_time]
            complete_candidates = [
                bar
                for bar in legacy_candidates
                if bar.is_complete and bar.quality_status is QualityStatus.OK
            ]
            existing_canonical = existing_by_time.get(canonical_time)
            if (
                existing_canonical is not None
                and existing_canonical.is_complete
                and existing_canonical.quality_status is QualityStatus.OK
            ):
                complete_candidates.append(existing_canonical)
            if (
                not incoming.is_complete
                or incoming.content_values[-1] != QualityStatus.OK.value
            ) and complete_candidates:
                preserved = max(
                    complete_candidates,
                    key=lambda bar: (bar.acquired_at, bar.bar_time),
                )
                normalized[canonical_time] = self._serialize_bar_commit(
                    key, [replace(preserved, bar_time=canonical_time)]
                )[canonical_time]
            removed_times.extend(bar.bar_time for bar in legacy_candidates)
        if not removed_times:
            return normalized, False
        placeholders = ", ".join("?" for _ in removed_times)
        connection.execute(
            f"""
            DELETE FROM bar_hot
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
              AND bar_time IN ({placeholders})
            """,
            (*self._key_values(key), *removed_times),
        )
        return normalized, True

    @staticmethod
    def _logical_period_key(period: str, value: datetime) -> tuple[int, int]:
        localized = value.astimezone(ZoneInfo("Asia/Shanghai"))
        if period == "1w":
            iso = localized.isocalendar()
            return iso.year, iso.week
        return localized.year, localized.month

    @staticmethod
    def _canonical_period_bar_time(period: str, value: datetime) -> datetime:
        localized = value.astimezone(ZoneInfo("Asia/Shanghai"))
        if period == "1w":
            period_start = localized.date() - timedelta(days=localized.weekday())
        else:
            period_start = localized.date().replace(day=1)
        return datetime.combine(period_start, time(15, 0), tzinfo=localized.tzinfo)

    def bar_updates_require_replace_all(
        self, key: BarSeriesKey, client_version: int
    ) -> bool:
        with self.database.lock:
            row = self.database.connection.execute(
                """
                SELECT replace_all_version
                FROM bar_replace_all_version
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                self._key_values(key),
            ).fetchone()
        return row is not None and client_version < row[0]

    def get_bar_changes_since_version(
        self,
        key: BarSeriesKey,
        version: int,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        with self.database.lock:
            rows = self.database.connection.execute(
                """
                SELECT code, market, period, adjustment, CAST(bar_time AS VARCHAR),
                       open_price, high_price, low_price, close_price,
                       volume, amount, source, is_complete,
                       CAST(acquired_at AS VARCHAR), quality_status
                FROM bar_hot
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                  AND updated_version > ? AND bar_time BETWEEN ? AND ?
                ORDER BY bar_time ASC
                """,
                (*self._key_values(key), version, start, end),
            ).fetchall()
        return [self._bar_from_row(row) for row in rows]

    def get_indicator_bundle_state(
        self, key: BarSeriesKey
    ) -> IndicatorBundleState | None:
        with self.database.lock:
            return self._load_indicator_bundle_state(self.database.connection, key)

    def get_indicator_bundle_snapshot(
        self, key: BarSeriesKey
    ) -> IndicatorBundleSnapshot | None:
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                state = self._load_indicator_bundle_state(connection, key)
                if state is None:
                    snapshot = None
                else:
                    snapshot = IndicatorBundleSnapshot(
                        macd=self.get_macd(key.market, key.code, key.period, key.adjustment),
                        kdj=self.get_kdj(key.market, key.code, key.period, key.adjustment),
                        boll=self.get_boll(key.market, key.code, key.period, key.adjustment),
                        bbiboll=self.get_bbiboll(key.market, key.code, key.period, key.adjustment),
                        psy=self.get_psy(key.market, key.code, key.period, key.adjustment),
                        dmi=self.get_dmi(key.market, key.code, key.period, key.adjustment),
                        state=state,
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return snapshot

    def mark_indicator_refreshing(
        self, key: BarSeriesKey, source_bar_version: int
    ) -> IndicatorBundleState:
        del source_bar_version
        return self._set_indicator_refresh_status(key, RefreshStatus.REFRESHING, None)

    def mark_indicator_refresh_failed(
        self, key: BarSeriesKey, source_bar_version: int, message: str
    ) -> IndicatorBundleState:
        del source_bar_version
        return self._set_indicator_refresh_status(key, RefreshStatus.FAILED, message)

    def commit_indicator_bundle(
        self,
        key: BarSeriesKey,
        *,
        source_bar_version: int,
        calculated_at: datetime,
        macd: MacdCalculation | None,
        kdj: KdjCalculation | None,
        boll: BollCalculation | None,
        bbiboll: BbiBollCalculation | None,
        psy: PsyCalculation | None,
        dmi: DmiCalculation | None,
    ) -> IndicatorBundleState:
        calculations = {
            "macd": macd,
            "kdj": kdj,
            "boll": boll,
            "bbiboll": bbiboll,
            "psy": psy,
            "dmi": dmi,
        }
        successful = {
            name: calculation
            for name, calculation in calculations.items()
            if calculation is not None
        }
        for calculation in successful.values():
            summary = calculation.summary
            if (summary.market, summary.code, summary.period) != (
                key.market,
                key.code,
                key.period,
            ):
                raise ValueError("指标计算结果与 K 线序列键不一致")

        successful_content = {
            name: _indicator_business_content(calculation)
            for name, calculation in successful.items()
        }
        all_succeeded = len(successful) == len(calculations)

        with self.database.lock:
            connection = self.database.connection
            previous_calculations = {
                "macd": self.get_macd(key.market, key.code, key.period, key.adjustment),
                "kdj": self.get_kdj(key.market, key.code, key.period, key.adjustment),
                "boll": self.get_boll(key.market, key.code, key.period, key.adjustment),
                "bbiboll": self.get_bbiboll(key.market, key.code, key.period, key.adjustment),
                "psy": self.get_psy(key.market, key.code, key.period, key.adjustment),
                "dmi": self.get_dmi(key.market, key.code, key.period, key.adjustment),
            }
            content_changed = any(
                successful_content[name]
                != _indicator_business_content(previous_calculations[name])
                for name in successful
            )
            connection.execute("BEGIN TRANSACTION")
            self._indicator_bundle_transaction_active = True
            try:
                current_bar_state = self._load_bar_series_state(connection, key)
                if (
                    current_bar_state is None
                    or current_bar_state.bar_version != source_bar_version
                ):
                    raise StaleBarVersionError(
                        source_bar_version,
                        (
                            current_bar_state.bar_version
                            if current_bar_state is not None
                            else None
                        ),
                    )
                for name, calculation in successful.items():
                    getattr(self, f"upsert_{name}")(calculation, key.adjustment)
                previous_state = self._load_indicator_bundle_state(connection, key)
                indicator_version = (
                    previous_state.indicator_version if previous_state is not None else 0
                ) + bool(content_changed)
                complete_source_version = (
                    source_bar_version
                    if all_succeeded
                    else (
                        previous_state.source_bar_version
                        if previous_state is not None
                        else 0
                    )
                )
                complete_calculated_at = (
                    calculated_at
                    if all_succeeded
                    else (
                        previous_state.calculated_at
                        if previous_state is not None
                        else None
                    )
                )
                failed_names = [
                    name.upper()
                    for name, calculation in calculations.items()
                    if calculation is None
                ]
                refresh_status = (
                    RefreshStatus.FRESH if all_succeeded else RefreshStatus.FAILED
                )
                last_error = (
                    None
                    if all_succeeded
                    else f"指标计算失败：{', '.join(failed_names)}"
                )
                connection.execute(
                    """
                    INSERT INTO indicator_bundle_state (
                      market, code, period, adjustment, indicator_version,
                      source_bar_version, calculated_at, refresh_status, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
                      indicator_version = EXCLUDED.indicator_version,
                      source_bar_version = EXCLUDED.source_bar_version,
                      calculated_at = EXCLUDED.calculated_at,
                      refresh_status = EXCLUDED.refresh_status,
                      last_error = EXCLUDED.last_error
                    """,
                    (
                        *self._key_values(key),
                        indicator_version,
                        complete_source_version,
                        complete_calculated_at,
                        refresh_status.value,
                        last_error,
                    ),
                )
                state = self._load_indicator_bundle_state(connection, key)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
            finally:
                self._indicator_bundle_transaction_active = False
        assert state is not None
        return state

    def _set_indicator_refresh_status(
        self, key: BarSeriesKey, status: RefreshStatus, message: str | None
    ) -> IndicatorBundleState:
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT INTO indicator_bundle_state (
                      market, code, period, adjustment, refresh_status, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (market, code, period, adjustment) DO UPDATE SET
                      refresh_status = EXCLUDED.refresh_status,
                      last_error = EXCLUDED.last_error
                    """,
                    (*self._key_values(key), status.value, message),
                )
                state = self._load_indicator_bundle_state(connection, key)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        assert state is not None
        return state

    @staticmethod
    def _key_values(key: BarSeriesKey) -> tuple[str, str, str, str]:
        return key.market.value, key.code, key.period, key.adjustment

    @classmethod
    def _serialize_bar_commit(
        cls, key: BarSeriesKey, bars: Sequence[Bar]
    ) -> dict[datetime, _PreparedBar]:
        if not key.code or not key.period or not key.adjustment:
            raise ValueError("K 线序列键不能为空")
        serialized: dict[datetime, _PreparedBar] = {}
        for bar in bars:
            if cls._key_values(key) != (
                bar.market.value,
                bar.code,
                bar.period,
                bar.adjustment,
            ):
                raise ValueError("提交的 K 线必须属于同一序列键")
            content_values = (
                bar.open_price,
                bar.high_price,
                bar.low_price,
                bar.close_price,
                bar.volume,
                bar.amount,
                bar.source,
                bar.is_complete,
                bar.quality_status.value,
            )
            serialized[bar.bar_time] = _PreparedBar(
                bar_time=bar.bar_time,
                is_complete=bar.is_complete,
                content_values=content_values,
                write_values=(
                    bar.market.value,
                    bar.code,
                    bar.period,
                    bar.adjustment,
                    bar.bar_time,
                    *content_values[:6],
                    bar.source,
                    bar.is_complete,
                    bar.acquired_at,
                    bar.quality_status.value,
                ),
                acquisition_update_values=(
                    bar.acquired_at,
                    bar.market.value,
                    bar.code,
                    bar.period,
                    bar.adjustment,
                    bar.bar_time,
                ),
            )
        return serialized

    @staticmethod
    def _bar_from_row(row: tuple[object, ...]) -> Bar:
        return Bar(
            code=row[0],
            market=Market(row[1]),
            period=row[2],
            adjustment=row[3],
            bar_time=datetime.fromisoformat(row[4]),
            open_price=row[5],
            high_price=row[6],
            low_price=row[7],
            close_price=row[8],
            volume=row[9],
            amount=row[10],
            source=row[11],
            is_complete=row[12],
            acquired_at=datetime.fromisoformat(row[13]),
            quality_status=QualityStatus(row[14]),
        )


    def _load_existing_bar_values(
        self, connection, key: BarSeriesKey, bar_times: list[datetime]
    ) -> dict[datetime, tuple[object, ...]]:
        if not bar_times:
            return {}
        placeholders = ", ".join("?" for _ in bar_times)
        rows = connection.execute(
            f"""
            SELECT CAST(bar_time AS VARCHAR), open_price, high_price, low_price, close_price,
                   volume, amount, source, is_complete, quality_status
            FROM bar_hot
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
              AND bar_time IN ({placeholders})
            """,
            (*self._key_values(key), *bar_times),
        ).fetchall()
        return {datetime.fromisoformat(row[0]): tuple(row[1:]) for row in rows}

    def _bar_series_summary(
        self, connection, key: BarSeriesKey
    ) -> tuple[datetime | None, datetime | None, QualityStatus]:
        completed_at, current_at = connection.execute(
            """
            SELECT
              CAST(MAX(bar_time) FILTER (WHERE is_complete) AS VARCHAR),
              CAST(MAX(bar_time) AS VARCHAR)
            FROM bar_hot
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            """,
            self._key_values(key),
        ).fetchone()
        if current_at is None:
            return completed_at, current_at, QualityStatus.PARTIAL
        quality = connection.execute(
            """
            SELECT quality_status FROM bar_hot
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            ORDER BY bar_time DESC
            LIMIT 1
            """,
            self._key_values(key),
        ).fetchone()[0]
        return (
            datetime.fromisoformat(completed_at) if completed_at is not None else None,
            datetime.fromisoformat(current_at),
            QualityStatus(quality),
        )

    def _load_bar_series_state(self, connection, key: BarSeriesKey) -> BarSeriesState | None:
        row = connection.execute(
            """
            SELECT bar_version,
                   CAST(last_completed_bar_time AS VARCHAR),
                   CAST(current_bar_time AS VARCHAR),
                   CAST(last_success_at AS VARCHAR),
                   quality_status, refresh_status, last_error
            FROM bar_series_state
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            """,
            self._key_values(key),
        ).fetchone()
        if row is None:
            return None
        return BarSeriesState(
            key=key,
            bar_version=row[0],
            last_completed_bar_time=(
                datetime.fromisoformat(row[1]) if row[1] is not None else None
            ),
            current_bar_time=datetime.fromisoformat(row[2]) if row[2] is not None else None,
            last_success_at=datetime.fromisoformat(row[3]) if row[3] is not None else None,
            quality_status=QualityStatus(row[4]),
            refresh_status=RefreshStatus(row[5]),
            last_error=row[6],
        )

    def _load_indicator_bundle_state(
        self, connection, key: BarSeriesKey
    ) -> IndicatorBundleState | None:
        row = connection.execute(
            """
            SELECT indicator_version, source_bar_version,
                   CAST(calculated_at AS VARCHAR), refresh_status, last_error
            FROM indicator_bundle_state
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            """,
            self._key_values(key),
        ).fetchone()
        if row is None:
            return None
        return IndicatorBundleState(
            key=key,
            indicator_version=row[0],
            source_bar_version=row[1],
            calculated_at=datetime.fromisoformat(row[2]) if row[2] is not None else None,
            refresh_status=RefreshStatus(row[3]),
            last_error=row[4],
        )

    def upsert_bars(self, bars: Iterable[Bar]) -> None:
        grouped: dict[BarSeriesKey, list[Bar]] = {}
        for bar in bars:
            key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)
            grouped.setdefault(key, []).append(bar)
        if not grouped:
            return
        commits = [
            (
                key,
                self._serialize_bar_commit(key, series),
                max(bar.acquired_at for bar in series),
            )
            for key, series in grouped.items()
        ]
        with self.database.lock:
            connection = self.database.connection
            connection.execute("BEGIN TRANSACTION")
            try:
                for key, serialized, refreshed_at in commits:
                    self._commit_serialized_bars(
                        connection,
                        key,
                        serialized,
                        refreshed_at,
                        update_unchanged_acquired_at=True,
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def list_all_stocks(self) -> list[Stock]:
        with self.database.lock:
            rows = self.database.connection.execute(
                """
                SELECT code, market, name, list_status, list_date
                FROM stock_master ORDER BY market, code
                """
            ).fetchall()
        return [
            Stock(
                code=row[0],
                market=Market(row[1]),
                name=row[2],
                list_status=row[3],
                list_date=row[4],
            )
            for row in rows
        ]

    def list_stocks(
        self,
        query: str | None,
        market: Market | None,
        sort_by: str,
        sort_order: str,
        page: int,
        page_size: int,
        macd_signal: str | None = None,
        macd_zero_axis: str | None = None,
        macd_recent_window: str | None = None,
        kdj_signal: str | None = None,
        kdj_signal_zone: str | None = None,
        kdj_recent_window: str | None = None,
        psy_filter: str | None = None,
        psy_recent_window: str | None = None,
        macd_divergences: list[str] | None = None,
        macd_divergence_cross: str | None = None,
        macd_divergence_recent_window: str | None = None,
        boll_tags: list[str] | None = None,
        boll_position: str | None = None,
        boll_recent_window: str | None = None,
        bbiboll_patterns: list[str] | None = None,
        bbiboll_structure: str | None = None,
        bbiboll_recent_window: str | None = None,
    ) -> StockPage:
        if sort_by not in SORT_COLUMNS:
            raise ValueError(f"不支持的排序字段：{sort_by}")
        normalized_order = sort_order.lower()
        if normalized_order not in {"asc", "desc"}:
            raise ValueError(f"不支持的排序方向：{sort_order}")
        if page < 1 or page_size < 1:
            raise ValueError("页码和每页数量必须大于零")
        if macd_signal is not None and macd_signal not in {
            MacdSignal.GOLDEN_CROSS.value,
            MacdSignal.DEATH_CROSS.value,
        }:
            raise ValueError(f"不支持的 MACD 信号：{macd_signal}")
        if macd_zero_axis is not None and macd_zero_axis not in {
            ZeroAxisPosition.ABOVE.value,
            ZeroAxisPosition.BELOW.value,
        }:
            raise ValueError(f"不支持的 MACD 零轴位置：{macd_zero_axis}")
        if macd_recent_window is not None and macd_recent_window not in _MACD_RECENT_WINDOWS:
            raise ValueError(f"不支持的 MACD 最近时间：{macd_recent_window}")
        if kdj_signal is not None and kdj_signal not in {
            KdjSignal.GOLDEN_CROSS.value,
            KdjSignal.DEATH_CROSS.value,
        }:
            raise ValueError(f"不支持的 KDJ 信号：{kdj_signal}")
        if kdj_signal_zone is not None and kdj_signal_zone not in {
            KdjSignalZone.LOW.value,
            KdjSignalZone.MIDDLE.value,
            KdjSignalZone.HIGH.value,
        }:
            raise ValueError(f"不支持的 KDJ 信号区域：{kdj_signal_zone}")
        if kdj_recent_window is not None and kdj_recent_window not in _KDJ_RECENT_WINDOWS:
            raise ValueError(f"不支持的 KDJ 最近时间：{kdj_recent_window}")
        if psy_filter is not None and psy_filter not in _PSY_FILTERS:
            raise ValueError(f"不支持的 PSY 筛选：{psy_filter}")
        if psy_recent_window is not None and psy_recent_window not in _PSY_RECENT_WINDOWS:
            raise ValueError(f"不支持的 PSY 最近时间：{psy_recent_window}")
        if macd_divergences is not None:
            unsupported_divergences = set(macd_divergences) - _MACD_DIVERGENCE_KEYS.keys()
            if unsupported_divergences:
                unsupported = next(iter(unsupported_divergences))
                raise ValueError(f"不支持的 MACD 背离：{unsupported}")
        if (
            macd_divergence_cross is not None
            and macd_divergence_cross not in _MACD_DIVERGENCE_CROSS
        ):
            raise ValueError(f"不支持的 MACD 背离交叉：{macd_divergence_cross}")
        if (
            macd_divergence_recent_window is not None
            and macd_divergence_recent_window not in _MACD_RECENT_WINDOWS
        ):
            raise ValueError(
                f"不支持的 MACD 背离最近时间：{macd_divergence_recent_window}"
            )
        if boll_tags is not None:
            unsupported = set(boll_tags) - {tag.value for tag in BollTagType}
            if unsupported:
                raise ValueError(f"不支持的 BOLL 标签：{next(iter(unsupported))}")
        if boll_position is not None and boll_position not in {
            position.value for position in BandPosition if position is not BandPosition.UNKNOWN
        }:
            raise ValueError(f"不支持的 BOLL 收盘位置：{boll_position}")
        if boll_recent_window is not None and boll_recent_window not in _BAND_RECENT_WINDOWS:
            raise ValueError(f"不支持的 BOLL 最近时间：{boll_recent_window}")
        if bbiboll_patterns is not None:
            unsupported = set(bbiboll_patterns) - {tag.value for tag in BbiBollTagType}
            if unsupported:
                raise ValueError(f"不支持的 BBIBOLL 标签：{next(iter(unsupported))}")
        if bbiboll_structure is not None and bbiboll_structure not in {
            structure.value
            for structure in BbiStructure
            if structure is not BbiStructure.UNKNOWN
        }:
            raise ValueError(f"不支持的 BBIBOLL 结构：{bbiboll_structure}")
        if (
            bbiboll_recent_window is not None
            and bbiboll_recent_window not in _BAND_RECENT_WINDOWS
        ):
            raise ValueError(f"不支持的 BBIBOLL 最近时间：{bbiboll_recent_window}")

        conditions: list[str] = []
        parameters: list[Any] = []
        if query:
            conditions.append("(s.code LIKE ? OR s.name LIKE ?)")
            parameters.extend((f"{query}%", f"%{query}%"))
        if market is not None:
            conditions.append("s.market = ?")
            parameters.append(market.value)
        if macd_signal is not None:
            conditions.append("m.signal_type = ?")
            parameters.append(macd_signal)
        if macd_zero_axis is not None:
            conditions.append("m.zero_axis = ?")
            parameters.append(macd_zero_axis)
        if macd_recent_window is not None:
            if macd_signal is None:
                conditions.append("m.signal_type <> 'none'")
            conditions.append("m.recent_signal_days IS NOT NULL")
            conditions.append("m.recent_signal_days BETWEEN 0 AND ?")
            parameters.append(_MACD_RECENT_WINDOWS[macd_recent_window])
        if any(value is not None for value in (kdj_signal, kdj_signal_zone, kdj_recent_window)):
            conditions.append("kdj.quality NOT IN ('error', 'insufficient')")
        if kdj_signal is not None:
            conditions.append("kdj.signal_type = ?")
            parameters.append(kdj_signal)
        elif kdj_signal_zone is not None or kdj_recent_window is not None:
            conditions.append("kdj.signal_type IN ('golden_cross', 'death_cross')")
        if kdj_signal_zone is not None:
            conditions.append("kdj.signal_zone = ?")
            parameters.append(kdj_signal_zone)
        if kdj_recent_window is not None:
            conditions.append("kdj.recent_signal_days IS NOT NULL")
            conditions.append("kdj.recent_signal_days BETWEEN 0 AND ?")
            parameters.append(_KDJ_RECENT_WINDOWS[kdj_recent_window])
        if psy_filter is not None or psy_recent_window is not None:
            conditions.append("psy.quality NOT IN ('error', 'insufficient')")
        if psy_filter in _PSY_FILTERS:
            conditions.append("psy.signal_type = ?")
            parameters.append(psy_filter)
        elif psy_recent_window is not None:
            conditions.append(
                "psy.signal_type IN ('above_75', 'below_25', 'cross_up_50', 'cross_down_50')"
            )
        if psy_recent_window is not None:
            conditions.append("psy.recent_signal_days IS NOT NULL")
            conditions.append("psy.recent_signal_days BETWEEN 0 AND ?")
            parameters.append(_PSY_RECENT_WINDOWS[psy_recent_window])
        if (
            macd_divergences
            or macd_divergence_cross is not None
            or macd_divergence_recent_window is not None
        ):
            divergence_conditions = [
                "d.market = s.market",
                "d.code = s.code",
                "d.period = '1d'",
                "d.adjustment = 'qfq'",
                "d.is_valid = TRUE",
            ]
            if macd_divergences:
                selected_types = [
                    _MACD_DIVERGENCE_KEYS[divergence]
                    for divergence in dict.fromkeys(macd_divergences)
                ]
                divergence_conditions.append(
                    "(" + " OR ".join(
                        "(d.direction = ? AND d.status = ?)"
                        for _ in selected_types
                    ) + ")"
                )
                parameters.extend(
                    value for selected_type in selected_types for value in selected_type
                )
            if macd_divergence_cross is not None:
                operator = "<>" if macd_divergence_cross == "present" else "="
                divergence_conditions.append(
                    f"d.corresponding_signal {operator} 'none'"
                )
            if macd_divergence_recent_window is not None:
                divergence_conditions.append("d.recent_days <= ?")
                parameters.append(
                    _MACD_RECENT_WINDOWS[macd_divergence_recent_window]
                )
            conditions.append(
                "EXISTS (SELECT 1 FROM indicator_macd_divergence d WHERE "
                + " AND ".join(divergence_conditions)
                + ")"
            )
        if any(value is not None for value in (boll_tags, boll_position, boll_recent_window)):
            conditions.append("boll.quality NOT IN ('error', 'insufficient')")
        if boll_position is not None:
            conditions.append("boll.position = ?")
            parameters.append(boll_position)
        if boll_tags or boll_recent_window is not None:
            tag_conditions = [
                "bt.market = s.market",
                "bt.code = s.code",
                "bt.period = '1d'",
                "bt.adjustment = 'qfq'",
                "bt.quality NOT IN ('error', 'insufficient')",
            ]
            if boll_tags:
                unique_tags = list(dict.fromkeys(boll_tags))
                tag_conditions.append(
                    "bt.tag_type IN (" + ", ".join("?" for _ in unique_tags) + ")"
                )
                parameters.extend(unique_tags)
            if boll_recent_window is not None:
                tag_conditions.append("bt.recent_days BETWEEN 0 AND ?")
                parameters.append(_BAND_RECENT_WINDOWS[boll_recent_window])
            conditions.append(
                "EXISTS (SELECT 1 FROM indicator_boll_tag bt WHERE "
                + " AND ".join(tag_conditions)
                + ")"
            )
        if any(
            value is not None
            for value in (bbiboll_patterns, bbiboll_structure, bbiboll_recent_window)
        ):
            conditions.append("bbiboll.quality NOT IN ('error', 'insufficient')")
        if bbiboll_structure is not None:
            conditions.append("bbiboll.structure = ?")
            parameters.append(bbiboll_structure)
        if bbiboll_patterns or bbiboll_recent_window is not None:
            pattern_conditions = [
                "bbt.market = s.market",
                "bbt.code = s.code",
                "bbt.period = '1d'",
                "bbt.adjustment = 'qfq'",
                "bbt.quality NOT IN ('error', 'insufficient')",
            ]
            if bbiboll_patterns:
                unique_patterns = list(dict.fromkeys(bbiboll_patterns))
                pattern_conditions.append(
                    "bbt.tag_type IN (" + ", ".join("?" for _ in unique_patterns) + ")"
                )
                parameters.extend(unique_patterns)
            if bbiboll_recent_window is not None:
                pattern_conditions.append("bbt.recent_days BETWEEN 0 AND ?")
                parameters.append(_BAND_RECENT_WINDOWS[bbiboll_recent_window])
            conditions.append(
                "EXISTS (SELECT 1 FROM indicator_bbiboll_tag bbt WHERE "
                + " AND ".join(pattern_conditions)
                + ")"
            )
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        offset = (page - 1) * page_size

        with self.database.lock:
            connection = self.database.connection
            total = connection.execute(
                f"""
                SELECT COUNT(*)
                FROM stock_master s
                {_MACD_JOIN}
                {_KDJ_JOIN}
                {_PSY_JOIN}
                {_BOLL_JOIN}
                {_BBIBOLL_JOIN}
                {where_clause}
                """,
                parameters,
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT {_QUOTE_COLUMNS}
                FROM stock_master s
                LEFT JOIN latest_quote q
                  ON q.market = s.market AND q.code = s.code
                {_MACD_JOIN}
                {_KDJ_JOIN}
                {_PSY_JOIN}
                {_BOLL_JOIN}
                {_BBIBOLL_JOIN}
                {where_clause}
                ORDER BY {SORT_COLUMNS[sort_by]} {normalized_order.upper()} NULLS LAST,
                         s.market ASC, s.code ASC
                LIMIT ? OFFSET ?
                """,
                [*parameters, page_size, offset],
            ).fetchall()
        return StockPage(
            items=[self._stock_quote_row(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    def get_stock(self, market: Market, code: str) -> StockQuoteRow | None:
        with self.database.lock:
            row = self.database.connection.execute(
                f"""
                SELECT {_QUOTE_COLUMNS}
                FROM stock_master s
                LEFT JOIN latest_quote q
                  ON q.market = s.market AND q.code = s.code
                {_MACD_JOIN}
                {_KDJ_JOIN}
                {_PSY_JOIN}
                {_BOLL_JOIN}
                {_BBIBOLL_JOIN}
                WHERE s.market = ? AND s.code = ?
                """,
                (market.value, code),
            ).fetchone()
        return None if row is None else self._stock_quote_row(row)

    def market_summary(self, stale_after_seconds: int, now: datetime) -> MarketSummary:
        if stale_after_seconds < 0:
            raise ValueError("陈旧阈值不能为负数")
        with self.database.lock:
            row = self.database.connection.execute(
                """
                SELECT total, rising, falling, flat, amount,
                       CAST(market_time AS VARCHAR)
                FROM market_summary_batch
                ORDER BY finished_at DESC, run_id DESC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                row = self.database.connection.execute(
                    """
                    SELECT
                      COUNT(*), 0, 0, 0, 0.0, NULL
                    FROM stock_master
                    """
                ).fetchone()
        last_updated_at = None if row[5] is None else datetime.fromisoformat(row[5])
        stale_before = now - timedelta(seconds=stale_after_seconds)
        return MarketSummary(
            total=row[0],
            rising=row[1],
            falling=row[2],
            flat=row[3],
            amount=float(row[4]),
            market_status="open" if self._is_market_open(now) else "closed",
            last_updated_at=last_updated_at,
            stale=last_updated_at is None or last_updated_at < stale_before,
        )

    def data_status(self) -> DataStatus:
        with self.database.lock:
            row = self.database.connection.execute(
                """
                SELECT
                  (SELECT COUNT(*) FROM stock_master),
                  (SELECT COUNT(*) FROM latest_quote),
                  (SELECT COUNT(*) FROM quote_snapshot_hot),
                  (SELECT COUNT(*) FROM bar_hot),
                  CAST((SELECT MAX(captured_at) FROM latest_quote) AS VARCHAR)
                """
            ).fetchone()
            latest_success = self.database.connection.execute(
                """
                SELECT CAST(finished_at AS VARCHAR), CAST(market_time AS VARCHAR)
                FROM ingestion_run
                WHERE kind = 'snapshot' AND status = 'success'
                ORDER BY finished_at DESC NULLS LAST, started_at DESC, run_id DESC
                LIMIT 1
                """
            ).fetchone()
            latest_failure = self.database.connection.execute(
                """
                SELECT CAST(finished_at AS VARCHAR)
                FROM ingestion_run
                WHERE kind = 'snapshot' AND status = 'failed'
                ORDER BY finished_at DESC NULLS LAST, started_at DESC, run_id DESC
                LIMIT 1
                """
            ).fetchone()
            latest_run = self.database.connection.execute(
                """
                SELECT expected_row_count, actual_row_count, quality_status
                FROM ingestion_run
                WHERE kind = 'snapshot'
                ORDER BY finished_at DESC NULLS LAST, started_at DESC, run_id DESC
                LIMIT 1
                """
            ).fetchone()
        expected = None if latest_run is None else latest_run[0]
        actual = None if latest_run is None else latest_run[1]
        return DataStatus(
            stock_count=row[0],
            latest_quote_count=row[1],
            snapshot_count=row[2],
            bar_count=row[3],
            latest_captured_at=None if row[4] is None else datetime.fromisoformat(row[4]),
            latest_success_at=(
                None if latest_success is None or latest_success[0] is None
                else datetime.fromisoformat(latest_success[0])
            ),
            latest_failure_at=(
                None if latest_failure is None or latest_failure[0] is None
                else datetime.fromisoformat(latest_failure[0])
            ),
            latest_market_time=(
                None if latest_success is None or latest_success[1] is None
                else datetime.fromisoformat(latest_success[1])
            ),
            snapshot_expected_count=expected,
            snapshot_actual_count=actual,
            snapshot_coverage_ratio=(
                None if expected in (None, 0) or actual is None else actual / expected
            ),
            snapshot_quality_status=None if latest_run is None else latest_run[2],
        )

    def upsert_macd(self, calculation: MacdCalculation, adjustment: str = "qfq") -> None:
        self._validate_macd_identity(calculation)
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.diff,
                point.dea,
                point.histogram,
                point.signal_type.value,
                point.zero_axis.value,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        divergence_rows = [
            (
                event.market.value,
                event.code,
                event.period,
                adjustment,
                event.direction.value,
                event.status.value,
                event.anchor_one_time,
                event.anchor_one_price,
                event.anchor_one_diff,
                event.anchor_two_time,
                event.anchor_two_price,
                event.anchor_two_diff,
                event.pivot_time,
                event.pivot_price,
                event.pivot_diff,
                event.detected_at,
                event.updated_at,
                event.calculated_at,
                event.quality.value,
                event.confirmed_at,
                event.invalidated_at,
                event.is_valid,
                event.corresponding_signal.value,
                event.corresponding_signal_time,
                event.recent_days,
            )
            for event in calculation.divergences
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_macd_latest (
                      market, code, period, adjustment, calculated_at, market_time, diff,
                      dea, histogram, signal_type, signal_date,
                      recent_signal_days, recent_signal_label, zero_axis,
                      status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.diff,
                        summary.dea,
                        summary.histogram,
                        summary.signal_type.value,
                        summary.signal_date,
                        summary.recent_signal_days,
                        summary.recent_signal_label,
                        summary.zero_axis.value,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM indicator_macd_series
                    WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                    """,
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT OR REPLACE INTO indicator_macd_series (
                          market, code, period, adjustment, bar_time, diff, dea, histogram,
                          signal_type, zero_axis, is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                connection.execute(
                    """
                    DELETE FROM indicator_macd_divergence
                    WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                    """,
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if divergence_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_macd_divergence (
                          market, code, period, adjustment, direction, status,
                          anchor_one_time, anchor_one_price, anchor_one_diff,
                          anchor_two_time, anchor_two_price, anchor_two_diff,
                          pivot_time, pivot_price, pivot_diff, detected_at,
                          updated_at, calculated_at, quality,
                          confirmed_at, invalidated_at, is_valid,
                          corresponding_signal, corresponding_signal_time, recent_days
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        divergence_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_macd(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> MacdCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), diff, dea, histogram,
                       signal_type, CAST(signal_date AS VARCHAR),
                       recent_signal_days, recent_signal_label, zero_axis,
                       status, is_intraday, quality
                FROM indicator_macd_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR),
                       diff, dea, histogram, signal_type, zero_axis,
                       is_intraday, quality
                FROM indicator_macd_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
            divergence_rows = connection.execute(
                """
                SELECT market, code, period, direction, status,
                       CAST(anchor_one_time AS VARCHAR), anchor_one_price, anchor_one_diff,
                       CAST(anchor_two_time AS VARCHAR), anchor_two_price, anchor_two_diff,
                       CAST(pivot_time AS VARCHAR), pivot_price, pivot_diff,
                       CAST(detected_at AS VARCHAR), CAST(updated_at AS VARCHAR),
                       CAST(calculated_at AS VARCHAR), quality,
                       CAST(confirmed_at AS VARCHAR), CAST(invalidated_at AS VARCHAR),
                       is_valid, corresponding_signal,
                       CAST(corresponding_signal_time AS VARCHAR), recent_days
                FROM indicator_macd_divergence
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY detected_at ASC, direction ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = MacdSummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=None if summary_row[4] is None else datetime.fromisoformat(summary_row[4]),
            diff=summary_row[5],
            dea=summary_row[6],
            histogram=summary_row[7],
            signal_type=MacdSignal(summary_row[8]),
            signal_date=None if summary_row[9] is None else date.fromisoformat(summary_row[9]),
            recent_signal_days=summary_row[10],
            recent_signal_label=summary_row[11],
            zero_axis=ZeroAxisPosition(summary_row[12]),
            status=summary_row[13],
            is_intraday=summary_row[14],
            quality=MacdQuality(summary_row[15]),
        )
        points = tuple(
            MacdPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                diff=row[4],
                dea=row[5],
                histogram=row[6],
                signal_type=MacdSignal(row[7]),
                zero_axis=ZeroAxisPosition(row[8]),
                is_intraday=row[9],
                quality=MacdQuality(row[10]),
            )
            for row in point_rows
        )
        divergences = tuple(
            MacdDivergenceEvent(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                direction=MacdDivergenceDirection(row[3]),
                status=MacdDivergenceStatus(row[4]),
                anchor_one_time=datetime.fromisoformat(row[5]),
                anchor_one_price=row[6],
                anchor_one_diff=row[7],
                anchor_two_time=datetime.fromisoformat(row[8]),
                anchor_two_price=row[9],
                anchor_two_diff=row[10],
                pivot_time=datetime.fromisoformat(row[11]),
                pivot_price=row[12],
                pivot_diff=row[13],
                detected_at=datetime.fromisoformat(row[14]),
                updated_at=datetime.fromisoformat(row[15]),
                calculated_at=datetime.fromisoformat(row[16]),
                quality=MacdQuality(row[17]),
                confirmed_at=None if row[18] is None else datetime.fromisoformat(row[18]),
                invalidated_at=None if row[19] is None else datetime.fromisoformat(row[19]),
                is_valid=row[20],
                corresponding_signal=MacdSignal(row[21]),
                corresponding_signal_time=(
                    None if row[22] is None else datetime.fromisoformat(row[22])
                ),
                recent_days=row[23],
            )
            for row in divergence_rows
        )
        return MacdCalculation(summary=summary, points=points, divergences=divergences)

    @staticmethod
    def _validate_macd_identity(calculation: MacdCalculation) -> None:
        summary = calculation.summary
        identity = (summary.market, summary.code, summary.period)
        if any(
            (point.market, point.code, point.period) != identity
            for point in calculation.points
        ):
            raise ValueError("MACD 点与摘要标识不一致")
        if any(
            (event.market, event.code, event.period) != identity
            for event in calculation.divergences
        ):
            raise ValueError("MACD 背离事件与摘要标识不一致")
        if any(
            (event.calculated_at, event.quality)
            != (summary.calculated_at, summary.quality)
            for event in calculation.divergences
        ):
            raise ValueError("MACD 背离事件与摘要计算元数据不一致")

    def upsert_kdj(self, calculation: KdjCalculation, adjustment: str = "qfq") -> None:
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.k_value,
                point.d_value,
                point.j_value,
                point.signal_type.value,
                point.signal_zone.value,
                point.current_zone.value,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_kdj_latest (
                      market, code, period, adjustment, calculated_at, market_time,
                      k_value, d_value, j_value, current_zone, signal_type,
                      signal_time, signal_zone, recent_signal_days,
                      recent_signal_label, status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.k_value,
                        summary.d_value,
                        summary.j_value,
                        summary.current_zone.value,
                        summary.signal_type.value,
                        summary.signal_time,
                        summary.signal_zone.value,
                        summary.recent_signal_days,
                        summary.recent_signal_label,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM indicator_kdj_series
                    WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                    """,
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_kdj_series (
                          market, code, period, adjustment, bar_time, k_value, d_value,
                          j_value, signal_type, signal_zone, current_zone,
                          is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_kdj(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> KdjCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), k_value, d_value, j_value,
                       current_zone, signal_type, CAST(signal_time AS VARCHAR),
                       signal_zone, recent_signal_days, recent_signal_label,
                       status, is_intraday, quality
                FROM indicator_kdj_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR),
                       k_value, d_value, j_value, signal_type, signal_zone,
                       current_zone, is_intraday, quality
                FROM indicator_kdj_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = KdjSummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=(
                None if summary_row[4] is None else datetime.fromisoformat(summary_row[4])
            ),
            k_value=summary_row[5],
            d_value=summary_row[6],
            j_value=summary_row[7],
            current_zone=KdjZone(summary_row[8]),
            signal_type=KdjSignal(summary_row[9]),
            signal_time=(
                None if summary_row[10] is None else datetime.fromisoformat(summary_row[10])
            ),
            signal_zone=KdjSignalZone(summary_row[11]),
            recent_signal_days=summary_row[12],
            recent_signal_label=summary_row[13],
            status=summary_row[14],
            is_intraday=summary_row[15],
            quality=KdjQuality(summary_row[16]),
        )
        points = tuple(
            KdjPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                k_value=row[4],
                d_value=row[5],
                j_value=row[6],
                signal_type=KdjSignal(row[7]),
                signal_zone=KdjSignalZone(row[8]),
                current_zone=KdjZone(row[9]),
                is_intraday=row[10],
                quality=KdjQuality(row[11]),
            )
            for row in point_rows
        )
        return KdjCalculation(summary=summary, points=points)

    def upsert_psy(self, calculation: PsyCalculation, adjustment: str = "qfq") -> None:
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.value,
                point.ma_value,
                point.zone.value,
                point.signal_type.value,
                point.ma_signal_type.value,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_psy_latest (
                      market, code, period, adjustment, calculated_at, market_time, value, ma_value,
                      zone, signal_type, ma_signal_type, signal_time, recent_signal_days,
                      recent_signal_label, status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.value,
                        summary.ma_value,
                        summary.zone.value,
                        summary.signal_type.value,
                        summary.ma_signal_type.value,
                        summary.signal_time,
                        summary.recent_signal_days,
                        summary.recent_signal_label,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM indicator_psy_series
                    WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                    """,
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_psy_series (
                          market, code, period, adjustment, bar_time, value, ma_value, zone,
                          signal_type, ma_signal_type, is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_psy(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> PsyCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), value, ma_value, zone, signal_type,
                       ma_signal_type, CAST(signal_time AS VARCHAR), recent_signal_days,
                       recent_signal_label, status, is_intraday, quality
                FROM indicator_psy_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR),
                       value, ma_value, zone, signal_type, ma_signal_type, is_intraday, quality
                FROM indicator_psy_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = PsySummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=(
                None if summary_row[4] is None else datetime.fromisoformat(summary_row[4])
            ),
            value=summary_row[5],
            ma_value=summary_row[6],
            zone=PsyZone(summary_row[7]),
            signal_type=PsySignal(summary_row[8]),
            ma_signal_type=PsyMaSignal(summary_row[9]),
            signal_time=(
                None if summary_row[10] is None else datetime.fromisoformat(summary_row[10])
            ),
            recent_signal_days=summary_row[11],
            recent_signal_label=summary_row[12],
            status=summary_row[13],
            is_intraday=summary_row[14],
            quality=PsyQuality(summary_row[15]),
        )
        points = tuple(
            PsyPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                value=row[4],
                ma_value=row[5],
                zone=PsyZone(row[6]),
                signal_type=PsySignal(row[7]),
                ma_signal_type=PsyMaSignal(row[8]),
                is_intraday=row[9],
                quality=PsyQuality(row[10]),
            )
            for row in point_rows
        )
        return PsyCalculation(summary=summary, points=points)

    def upsert_dmi(self, calculation: DmiCalculation, adjustment: str = "qfq") -> None:
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.pdi,
                point.mdi,
                point.adx,
                point.adxr,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_dmi_latest (
                      market, code, period, adjustment, calculated_at, market_time, pdi, mdi,
                      adx, adxr, status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.pdi,
                        summary.mdi,
                        summary.adx,
                        summary.adxr,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM indicator_dmi_series
                    WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                    """,
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_dmi_series (
                          market, code, period, adjustment, bar_time, pdi, mdi, adx, adxr,
                          is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_dmi(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> DmiCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), pdi, mdi, adx, adxr,
                       status, is_intraday, quality
                FROM indicator_dmi_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR),
                       pdi, mdi, adx, adxr, is_intraday, quality
                FROM indicator_dmi_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = DmiSummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=(
                None if summary_row[4] is None else datetime.fromisoformat(summary_row[4])
            ),
            pdi=summary_row[5],
            mdi=summary_row[6],
            adx=summary_row[7],
            adxr=summary_row[8],
            status=summary_row[9],
            is_intraday=summary_row[10],
            quality=DmiQuality(summary_row[11]),
        )
        points = tuple(
            DmiPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                pdi=row[4],
                mdi=row[5],
                adx=row[6],
                adxr=row[7],
                is_intraday=row[8],
                quality=DmiQuality(row[9]),
            )
            for row in point_rows
        )
        return DmiCalculation(summary=summary, points=points)

    def upsert_boll(self, calculation: BollCalculation, adjustment: str = "qfq") -> None:
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.middle,
                point.upper,
                point.lower,
                point.bandwidth,
                point.percent_b,
                point.position.value,
                point.volatility.value,
                point.run_state.value,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        tag_rows = [
            (
                tag.market.value,
                tag.code,
                tag.period,
                adjustment,
                tag.tag_type.value,
                tag.tag_time,
                tag.is_intraday,
                tag.recent_days,
                summary.calculated_at,
                tag.quality.value,
            )
            for tag in calculation.tags
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_boll_latest (
                      market, code, period, adjustment, calculated_at, market_time,
                      middle, upper, lower, bandwidth, percent_b,
                      position, volatility, run_state, status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.middle,
                        summary.upper,
                        summary.lower,
                        summary.bandwidth,
                        summary.percent_b,
                        summary.position.value,
                        summary.volatility.value,
                        summary.run_state.value,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    "DELETE FROM indicator_boll_series WHERE market = ? AND code = ? AND period = ? AND adjustment = ?",
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                connection.execute(
                    "DELETE FROM indicator_boll_tag WHERE market = ? AND code = ? AND period = ? AND adjustment = ?",
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_boll_series (
                          market, code, period, adjustment, bar_time, middle, upper, lower,
                          bandwidth, percent_b, position, volatility, run_state,
                          is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                if tag_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_boll_tag (
                          market, code, period, adjustment, tag_type, tag_time, is_intraday,
                          recent_days, calculated_at, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        tag_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_boll(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> BollCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), middle, upper, lower,
                       bandwidth, percent_b, position, volatility, run_state,
                       status, is_intraday, quality
                FROM indicator_boll_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR), middle,
                       upper, lower, bandwidth, percent_b, position, volatility,
                       run_state, is_intraday, quality
                FROM indicator_boll_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
            tag_rows = connection.execute(
                """
                SELECT market, code, period, tag_type, CAST(tag_time AS VARCHAR),
                       is_intraday, recent_days, quality
                FROM indicator_boll_tag
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY tag_time ASC, tag_type ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = BollSummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=(
                None if summary_row[4] is None else datetime.fromisoformat(summary_row[4])
            ),
            middle=summary_row[5],
            upper=summary_row[6],
            lower=summary_row[7],
            bandwidth=summary_row[8],
            percent_b=summary_row[9],
            position=BandPosition(summary_row[10]),
            volatility=BandVolatility(summary_row[11]),
            run_state=BandRunState(summary_row[12]),
            status=summary_row[13],
            is_intraday=summary_row[14],
            quality=BandQuality(summary_row[15]),
        )
        points = tuple(
            BollPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                middle=row[4],
                upper=row[5],
                lower=row[6],
                bandwidth=row[7],
                percent_b=row[8],
                position=BandPosition(row[9]),
                volatility=BandVolatility(row[10]),
                run_state=BandRunState(row[11]),
                is_intraday=row[12],
                quality=BandQuality(row[13]),
            )
            for row in point_rows
        )
        tags = tuple(
            BollTag(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                tag_type=BollTagType(row[3]),
                tag_time=datetime.fromisoformat(row[4]),
                is_intraday=row[5],
                recent_days=row[6],
                quality=BandQuality(row[7]),
            )
            for row in tag_rows
        )
        return BollCalculation(summary=summary, points=points, tags=tags)

    def upsert_bbiboll(
        self, calculation: BbiBollCalculation, adjustment: str = "qfq"
    ) -> None:
        summary = calculation.summary
        point_rows = [
            (
                point.market.value,
                point.code,
                point.period,
                adjustment,
                point.bar_time,
                point.middle,
                point.upper,
                point.lower,
                point.bandwidth,
                point.percent_b,
                point.position.value,
                point.volatility.value,
                point.run_state.value,
                point.middle_direction.value,
                point.structure.value,
                point.is_intraday,
                point.quality.value,
            )
            for point in calculation.points
        ]
        tag_rows = [
            (
                tag.market.value,
                tag.code,
                tag.period,
                adjustment,
                tag.tag_type.value,
                tag.tag_time,
                tag.is_intraday,
                tag.recent_days,
                summary.calculated_at,
                tag.quality.value,
            )
            for tag in calculation.tags
        ]
        with self.database.lock:
            connection = self.database.connection
            owns_transaction = not getattr(
                self, "_indicator_bundle_transaction_active", False
            )
            if owns_transaction:
                connection.execute("BEGIN TRANSACTION")
            try:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO indicator_bbiboll_latest (
                      market, code, period, adjustment, calculated_at, market_time,
                      middle, upper, lower, bandwidth, percent_b,
                      position, volatility, run_state, middle_direction,
                      structure, status, is_intraday, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary.market.value,
                        summary.code,
                        summary.period,
                        adjustment,
                        summary.calculated_at,
                        summary.market_time,
                        summary.middle,
                        summary.upper,
                        summary.lower,
                        summary.bandwidth,
                        summary.percent_b,
                        summary.position.value,
                        summary.volatility.value,
                        summary.run_state.value,
                        summary.middle_direction.value,
                        summary.structure.value,
                        summary.status,
                        summary.is_intraday,
                        summary.quality.value,
                    ),
                )
                connection.execute(
                    "DELETE FROM indicator_bbiboll_series WHERE market = ? AND code = ? AND period = ? AND adjustment = ?",
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                connection.execute(
                    "DELETE FROM indicator_bbiboll_tag WHERE market = ? AND code = ? AND period = ? AND adjustment = ?",
                    (summary.market.value, summary.code, summary.period, adjustment),
                )
                if point_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_bbiboll_series (
                          market, code, period, adjustment, bar_time, middle, upper, lower,
                          bandwidth, percent_b, position, volatility, run_state,
                          middle_direction, structure, is_intraday, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        point_rows,
                    )
                if tag_rows:
                    connection.executemany(
                        """
                        INSERT INTO indicator_bbiboll_tag (
                          market, code, period, adjustment, tag_type, tag_time, is_intraday,
                          recent_days, calculated_at, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        tag_rows,
                    )
                if owns_transaction:
                    connection.execute("COMMIT")
            except Exception:
                if owns_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get_bbiboll(
        self, market: Market, code: str, period: str = "1d", adjustment: str | None = None
    ) -> BbiBollCalculation | None:
        adjustment = adjustment or ("none" if period == "1m" else "qfq")
        with self.database.lock:
            connection = self.database.connection
            summary_row = connection.execute(
                """
                SELECT market, code, period, CAST(calculated_at AS VARCHAR),
                       CAST(market_time AS VARCHAR), middle, upper, lower,
                       bandwidth, percent_b, position, volatility, run_state,
                       middle_direction, structure, status, is_intraday, quality
                FROM indicator_bbiboll_latest
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                """,
                (market.value, code, period, adjustment),
            ).fetchone()
            if summary_row is None:
                return None
            point_rows = connection.execute(
                """
                SELECT market, code, period, CAST(bar_time AS VARCHAR), middle,
                       upper, lower, bandwidth, percent_b, position, volatility,
                       run_state, middle_direction, structure, is_intraday, quality
                FROM indicator_bbiboll_series
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
            tag_rows = connection.execute(
                """
                SELECT market, code, period, tag_type, CAST(tag_time AS VARCHAR),
                       is_intraday, recent_days, quality
                FROM indicator_bbiboll_tag
                WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
                ORDER BY tag_time ASC, tag_type ASC
                """,
                (market.value, code, period, adjustment),
            ).fetchall()
        summary = BbiBollSummary(
            market=Market(summary_row[0]),
            code=summary_row[1],
            period=summary_row[2],
            calculated_at=datetime.fromisoformat(summary_row[3]),
            market_time=(
                None if summary_row[4] is None else datetime.fromisoformat(summary_row[4])
            ),
            middle=summary_row[5],
            upper=summary_row[6],
            lower=summary_row[7],
            bandwidth=summary_row[8],
            percent_b=summary_row[9],
            position=BandPosition(summary_row[10]),
            volatility=BandVolatility(summary_row[11]),
            run_state=BandRunState(summary_row[12]),
            middle_direction=BbiDirection(summary_row[13]),
            structure=BbiStructure(summary_row[14]),
            status=summary_row[15],
            is_intraday=summary_row[16],
            quality=BandQuality(summary_row[17]),
        )
        points = tuple(
            BbiBollPoint(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                bar_time=datetime.fromisoformat(row[3]),
                middle=row[4],
                upper=row[5],
                lower=row[6],
                bandwidth=row[7],
                percent_b=row[8],
                position=BandPosition(row[9]),
                volatility=BandVolatility(row[10]),
                run_state=BandRunState(row[11]),
                middle_direction=BbiDirection(row[12]),
                structure=BbiStructure(row[13]),
                is_intraday=row[14],
                quality=BandQuality(row[15]),
            )
            for row in point_rows
        )
        tags = tuple(
            BbiBollTag(
                market=Market(row[0]),
                code=row[1],
                period=row[2],
                tag_type=BbiBollTagType(row[3]),
                tag_time=datetime.fromisoformat(row[4]),
                is_intraday=row[5],
                recent_days=row[6],
                quality=BandQuality(row[7]),
            )
            for row in tag_rows
        )
        return BbiBollCalculation(summary=summary, points=points, tags=tags)

    def get_bars(
        self,
        market: Market,
        code: str,
        period: str,
        start: datetime,
        end: datetime,
        adjustment: str,
    ) -> list[Bar]:
        with self.database.lock:
            rows = self.database.connection.execute(
                """
                SELECT code, market, period, adjustment, CAST(bar_time AS VARCHAR),
                       open_price, high_price, low_price, close_price,
                       volume, amount, source, is_complete,
                       CAST(acquired_at AS VARCHAR), quality_status
                FROM bar_hot
                WHERE market = ? AND code = ? AND period = ?
                  AND adjustment = ? AND bar_time BETWEEN ? AND ?
                ORDER BY bar_time ASC
                """,
                (market.value, code, period, adjustment, start, end),
            ).fetchall()
        return [
            Bar(
                code=row[0],
                market=Market(row[1]),
                period=row[2],
                adjustment=row[3],
                bar_time=datetime.fromisoformat(row[4]),
                open_price=row[5],
                high_price=row[6],
                low_price=row[7],
                close_price=row[8],
                volume=row[9],
                amount=row[10],
                source=row[11],
                is_complete=row[12],
                acquired_at=datetime.fromisoformat(row[13]),
                quality_status=QualityStatus(row[14]),
            )
            for row in rows
        ]

    def snapshot_count(self) -> int:
        with self.database.lock:
            return self.database.connection.execute(
                "SELECT COUNT(*) FROM quote_snapshot_hot"
            ).fetchone()[0]

    def snapshot_count_for_date(self, trade_date: date) -> int:
        with self.database.lock:
            return self.database.connection.execute(
                """
                SELECT COUNT(*) FROM quote_snapshot_hot
                WHERE CAST(timezone('Asia/Shanghai', captured_at) AS DATE) = ?
                """,
                [trade_date],
            ).fetchone()[0]

    def pending_snapshot_dates(self, through_date: date) -> list[date]:
        with self.database.lock:
            rows = self.database.connection.execute(
                """
                SELECT DISTINCT CAST(timezone('Asia/Shanghai', captured_at) AS DATE)
                FROM quote_snapshot_hot
                WHERE CAST(timezone('Asia/Shanghai', captured_at) AS DATE) <= ?
                ORDER BY 1
                """,
                [through_date],
            ).fetchall()
        return [row[0] for row in rows]

    def copy_snapshots_to_parquet(self, trade_date: date, path: Path) -> None:
        with self.database.lock:
            table = self.database.connection.execute(
                """
                SELECT * FROM quote_snapshot_hot
                WHERE CAST(timezone('Asia/Shanghai', captured_at) AS DATE) = ?
                ORDER BY market, code, captured_at
                """,
                [trade_date],
            ).to_arrow_table()
        pq.write_table(table, path)

    @staticmethod
    def parquet_count(path: Path) -> int:
        return pq.read_metadata(path).num_rows

    def merge_snapshot_parquet(self, target: Path, temporary: Path) -> int:
        hot_table = pq.read_table(temporary)
        if not target.exists():
            return hot_table.num_rows

        existing_table = pq.read_table(target)
        with self.database.lock:
            connection = self.database.connection
            connection.register(_ARCHIVE_EXISTING_RELATION, existing_table)
            connection.register(_ARCHIVE_HOT_RELATION, hot_table)
            try:
                merged = connection.execute(
                    f"""
                    SELECT * EXCLUDE (_archive_priority, _identity_rank)
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY market, code, captured_at
                            ORDER BY _archive_priority DESC
                        ) AS _identity_rank
                        FROM (
                            SELECT *, 0 AS _archive_priority
                            FROM {_ARCHIVE_EXISTING_RELATION}
                            UNION ALL
                            SELECT *, 1 AS _archive_priority
                            FROM {_ARCHIVE_HOT_RELATION}
                        )
                    )
                    WHERE _identity_rank = 1
                    ORDER BY market, code, captured_at
                    """
                ).to_arrow_table()
            finally:
                connection.unregister(_ARCHIVE_HOT_RELATION)
                connection.unregister(_ARCHIVE_EXISTING_RELATION)
        pq.write_table(merged, temporary)
        return merged.num_rows

    def delete_snapshots_for_date(self, trade_date: date) -> None:
        with self.database.lock:
            self.database.connection.execute(
                """
                DELETE FROM quote_snapshot_hot
                WHERE CAST(timezone('Asia/Shanghai', captured_at) AS DATE) = ?
                """,
                [trade_date],
            )

    def _transactional_executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        connection = self.database.connection
        connection.execute("BEGIN TRANSACTION")
        try:
            connection.executemany(sql, rows)
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _quote_values(quote: QuoteSnapshot) -> tuple[Any, ...]:
        return (
            quote.market.value,
            quote.code,
            quote.name,
            quote.captured_at,
            quote.latest_price,
            quote.change_percent,
            quote.change_amount,
            quote.open_price,
            quote.high_price,
            quote.low_price,
            quote.previous_close,
            quote.volume,
            quote.amount,
            quote.turnover_rate,
            quote.total_market_cap,
            quote.source,
            quote.quality_status.value,
        )

    @staticmethod
    def _snapshot_batch(rows: list[tuple[Any, ...]]) -> pa.Table:
        columns = zip(*rows, strict=True)
        arrays = [
            pa.array(column, type=field.type)
            for column, field in zip(columns, _SNAPSHOT_SCHEMA, strict=True)
        ]
        return pa.Table.from_arrays(arrays, schema=_SNAPSHOT_SCHEMA)

    @staticmethod
    def _stock_quote_row(row: tuple[Any, ...]) -> StockQuoteRow:
        return StockQuoteRow(
            code=row[0], market=Market(row[1]), name=row[2], list_status=row[3], list_date=row[4],
            captured_at=None if row[5] is None else datetime.fromisoformat(row[5]),
            latest_price=row[6], change_percent=row[7], change_amount=row[8],
            open_price=row[9], high_price=row[10], low_price=row[11], previous_close=row[12],
            volume=row[13], amount=row[14], turnover_rate=row[15], total_market_cap=row[16],
            source=row[17], quality_status=None if row[18] is None else QualityStatus(row[18]),
            macd_signal_type=None if row[19] is None else MacdSignal(row[19]),
            macd_signal_date=None if row[20] is None else date.fromisoformat(row[20]),
            macd_recent_signal_days=row[21],
            macd_signal_label=row[22],
            macd_zero_axis=None if row[23] is None else ZeroAxisPosition(row[23]),
            macd_quality=None if row[24] is None else MacdQuality(row[24]),
            kdj_signal_type=None if row[25] is None else KdjSignal(row[25]),
            kdj_signal_time=None if row[26] is None else datetime.fromisoformat(row[26]),
            kdj_recent_signal_days=row[27],
            kdj_signal_label=row[28],
            kdj_signal_zone=None if row[29] is None else KdjSignalZone(row[29]),
            kdj_current_zone=None if row[30] is None else KdjZone(row[30]),
            kdj_quality=None if row[31] is None else KdjQuality(row[31]),
            psy_value=row[32],
            psy_zone=None if row[33] is None else PsyZone(row[33]),
            psy_signal_type=None if row[34] is None else PsySignal(row[34]),
            psy_signal_time=None if row[35] is None else datetime.fromisoformat(row[35]),
            psy_recent_signal_days=row[36],
            psy_signal_label=row[37],
            psy_quality=None if row[38] is None else PsyQuality(row[38]),
            macd_divergence_labels=(
                () if row[39] is None else tuple(dict.fromkeys(row[39].split(",")))
            ),
            boll_position=None if row[40] is None else BandPosition(row[40]),
            boll_volatility=None if row[41] is None else BandVolatility(row[41]),
            boll_run_state=None if row[42] is None else BandRunState(row[42]),
            boll_quality=None if row[43] is None else BandQuality(row[43]),
            boll_tags=() if row[44] is None else tuple(dict.fromkeys(row[44].split(","))),
            bbiboll_position=None if row[45] is None else BandPosition(row[45]),
            bbiboll_volatility=(
                None if row[46] is None else BandVolatility(row[46])
            ),
            bbiboll_run_state=None if row[47] is None else BandRunState(row[47]),
            bbiboll_middle_direction=(
                None if row[48] is None else BbiDirection(row[48])
            ),
            bbiboll_structure=None if row[49] is None else BbiStructure(row[49]),
            bbiboll_quality=None if row[50] is None else BandQuality(row[50]),
            bbiboll_tags=(
                () if row[51] is None else tuple(dict.fromkeys(row[51].split(",")))
            ),
        )

    @staticmethod
    def _is_market_open(now: datetime) -> bool:
        shanghai_now = now.astimezone(ZoneInfo("Asia/Shanghai"))
        current_time = shanghai_now.time()
        return shanghai_now.weekday() < 5 and (
            time(9, 30) <= current_time <= time(11, 30)
            or time(13) <= current_time <= time(15)
        )
