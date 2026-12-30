"""Auditor checks for the Canadian monthly 200MA book.

Same contract as the US checks: a missing series is a failed check, not a
skipped one. The published CDN book is Monthly 200MA 40/35/10/15.
"""
from __future__ import annotations

import json
from datetime import datetime

import pandas as pd

from src.backtester.cdn_clock import (
    CDN_BENCHMARK,
    CDN_COMPARISON,
    CDN_CONFIG,
    CDN_EQUITY,
    CDN_MONTHLY,
    CDN_PRICE_CACHE,
    US_EQUITY,
)
from src.backtester.consistency import parse_percent, verify_files

CHECK_PRICE = "CDN price freshness"
CHECK_ARTIFACT = "CDN artifact freshness"
CHECK_CONSISTENCY = "CDN backtest consistency"
CHECK_HEATMAP = "CDN heatmap benchmark"
CHECK_CLOCK = "CDN 200MA rules"
CHECK_PATHS = "CDN sample start"

CDN_CHECKS = (
    CHECK_PRICE,
    CHECK_ARTIFACT,
    CHECK_CONSISTENCY,
    CHECK_HEATMAP,
    CHECK_CLOCK,
    CHECK_PATHS,
)

_STALE_WARN_DAYS = 10
_STALE_FAIL_DAYS = 21
_LAG_VS_US_DAYS = 5


def _row(check, status, value, threshold, location, remedy, desc) -> dict:
    return {
        "check": check,
        "status": status,
        "value": value,
        "threshold": threshold,
        "location": location,
        "remedy": remedy,
        "desc": desc,
    }


def _read_series(path) -> pd.Series:
    file = path
    if file is None or not file.exists():
        return pd.Series(dtype=float)
    frame = pd.read_csv(file, index_col=0, parse_dates=True)
    if frame.shape[1] == 0:
        return pd.Series(dtype=float)
    series = frame.iloc[:, 0].dropna()
    series.index = pd.to_datetime(series.index)
    return series.sort_index()


def _end(series) -> pd.Timestamp | None:
    if series is None or len(series) == 0:
        return None
    return pd.Timestamp(series.index.max())


def _internal_gaps(prices: pd.DataFrame) -> list[str]:
    gaps = []
    for col in prices.columns:
        series = prices[col]
        first = series.first_valid_index()
        if first is None:
            continue
        nans = int(series.loc[first:].isna().sum())
        if nans:
            gaps.append(f"{col} ({nans})")
    return gaps


def audit_cdn_book(
    prices: pd.DataFrame | None = None,
    us_prices: pd.DataFrame | None = None,
    us_equity: pd.Series | None = None,
    cdn_equity: pd.Series | None = None,
    monthly: pd.Series | None = None,
    benchmark: pd.Series | None = None,
    spx: pd.Series | None = None,
    honesty: pd.DataFrame | None = None,
    clock_config: dict | None = None,
    today=None,
    load_defaults: bool = True,
) -> list[dict]:
    """Six CDN checks. Always returned, including when the cache is absent."""
    today = pd.Timestamp(today or datetime.now())
    if today.tzinfo is not None:
        today = today.tz_convert(None)
    today = today.normalize()
    return [
        _price_check(prices, us_prices, today, load_defaults),
        _artifact_check(us_equity, cdn_equity, load_defaults),
        _consistency_check(),
        _heatmap_check(monthly, benchmark, cdn_equity, spx, load_defaults),
        _clock_check(clock_config, load_defaults),
        _path_check(cdn_equity, load_defaults),
    ]


