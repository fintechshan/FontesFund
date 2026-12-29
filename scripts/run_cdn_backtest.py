"""
scripts/run_cdn_backtest.py
===========================
Canadian Monthly 200MA 40/35/10/15 backtest.

Universe: XIU.TO 40%, VFV.TO 35%, CGL-C.TO 10%, cash 15%.
Cash is CMR.TO on and before CBIL.TO's first close, then CBIL.TO.
XIU.TO and VFV.TO are cut in half below their 200-day SMA at month-end.
Execution is strict T+1. Costs are 5 bp one-way. The sample starts
2012-11-08, VFV.TO's first close, with no pre-VFV padding.

Outputs:
  data/backtest_results/cdn_equity_curve.csv
  data/backtest_results/cdn_monthly_returns.csv
  data/backtest_results/cdn_comparison.csv
  data/backtest_results/cdn_strategy_config.json
  data/backtest_results/cdn_rebalances.csv
  data/backtest_results/cdn_benchmark_xiu.csv
"""

import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import json
import pandas as pd

from src.backtester.cdn_clock import (
    CDN_BENCHMARK,
    CDN_BENCHMARK_TICKER,
    CDN_REBALANCES,
)
from src.backtester.cdn_monthly import live_allocation, run_cdn_monthly_backtest
from config.cdn_regime_rules import (
    CDN_AB_WINNER,
    CDN_BASE_WEIGHTS,
    CDN_CASH_LIVE,
    CDN_COST_BPS,
    CDN_PRICE_TICKERS,
    CDN_RISK_FREE,
    CDN_SAMPLE_START,
    CDN_SMA_WINDOW,
    CDN_UNIVERSE,
    CDN_VERSION,
)


def cdn_prices_need_refresh(path, today=None, force=None) -> bool:
    """True when the TSX cache is missing, stale, or lacks a required ticker.

    ``FORCE_REFRESH=1`` (the Cloud Scheduler path) always re-downloads. A GCS
    pull stamps a fresh mtime on a file whose last row can still be weeks old,
    so the decision uses the last index date inside the CSV, not the mtime.
    """
    if force is None:
        force = bool(os.getenv('FORCE_REFRESH'))
    if force:
        return True
    file = Path(path)
    if not file.exists():
        return True
    try:
        frame = pd.read_csv(file, index_col=0, parse_dates=True)
    except Exception:
        return True
    if frame.empty:
        return True
    missing = [ticker for ticker in CDN_PRICE_TICKERS if ticker not in frame.columns]
    if missing:
        return True
    last = pd.Timestamp(frame.index.max())
    if getattr(last, 'tzinfo', None) is not None:
        last = last.tz_localize(None)
    last = last.normalize()
    anchor = pd.Timestamp(today or pd.Timestamp.now())
    if getattr(anchor, 'tzinfo', None) is not None:
        anchor = anchor.tz_localize(None)
    anchor = anchor.normalize()
    return last < anchor


