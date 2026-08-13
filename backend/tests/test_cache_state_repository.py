import asyncio
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb

from a_share_radar.domain.cache_state import BarSeriesKey, RefreshStatus
from a_share_radar.domain.models import QualityStatus
from a_share_radar.services.bbiboll import calculate_bbiboll_series
from a_share_radar.services.boll import calculate_boll_series
from a_share_radar.services.dmi import calculate_dmi_series
from a_share_radar.services.kdj import calculate_kdj_series
from a_share_radar.services.macd import calculate_macd_series
from a_share_radar.services.psy import calculate_psy_series
from a_share_radar.storage.database import Database


def _indicator_calculations(bars, now):
    arguments = {
        "latest_quote": None,
        "trading_days": sorted({bar.bar_time.date() for bar in bars}),
        "now": now,
        "market_open": False,
        "period": bars[0].period,
    }
    return {
        "macd": calculate_macd_series(bars, **arguments),
        "kdj": calculate_kdj_series(bars, **arguments),
        "boll": calculate_boll_series(bars, **arguments),
        "bbiboll": calculate_bbiboll_series(bars, **arguments),
        "psy": calculate_psy_series(bars, **arguments),
        "dmi": calculate_dmi_series(bars, **arguments),
    }


def test_bar_version_only_increments_when_content_changes(repository, fake_source):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)

    first = repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)
    unchanged = repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)
    changed = repository.commit_bars(
        key,
        [
            replace(
                bar,
                close_price=bar.close_price + 1,
                acquired_at=bar.acquired_at + timedelta(minutes=1),
            )
        ],
        refreshed_at=bar.acquired_at + timedelta(minutes=1),
    )

    assert first.bar_version == 1
    assert unchanged.bar_version == 1
    assert changed.bar_version == 2
    assert changed.current_bar_time == bar.bar_time


def test_commit_weekly_bar_replaces_legacy_period_end_key(repository, fake_source):
    timezone = ZoneInfo("Asia/Shanghai")
    template = fake_source.bar_rows[0]
    legacy = replace(
        template,
        period="1w",
        bar_time=datetime(2026, 8, 7, 15, 0, tzinfo=timezone),
        is_complete=True,
        quality_status=QualityStatus.OK,
    )
    canonical = replace(
        legacy,
        bar_time=datetime(2026, 8, 3, 15, 0, tzinfo=timezone),
        close_price=legacy.close_price + 1,
    )
    key = BarSeriesKey(legacy.market, legacy.code, legacy.period, legacy.adjustment)
    repository.commit_bars(key, [legacy], refreshed_at=legacy.acquired_at)

    state = repository.commit_bars(key, [canonical], refreshed_at=canonical.acquired_at)
    snapshot = repository.get_bar_series_snapshot(
        key,
        datetime(2026, 8, 1, tzinfo=timezone),
        datetime(2026, 8, 10, tzinfo=timezone),
    )

    assert state.bar_version == 2
    assert snapshot.bars == (canonical,)
    assert repository.bar_updates_require_replace_all(key, 1) is True
    assert repository.bar_updates_require_replace_all(key, 2) is False


def test_commit_monthly_partial_bar_preserves_complete_legacy_content(
    repository, fake_source
):
    timezone = ZoneInfo("Asia/Shanghai")
    template = fake_source.bar_rows[0]
    legacy = replace(
        template,
        period="1mo",
        bar_time=datetime(2026, 7, 31, 15, 0, tzinfo=timezone),
        is_complete=True,
        quality_status=QualityStatus.OK,
    )
    partial = replace(
        legacy,
        bar_time=datetime(2026, 7, 1, 15, 0, tzinfo=timezone),
        close_price=legacy.close_price + 1,
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
    )
    key = BarSeriesKey(legacy.market, legacy.code, legacy.period, legacy.adjustment)
    repository.commit_bars(key, [legacy], refreshed_at=legacy.acquired_at)

    state = repository.commit_bars(key, [partial], refreshed_at=partial.acquired_at)
    snapshot = repository.get_bar_series_snapshot(
        key,
        datetime(2026, 7, 1, tzinfo=timezone),
        datetime(2026, 8, 1, tzinfo=timezone),
    )

    assert state.bar_version == 2
    assert len(snapshot.bars) == 1
    assert snapshot.bars[0].bar_time == partial.bar_time
    assert snapshot.bars[0].close_price == legacy.close_price
    assert snapshot.bars[0].is_complete is True