def _price_check(prices, us_prices, today, load_defaults) -> dict:
    from config.cdn_regime_rules import CDN_PRICE_TICKERS

    location = "data/cache/cdn_price_data.csv"
    frame = prices
    if frame is None and load_defaults and CDN_PRICE_CACHE.exists():
        frame = pd.read_csv(CDN_PRICE_CACHE, index_col=0, parse_dates=True)
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return _row(
            CHECK_PRICE, "FAIL", "No Data", "TSX price cache present and not behind the US sample",
            location,
            "Run scripts/run_cdn_backtest.py to write data/cache/cdn_price_data.csv.",
            "CDN price cache is missing. This check does not pass by omission.",
        )
    frame = frame.copy()
    frame.index = pd.to_datetime(frame.index)
    cdn_end = frame.index.max()
    gaps = _internal_gaps(frame)
    missing = [ticker for ticker in CDN_PRICE_TICKERS if ticker not in frame.columns]
    us_end = None
    if isinstance(us_prices, pd.DataFrame) and not us_prices.empty:
        us_index = pd.to_datetime(us_prices.index)
        us_end = us_index.max()
    parts = [f"CDN prices end {pd.Timestamp(cdn_end).date()}."]
    status = "PASS"
    remedy = "None required. CDN prices cover the US sample without internal gaps."
    if missing:
        status = "FAIL"
        remedy = "Download XIU.TO, VFV.TO, CGL-C.TO, CBIL.TO, and CMR.TO into the TSX cache."
        parts.append("Missing tickers: " + ", ".join(missing) + ".")
    if us_end is not None:
        lag_days = int((pd.Timestamp(us_end).normalize() - pd.Timestamp(cdn_end).normalize()).days)
        parts.append(f"US prices end {pd.Timestamp(us_end).date()} (CDN is {lag_days}d behind).")
        if lag_days > _LAG_VS_US_DAYS:
            status = "FAIL"
            remedy = "Refresh the TSX cache. CDN prices must not lag the US price sample."
            parts.append(f"CDN price history stops more than {_LAG_VS_US_DAYS} days before US.")
    else:
        age = int((today - pd.Timestamp(cdn_end).normalize()).days)
        parts.append(f"{age}d old versus the audit date.")
        if age > _STALE_FAIL_DAYS:
            status = "FAIL"
            remedy = "Refresh the TSX cache. No US sample was loaded to compare against."
            parts.append(f"Stale CDN prices (>{_STALE_FAIL_DAYS}d).")
        elif age > _STALE_WARN_DAYS:
            status = "WARNING"
            remedy = "Refresh the TSX cache."
            parts.append(f"CDN prices are older than {_STALE_WARN_DAYS} days.")
    if gaps:
        if status == "PASS":
            status = "WARNING"
            remedy = "Forward-fill or re-download the TSX names with internal gaps."
        parts.append("Internal gaps: " + ", ".join(gaps[:4]) + ".")
    return _row(
        CHECK_PRICE, status, pd.Timestamp(cdn_end).strftime("%Y-%m-%d"),
        f"Within {_LAG_VS_US_DAYS}d of the US sample; 0 internal gaps; five CDN tickers present",
        location, remedy, " ".join(parts),
    )


