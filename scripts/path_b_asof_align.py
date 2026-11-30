#!/usr/bin/env python3
"""Recompute Path B through the official Vegas as_of. Diagnostic files only.

Does not write aggressive_equity_curve.csv, aggressive_monthly_returns.csv,
lag_honesty.csv, or any other published book. Does not change STRATEGY_PARAMS.

    python scripts/path_b_asof_align.py
"""
from __future__ import annotations

import io
import json
import sys
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.backtester.path_b_asof_align import (  # noqa: E402
    DIAGNOSTIC_DIRNAME,
    SLEEVE,
    assert_official_unchanged,
    build_diagnostic_payload,
    monthly_rows,
    read_vegas_as_of,
    snapshot_official,
    write_diagnostic,
)

OUTPUT_DIR = ROOT / "data" / "backtest_results" / DIAGNOSTIC_DIRNAME
VEGAS_SUMMARY = ROOT / "data" / "qqq_vegas" / "summary.json"
PUBLISHED_MONTHLY = ROOT / "data" / "backtest_results" / "aggressive_monthly_returns.csv"
PUBLISHED_EQUITY = ROOT / "data" / "backtest_results" / "aggressive_equity_curve.csv"
PUBLISHED_HONESTY = ROOT / "data" / "backtest_results" / "lag_honesty.csv"
PRICE_TICKERS = (*SLEEVE, "SHY", "AGG")
PRICE_SOURCE = (
    "Prices: Yahoo Finance chart API adjusted close (indicators.adjclose), aligned to "
    "the SPY session calendar and clipped to the official Vegas as_of. "
    "VIX: Yahoo Finance ^VIX daily close. FRED fredgraph.csv did not return bytes from "
    "this runner, so VIXCLS was not downloaded from FRED; ^VIX is the CBOE close Yahoo "
    "prints. CPI: BLS public API CUSR0000SA0 (CPI-U, seasonally adjusted), the index "
    "FRED publishes as CPIAUCSL, stamped on the first of the month. "
    "GDP: BEA NIPA Table 1.1.1 line 1, account A191RL, quarterly percent change from "
    "the preceding period at an annual rate, dated on the quarter start so the CPI+1 / "
    "GDP+4 clock matches FRED A191RL1Q225SBEA. "
    "Risk-free rate: New York Fed effective federal funds rate (EFFR), the rate FRED "
    "publishes as DFF. Unemployment and Treasury yields are not inputs to the targeted "
    "classifier and were not filled in. Not the published price cache. Not a rewrite "
    "of aggressive_equity_curve.csv."
)
_UA = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}


def _read_url(url: str, timeout: int = 60, attempts: int = 3) -> bytes:
    last = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers=_UA)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception as exc:
            last = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"download failed: {last}")


def _post_json(url: str, payload: dict, timeout: int = 60) -> dict:
    last = None
    body = json.dumps(payload).encode()
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url, data=body, headers={**_UA, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode())
        except Exception as exc:
            last = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"POST failed: {last}")


def _unix(day: str) -> int:
    return int(pd.Timestamp(day).tz_localize("UTC").timestamp())


def _yahoo_series(symbol: str, start: str, end: str, field: str) -> pd.Series:
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(symbol)}?period1={_unix(start)}&period2={_unix(end)}"
        "&interval=1d&events=div%7Csplit&includeAdjustedClose=true"
    )
    chart = json.loads(_read_url(url).decode())["chart"]["result"][0]
    stamps = chart.get("timestamp") or []
    if field == "adjclose":
        block = (chart["indicators"].get("adjclose") or [{}])[0].get("adjclose") or []
    else:
        block = (chart["indicators"].get("quote") or [{}])[0].get(field) or []
    if not stamps or not block:
        raise RuntimeError(f"Yahoo returned no {field} rows for {symbol}")
    index = pd.to_datetime(stamps, unit="s", utc=True).tz_convert("America/New_York")
    index = index.tz_localize(None).normalize()
    series = pd.Series(pd.to_numeric(block, errors="coerce"), index=index).dropna()
    series = series[~series.index.duplicated(keep="last")].sort_index()
    if series.empty:
        raise RuntimeError(f"Yahoo {field} series for {symbol} is empty")
    print(f"  {symbol} {field} {series.index.min().date()} -> {series.index.max().date()} n={len(series)}", flush=True)
    return series


