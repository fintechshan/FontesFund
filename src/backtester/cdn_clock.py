"""Canadian monthly 200MA book: paths, live payload, and dashboard series.

The production CDN curve is ``run_cdn_monthly_backtest``. It is not the US
Merrill clock. Path A/B/C remain US comparison clocks and are not CDN cards.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from config.cdn_regime_rules import (
    CDN_AB_WINNER,
    CDN_BASE_WEIGHTS,
    CDN_CASH_LIVE,
    CDN_PRICE_TICKERS,
    CDN_SAMPLE_START,
)

ROOT = Path(__file__).resolve().parents[2]
CDN_PRICE_CACHE = ROOT / "data" / "cache" / "cdn_price_data.csv"
CDN_COMPARISON = ROOT / "data" / "backtest_results" / "cdn_comparison.csv"
CDN_EQUITY = ROOT / "data" / "backtest_results" / "cdn_equity_curve.csv"
CDN_MONTHLY = ROOT / "data" / "backtest_results" / "cdn_monthly_returns.csv"
CDN_CONFIG = ROOT / "data" / "backtest_results" / "cdn_strategy_config.json"
CDN_BENCHMARK = ROOT / "data" / "backtest_results" / "cdn_benchmark_xiu.csv"
CDN_REBALANCES = ROOT / "data" / "backtest_results" / "cdn_rebalances.csv"
CDN_HONESTY = ROOT / "data" / "backtest_results" / "cdn_lag_honesty.csv"
US_EQUITY = ROOT / "data" / "backtest_results" / "aggressive_equity_curve.csv"
CDN_BENCHMARK_TICKER = "XIU.TO"


def load_benchmark_series() -> pd.Series:
    if not CDN_BENCHMARK.exists():
        return pd.Series(dtype=float)
    frame = pd.read_csv(CDN_BENCHMARK, index_col=0, parse_dates=True)
    if frame.shape[1] == 0:
        return pd.Series(dtype=float)
    series = frame.iloc[:, 0].dropna()
    series.index = pd.to_datetime(series.index)
    return series.sort_index()


def load_cdn_prices() -> pd.DataFrame:
    if not CDN_PRICE_CACHE.exists():
        return pd.DataFrame()
    frame = pd.read_csv(CDN_PRICE_CACHE, index_col=0, parse_dates=True)
    frame.index = pd.to_datetime(frame.index)
    return frame.sort_index()


def _read_series(path: Path) -> pd.Series:
    if not path.exists():
        return pd.Series(dtype=float)
    frame = pd.read_csv(path, index_col=0, parse_dates=True)
    if frame.shape[1] == 0:
        return pd.Series(dtype=float)
    series = frame.iloc[:, 0]
    series.index = pd.to_datetime(series.index)
    return series.sort_index()


def live_cdn_state(prices: pd.DataFrame | None = None, meta: dict | None = None) -> dict:
    """Live target weights and 200MA status. Prefers a fresh price frame."""
    from src.backtester.cdn_monthly import live_allocation

    if prices is not None and isinstance(prices, pd.DataFrame) and not prices.empty:
        needed = [ticker for ticker in CDN_PRICE_TICKERS if ticker in prices.columns]
        if len(needed) >= 4:
            try:
                return live_allocation(prices)
            except Exception:
                pass
    payload = meta if isinstance(meta, dict) else {}
    live = payload.get("live") if isinstance(payload.get("live"), dict) else {}
    if live.get("weights"):
        return live
    return {
        "as_of": payload.get("as_of"),
        "weights": {
            "XIU.TO": CDN_BASE_WEIGHTS["XIU.TO"],
            "VFV.TO": CDN_BASE_WEIGHTS["VFV.TO"],
            "CGL-C.TO": CDN_BASE_WEIGHTS["CGL-C.TO"],
            CDN_CASH_LIVE: CDN_BASE_WEIGHTS["CASH"],
        },
        "signals": {},
        "month_end": None,
        "execution_pending": False,
    }


def dashboard_cdn_payload(macro=None, us_regime: str = "goldilocks", us_history: pd.DataFrame | None = None) -> dict:
    """Series and weights the CDN tab and the auditor read.

    ``macro`` and ``us_regime`` are unused. The CDN book does not follow the
    US Merrill label.
    """
    equity = _read_series(CDN_EQUITY)
    monthly = _read_series(CDN_MONTHLY)
    meta: dict = {}
    if CDN_CONFIG.exists():
        meta = json.loads(CDN_CONFIG.read_text())
    prices = load_cdn_prices()
    live = live_cdn_state(prices, meta)
    weights = dict(live.get("weights") or {})
    changes = []
    if CDN_REBALANCES.exists():
        log = pd.read_csv(CDN_REBALANCES)
        for _, row in log.tail(20).iloc[::-1].iterrows():
            diffs = []
            for ticker, col in (
                ("XIU.TO", "XIU.TO"),
                ("VFV.TO", "VFV.TO"),
                ("CGL-C.TO", "CGL-C.TO"),
                (CDN_CASH_LIVE, "CASH"),
            ):
                before = float(row.get(f"before_{col}", 0.0))
                after = float(row.get(f"after_{col}", 0.0))
                delta = after - before
                if abs(delta) > 0.005:
                    diffs.append(f"{ticker}: {delta:+.1%}")
            changes.append({
                "date": str(row.get("execution_date", ""))[:10],
                "from_regime": str(row.get("decision_date", ""))[:10],
                "to_regime": "T+1 rebalance",
                "reason": (
                    "Month-end 200MA decision, executed next session"
                    if bool(row.get("monthly_rebalance"))
                    else "Trend-cut change"
                ),
                "key_changes": " | ".join(diffs) if diffs else "Drift reset to target",
            })
    return {
        "cdn_equity_curve": equity,
        "cdn_monthly_returns": monthly,
        "cdn_backtest_meta": meta,
        "cdn_current_weights": weights,
        "cdn_all_weights": {},
        "cdn_regime_changes": changes,
        "cdn_benchmark": load_benchmark_series(),
        "cdn_prices": prices,
        "cdn_regime_source": "monthly_200ma",
        "cdn_regime": CDN_AB_WINNER,
        "cdn_live": live,
        "cdn_sample_start": CDN_SAMPLE_START,
    }