def _artifact_check(us_equity, cdn_equity, load_defaults) -> dict:
    location = "data/backtest_results/cdn_equity_curve.csv"
    if cdn_equity is not None and len(cdn_equity):
        cdn = cdn_equity.dropna().copy()
        cdn.index = pd.to_datetime(cdn.index)
    elif load_defaults:
        cdn = _read_series(CDN_EQUITY)
    else:
        cdn = pd.Series(dtype=float)
    if len(cdn) == 0:
        return _row(
            CHECK_ARTIFACT, "FAIL", "No curve", "CDN equity ends with the US curve",
            location,
            "Run scripts/run_cdn_backtest.py and keep the curve next to the US curve.",
            "CDN equity curve is missing.",
        )
    us = us_equity if us_equity is not None and len(us_equity) else (
        _read_series(US_EQUITY) if load_defaults else pd.Series(dtype=float)
    )
    cdn_end = _end(cdn)
    if us is None or len(us) == 0:
        return _row(
            CHECK_ARTIFACT, "WARNING", pd.Timestamp(cdn_end).strftime("%Y-%m-%d"),
            "US equity curve loaded",
            location,
            "Load the US equity curve so CDN staleness can be compared.",
            f"CDN curve ends {pd.Timestamp(cdn_end).date()}. The US curve was not loaded.",
        )
    us_end = _end(us)
    lag_days = int((pd.Timestamp(us_end).normalize() - pd.Timestamp(cdn_end).normalize()).days)
    status = "PASS" if lag_days <= _LAG_VS_US_DAYS else "FAIL"
    remedy = (
        "None required. The CDN curve ends with the US curve."
        if status == "PASS"
        else "Regenerate the CDN curve with scripts/run_cdn_backtest.py. It is behind the US book."
    )
    return _row(
        CHECK_ARTIFACT, status, pd.Timestamp(cdn_end).strftime("%Y-%m-%d"),
        f"CDN end within {_LAG_VS_US_DAYS}d of US end {pd.Timestamp(us_end).date()}",
        location, remedy,
        f"CDN curve ends {pd.Timestamp(cdn_end).date()}; US curve ends {pd.Timestamp(us_end).date()} "
        f"({lag_days}d).",
    )


def _consistency_check() -> dict:
    location = "data/backtest_results/cdn_comparison.csv"
    from config.cdn_regime_rules import CDN_AB_WINNER
    if not (CDN_COMPARISON.exists() and CDN_EQUITY.exists() and CDN_MONTHLY.exists()):
        return _row(
            CHECK_CONSISTENCY, "FAIL", "Missing file", "CAGR, equity, and heatmap are one series",
            location,
            "Run scripts/run_cdn_backtest.py so the comparison, equity, and monthly files exist.",
            "CDN comparison, equity curve, or monthly heatmap file is missing.",
        )
    report = verify_files(CDN_COMPARISON, CDN_EQUITY, CDN_MONTHLY, strategy=CDN_AB_WINNER)
    status = "PASS" if report.ok else "FAIL"
    detail = next(
        (line for line in report.messages if line.startswith((
            "total_return", "cagr_252", "max_dd_daily", "heatmap_", "monthly heatmap",
            "equity curve",
        ))),
        "CDN comparison, equity curve, and monthly heatmap are one series.",
    )
    return _row(
        CHECK_CONSISTENCY, status, "one series" if report.ok else "split series",
        "Same tolerance as the US book (heatmap total, 252-day CAGR, daily max DD)",
        location,
        "Regenerate the CDN artifacts together. Do not mix a heatmap from another path.",
        detail,
    )


def _uncovered_years(strategy_years, bench_years) -> list[str]:
    missing = []
    for year in strategy_years.index:
        value = bench_years.reindex([int(year)])
        if len(value) == 0 or pd.isna(value.iloc[0]):
            missing.append(str(int(year)))
    return missing