def fetch_prices(as_of: str) -> pd.DataFrame:
    """Adjusted closes through as_of. Sessions after as_of are not used."""
    end = str((pd.Timestamp(as_of) + pd.DateOffset(days=5)).date())
    columns = {}
    for ticker in PRICE_TICKERS:
        columns[ticker] = _yahoo_series(ticker, "2005-01-01", end, "adjclose")
    prices = pd.DataFrame(columns)
    if "SPY" not in prices.columns or prices["SPY"].dropna().empty:
        raise RuntimeError("SPY prices are required to align the session calendar")
    spy_index = prices["SPY"].dropna().index
    prices = prices.reindex(spy_index).ffill()
    clipped = prices.loc[:pd.Timestamp(as_of)]
    missing = [ticker for ticker in SLEEVE if ticker not in clipped.columns or clipped[ticker].dropna().empty]
    if missing:
        raise RuntimeError("sleeve names missing after download: " + ", ".join(missing))
    defense = [ticker for ticker in ("SHY", "AGG") if ticker not in clipped.columns or clipped[ticker].dropna().empty]
    if defense:
        raise RuntimeError("defense basket names missing after download: " + ", ".join(defense))
    return clipped


def _fetch_vix(as_of: str) -> pd.Series:
    end = str((pd.Timestamp(as_of) + pd.DateOffset(days=5)).date())
    return _yahoo_series("^VIX", "2000-01-01", end, "close")


def _fetch_cpi() -> pd.Series:
    frames = []
    for start_year, end_year in ((1999, 2008), (2008, 2017), (2017, 2026)):
        payload = _post_json(
            "https://api.bls.gov/publicAPI/v2/timeseries/data/",
            {"seriesid": ["CUSR0000SA0"], "startyear": str(start_year), "endyear": str(end_year)},
        )
        if payload.get("status") != "REQUEST_SUCCEEDED":
            raise RuntimeError(f"BLS CPI request failed: {payload.get('message')}")
        rows = payload["Results"]["series"][0]["data"]
        for row in rows:
            period = str(row.get("period") or "")
            if not period.startswith("M") or period == "M13":
                continue
            month = int(period[1:])
            if month < 1 or month > 12:
                continue
            text = str(row.get("value") or "").strip()
            if text in {"", "-", "."}:
                continue
            try:
                value = float(text)
            except ValueError:
                continue
            frames.append((pd.Timestamp(int(row["year"]), month, 1), value))
    series = pd.Series({day: value for day, value in frames}).sort_index()
    series = series[~series.index.duplicated(keep="last")]
    if len(series) < 24 * 12:
        raise RuntimeError(f"BLS CPI history is too short ({len(series)} months)")
    print(f"  CPI {series.index.min().date()} -> {series.index.max().date()} n={len(series)}", flush=True)
    return series


def _quarter_start(label: str) -> pd.Timestamp:
    text = str(label).strip().upper()
    year = int(text[:4])
    quarter = int(text[-1])
    month = {1: 1, 2: 4, 3: 7, 4: 10}[quarter]
    return pd.Timestamp(year=year, month=month, day=1)