def test_commit_partial_period_bar_prefers_existing_complete_canonical_content(
    repository, fake_source
):
    timezone = ZoneInfo("Asia/Shanghai")
    template = fake_source.bar_rows[0]
    canonical = replace(
        template,
        period="1w",
        bar_time=datetime(2026, 8, 3, 15, 0, tzinfo=timezone),
        close_price=15.0,
        source="canonical-newer",
        is_complete=True,
        quality_status=QualityStatus.OK,
    )
    legacy = replace(
        canonical,
        bar_time=datetime(2026, 8, 7, 15, 0, tzinfo=timezone),
        close_price=11.0,
        source="legacy-older",
        acquired_at=canonical.acquired_at - timedelta(days=1),
    )
    partial = replace(
        canonical,
        close_price=16.0,
        source="incoming-partial",
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
    )
    key = BarSeriesKey(canonical.market, canonical.code, canonical.period, canonical.adjustment)
    repository.commit_bars(key, [canonical, legacy], refreshed_at=canonical.acquired_at)

    repository.commit_bars(key, [partial], refreshed_at=partial.acquired_at)
    snapshot = repository.get_bar_series_snapshot(
        key,
        datetime(2026, 8, 1, tzinfo=timezone),
        datetime(2026, 8, 10, tzinfo=timezone),
    )

    assert len(snapshot.bars) == 1
    assert snapshot.bars[0].bar_time == canonical.bar_time
    assert snapshot.bars[0].close_price == 15.0
    assert snapshot.bars[0].source == "canonical-newer"


def test_commit_complete_but_partial_quality_period_bar_preserves_existing_ok(
    repository, fake_source
):
    timezone = ZoneInfo("Asia/Shanghai")
    template = fake_source.bar_rows[0]
    legacy_ok = replace(
        template,
        period="1w",
        bar_time=datetime(2026, 8, 7, 15, 0, tzinfo=timezone),
        close_price=15.0,
        source="legacy-ok",
        is_complete=True,
        quality_status=QualityStatus.OK,
    )
    incoming_partial = replace(
        legacy_ok,
        bar_time=datetime(2026, 8, 3, 15, 0, tzinfo=timezone),
        close_price=11.0,
        source="incoming-partial",
        quality_status=QualityStatus.PARTIAL,
    )
    key = BarSeriesKey(
        legacy_ok.market, legacy_ok.code, legacy_ok.period, legacy_ok.adjustment
    )
    repository.commit_bars(key, [legacy_ok], refreshed_at=legacy_ok.acquired_at)

    repository.commit_bars(
        key, [incoming_partial], refreshed_at=incoming_partial.acquired_at
    )
    snapshot = repository.get_bar_series_snapshot(
        key,
        datetime(2026, 8, 1, tzinfo=timezone),
        datetime(2026, 8, 10, tzinfo=timezone),
    )

    assert len(snapshot.bars) == 1
    assert snapshot.bars[0].bar_time == incoming_partial.bar_time
    assert snapshot.bars[0].close_price == 15.0
    assert snapshot.bars[0].source == "legacy-ok"
    assert snapshot.bars[0].quality_status is QualityStatus.OK


def test_bar_state_tracks_completed_time_quality_and_refresh_lifecycle(
    repository, fake_source
):
    complete = replace(
        fake_source.bar_rows[0], bar_time=fake_source.bar_rows[0].bar_time - timedelta(minutes=1)
    )
    current = replace(
        fake_source.bar_rows[0],
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
    )
    key = BarSeriesKey(current.market, current.code, current.period, current.adjustment)

    refreshing = repository.mark_bar_refreshing(key, current.acquired_at)
    state = repository.commit_bars(key, [complete, current], refreshed_at=current.acquired_at)

    assert refreshing.refresh_status is RefreshStatus.REFRESHING
    assert state.refresh_status is RefreshStatus.FRESH
    assert state.last_completed_bar_time == complete.bar_time
    assert state.current_bar_time == current.bar_time
    assert state.quality_status is QualityStatus.PARTIAL
    assert state.last_success_at == current.acquired_at
    assert state.last_error is None