def _heatmap_check(monthly, benchmark, equity, spx, load_defaults) -> dict:
    location = (
        "data/backtest_results/cdn_benchmark_xiu.csv; "
        "data/backtest_results/all_equity_curves.csv (S&P 500)"
    )
    from src.dashboard.app import (
        BACKTEST_SPX_COLUMN,
        CDN_BENCH_COLUMN,
        cdn_benchmark_year_returns,
        compounded_year_returns,
    )
    if monthly is None and load_defaults:
        monthly = _read_series(CDN_MONTHLY) if CDN_MONTHLY.exists() else pd.Series(dtype=float)
    if monthly is None:
        monthly = pd.Series(dtype=float)
    if equity is None and load_defaults:
        equity = _read_series(CDN_EQUITY) if CDN_EQUITY.exists() else pd.Series(dtype=float)
    if equity is None:
        equity = pd.Series(dtype=float)
    if benchmark is None and load_defaults:
        bench_px = _read_series(CDN_BENCHMARK) if CDN_BENCHMARK.exists() else pd.Series(dtype=float)
    else:
        bench_px = benchmark if benchmark is not None else pd.Series(dtype=float)
        if len(bench_px):
            bench_px = bench_px.dropna().copy()
            bench_px.index = pd.to_datetime(bench_px.index)
    if len(monthly) == 0 or len(bench_px) == 0:
        missing = "monthly heatmap" if len(monthly) == 0 else "XIU.TO benchmark"
        return _row(
            CHECK_HEATMAP, "FAIL", "Missing",
            f"Strategy, {CDN_BENCH_COLUMN}, and {BACKTEST_SPX_COLUMN} for every heatmap year",
            location,
            "Keep cdn_monthly_returns.csv, cdn_benchmark_xiu.csv (XIU.TO), and the S&P 500 column of all_equity_curves.csv.",
            f"CDN heatmap benchmark check failed: {missing} is missing.",
        )
    if spx is None and load_defaults:
        from src.dashboard.app import _load_disk_spx_level
        spx_px = _load_disk_spx_level()
    else:
        spx_px = spx if spx is not None else pd.Series(dtype=float)
        if len(spx_px):
            spx_px = spx_px.dropna().copy()
            spx_px.index = pd.to_datetime(spx_px.index)
    if len(spx_px) == 0:
        return _row(
            CHECK_HEATMAP, "FAIL", "Missing S&P 500",
            f"{BACKTEST_SPX_COLUMN} covers every CDN strategy year",
            location,
            "Keep the S&P 500 column in data/backtest_results/all_equity_curves.csv. That is the US heatmap series.",
            "CDN heatmap benchmark check failed: S&P 500 series is missing.",
        )
    strategy_years = compounded_year_returns(monthly)
    sample = equity if len(equity) else None
    bench_years = cdn_benchmark_year_returns(bench_px, sample)
    spx_years = cdn_benchmark_year_returns(spx_px, sample)
    uncovered = _uncovered_years(strategy_years, bench_years)
    uncovered_spx = _uncovered_years(strategy_years, spx_years)
    if uncovered or uncovered_spx:
        parts = []
        if uncovered:
            parts.append("TSX60 year is missing for: " + ", ".join(uncovered[:8]) + ".")
        if uncovered_spx:
            parts.append("S&P500 year is missing for: " + ", ".join(uncovered_spx[:8]) + ".")
        return _row(
            CHECK_HEATMAP, "FAIL", f"{len(uncovered) + len(uncovered_spx)} gaps",
            f"{CDN_BENCH_COLUMN} (XIU.TO) and {BACKTEST_SPX_COLUMN} cover every strategy year",
            location,
            "Extend XIU.TO and the S&P 500 equity curve through the CDN sample.",
            " ".join(parts),
        )
    last = int(strategy_years.index.max())
    strat = float(strategy_years.loc[last])
    bench = float(bench_years.loc[last])
    spx_last = float(spx_years.loc[last])
    return _row(
        CHECK_HEATMAP, "PASS", f"{last}: {strat:+.1f}% | {bench:+.1f}% | {spx_last:+.1f}%",
        f"Strategy, {CDN_BENCH_COLUMN} (XIU.TO), and {BACKTEST_SPX_COLUMN} on every CDN year",
        location,
        "None required. The heatmap can show Strategy, TSX60, and S&P500.",
        f"Last overlapping year {last}: strategy {strat:+.1f}%, "
        f"{CDN_BENCH_COLUMN} {bench:+.1f}% (XIU.TO), "
        f"{BACKTEST_SPX_COLUMN} {spx_last:+.1f}% "
        "(S&P 500 column of all_equity_curves.csv, clipped to the CDN sample).",
    )


