from pathlib import Path
from threading import RLock

import duckdb

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stock_master (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  name VARCHAR NOT NULL,
  list_status VARCHAR NOT NULL,
  list_date DATE,
  updated_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (market, code)
);

CREATE TABLE IF NOT EXISTS latest_quote (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  captured_at TIMESTAMPTZ NOT NULL,
  latest_price DOUBLE,
  change_percent DOUBLE,
  change_amount DOUBLE,
  open_price DOUBLE,
  high_price DOUBLE,
  low_price DOUBLE,
  previous_close DOUBLE,
  volume BIGINT,
  amount DOUBLE,
  turnover_rate DOUBLE,
  total_market_cap DOUBLE,
  source VARCHAR NOT NULL,
  quality_status VARCHAR NOT NULL,
  PRIMARY KEY (market, code)
);

CREATE TABLE IF NOT EXISTS quote_snapshot_hot AS
SELECT * FROM latest_quote WHERE FALSE;

CREATE UNIQUE INDEX IF NOT EXISTS snapshot_identity
ON quote_snapshot_hot (market, code, captured_at);

CREATE TABLE IF NOT EXISTS bar_hot (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  open_price DOUBLE NOT NULL,
  high_price DOUBLE NOT NULL,
  low_price DOUBLE NOT NULL,
  close_price DOUBLE NOT NULL,
  volume BIGINT NOT NULL,
  amount DOUBLE NOT NULL,
  source VARCHAR NOT NULL,
  is_complete BOOLEAN NOT NULL,
  acquired_at TIMESTAMPTZ NOT NULL,
  quality_status VARCHAR NOT NULL,
  updated_version BIGINT NOT NULL DEFAULT 1,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS bar_series_state (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_version BIGINT NOT NULL DEFAULT 0,
  last_completed_bar_time TIMESTAMPTZ,
  current_bar_time TIMESTAMPTZ,
  last_success_at TIMESTAMPTZ,
  quality_status VARCHAR NOT NULL DEFAULT 'partial',
  refresh_status VARCHAR NOT NULL DEFAULT 'preparing',
  last_error VARCHAR,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS bar_replace_all_version (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  replace_all_version BIGINT NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_bundle_state (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  indicator_version BIGINT NOT NULL DEFAULT 0,
  source_bar_version BIGINT NOT NULL DEFAULT 0,
  calculated_at TIMESTAMPTZ,
  refresh_status VARCHAR NOT NULL DEFAULT 'preparing',
  last_error VARCHAR,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS ingestion_run (
  run_id UUID PRIMARY KEY,
  kind VARCHAR NOT NULL,
  started_at TIMESTAMPTZ NOT NULL,
  finished_at TIMESTAMPTZ,
  source VARCHAR NOT NULL,
  market_time TIMESTAMPTZ,
  expected_row_count BIGINT,
  actual_row_count BIGINT,
  row_count BIGINT NOT NULL DEFAULT 0,
  status VARCHAR NOT NULL,
  quality_status VARCHAR,
  error_message VARCHAR,
  market VARCHAR,
  code VARCHAR,
  period VARCHAR,
  adjustment VARCHAR,
  invalid_row_count BIGINT
);

CREATE TABLE IF NOT EXISTS bar_range_check (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  range_start TIMESTAMPTZ NOT NULL,
  range_end TIMESTAMPTZ NOT NULL,
  checked_at TIMESTAMPTZ NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  source VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  quality_status VARCHAR NOT NULL,
  raw_row_count BIGINT NOT NULL,
  valid_row_count BIGINT NOT NULL,
  invalid_row_count BIGINT NOT NULL,
  PRIMARY KEY (
    market, code, period, adjustment, range_start, range_end
  )
);

CREATE TABLE IF NOT EXISTS market_summary_batch (
  run_id UUID PRIMARY KEY,
  market_time TIMESTAMPTZ NOT NULL,
  total BIGINT NOT NULL,
  rising BIGINT NOT NULL,
  falling BIGINT NOT NULL,
  flat BIGINT NOT NULL,
  amount DOUBLE NOT NULL,
  source VARCHAR NOT NULL,
  quality_status VARCHAR NOT NULL,
  finished_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS trading_calendar (
  trade_date DATE PRIMARY KEY,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS indicator_macd_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  diff DOUBLE,
  dea DOUBLE,
  histogram DOUBLE,
  signal_type VARCHAR NOT NULL,
  signal_date DATE,
  recent_signal_days INTEGER,
  recent_signal_label VARCHAR NOT NULL,
  zero_axis VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_macd_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  diff DOUBLE,
  dea DOUBLE,
  histogram DOUBLE,
  signal_type VARCHAR NOT NULL,
  zero_axis VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_kdj_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  k_value DOUBLE,
  d_value DOUBLE,
  j_value DOUBLE,
  current_zone VARCHAR NOT NULL,
  signal_type VARCHAR NOT NULL,
  signal_time TIMESTAMPTZ,
  signal_zone VARCHAR NOT NULL,
  recent_signal_days INTEGER,
  recent_signal_label VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_kdj_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  k_value DOUBLE,
  d_value DOUBLE,
  j_value DOUBLE,
  signal_type VARCHAR NOT NULL,
  signal_zone VARCHAR NOT NULL,
  current_zone VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_psy_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  value DOUBLE,
  ma_value DOUBLE,
  zone VARCHAR NOT NULL,
  signal_type VARCHAR NOT NULL,
  ma_signal_type VARCHAR NOT NULL,
  signal_time TIMESTAMPTZ,
  recent_signal_days INTEGER,
  recent_signal_label VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_psy_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  value DOUBLE,
  ma_value DOUBLE,
  zone VARCHAR NOT NULL,
  signal_type VARCHAR NOT NULL,
  ma_signal_type VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_dmi_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  pdi DOUBLE,
  mdi DOUBLE,
  adx DOUBLE,
  adxr DOUBLE,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_dmi_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  pdi DOUBLE,
  mdi DOUBLE,
  adx DOUBLE,
  adxr DOUBLE,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_boll_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  middle DOUBLE,
  upper DOUBLE,
  lower DOUBLE,
  bandwidth DOUBLE,
  percent_b DOUBLE,
  position VARCHAR NOT NULL,
  volatility VARCHAR NOT NULL,
  run_state VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_boll_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  middle DOUBLE NOT NULL,
  upper DOUBLE NOT NULL,
  lower DOUBLE NOT NULL,
  bandwidth DOUBLE,
  percent_b DOUBLE NOT NULL,
  position VARCHAR NOT NULL,
  volatility VARCHAR NOT NULL,
  run_state VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_boll_tag (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  tag_type VARCHAR NOT NULL,
  tag_time TIMESTAMPTZ NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  recent_days INTEGER,
  calculated_at TIMESTAMPTZ NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, tag_type, tag_time)
);

CREATE TABLE IF NOT EXISTS indicator_bbiboll_latest (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  market_time TIMESTAMPTZ,
  middle DOUBLE,
  upper DOUBLE,
  lower DOUBLE,
  bandwidth DOUBLE,
  percent_b DOUBLE,
  position VARCHAR NOT NULL,
  volatility VARCHAR NOT NULL,
  run_state VARCHAR NOT NULL,
  middle_direction VARCHAR NOT NULL,
  structure VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment)
);

CREATE TABLE IF NOT EXISTS indicator_bbiboll_series (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  bar_time TIMESTAMPTZ NOT NULL,
  middle DOUBLE NOT NULL,
  upper DOUBLE NOT NULL,
  lower DOUBLE NOT NULL,
  bandwidth DOUBLE,
  percent_b DOUBLE NOT NULL,
  position VARCHAR NOT NULL,
  volatility VARCHAR NOT NULL,
  run_state VARCHAR NOT NULL,
  middle_direction VARCHAR NOT NULL,
  structure VARCHAR NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, bar_time)
);

CREATE TABLE IF NOT EXISTS indicator_bbiboll_tag (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  tag_type VARCHAR NOT NULL,
  tag_time TIMESTAMPTZ NOT NULL,
  is_intraday BOOLEAN NOT NULL,
  recent_days INTEGER,
  calculated_at TIMESTAMPTZ NOT NULL,
  quality VARCHAR NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, tag_type, tag_time)
);

CREATE TABLE IF NOT EXISTS indicator_macd_divergence (
  market VARCHAR NOT NULL,
  code VARCHAR NOT NULL,
  period VARCHAR NOT NULL,
  adjustment VARCHAR NOT NULL,
  direction VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  anchor_one_time TIMESTAMPTZ NOT NULL,
  anchor_one_price DOUBLE NOT NULL,
  anchor_one_diff DOUBLE NOT NULL,
  anchor_two_time TIMESTAMPTZ NOT NULL,
  anchor_two_price DOUBLE NOT NULL,
  anchor_two_diff DOUBLE NOT NULL,
  pivot_time TIMESTAMPTZ NOT NULL,
  pivot_price DOUBLE NOT NULL,
  pivot_diff DOUBLE NOT NULL,
  detected_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  calculated_at TIMESTAMPTZ NOT NULL,
  quality VARCHAR NOT NULL,
  confirmed_at TIMESTAMPTZ,
  invalidated_at TIMESTAMPTZ,
  is_valid BOOLEAN NOT NULL,
  corresponding_signal VARCHAR NOT NULL,
  corresponding_signal_time TIMESTAMPTZ,
  recent_days INTEGER NOT NULL,
  PRIMARY KEY (market, code, period, adjustment, direction, detected_at)
);
"""

MIGRATION_SQL = (
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS market_time TIMESTAMPTZ",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS expected_row_count BIGINT",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS actual_row_count BIGINT",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS quality_status VARCHAR",
    "ALTER TABLE bar_hot ADD COLUMN IF NOT EXISTS acquired_at TIMESTAMPTZ",
    "ALTER TABLE bar_hot ADD COLUMN IF NOT EXISTS quality_status VARCHAR",
    "ALTER TABLE bar_hot ADD COLUMN IF NOT EXISTS updated_version BIGINT DEFAULT 1",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS market VARCHAR",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS code VARCHAR",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS period VARCHAR",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS adjustment VARCHAR",
    "ALTER TABLE ingestion_run ADD COLUMN IF NOT EXISTS invalid_row_count BIGINT",
    "ALTER TABLE bar_range_check ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ",
    ("UPDATE ingestion_run SET actual_row_count = row_count WHERE actual_row_count IS NULL"),
    "UPDATE bar_range_check SET expires_at = checked_at WHERE expires_at IS NULL",
    "UPDATE bar_hot SET acquired_at = bar_time WHERE acquired_at IS NULL",
    (
        "UPDATE bar_hot SET quality_status = "
        "CASE WHEN is_complete THEN 'ok' ELSE 'partial' END "
        "WHERE quality_status IS NULL"
    ),
    "UPDATE bar_hot SET updated_version = 1 WHERE updated_version IS NULL",
    "ALTER TABLE bar_hot ALTER COLUMN updated_version SET NOT NULL",
    """
    CREATE TABLE IF NOT EXISTS bar_series_state (
      market VARCHAR NOT NULL,
      code VARCHAR NOT NULL,
      period VARCHAR NOT NULL,
      adjustment VARCHAR NOT NULL,
      bar_version BIGINT NOT NULL DEFAULT 0,
      last_completed_bar_time TIMESTAMPTZ,
      current_bar_time TIMESTAMPTZ,
      last_success_at TIMESTAMPTZ,
      quality_status VARCHAR NOT NULL DEFAULT 'partial',
      refresh_status VARCHAR NOT NULL DEFAULT 'preparing',
      last_error VARCHAR,
      PRIMARY KEY (market, code, period, adjustment)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS indicator_bundle_state (
      market VARCHAR NOT NULL,
      code VARCHAR NOT NULL,
      period VARCHAR NOT NULL,
      adjustment VARCHAR NOT NULL,
      indicator_version BIGINT NOT NULL DEFAULT 0,
      source_bar_version BIGINT NOT NULL DEFAULT 0,
      calculated_at TIMESTAMPTZ,
      refresh_status VARCHAR NOT NULL DEFAULT 'preparing',
      last_error VARCHAR,
      PRIMARY KEY (market, code, period, adjustment)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bar_replace_all_version (
      market VARCHAR NOT NULL,
      code VARCHAR NOT NULL,
      period VARCHAR NOT NULL,
      adjustment VARCHAR NOT NULL,
      replace_all_version BIGINT NOT NULL,
      PRIMARY KEY (market, code, period, adjustment)
    )
    """,
    """
    INSERT INTO bar_series_state (
      market, code, period, adjustment, bar_version,
      last_completed_bar_time, current_bar_time, last_success_at,
      quality_status, refresh_status, last_error
    )
    SELECT
      market, code, period, adjustment, 1,
      MAX(bar_time) FILTER (WHERE is_complete),
      MAX(bar_time),
      MAX(acquired_at),
      CASE
        WHEN COUNT(*) FILTER (WHERE quality_status = 'error') > 0 THEN 'error'
        WHEN COUNT(*) FILTER (WHERE quality_status = 'stale') > 0 THEN 'stale'
        WHEN COUNT(*) FILTER (WHERE quality_status = 'partial') > 0 THEN 'partial'
        ELSE 'ok'
      END,
      'fresh',
      NULL
    FROM bar_hot
    GROUP BY market, code, period, adjustment
    ON CONFLICT (market, code, period, adjustment) DO NOTHING
    """,
    "DROP INDEX IF EXISTS indicator_macd_divergence_filter",
    "ALTER TABLE indicator_macd_divergence ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ",
    "ALTER TABLE indicator_macd_divergence ADD COLUMN IF NOT EXISTS calculated_at TIMESTAMPTZ",
    "ALTER TABLE indicator_macd_divergence ADD COLUMN IF NOT EXISTS quality VARCHAR",
    (
        "UPDATE indicator_macd_divergence "
        "SET updated_at = COALESCE(updated_at, pivot_time, detected_at) "
        "WHERE updated_at IS NULL"
    ),
    (
        "UPDATE indicator_macd_divergence AS d "
        "SET calculated_at = COALESCE("
        "calculated_at, "
        "(SELECT m.calculated_at FROM indicator_macd_latest AS m "
        "WHERE m.market = d.market AND m.code = d.code AND m.period = d.period), "
        "updated_at, detected_at) "
        "WHERE calculated_at IS NULL"
    ),
    (
        "UPDATE indicator_macd_divergence AS d "
        "SET quality = COALESCE("
        "quality, "
        "(SELECT m.quality FROM indicator_macd_latest AS m "
        "WHERE m.market = d.market AND m.code = d.code AND m.period = d.period), "
        "'ok') "
        "WHERE quality IS NULL"
    ),
    "ALTER TABLE indicator_macd_divergence ALTER COLUMN updated_at SET NOT NULL",
    "ALTER TABLE indicator_macd_divergence ALTER COLUMN calculated_at SET NOT NULL",
    "ALTER TABLE indicator_macd_divergence ALTER COLUMN quality SET NOT NULL",
    "ALTER TABLE indicator_psy_latest ADD COLUMN IF NOT EXISTS ma_value DOUBLE",
    "ALTER TABLE indicator_psy_latest ADD COLUMN IF NOT EXISTS ma_signal_type VARCHAR",
    (
        "UPDATE indicator_psy_latest SET ma_signal_type = 'none' "
        "WHERE ma_signal_type IS NULL"
    ),
    "ALTER TABLE indicator_psy_latest ALTER COLUMN ma_signal_type SET NOT NULL",
    "ALTER TABLE indicator_psy_series ADD COLUMN IF NOT EXISTS ma_value DOUBLE",
    "ALTER TABLE indicator_psy_series ADD COLUMN IF NOT EXISTS ma_signal_type VARCHAR",
    (
        "UPDATE indicator_psy_series SET ma_signal_type = 'none' "
        "WHERE ma_signal_type IS NULL"
    ),
    "ALTER TABLE indicator_psy_series ALTER COLUMN ma_signal_type SET NOT NULL",
    (
        "CREATE INDEX IF NOT EXISTS indicator_macd_divergence_filter "
        "ON indicator_macd_divergence "
        "(market, code, period, direction, status, is_valid, recent_days)"
    ),
)

_ADJUSTMENT_SCOPED_INDICATOR_TABLES = (
    "indicator_macd_latest",
    "indicator_macd_series",
    "indicator_macd_divergence",
    "indicator_kdj_latest",
    "indicator_kdj_series",
    "indicator_psy_latest",
    "indicator_psy_series",
    "indicator_dmi_latest",
    "indicator_dmi_series",
    "indicator_boll_latest",
    "indicator_boll_series",
    "indicator_boll_tag",
    "indicator_bbiboll_latest",
    "indicator_bbiboll_series",
    "indicator_bbiboll_tag",
)


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = duckdb.connect(str(path))
        self.lock = RLock()
        self.initialize()

    def initialize(self) -> None:
        with self.lock:
            self.connection.execute("BEGIN TRANSACTION")
            try:
                self.connection.execute(
                    "DROP INDEX IF EXISTS indicator_macd_divergence_filter"
                )
                legacy_tables = self._rename_legacy_indicator_tables()
                self.connection.execute(SCHEMA_SQL)
                if legacy_tables:
                    self._copy_legacy_indicator_tables(legacy_tables)
                self.connection.execute("COMMIT")
            except Exception:
                self.connection.execute("ROLLBACK")
                raise
            for statement in MIGRATION_SQL:
                self.connection.execute(statement)
            self.connection.execute("BEGIN TRANSACTION")
            try:
                self.connection.execute(
                    "DROP INDEX IF EXISTS indicator_macd_divergence_filter"
                )
                self.connection.execute(
                    "CREATE INDEX indicator_macd_divergence_filter "
                    "ON indicator_macd_divergence "
                    "(market, code, period, adjustment, direction, status, is_valid, recent_days)"
                )
                self.connection.execute("COMMIT")
            except Exception:
                self.connection.execute("ROLLBACK")
                raise

    def _rename_legacy_indicator_tables(self) -> list[tuple[str, str]]:
        legacy_tables: list[tuple[str, str]] = []
        for table in _ADJUSTMENT_SCOPED_INDICATOR_TABLES:
            exists = self.connection.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_name = ?",
                (table,),
            ).fetchone()
            if exists is None:
                continue
            columns = {
                row[1]
                for row in self.connection.execute(
                    f"PRAGMA table_info('{table}')"
                ).fetchall()
            }
            if "adjustment" in columns:
                continue
            legacy = f"{table}__before_adjustment"
            self.connection.execute(f'ALTER TABLE "{table}" RENAME TO "{legacy}"')
            legacy_tables.append((table, legacy))
        return legacy_tables

    def _copy_legacy_indicator_tables(
        self, legacy_tables: list[tuple[str, str]]
    ) -> None:
        for table, legacy in legacy_tables:
            legacy_columns = {
                row[1]
                for row in self.connection.execute(
                    f"PRAGMA table_info('{legacy}')"
                ).fetchall()
            }
            target_columns = self.connection.execute(
                f"PRAGMA table_info('{table}')"
            ).fetchall()
            column_names = [row[1] for row in target_columns]
            expressions = [
                self._migration_source_expression(
                    table, name, data_type, is_not_null, legacy_columns
                )
                for _, name, data_type, is_not_null, *_ in target_columns
            ]
            self.connection.execute(
                f'INSERT INTO "{table}" ({", ".join(column_names)}) '
                f'SELECT {", ".join(expressions)} FROM "{legacy}" AS source'
            )
            self.connection.execute(f'DROP TABLE "{legacy}"')

    def _migration_source_expression(
        self,
        table: str,
        name: str,
        data_type: str,
        is_not_null: bool,
        legacy_columns: set[str],
    ) -> str:
        if name in legacy_columns:
            return f'source."{name}"'
        if name == "adjustment":
            return "'qfq'"
        if table == "indicator_macd_divergence":
            if name == "updated_at":
                candidates = [
                    f'source."{column}"'
                    for column in ("pivot_time", "detected_at")
                    if column in legacy_columns
                ]
                if candidates:
                    return f"COALESCE({', '.join(candidates)})"
            if name in {"calculated_at", "quality"}:
                fallback = (
                    "TIMESTAMPTZ '1970-01-01 00:00:00+00:00'"
                    if name == "calculated_at"
                    else "'insufficient'"
                )
                latest_value = (
                    f"(SELECT latest.{name} FROM indicator_macd_latest AS latest "
                    "WHERE latest.market = source.market "
                    "AND latest.code = source.code "
                    "AND latest.period = source.period "
                    "AND latest.adjustment = 'qfq')"
                )
                time_candidates = [
                    f'source."{column}"'
                    for column in ("pivot_time", "detected_at")
                    if column in legacy_columns
                ]
                candidates = [latest_value]
                if name == "calculated_at":
                    candidates.extend(time_candidates)
                candidates.append(fallback)
                return f"COALESCE({', '.join(candidates)})"
        return self._migration_default_expression(name, data_type, is_not_null)

    @staticmethod
    def _migration_default_expression(
        name: str, data_type: str, is_not_null: bool
    ) -> str:
        text_defaults = {
            "signal_type": "none",
            "recent_signal_label": "暂无",
            "zero_axis": "unknown",
            "status": "insufficient",
            "zone": "unknown",
            "ma_signal_type": "none",
            "signal_zone": "unknown",
            "current_zone": "unknown",
            "position": "unknown",
            "volatility": "unknown",
            "run_state": "unknown",
            "middle_direction": "unknown",
            "structure": "unknown",
            "quality": "insufficient",
        }
        if name in text_defaults:
            return f"'{text_defaults[name]}'"
        if data_type == "BOOLEAN":
            return "FALSE"
        if any(token in data_type for token in ("INT", "DOUBLE", "DECIMAL", "FLOAT")):
            return "0"
        if is_not_null and "TIMESTAMP" in data_type:
            return "TIMESTAMPTZ '1970-01-01 00:00:00+00:00'"
        return "NULL"

    def close(self) -> None:
        with self.lock:
            self.connection.close()