def test_bar_refresh_failure_preserves_last_successful_version(repository, fake_source):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)
    committed = repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)

    failed = repository.mark_bar_refresh_failed(
        key, bar.acquired_at + timedelta(minutes=1), "上游超时"
    )

    assert committed.bar_version == 1
    assert failed.bar_version == 1
    assert failed.refresh_status is RefreshStatus.FAILED
    assert failed.last_error == "上游超时"


def test_bar_changes_only_returns_rows_updated_after_requested_version(
    repository, fake_source
):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)
    repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)
    changed = replace(bar, close_price=bar.close_price + 1)
    repository.commit_bars(
        key, [changed], refreshed_at=bar.acquired_at + timedelta(minutes=1)
    )

    changes = repository.get_bar_changes_since_version(
        key,
        version=1,
        start=bar.bar_time - timedelta(minutes=1),
        end=bar.bar_time + timedelta(minutes=1),
    )

    assert changes == [changed]


def test_bar_series_snapshot_never_mixes_old_bars_with_new_version(
    repository, fake_source, monkeypatch
):
    old_bar = fake_source.bar_rows[0]
    key = BarSeriesKey(old_bar.market, old_bar.code, old_bar.period, old_bar.adjustment)
    old_state = repository.commit_bars(key, [old_bar], refreshed_at=old_bar.acquired_at)
    new_bar = replace(
        old_bar,
        close_price=old_bar.close_price + 1,
        acquired_at=old_bar.acquired_at + timedelta(minutes=1),
    )
    state_read_started = threading.Event()
    release_state_read = threading.Event()
    commit_started = threading.Event()
    commit_completed = threading.Event()
    snapshot_thread_id: list[int] = []
    snapshot_result = []
    original_load_state = repository._load_bar_series_state

    def blocking_load_state(connection, request_key):
        if snapshot_thread_id and threading.get_ident() == snapshot_thread_id[0]:
            state_read_started.set()
            assert release_state_read.wait(timeout=5)
        return original_load_state(connection, request_key)

    def read_snapshot():
        snapshot_thread_id.append(threading.get_ident())
        snapshot_result.append(
            repository.get_bar_series_snapshot(
                key,
                old_bar.bar_time - timedelta(minutes=1),
                old_bar.bar_time + timedelta(minutes=1),
            )
        )

    def commit_new_bar():
        commit_started.set()
        repository.commit_bars(
            key,
            [new_bar],
            refreshed_at=new_bar.acquired_at,
        )
        commit_completed.set()

    monkeypatch.setattr(repository, "_load_bar_series_state", blocking_load_state)
    snapshot_thread = threading.Thread(target=read_snapshot)
    snapshot_thread.start()
    assert state_read_started.wait(timeout=5)
    commit_thread = threading.Thread(target=commit_new_bar)
    commit_thread.start()
    assert commit_started.wait(timeout=5)
    assert not commit_completed.wait(timeout=0.1)
    release_state_read.set()
    snapshot_thread.join(timeout=5)
    commit_thread.join(timeout=5)

    assert not snapshot_thread.is_alive()
    assert not commit_thread.is_alive()
    assert snapshot_result[0].bars == (old_bar,)
    assert snapshot_result[0].state == old_state
    assert repository.get_bar_series_state(key).bar_version == 2


def test_legacy_upsert_bars_keeps_series_version_and_changes_in_sync(
    repository, fake_source
):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)
    repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)
    changed = replace(bar, close_price=bar.close_price + 1)

    repository.upsert_bars([changed])

    state = repository.get_bar_series_state(key)
    changes = repository.get_bar_changes_since_version(
        key,
        version=1,
        start=bar.bar_time - timedelta(minutes=1),
        end=bar.bar_time + timedelta(minutes=1),
    )
    assert state is not None
    assert state.bar_version == 2
    assert changes == [changed]


def test_legacy_upsert_bars_updates_acquisition_time_without_bumping_version(
    repository, fake_source
):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)
    repository.commit_bars(key, [bar], refreshed_at=bar.acquired_at)
    refreshed = replace(bar, acquired_at=bar.acquired_at + timedelta(seconds=30))

    repository.upsert_bars([refreshed])

    state = repository.get_bar_series_state(key)
    saved = repository.get_bars(
        bar.market,
        bar.code,
        bar.period,
        bar.bar_time,
        bar.bar_time,
        bar.adjustment,
    )
    assert state is not None
    assert state.bar_version == 1
    assert saved == [refreshed]