def _coerce_cdn_prices(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    out = frame.copy()
    out.index = pd.to_datetime(out.index)
    if getattr(out.index, 'tz', None) is not None:
        out.index = out.index.tz_localize(None)
    out = out.sort_index()
    out = out[~out.index.duplicated(keep='last')]
    out.columns = [str(col) for col in out.columns]
    return out


def _read_cdn_cache(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    try:
        return _coerce_cdn_prices(pd.read_csv(path, index_col=0, parse_dates=True))
    except Exception as exc:
        print(f'CDN price cache unreadable ({exc}).')
        return pd.DataFrame()


def _download_cdn_prices() -> pd.DataFrame:
    import yfinance as yf
    raw = yf.download(
        list(CDN_UNIVERSE), start='2011-01-01', auto_adjust=True, progress=False, threads=False,
    )
    if raw is None or getattr(raw, 'empty', True):
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        levels = raw.columns.get_level_values(0)
        px = raw['Close'] if 'Close' in levels else raw.iloc[:, 0]
    else:
        px = raw['Close'] if 'Close' in raw.columns else raw
    if isinstance(px, pd.Series):
        px = px.to_frame()
    return _coerce_cdn_prices(px)


def load_cdn_price_frame(cache_path=None, today=None, force=None) -> pd.DataFrame:
    """Return TSX closes, refreshing when the cache stops before ``today``.

    A failed or shorter download keeps the previous file. Names that Yahoo
    omits stay on the previous column via ``combine_first``.
    """
    cdn_cache = Path(cache_path) if cache_path is not None else ROOT / 'data' / 'cache' / 'cdn_price_data.csv'
    existing = _read_cdn_cache(cdn_cache)
    if not cdn_prices_need_refresh(cdn_cache, today=today, force=force):
        if not existing.empty:
            print(f"CDN prices {existing.index.min().date()} → {existing.index.max().date()} (cache)")
        return existing
    print("Downloading Canadian ETF prices...")
    try:
        fresh = _download_cdn_prices()
    except Exception as exc:
        print(f'CDN price refresh failed ({exc}); keeping the previous cache.')
        fresh = pd.DataFrame()
    if fresh.empty:
        if existing.empty:
            raise RuntimeError(f'CDN price download failed and {cdn_cache} is empty.')
        print('CDN download was empty; keeping the previous cache.')
        return existing
    merged = fresh if existing.empty else fresh.combine_first(existing)
    merged = _coerce_cdn_prices(merged)
    missing = [ticker for ticker in CDN_PRICE_TICKERS if ticker not in merged.columns or merged[ticker].dropna().empty]
    if missing:
        print(f'CDN download is missing {missing}.')
        if existing.empty or any(ticker not in existing.columns for ticker in CDN_PRICE_TICKERS):
            if existing.empty:
                raise RuntimeError(f'CDN price download is missing {missing} and there is no previous cache.')
    if len(merged) < 100:
        print(f'CDN download returned {len(merged)} rows; keeping the previous cache.')
        if existing.empty:
            raise RuntimeError('CDN price download is too short and there is no previous cache.')
        return existing
    if not existing.empty and merged.index.max() < existing.index.max():
        print(
            f'CDN download ends {merged.index.max().date()}, '
            f'behind the cache {existing.index.max().date()}; keeping the cache.'
        )
        return existing
    cdn_cache.parent.mkdir(parents=True, exist_ok=True)
    merged.to_csv(cdn_cache)
    print(f"CDN prices {merged.index.min().date()} → {merged.index.max().date()} (refreshed)")
    return merged


def load_data():
    """Load Canadian ETF prices. The monthly 200MA book does not use the US macro cache."""
    cdn_px = load_cdn_price_frame()
    if cdn_px.empty:
        raise FileNotFoundError('CDN price cache is empty.')
    return cdn_px


def refresh_xiu_benchmark():
    """Adjusted close of XIU.TO, the S&P/TSX 60 proxy and a 40% sleeve holding."""
    dest = CDN_BENCHMARK
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        import yfinance as yf
        raw = yf.download(CDN_BENCHMARK_TICKER, start='2011-01-01', auto_adjust=True, progress=False)
        px = raw['Close'] if isinstance(raw.columns, pd.MultiIndex) else raw
        if isinstance(px, pd.DataFrame):
            px = px.iloc[:, 0]
        px = px.dropna()
        px.index = pd.to_datetime(px.index)
        if getattr(px.index, 'tz', None) is not None:
            px.index = px.index.tz_convert(None)
        if len(px) < 100:
            raise RuntimeError(f'XIU.TO download returned {len(px)} rows')
        px.to_csv(dest, header=[CDN_BENCHMARK_TICKER])
        print(f'Saved: {dest} ({px.index.min().date()} → {px.index.max().date()})')
    except Exception as exc:
        print(f'XIU benchmark unchanged ({exc}).')
    return dest


def _fmt_pct(value, digits=2):
    return f'{value:.{digits}%}'


def run_cdn_backtest():
    cdn_px = load_data()
    refresh_xiu_benchmark()
    missing = [ticker for ticker in CDN_PRICE_TICKERS if ticker not in cdn_px.columns]
    if missing:
        raise RuntimeError(f'CDN price cache is missing {missing}')

    result = run_cdn_monthly_backtest(cdn_px)
    live = live_allocation(cdn_px)

    print(f"Canadian Backtest Period: {result.start_date} to {result.end_date}")
    print("\n" + "=" * 60)
    print(f"CANADIAN MONTHLY 200MA STRATEGY RESULTS ({CDN_VERSION})")
    print("=" * 60)
    print(f"  CAGR:          {result.annual_return:.2%}")
    print(f"  Volatility:    {result.volatility:.2%}")
    print(f"  Sharpe Ratio:  {result.sharpe_ratio:.2f}")
    print(f"  Sortino Ratio: {result.sortino_ratio:.2f}")
    print(f"  Max Drawdown:  {result.max_drawdown:.2%}")
    print(f"  Calmar Ratio:  {result.calmar_ratio:.2f}")
    print(f"  Win Rate:      {result.win_rate:.1%}")
    print(f"  Total Return:  {result.total_return:.2%}")
    print(f"  Turnover:      {result.turnover_ann:.3f}x")

    out_dir = ROOT / 'data' / 'backtest_results'
    out_dir.mkdir(parents=True, exist_ok=True)

    result.equity_curve.to_csv(out_dir / 'cdn_equity_curve.csv', header=[CDN_AB_WINNER])
    print(f"Saved: {out_dir / 'cdn_equity_curve.csv'}")

    result.monthly_returns.to_csv(out_dir / 'cdn_monthly_returns.csv', header=[CDN_AB_WINNER])
    print(f"Saved: {out_dir / 'cdn_monthly_returns.csv'}")

    if result.rebalances is not None and len(result.rebalances):
        result.rebalances.to_csv(CDN_REBALANCES, index=False)
        print(f"Saved: {CDN_REBALANCES}")

    comp_df = pd.DataFrame([{
        'Strategy': CDN_AB_WINNER,
        'Annual Return': _fmt_pct(result.annual_return),
        'Volatility': _fmt_pct(result.volatility),
        'Sharpe Ratio': f'{result.sharpe_ratio:.2f}',
        'Sortino Ratio': f'{result.sortino_ratio:.2f}',
        'Max Drawdown': _fmt_pct(result.max_drawdown),
        'Calmar Ratio': f'{result.calmar_ratio:.2f}',
        'Win Rate': f'{result.win_rate:.1%}',
        'Total Return': _fmt_pct(result.total_return),
        'Turnover': f'{result.turnover_ann:.3f}x',
        'Winner': 'YES',
    }]).set_index('Strategy')
    comp_df.to_csv(out_dir / 'cdn_comparison.csv')
    print(f"Saved: {out_dir / 'cdn_comparison.csv'}")

    cfg_out = {
        'name': CDN_AB_WINNER,
        'as_of': result.end_date,
        'tickers': list(CDN_PRICE_TICKERS),
        'live_tickers': ['XIU.TO', 'VFV.TO', 'CGL-C.TO', CDN_CASH_LIVE],
        'sample_start': CDN_SAMPLE_START,
        'clock': {
            'mode': 'monthly_200ma',
            'sma_window': CDN_SMA_WINDOW,
            'execution': 'strict_t+1',
            'cost_bps': CDN_COST_BPS,
            'risk_free': CDN_RISK_FREE,
            'cash_live': CDN_CASH_LIVE,
            'cash_history': 'CMR.TO',
            'cbil_first_close': '2023-04-14',
        },
        'weights': CDN_BASE_WEIGHTS,
        'live': live,
        'metrics': {
            'CAGR': _fmt_pct(result.annual_return),
            'MaxDD': _fmt_pct(result.max_drawdown),
            'Sharpe': f'{result.sharpe_ratio:.2f}',
            'Volatility': _fmt_pct(result.volatility),
            'Calmar': f'{result.calmar_ratio:.2f}',
            'WinRate': f'{result.win_rate:.1%}',
            'TotalReturn': _fmt_pct(result.total_return),
            'Turnover': f'{result.turnover_ann:.3f}x',
        },
    }
    with open(out_dir / 'cdn_strategy_config.json', 'w') as f:
        json.dump(cfg_out, f, indent=2)
    print(f"Saved: {out_dir / 'cdn_strategy_config.json'}")

    from src.backtester.consistency import verify_series
    report = verify_series(
        result.annual_return,
        result.total_return,
        result.max_drawdown,
        result.equity_curve,
        result.monthly_returns,
    )
    print("\n" + report.text())
    if not report.ok:
        print('Consistency check failed. This CDN run is not publishable.')
        sys.exit(3)


if __name__ == '__main__':
    run_cdn_backtest()
