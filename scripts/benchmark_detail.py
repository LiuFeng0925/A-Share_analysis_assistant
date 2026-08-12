"""测量详情聚合、周期切换热缓存和无变化增量响应。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any
from urllib import error, parse, request

DEFAULT_TIMEOUT_SECONDS = 5.0
RequestResult = tuple[int, dict[str, Any]] | tuple[int, dict[str, Any], int]
RequestJson = Callable[[str, float], RequestResult]


@dataclass(slots=True)
class Measurement:
    label: str
    durations_ms: list[float] = field(default_factory=list)
    response_sizes: list[int] = field(default_factory=list)
    failures: int = 0


def _request_json(url: str, timeout: float) -> tuple[int, dict[str, Any], int]:
    try:
        with request.urlopen(url, timeout=timeout) as response:
            status = response.status
            raw = response.read()
    except error.HTTPError as response_error:
        status = response_error.code
        raw = response_error.read()
    body = json.loads(raw.decode("utf-8"))
    if not isinstance(body, dict):
        raise TypeError("响应根节点不是对象")
    return status, body, len(raw)


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    rank = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[rank]


def _detail_url(base_url: str, market: str, code: str, period: str) -> str:
    range_name = "today" if period == "1m" else "60d"
    adjustment = "none" if period == "1m" else "qfq"
    query = parse.urlencode(
        {
            "period": period,
            "range": range_name,
            "adjustment": adjustment,
            "intent": "active",
        }
    )
    return f"{base_url.rstrip('/')}/api/stocks/{market}/{parse.quote(code)}/detail?{query}"


def _updates_url(
    base_url: str,
    market: str,
    code: str,
    snapshot: dict[str, Any],
) -> str:
    versions = snapshot.get("versions")
    if not isinstance(versions, dict):
        raise TypeError("详情响应缺少 versions")
    query_values: dict[str, object] = {
        "period": "30m",
        "range": "60d",
        "adjustment": "qfq",
        "bar_version": versions.get("bar"),
        "indicator_version": versions.get("indicator"),
    }
    if versions.get("quote") is not None:
        query_values["quote_version"] = versions["quote"]
    return (
        f"{base_url.rstrip('/')}/api/stocks/{market}/{parse.quote(code)}"
        f"/detail/updates?{parse.urlencode(query_values)}"
    )


def _measure(
    measurement: Measurement,
    url: str,
    *,
    rounds: int,
    timeout: float,
    request_json: RequestJson,
    validator: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any] | None:
    latest: dict[str, Any] | None = None
    for _ in range(rounds):
        started = perf_counter()
        try:
            result = request_json(url, timeout)
            status, body = result[0], result[1]
            duration = (perf_counter() - started) * 1000
            measurement.durations_ms.append(duration)
            response_size = (
                result[2]
                if len(result) == 3
                else len(
                    json.dumps(
                        body,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                )
            )
            measurement.response_sizes.append(response_size)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            if validator is not None:
                validator(body)
            latest = body
        except (OSError, ValueError, TypeError, RuntimeError) as failure:
            measurement.failures += 1
            print(f"{measurement.label} 请求失败：{failure}", file=sys.stderr)
    return latest


def _validate_detail(body: dict[str, Any]) -> None:
    for field_name in ("stock", "bars", "indicators", "versions", "status"):
        if field_name not in body:
            raise ValueError(f"详情响应缺少 {field_name}")
    stock = body["stock"]
    if not isinstance(stock, dict) or not stock.get("code"):
        raise ValueError("详情响应 stock 无效")
    bars = body["bars"]
    if not isinstance(bars, dict) or not isinstance(bars.get("items"), list):
        raise TypeError("详情响应 bars.items 必须为列表")
    if not bars["items"]:
        raise ValueError("有缓存详情验收不允许 bars.items 为空")
    _validate_status(body)


def _validate_status(body: dict[str, Any]) -> None:
    status = body.get("status")
    if not isinstance(status, dict):
        raise TypeError("响应 status 无效")
    failed_parts = [
        field_name
        for field_name in ("bars", "indicators")
        if status.get(field_name) == "failed"
    ]
    if failed_parts:
        raise ValueError(f"业务状态失败：{','.join(failed_parts)}")


def _validate_unchanged_update(body: dict[str, Any]) -> None:
    _validate_status(body)
    for field_name in ("stock", "bars", "indicators"):
        if body.get(field_name) is not None:
            raise ValueError(f"无变化 updates 不应携带 {field_name}")


def _print_measurement(measurement: Measurement) -> None:
    p50 = _percentile(measurement.durations_ms, 0.50)
    p95 = _percentile(measurement.durations_ms, 0.95)
    maximum_size = max(measurement.response_sizes, default=0)
    p50_text = "无" if math.isnan(p50) else f"{p50:.2f}ms"
    p95_text = "无" if math.isnan(p95) else f"{p95:.2f}ms"
    print(
        f"{measurement.label}：p50={p50_text}，p95={p95_text}，"
        f"最大响应体={maximum_size}B，失败数={measurement.failures}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A 股详情缓存基准")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--market", required=True, choices=("SH", "SZ", "BJ"))
    parser.add_argument("--code", required=True)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    request_json: RequestJson = _request_json,
) -> int:
    arguments = build_parser().parse_args(argv)
    if arguments.rounds < 1:
        print("--rounds 必须大于零", file=sys.stderr)
        return 2
    if arguments.timeout <= 0:
        print("--timeout 必须大于零", file=sys.stderr)
        return 2

    measurements: list[Measurement] = []
    first_daily = Measurement("首次1d")
    measurements.append(first_daily)
    _measure(
        first_daily,
        _detail_url(arguments.base_url, arguments.market, arguments.code, "1d"),
        rounds=1,
        timeout=arguments.timeout,
        request_json=request_json,
        validator=_validate_detail,
    )

    snapshots: dict[str, dict[str, Any] | None] = {}
    for period in ("30m", "15m", "5m", "60m"):
        measurement = Measurement(f"{period}聚合")
        measurements.append(measurement)
        snapshots[period] = _measure(
            measurement,
            _detail_url(arguments.base_url, arguments.market, arguments.code, period),
            rounds=1,
            timeout=arguments.timeout,
            request_json=request_json,
            validator=_validate_detail,
        )

    hot_cache = Measurement("热缓存")
    measurements.append(hot_cache)
    latest_hot_snapshot = _measure(
        hot_cache,
        _detail_url(arguments.base_url, arguments.market, arguments.code, "30m"),
        rounds=arguments.rounds,
        timeout=arguments.timeout,
        request_json=request_json,
        validator=_validate_detail,
    )

    updates = Measurement("无变化updates")
    measurements.append(updates)
    thirty_minute_snapshot = latest_hot_snapshot or snapshots["30m"]
    if thirty_minute_snapshot is None:
        updates.failures = arguments.rounds
    else:
        try:
            updates_url = _updates_url(
                arguments.base_url,
                arguments.market,
                arguments.code,
                thirty_minute_snapshot,
            )
        except (ValueError, TypeError) as failure:
            updates.failures = arguments.rounds
            print(f"无变化updates准备失败：{failure}", file=sys.stderr)
        else:
            _measure(
                updates,
                updates_url,
                rounds=arguments.rounds,
                timeout=arguments.timeout,
                request_json=request_json,
                validator=_validate_unchanged_update,
            )

    for measurement in measurements:
        _print_measurement(measurement)
    return 1 if any(item.failures for item in measurements) else 0


if __name__ == "__main__":
    raise SystemExit(main())