def test_incomplete_bar_cannot_replace_completed_bar_but_completed_correction_can(
    repository, fake_source
):
    completed = fake_source.bar_rows[0]
    key = BarSeriesKey(
        completed.market,
        completed.code,
        completed.period,
        completed.adjustment,
    )
    first = repository.commit_bars(key, [completed], refreshed_at=completed.acquired_at)
    incomplete = replace(
        completed,
        close_price=completed.close_price + 1,
        is_complete=False,
        quality_status=QualityStatus.PARTIAL,
        acquired_at=completed.acquired_at + timedelta(minutes=1),
    )

    ignored = repository.commit_bars(
        key, [incomplete], refreshed_at=incomplete.acquired_at
    )
    repository.upsert_bars([incomplete])
    stored_after_incomplete = repository.get_bars(
        completed.market,
        completed.code,
        completed.period,
        completed.bar_time,
        completed.bar_time,
        completed.adjustment,
    )
    corrected = replace(
        completed,
        close_price=completed.close_price + 2,
        acquired_at=completed.acquired_at + timedelta(minutes=2),
    )

    updated = repository.commit_bars(
        key, [corrected], refreshed_at=corrected.acquired_at
    )

    assert first.bar_version == 1
    assert ignored.bar_version == 1
    assert stored_after_incomplete == [completed]
    assert updated.bar_version == 2
    assert repository.get_bars(
        completed.market,
        completed.code,
        completed.period,
        completed.bar_time,
        completed.bar_time,
        completed.adjustment,
    ) == [corrected]


def test_indicator_bundle_tracks_source_version_and_refresh_lifecycle(
    repository, fake_source
):
    bar = fake_source.bar_rows[0]
    key = BarSeriesKey(bar.market, bar.code, bar.period, bar.adjustment)

    refreshing = repository.mark_indicator_refreshing(key, source_bar_version=3)
    failed = repository.mark_indicator_refresh_failed(
        key, source_bar_version=3, message="指标计算失败"
    )

    assert refreshing.indicator_version == 0
    assert refreshing.source_bar_version == 0
    assert refreshing.refresh_status is RefreshStatus.REFRESHING
    assert failed.indicator_version == 0
    assert failed.source_bar_version == 0
    assert failed.refresh_status is RefreshStatus.FAILED
    assert failed.last_error == "指标计算失败"


def test_commit_indicator_bundle_advances_source_without_version_for_metadata_only_change(
    repository, fake_source
):
    bars = [fake_source.bar_rows[0]]
    now = bars[-1].acquired_at
    key = BarSeriesKey(bars[0].market, bars[0].code, bars[0].period, bars[0].adjustment)
    calculations = _indicator_calculations(bars, now)
    repository.commit_bars(key, bars, refreshed_at=now)

    first = repository.commit_indicator_bundle(
        key,
        source_bar_version=1,
        calculated_at=now,
        **calculations,
    )
    metadata_only = {
        name: replace(calculation, summary=replace(calculation.summary, calculated_at=now + timedelta(minutes=1)))
        for name, calculation in calculations.items()
    }
    repository.commit_bars(
        key,
        [replace(bars[-1], close_price=bars[-1].close_price + 1)],
        refreshed_at=now + timedelta(minutes=1),
    )
    second = repository.commit_indicator_bundle(
        key,
        source_bar_version=2,
        calculated_at=now + timedelta(minutes=1),
        **metadata_only,
    )

    assert first.indicator_version == 1
    assert first.source_bar_version == 1
    assert second.indicator_version == 1
    assert second.source_bar_version == 2
    assert second.calculated_at == now + timedelta(minutes=1)
    assert second.refresh_status is RefreshStatus.FRESH


