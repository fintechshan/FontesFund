"""
config/cdn_regime_rules.py
==========================
Canadian ETF Portfolio (CAD, TSX) — Monthly 200MA 40/35/10/15.

This book is not the US Merrill sleeve and it is not the old 6-ETF
Portfolio B regime book. Base weights:

  XIU.TO    40%  S&P/TSX 60
  VFV.TO    35%  S&P 500, unhedged CAD
  CGL-C.TO  10%  gold bullion, CAD (not trend-filtered)
  cash      15%  CBIL.TO live; historical backtests use CMR.TO on and
                 before CBIL.TO's first valid close (2023-04-14) and
                 CBIL.TO strictly after that date

XIU.TO and VFV.TO are cut in half when that name's adjusted close is
below its 200-day SMA at the last TSX session of the month. The freed
weight moves to the cash leg. CGL-C.TO stays at 10%.

The published curve is ``data/backtest_results/cdn_equity_curve.csv``.
The common sample starts on 2012-11-08, VFV.TO's first close. There is
no flat padding before that date. Last-run metrics live in
``data/backtest_results/cdn_comparison.csv``. Do not copy those figures here.
"""

CDN_BASE_WEIGHTS = {
    "XIU.TO": 0.40,
    "VFV.TO": 0.35,
    "CGL-C.TO": 0.10,
    "CASH": 0.15,
}

CDN_TREND_TICKERS = ("XIU.TO", "VFV.TO")
CDN_CASH_LIVE = "CBIL.TO"
CDN_CASH_HISTORY = "CMR.TO"
CDN_CBIL_FIRST_CLOSE = "2023-04-14"
CDN_SAMPLE_START = "2012-11-08"
CDN_SMA_WINDOW = 200
CDN_COST_BPS = 5.0
CDN_RISK_FREE = 0.025

CDN_PRICE_TICKERS = ["XIU.TO", "VFV.TO", "CGL-C.TO", "CBIL.TO", "CMR.TO"]
CDN_LIVE_TICKERS = ["XIU.TO", "VFV.TO", "CGL-C.TO", "CBIL.TO"]

# Price download universe. Includes both cash ETFs so the historical splice
# and the live CBIL target can be built from one cache.
CDN_UNIVERSE = list(CDN_PRICE_TICKERS)
CDN_VERSION = "Monthly 200MA 40/35/10/15"
CDN_AB_WINNER = "CDN Monthly 200MA 40/35/10/15"

_s = round(sum(CDN_BASE_WEIGHTS.values()), 10)
assert _s == 1.0, f"CDN base weights sum to {_s}, not 1.0"