def _clock_check(clock_config, load_defaults) -> dict:
    location = "config/cdn_regime_rules.py"
    from config.cdn_regime_rules import (
        CDN_BASE_WEIGHTS,
        CDN_CASH_LIVE,
        CDN_COST_BPS,
        CDN_SAMPLE_START,
        CDN_SMA_WINDOW,
    )
    weights_ok = (
        abs(CDN_BASE_WEIGHTS.get("XIU.TO", 0) - 0.40) < 1e-12
        and abs(CDN_BASE_WEIGHTS.get("VFV.TO", 0) - 0.35) < 1e-12
        and abs(CDN_BASE_WEIGHTS.get("CGL-C.TO", 0) - 0.10) < 1e-12
        and abs(CDN_BASE_WEIGHTS.get("CASH", 0) - 0.15) < 1e-12
        and CDN_SMA_WINDOW == 200
        and CDN_COST_BPS == 5.0
        and CDN_CASH_LIVE == "CBIL.TO"
        and CDN_SAMPLE_START == "2012-11-08"
    )
    config_ok = True
    config_note = "Published config records monthly 200MA, strict T+1, and 5 bp costs."
    payload = None
    if clock_config is not None:
        payload = {"clock": clock_config}
    elif load_defaults and CDN_CONFIG.exists():
        try:
            payload = json.loads(CDN_CONFIG.read_text())
        except Exception as exc:
            config_ok = False
            config_note = f"CDN strategy config is unreadable ({exc})."
    elif load_defaults:
        config_ok = False
        config_note = "cdn_strategy_config.json is missing."
    if payload is not None and config_ok:
        clock = payload.get("clock") if isinstance(payload, dict) else None
        if clock_config is not None:
            clock = clock_config
        if not isinstance(clock, dict):
            config_ok = False
            config_note = "Published CDN config does not record its clock."
        else:
            config_ok = (
                clock.get("mode") == "monthly_200ma"
                and clock.get("execution") == "strict_t+1"
                and int(clock.get("sma_window", -1)) == 200
                and float(clock.get("cost_bps", -1)) == 5.0
                and clock.get("cash_live") == "CBIL.TO"
            )
            if not config_ok:
                config_note = (
                    "Published CDN clock is not monthly 200MA with strict T+1 "
                    f"({clock.get('mode')}, execution {clock.get('execution')}, "
                    f"window {clock.get('sma_window')})."
                )
    ok = bool(weights_ok and config_ok)
    status = "PASS" if ok else "FAIL"
    remedy = (
        "None required. CDN is the monthly 200MA 40/35/10/15 book with strict T+1 execution."
        if ok else
        "Keep XIU 40 / VFV 35 / CGL-C 10 / cash 15, SMA200, month-end signal, and T+1 execution."
    )
    desc = (
        f"Base weights {'match' if weights_ok else 'do not match'} 40/35/10/15. "
        f"{config_note}"
    )
    return _row(
        CHECK_CLOCK, status,
        "monthly_200ma" if ok else "mismatch",
        "SMA200 month-end, strict T+1, 5 bp, CBIL live cash",
        location, remedy, desc,
    )


def _path_check(cdn_equity, load_defaults) -> dict:
    from config.cdn_regime_rules import CDN_SAMPLE_START

    location = "data/backtest_results/cdn_equity_curve.csv"
    if cdn_equity is not None and len(cdn_equity):
        cdn = cdn_equity.dropna().copy()
        cdn.index = pd.to_datetime(cdn.index)
    elif load_defaults:
        cdn = _read_series(CDN_EQUITY)
    else:
        cdn = pd.Series(dtype=float)
    if len(cdn) == 0:
        return _row(
            CHECK_PATHS, "FAIL", "No curve", f"Sample starts {CDN_SAMPLE_START}",
            location,
            "Run scripts/run_cdn_backtest.py. The curve must start on VFV.TO's first close.",
            "CDN equity curve is missing.",
        )
    start = pd.Timestamp(cdn.index.min()).normalize()
    expected = pd.Timestamp(CDN_SAMPLE_START)
    padded = start < expected
    ok = start == expected
    status = "PASS" if ok else "FAIL"
    desc = (
        f"CDN curve starts {start.date()}."
        + (" That is VFV.TO's first close, with no earlier padding." if ok else
           f" Expected {CDN_SAMPLE_START}.")
    )
    if padded:
        desc += " Pre-VFV padding is present."
    return _row(
        CHECK_PATHS, status, start.strftime("%Y-%m-%d"),
        f"Curve, cards, and heatmap share {CDN_SAMPLE_START}",
        location,
        "Start the CDN sample on 2012-11-08. Do not pad a flat series before VFV.TO lists.",
        desc,
    )