def test_indicator_bundle_is_isolated_by_adjustment(repository, fake_source):
    base_bar = replace(fake_source.bar_rows[1], close_price=40.0)
    qfq_bar = replace(base_bar, adjustment="qfq")
    hfq_bar = replace(base_bar, adjustment="hfq", close_price=130.0)
    qfq_key = BarSeriesKey(qfq_bar.market, qfq_bar.code, qfq_bar.period, "qfq")
    hfq_key = BarSeriesKey(hfq_bar.market, hfq_bar.code, hfq_bar.period, "hfq")
    qfq_calculations = _indicator_calculations([qfq_bar], qfq_bar.acquired_at)
    hfq_calculations = _indicator_calculations([hfq_bar], hfq_bar.acquired_at)
    qfq_calculations["macd"] = replace(
        qfq_calculations["macd"],
        summary=replace(qfq_calculations["macd"].summary, diff=40.0),
    )
    hfq_calculations["macd"] = replace(
        hfq_calculations["macd"],
        summary=replace(hfq_calculations["macd"].summary, diff=130.0),
    )

    repository.commit_bars(qfq_key, [qfq_bar], refreshed_at=qfq_bar.acquired_at)
    repository.commit_indicator_bundle(
        qfq_key,
        source_bar_version=1,
        calculated_at=qfq_bar.acquired_at,
        **qfq_calculations,
    )
    repository.commit_bars(hfq_key, [hfq_bar], refreshed_at=hfq_bar.acquired_at)
    repository.commit_indicator_bundle(
        hfq_key,
        source_bar_version=1,
        calculated_at=hfq_bar.acquired_at,
        **hfq_calculations,
    )

    qfq_snapshot = repository.get_indicator_bundle_snapshot(qfq_key)
    hfq_snapshot = repository.get_indicator_bundle_snapshot(hfq_key)

    assert qfq_snapshot is not None
    assert hfq_snapshot is not None
    assert qfq_snapshot.macd is not None
    assert hfq_snapshot.macd is not None
    assert qfq_snapshot.macd.summary.diff == 40.0
    assert hfq_snapshot.macd.summary.diff == 130.0
    assert qfq_snapshot.state.key == qfq_key
    assert hfq_snapshot.state.key == hfq_key
    assert qfq_snapshot.state.source_bar_version == 1
    assert hfq_snapshot.state.source_bar_version == 1
    assert (
        qfq_snapshot.macd,
        qfq_snapshot.kdj,
        qfq_snapshot.boll,
        qfq_snapshot.bbiboll,
        qfq_snapshot.psy,
        qfq_snapshot.dmi,
    ) == tuple(qfq_calculations.values())
    assert (
        hfq_snapshot.macd,
        hfq_snapshot.kdj,
        hfq_snapshot.boll,
        hfq_snapshot.bbiboll,
        hfq_snapshot.psy,
        hfq_snapshot.dmi,
    ) == tuple(hfq_calculations.values())


def test_partial_indicator_bundle_commit_keeps_failed_indicator_and_complete_source_version(
    repository, fake_source
):
    bars = [fake_source.bar_rows[0]]
    now = bars[-1].acquired_at
    key = BarSeriesKey(bars[0].market, bars[0].code, bars[0].period, bars[0].adjustment)
    calculations = _indicator_calculations(bars, now)
    repository.commit_bars(key, bars, refreshed_at=now)
    repository.commit_indicator_bundle(
        key,
        source_bar_version=1,
        calculated_at=now,
        **calculations,
    )
    changed_macd = replace(
        calculations["macd"],
        summary=replace(calculations["macd"].summary, status="新版 MACD"),
    )
    repository.commit_bars(
        key,
        [replace(bars[-1], close_price=bars[-1].close_price + 1)],
        refreshed_at=now + timedelta(minutes=1),
    )

    failed = repository.commit_indicator_bundle(
        key,
        source_bar_version=2,
        calculated_at=now + timedelta(minutes=1),
        macd=changed_macd,
        kdj=None,
        boll=calculations["boll"],
        bbiboll=calculations["bbiboll"],
        psy=calculations["psy"],
        dmi=calculations["dmi"],
    )

    assert failed.indicator_version == 2
    assert failed.source_bar_version == 1
    assert failed.refresh_status is RefreshStatus.FAILED
    assert repository.get_macd(key.market, key.code, key.period) == changed_macd
    assert repository.get_kdj(key.market, key.code, key.period) == calculations["kdj"]

    recovered = repository.commit_indicator_bundle(
        key,
        source_bar_version=2,
        calculated_at=now + timedelta(minutes=2),
        macd=changed_macd,
        kdj=calculations["kdj"],
        boll=calculations["boll"],
        bbiboll=calculations["bbiboll"],
        psy=calculations["psy"],
        dmi=calculations["dmi"],
    )
    assert recovered.indicator_version == 2
    assert recovered.source_bar_version == 2
    assert recovered.refresh_status is RefreshStatus.FRESH