def _fetch_gdp() -> pd.Series:
    import openpyxl

    raw = _read_url("https://apps.bea.gov/national/Release/XLS/Survey/Section1All_xls.xlsx", timeout=90)
    book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    sheet = book["T10101-Q"]
    header = None
    values = None
    for row in sheet.iter_rows(values_only=True):
        if row and row[0] == "Line" and header is None:
            header = row
        if row and len(row) > 2 and row[2] == "A191RL":
            values = row
            break
    book.close()
    if header is None or values is None:
        raise RuntimeError("BEA Table 1.1.1 line A191RL was not found")
    points = {}
    for label, value in zip(header, values):
        if not isinstance(label, str) or len(label) < 6 or label[4] != "Q":
            continue
        if value is None or value == "---":
            continue
        points[_quarter_start(label)] = float(value)
    series = pd.Series(points).sort_index()
    if len(series) < 40:
        raise RuntimeError(f"BEA GDP history is too short ({len(series)} quarters)")
    print(f"  GDP {series.index.min().date()} -> {series.index.max().date()} n={len(series)} last={series.iloc[-1]}", flush=True)
    return series


def _fetch_effr(as_of: str) -> pd.Series:
    url = (
        "https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json"
        f"?startDate=2000-01-01&endDate={as_of}"
    )
    payload = json.loads(_read_url(url, timeout=90).decode())
    rows = payload.get("refRates") or []
    points = {}
    for row in rows:
        day = pd.Timestamp(row.get("effectiveDate"))
        rate = row.get("percentRate")
        if rate is None or pd.isna(day):
            continue
        points[day] = float(rate)
    series = pd.Series(points).sort_index()
    series = series[~series.index.duplicated(keep="last")]
    if len(series) < 1000:
        raise RuntimeError(f"NY Fed EFFR history is too short ({len(series)} days)")
    print(f"  EFFR {series.index.min().date()} -> {series.index.max().date()} n={len(series)}", flush=True)
    return series


def fetch_macro(as_of: str) -> dict:
    return {
        "vix": _fetch_vix(as_of),
        "gdp": _fetch_gdp(),
        "cpi": _fetch_cpi(),
        "unemp": pd.Series(dtype=float),
        "t10y": pd.Series(dtype=float),
        "t2y": pd.Series(dtype=float),
        "ff_rate": _fetch_effr(as_of),
    }


def _filter_weights(weights: dict, available: list[str]) -> dict:
    filtered = {key: value for key, value in weights.items() if key in available}
    total = sum(filtered.values())
    if total > 0:
        filtered = {key: value / total for key, value in filtered.items()}
    return filtered


def run_path_b(prices: pd.DataFrame, macro: dict):
    """Production engine, production params. No overlay-flag overrides."""
    from config.regime_rules import REGIME_WEIGHTS, STRATEGY_PARAMS
    from src.backtester.engine import BacktestEngine
    from src.backtester.regime_clock import MODE_TARGETED, classify_regimes

    regime_history, _current, clock_info = classify_regimes(
        macro, prices, mode=MODE_TARGETED,
    )
    available = list(prices.columns)
    weights = {
        name: _filter_weights(sleeve, available)
        for name, sleeve in REGIME_WEIGHTS.items()
    }
    ff = macro.get("ff_rate")
    if ff is not None and len(ff):
        window = ff.copy()
        window.index = pd.to_datetime(window.index)
        window = window.loc[str(prices.index.min().date()):]
        rf = float(window.mean() / 100.0) if len(window) else 0.02
    else:
        rf = 0.02
    engine = BacktestEngine(prices, initial_capital=100_000, risk_free_rate=rf)
    result = engine.run_optimized_regime_backtest(
        regime_history=regime_history,
        regime_weights=weights,
        name="Optimized Regime Strategy",
        vix_data=macro.get("vix"),
        **STRATEGY_PARAMS,
    )
    return result, regime_history, clock_info, STRATEGY_PARAMS