def merge_cdn_audit(audit: dict | None, **kwargs) -> dict:
    """Attach CDN rows to an auditor payload. A second call replaces CDN rows."""
    checks = audit_cdn_book(**kwargs)
    payload = dict(audit or {})
    payload["cdn_checks"] = checks
    fresh = [
        row for row in (payload.get("data_checks") or [])
        if row.get("check") not in CDN_CHECKS and row.get("check") != "CDN book"
        and row.get("check") not in {"CDN clock", "CDN path A/B/C"}
    ]
    payload["data_checks"] = fresh + checks
    return payload


def build_cdn_audit_panel(checks=None):
    """Auditor panel for the Canadian book. Renders even when a caller forgot the rows."""
    from dash import dash_table, html

    if not checks:
        checks = audit_cdn_book()

    def fmt_status(status):
        if status == "PASS":
            return "✅ PASS"
        if status in {"WARNING", "WARN"}:
            return "⚠️ WARN"
        if status in {"FAIL", "CRITICAL"}:
            return "❌ FAIL"
        return status or "—"

    rows = [{
        "Check": item.get("check", "—"),
        "Status": fmt_status(item.get("status")),
        "Value": item.get("value", "—"),
        "Threshold": item.get("threshold", "—"),
        "Location": item.get("location", "—"),
        "How to Improve": item.get("remedy", "—"),
        "Description": item.get("desc", "—"),
    } for item in checks]
    return html.Div([
        html.H5(
            "🍁 CDN book · freshness, consistency, monthly 200MA",
            style={"color": "#f5a623", "marginBottom": "6px", "fontWeight": "700"},
        ),
        html.Div(
            "Same pass/fail contract as the US book. The published CDN curve is "
            "Monthly 200MA 40/35/10/15 with strict T+1 execution. "
            "TSX60 on the heatmap is XIU.TO. S&P500 is the US heatmap’s S&P 500 column in all_equity_curves.csv. "
            "These rows do not change US sleeve weights.",
            style={"color": "#8888a0", "fontSize": "12px", "marginBottom": "10px"},
        ),
        dash_table.DataTable(
            id="cdn-audit-table",
            columns=[{"name": column, "id": column} for column in (
                "Check", "Status", "Value", "Threshold", "Location", "How to Improve", "Description",
            )],
            data=rows,
            style_header={
                "backgroundColor": "#16213e", "color": "#c8c8d4", "fontWeight": "600",
                "border": "1px solid #2d2d44", "fontFamily": "Inter", "fontSize": "11px",
            },
            style_cell={
                "backgroundColor": "#1a1a2e", "color": "#c8c8d4", "border": "1px solid #2d2d44",
                "fontFamily": "Inter", "fontSize": "11px", "padding": "6px", "textAlign": "left",
                "whiteSpace": "normal", "height": "auto",
            },
            style_data_conditional=[
                {"if": {"row_index": "odd"}, "backgroundColor": "#16213e"},
                {"if": {"filter_query": '{Status} contains "PASS"'}, "color": "#00d97e"},
                {"if": {"filter_query": '{Status} contains "WARN"'}, "color": "#f5a623"},
                {"if": {"filter_query": '{Status} contains "FAIL"'}, "color": "#e74c3c", "fontWeight": "bold"},
            ],
        ),
    ], id="cdn-audit", style={
        "backgroundColor": "#1a1a2e", "border": "1px solid #f5a623",
        "borderRadius": "12px", "padding": "20px", "marginBottom": "16px",
    })