async def test_indicator_bundle_snapshot_blocks_commit_and_returns_one_version(
    repository, fake_source, monkeypatch
):
    snapshot_reader = repository.get_indicator_bundle_snapshot
    bars = [fake_source.bar_rows[0]]
    now = bars[0].acquired_at
    key = BarSeriesKey(bars[0].market, bars[0].code, bars[0].period, bars[0].adjustment)
    calculations = _indicator_calculations(bars, now)
    repository.commit_bars(key, bars, refreshed_at=now)
    repository.commit_indicator_bundle(
        key,
        source_bar_version=1,
        calculated_at=now,
        **calculations,
    )
    repository.commit_bars(
        key,
        [replace(bars[0], close_price=bars[0].close_price + 1)],
        refreshed_at=now + timedelta(minutes=1),
    )
    changed_calculations = {
        name: replace(
            calculation,
            summary=replace(calculation.summary, status=f"版本 2 {name}"),
        )
        for name, calculation in calculations.items()
    }
    snapshot_started = threading.Event()
    release_snapshot = threading.Event()
    original_get_macd = repository.get_macd

    def blocking_get_macd(*args, **kwargs):
        snapshot_started.set()
        assert release_snapshot.wait(timeout=5)
        return original_get_macd(*args, **kwargs)

    monkeypatch.setattr(repository, "get_macd", blocking_get_macd)
    snapshot_task = asyncio.create_task(asyncio.to_thread(snapshot_reader, key))
    assert await asyncio.to_thread(snapshot_started.wait, 5)
    commit_task = asyncio.create_task(
        asyncio.to_thread(
            repository.commit_indicator_bundle,
            key,
            source_bar_version=2,
            calculated_at=now + timedelta(minutes=1),
            **changed_calculations,
        )
    )
    try:
        await asyncio.sleep(0.05)
        assert not commit_task.done()
        release_snapshot.set()
        snapshot = await snapshot_task
        await commit_task
    finally:
        release_snapshot.set()

    assert snapshot is not None
    assert snapshot.state.source_bar_version == 1
    assert (
        snapshot.macd,
        snapshot.kdj,
        snapshot.boll,
        snapshot.bbiboll,
        snapshot.psy,
        snapshot.dmi,
    ) == tuple(calculations.values())
    latest = repository.get_indicator_bundle_snapshot(key)
    assert latest is not None
    assert latest.state.source_bar_version == 2
    assert (
        latest.macd,
        latest.kdj,
        latest.boll,
        latest.bbiboll,
        latest.psy,
        latest.dmi,
    ) == tuple(changed_calculations.values())