def _published_headline() -> dict | None:
    if not PUBLISHED_HONESTY.is_file():
        return None
    frame = pd.read_csv(PUBLISHED_HONESTY)
    rows = frame[frame["mode"] == "B_targeted"]
    if rows.empty:
        return None
    row = rows.iloc[0]
    return {
        "source": "data/backtest_results/lag_honesty.csv",
        "mode": "B_targeted",
        "cagr": float(row["cagr"]),
        "max_dd": float(row["max_dd"]),
        "sharpe": float(row["sharpe"]),
        "start": str(row["start"]),
        "end": str(row["end"]),
        "missing_etf_policy": str(row.get("missing_etf_policy") or ""),
        "note": "Published Path B row. Not recomputed and not overwritten by this diagnostic.",
    }


def _read_series(path: Path) -> pd.Series | None:
    if not path.is_file():
        return None
    frame = pd.read_csv(path, index_col=0, parse_dates=True)
    return frame.iloc[:, 0]


def _regime_on(regime_history: pd.DataFrame, as_of: str) -> str | None:
    history = regime_history.copy()
    if "date" in history.columns:
        history = history.set_index("date")
    history.index = pd.to_datetime(history.index)
    stamp = pd.Timestamp(as_of)
    eligible = history.loc[history.index <= stamp]
    if eligible.empty or "regime" not in eligible.columns:
        return None
    return str(eligible["regime"].iloc[-1])


def main(argv=None) -> int:
    del argv
    before = snapshot_official(ROOT)
    try:
        vegas_as_of = read_vegas_as_of(VEGAS_SUMMARY)
        print(f"downloading prices through {vegas_as_of}", flush=True)
        prices = fetch_prices(vegas_as_of)
        print(
            f"prices {prices.index.min().date()} -> {prices.index.max().date()} cols={list(prices.columns)}",
            flush=True,
        )
        print("downloading macro", flush=True)
        macro = fetch_macro(vegas_as_of)
        print("running Path B engine", flush=True)
        result, regime_history, clock_info, params = run_path_b(prices, macro)
    except Exception as exc:
        traceback.print_exc()
        print(f"Path B diagnostic not written: {exc}", file=sys.stderr)
        print("Official published CSVs were not modified.", file=sys.stderr)
        return 2
    if result.equity_curve is None or result.monthly_returns is None:
        print("Path B diagnostic not written: engine returned no curve.", file=sys.stderr)
        return 2
    metrics = {
        "cagr": result.annual_return,
        "total_return": result.total_return,
        "max_drawdown": result.max_drawdown,
        "sharpe": result.sharpe_ratio,
        "volatility": result.volatility,
        "start": result.start_date,
        "end": result.end_date,
    }
    payload = build_diagnostic_payload(
        equity=result.equity_curve,
        monthly=result.monthly_returns,
        vegas_as_of=vegas_as_of,
        price_source=PRICE_SOURCE,
        clock_info=clock_info,
        published_monthly=_read_series(PUBLISHED_MONTHLY),
        published_equity=_read_series(PUBLISHED_EQUITY),
        published_headline=_published_headline(),
        metrics=metrics,
        regime_on_as_of=_regime_on(regime_history, vegas_as_of),
        price_columns=list(prices.columns),
        strategy_params=params,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    rows = monthly_rows(result.equity_curve, result.monthly_returns)
    write_diagnostic(OUTPUT_DIR, payload, rows, result.equity_curve)
    after = snapshot_official(ROOT)
    assert_official_unchanged(before, after)
    alignment = payload["as_of_alignment"]
    november = payload["november_2026"]
    ytd = payload["ytd_2026"]
    print(
        f"wrote {OUTPUT_DIR} vegas_as_of={alignment['vegas_as_of']} "
        f"diagnostic_as_of={alignment['diagnostic_as_of']} aligned={alignment['aligned']} "
        f"november={november.get('status')} ytd_2026={ytd.get('status')} "
        "(diagnostic only; official CSVs not rewritten)"
    )
    if not alignment["aligned"] or november.get("status") != "computed" or ytd.get("status") != "computed":
        print(
            "Path B diagnostic is not aligned to the official Vegas as_of. "
            "November and YTD are UNVERIFIED.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