def test_database_migration_versions_existing_bar_series_at_one(tmp_path, fake_source):
    database_path = tmp_path / "旧版K线.duckdb"
    bar = fake_source.bar_rows[0]
    connection = duckdb.connect(str(database_path))
    connection.execute(
        """
        CREATE TABLE bar_hot (
          market VARCHAR NOT NULL, code VARCHAR NOT NULL, period VARCHAR NOT NULL,
          adjustment VARCHAR NOT NULL, bar_time TIMESTAMPTZ NOT NULL,
          open_price DOUBLE NOT NULL, high_price DOUBLE NOT NULL,
          low_price DOUBLE NOT NULL, close_price DOUBLE NOT NULL,
          volume BIGINT NOT NULL, amount DOUBLE NOT NULL, source VARCHAR NOT NULL,
          is_complete BOOLEAN NOT NULL,
          PRIMARY KEY (market, code, period, adjustment, bar_time)
        )
        """
    )
    connection.execute(
        """
        INSERT INTO bar_hot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            bar.market.value,
            bar.code,
            bar.period,
            bar.adjustment,
            bar.bar_time,
            bar.open_price,
            bar.high_price,
            bar.low_price,
            bar.close_price,
            bar.volume,
            bar.amount,
            bar.source,
            bar.is_complete,
        ),
    )
    connection.close()

    database = Database(database_path)
    try:
        state = database.connection.execute(
            """
            SELECT bar_version, refresh_status
            FROM bar_series_state
            WHERE market = ? AND code = ? AND period = ? AND adjustment = ?
            """,
            (bar.market.value, bar.code, bar.period, bar.adjustment),
        ).fetchone()
        updated_version = database.connection.execute(
            "SELECT updated_version FROM bar_hot"
        ).fetchone()[0]
        nullable = database.connection.execute(
            """
            SELECT "notnull"
            FROM pragma_table_info('bar_hot')
            WHERE name = 'updated_version'
            """
        ).fetchone()[0]
    finally:
        database.close()

    assert state == (1, RefreshStatus.FRESH.value)
    assert updated_version == 1
    assert nullable is True


def test_database_migration_preserves_existing_indicator_rows_as_qfq(tmp_path):
    database_path = tmp_path / "旧版指标.duckdb"
    database = Database(database_path)
    database.connection.execute("DROP TABLE indicator_macd_latest")
    database.connection.execute(
        """
        CREATE TABLE indicator_macd_latest (
          market VARCHAR NOT NULL, code VARCHAR NOT NULL, period VARCHAR NOT NULL,
          calculated_at TIMESTAMPTZ NOT NULL, market_time TIMESTAMPTZ,
          diff DOUBLE, dea DOUBLE, histogram DOUBLE, signal_type VARCHAR NOT NULL,
          signal_date DATE, recent_signal_days INTEGER,
          recent_signal_label VARCHAR NOT NULL, zero_axis VARCHAR NOT NULL,
          status VARCHAR NOT NULL, is_intraday BOOLEAN NOT NULL,
          quality VARCHAR NOT NULL, PRIMARY KEY (market, code, period)
        )
        """
    )
    database.connection.execute(
        """
        INSERT INTO indicator_macd_latest VALUES (
          'SH', '600519', '1d', '2026-08-06 15:05:00+08:00',
          '2026-08-06 15:00:00+08:00', 40, 30, 20, 'none', NULL, NULL,
          '暂无', 'above', 'ready', FALSE, 'ok'
        )
        """
    )
    database.close()

    migrated = Database(database_path)
    migrated.close()
    reopened = Database(database_path)
    try:
        rows = reopened.connection.execute(
            """
            SELECT adjustment, diff
            FROM indicator_macd_latest
            WHERE market = 'SH' AND code = '600519' AND period = '1d'
            """
        ).fetchall()
        primary_key_columns = [
            row[1]
            for row in reopened.connection.execute(
                "PRAGMA table_info('indicator_macd_latest')"
            ).fetchall()
            if row[5]
        ]
    finally:
        reopened.close()

    assert rows == [("qfq", 40.0)]
    assert primary_key_columns == ["market", "code", "period", "adjustment"]


def test_database_migration_rebuilds_minimal_indicator_tables_without_losing_rows(
    tmp_path,
):
    database_path = tmp_path / "极简旧版指标.duckdb"
    connection = duckdb.connect(str(database_path))
    connection.execute(
        """
        CREATE TABLE indicator_macd_latest (
          market VARCHAR NOT NULL,
          code VARCHAR NOT NULL,
          period VARCHAR NOT NULL,
          diff DOUBLE
        )
        """
    )
    connection.execute(
        "INSERT INTO indicator_macd_latest VALUES ('SH', '600519', '1d', 40)"
    )
    connection.execute(
        """
        CREATE TABLE indicator_boll_series (
          market VARCHAR NOT NULL,
          code VARCHAR NOT NULL,
          period VARCHAR NOT NULL,
          middle DOUBLE
        )
        """
    )
    connection.execute(
        "INSERT INTO indicator_boll_series VALUES ('SH', '600519', '1d', 100)"
    )
    connection.close()

    migrated = Database(database_path)
    migrated.close()
    reopened = Database(database_path)
    try:
        macd = reopened.connection.execute(
            """
            SELECT adjustment, diff, epoch(calculated_at), signal_type, quality
            FROM indicator_macd_latest
            """
        ).fetchall()
        boll = reopened.connection.execute(
            """
            SELECT adjustment, middle, epoch(bar_time), upper, lower, percent_b, quality
            FROM indicator_boll_series
            """
        ).fetchall()
    finally:
        reopened.close()

    assert macd == [("qfq", 40.0, 0.0, "none", "insufficient")]
    assert boll == [("qfq", 100.0, 0.0, 0.0, 0.0, 0.0, "insufficient")]
