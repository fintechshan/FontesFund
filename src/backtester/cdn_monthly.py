"""CDN Monthly 200MA 40/35/10/15 production engine.

Signal at the close of the last TSX session of the month (t). Rebalance at
the close of the next session (t+1). The first return under the new weights
is t+1 to t+2. Costs are 5 bp one-way on traded notional, including the cash
ETF, and the initial entry is not charged.

This module does not import the US regime engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from config.cdn_regime_rules import (
    CDN_BASE_WEIGHTS,
    CDN_CASH_HISTORY,
    CDN_CASH_LIVE,
    CDN_COST_BPS,
    CDN_RISK_FREE,
    CDN_SAMPLE_START,
    CDN_SMA_WINDOW,
    CDN_TREND_TICKERS,
)

BOOK_COLS = ("XIU.TO", "VFV.TO", "CGL-C.TO", "CASH")
TRADING_DAYS = 252


@dataclass
class CdnBacktestResult:
    name: str
    equity_curve: pd.Series
    monthly_returns: pd.Series
    daily_returns: pd.Series
    turnover: pd.Series
    held_weights: pd.DataFrame
    target_weights: pd.DataFrame
    rebalances: pd.DataFrame
    signals: dict
    live: dict
    annual_return: float = 0.0
    volatility: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    max_drawdown: float = 0.0
    calmar_ratio: float = 0.0
    win_rate: float = 0.0
    total_return: float = 0.0
    turnover_ann: float = 0.0
    start_date: str = ""
    end_date: str = ""
    metrics: dict = field(default_factory=dict)


def coerce_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    out = frame.copy()
    out.index = pd.to_datetime(out.index)
    if getattr(out.index, "tz", None) is not None:
        out.index = out.index.tz_localize(None)
    out = out.sort_index()
    out = out[~out.index.duplicated(keep="last")]
    out.columns = [str(col) for col in out.columns]
    return out


def tsx_calendar(prices: pd.DataFrame) -> pd.DataFrame:
    """TSX sessions from XIU.TO. Other names keep their own NaNs."""
    px = coerce_price_frame(prices)
    if px.empty:
        return px
    if "XIU.TO" in px.columns:
        px = px.loc[px["XIU.TO"].notna()]
    return px


def cash_returns(prices: pd.DataFrame) -> pd.Series:
    """CMR.TO through CBIL.TO's first valid close; CBIL.TO strictly after."""
    px = coerce_price_frame(prices)
    rets = px.pct_change(fill_method=None)
    if CDN_CASH_HISTORY not in rets.columns:
        raise KeyError(f"{CDN_CASH_HISTORY} is required for the historical cash leg")
    cash = rets[CDN_CASH_HISTORY].copy()
    if CDN_CASH_LIVE in px.columns:
        first = px[CDN_CASH_LIVE].first_valid_index()
        if first is not None and CDN_CASH_LIVE in rets.columns:
            cash.loc[cash.index > first] = rets.loc[rets.index > first, CDN_CASH_LIVE]
    cash.name = "CASH"
    return cash


def monthly_trend_signal(prices: pd.DataFrame, ticker: str, window: int = CDN_SMA_WINDOW) -> pd.Series:
    """True when the last completed month-end close is below the 200-day SMA.

    The SMA uses that ticker's own adjusted closes and
    ``rolling(window, min_periods=window)``. The cut flag is set on the last
    TSX session of the month and held until the next month-end evaluation.
    """
    px = coerce_price_frame(prices)
    if ticker not in px.columns:
        return pd.Series(False, index=px.index, dtype=bool)
    close = px[ticker].dropna()
    sma = close.rolling(window, min_periods=window).mean()
    close = close.reindex(px.index)
    sma = sma.reindex(px.index)
    cut = False
    values = []
    period = px.index.to_period("M")
    for i in range(len(px.index)):
        price = close.iloc[i]
        average = sma.iloc[i]
        month_end = i + 1 < len(px.index) and period[i + 1] != period[i]
        if month_end and np.isfinite(price) and np.isfinite(average):
            cut = bool(price < average)
        values.append(cut)
    return pd.Series(values, index=px.index, dtype=bool)


def target_weights_frame(prices: pd.DataFrame, window: int = CDN_SMA_WINDOW) -> tuple[pd.DataFrame, dict]:
    px = tsx_calendar(prices)
    signals = {ticker: monthly_trend_signal(px, ticker, window) for ticker in CDN_TREND_TICKERS}
    base = np.tile(np.array([CDN_BASE_WEIGHTS[col] for col in BOOK_COLS], dtype=float), (len(px), 1))
    for k, ticker in enumerate(BOOK_COLS[:3]):
        if ticker not in signals:
            continue
        cut = signals[ticker].to_numpy()
        base[cut, 3] += CDN_BASE_WEIGHTS[ticker] * 0.5
        base[cut, k] -= CDN_BASE_WEIGHTS[ticker] * 0.5
    targets = pd.DataFrame(base, index=px.index, columns=list(BOOK_COLS))
    return targets, signals


def monthly_from_equity(curve: pd.Series) -> pd.Series:
    """Month-end compound return of one equity curve. Same rule as the dashboard."""
    eq = pd.Series(curve).dropna().astype(float).sort_index()
    if len(eq) == 0:
        return pd.Series(dtype=float)
    eq.index = pd.to_datetime(eq.index)
    prior = (eq.index[0].to_period("M") - 1).to_timestamp(how="end").normalize()
    padded = pd.concat([pd.Series({prior: 1.0}), eq])
    padded = padded[~padded.index.duplicated(keep="last")].sort_index()
    month_end = padded.resample("ME").last().dropna()
    monthly = month_end.pct_change().dropna()
    first_month = eq.index[0].to_period("M")
    return monthly[monthly.index.to_period("M") >= first_month]


def _is_new_month(calendar: pd.DatetimeIndex, k: int) -> bool:
    return k > 0 and (calendar[k].year, calendar[k].month) != (calendar[k - 1].year, calendar[k - 1].month)


def _metrics(equity: pd.Series, turnover: pd.Series, rf: float = CDN_RISK_FREE) -> dict:
    eq = equity.dropna().astype(float)
    rets = eq.pct_change().dropna()
    total = float(eq.iloc[-1] - 1.0) if len(eq) else float("nan")
    n = max(len(rets), 1)
    years = n / TRADING_DAYS
    cagr = float((1.0 + total) ** (1.0 / max(years, 0.01)) - 1.0) if np.isfinite(total) else float("nan")
    vol = float(rets.std() * np.sqrt(TRADING_DAYS)) if len(rets) else float("nan")
    # Shadow v3 Sharpe: annualized mean excess return, rf = 2.5%.
    sharpe = float(((rets.mean() * TRADING_DAYS) - rf) / vol) if vol and vol > 0 else 0.0
    downside = rets[rets < 0]
    downside_std = float(downside.std() * np.sqrt(TRADING_DAYS)) if len(downside) else 0.0
    sortino = float(((rets.mean() * TRADING_DAYS) - rf) / downside_std) if downside_std > 0 else 0.0
    drawdown = eq / eq.cummax() - 1.0
    max_dd = float(abs(drawdown.min())) if len(eq) else float("nan")
    calmar = float(cagr / max_dd) if max_dd and max_dd > 0 else 0.0
    win_rate = float((rets > 0).sum() / len(rets)) if len(rets) else 0.0
    turnover_ann = float(turnover.reindex(eq.index).fillna(0.0).sum() / years) if years > 0 else 0.0
    return {
        "total_return": total,
        "annual_return": cagr,
        "volatility": vol,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "max_drawdown": max_dd,
        "calmar_ratio": calmar,
        "win_rate": win_rate,
        "turnover_ann": turnover_ann,
        "n_sessions": int(len(eq)),
        "n_returns": int(len(rets)),
    }


def live_allocation(prices: pd.DataFrame, window: int = CDN_SMA_WINDOW) -> dict:
    """Current live target: last executed month-end signal, cash leg CBIL.TO.

    A month-end close publishes the next target. Execution is the following
    session, so a month-end print still shows the previously executed book
    and marks the new signal as pending.
    """
    px = tsx_calendar(prices)
    empty = {
        "as_of": None,
        "weights": {
            "XIU.TO": CDN_BASE_WEIGHTS["XIU.TO"],
            "VFV.TO": CDN_BASE_WEIGHTS["VFV.TO"],
            "CGL-C.TO": CDN_BASE_WEIGHTS["CGL-C.TO"],
            CDN_CASH_LIVE: CDN_BASE_WEIGHTS["CASH"],
        },
        "pending_weights": None,
        "signals": {},
        "month_end": None,
        "execution_pending": False,
    }
    if px.empty or len(px) < 2:
        return empty
    targets, signals = target_weights_frame(px, window)
    last = px.index[-1]
    period = px.index.to_period("M")
    # A month-end is known only after the next session prints. The last row of
    # a live download is therefore never treated as a completed month-end.
    completed = [i for i in range(len(px) - 1) if period[i + 1] != period[i]]
    last_completed_i = completed[-1] if completed else 0
    live_target = targets.iloc[last_completed_i]
    signal_stamp = px.index[last_completed_i]
    signal_rows = {}
    for ticker in CDN_TREND_TICKERS:
        close = px[ticker].dropna()
        sma = close.rolling(window, min_periods=window).mean()
        px_t = float(close.reindex([signal_stamp]).iloc[0]) if signal_stamp in close.index else float("nan")
        sma_t = float(sma.reindex([signal_stamp]).iloc[0]) if signal_stamp in sma.index else float("nan")
        below = bool(signals[ticker].loc[signal_stamp]) if signal_stamp in signals[ticker].index else False
        signal_rows[ticker] = {
            "close": px_t,
            "sma200": sma_t,
            "below": below,
            "cut": below,
            "base_weight": CDN_BASE_WEIGHTS[ticker],
            "target_weight": CDN_BASE_WEIGHTS[ticker] * (0.5 if below else 1.0),
        }
    return {
        "as_of": str(pd.Timestamp(last).date()),
        "weights": _live_weight_map(live_target),
        "pending_weights": None,
        "signals": signal_rows,
        "month_end": str(pd.Timestamp(signal_stamp).date()),
        "execution_pending": False,
    }


def _live_weight_map(row) -> dict:
    return {
        "XIU.TO": float(row["XIU.TO"]),
        "VFV.TO": float(row["VFV.TO"]),
        "CGL-C.TO": float(row["CGL-C.TO"]),
        CDN_CASH_LIVE: float(row["CASH"]),
    }


def run_cdn_monthly_backtest(
    prices: pd.DataFrame,
    start: str = CDN_SAMPLE_START,
    end: str | None = None,
    bps: float = CDN_COST_BPS,
    window: int = CDN_SMA_WINDOW,
    name: str = "CDN Monthly 200MA 40/35/10/15",
) -> CdnBacktestResult:
    px = tsx_calendar(prices)
    missing = [col for col in ("XIU.TO", "VFV.TO", "CGL-C.TO", CDN_CASH_HISTORY) if col not in px.columns]
    if missing:
        raise KeyError(f"CDN price frame is missing {missing}")
    targets, signals = target_weights_frame(px, window)
    rets = px.pct_change(fill_method=None)
    rets = rets.copy()
    rets["CASH"] = cash_returns(px)
    calendar = px.index
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end is not None else calendar.max()
    idx = calendar[(calendar >= start_ts) & (calendar <= end_ts)]
    if len(idx) < 3:
        raise RuntimeError("CDN sample is too short to run the monthly 200MA book")
    pos = {stamp: i for i, stamp in enumerate(calendar)}
    st = pos[idx[0]]
    if st < 2:
        raise RuntimeError("CDN sample needs two sessions of history before the start date")
    lag = 2
    cur = targets.iloc[st - lag].to_numpy(dtype=float).copy()
    prev = cur.copy()
    equity = np.ones(len(idx))
    turnover = np.zeros(len(idx))
    held = np.zeros((len(idx), 4))
    held[0] = cur
    log = []
    target_hist = np.zeros((len(idx), 4))
    target_hist[0] = cur
    for i in range(1, len(idx)):
        j = st + i
        target = targets.iloc[j - lag].to_numpy(dtype=float)
        decision = j - lag
        execution = j - 1
        monthly = _is_new_month(calendar, j - 1)
        changed = not np.allclose(target, prev)
        if monthly or changed:
            turnover[i] = 0.5 * np.abs(target - cur).sum()
            before = cur.copy()
            cur = target.copy()
            prev = target.copy()
            log.append({
                "decision_date": str(calendar[decision].date()),
                "execution_date": str(calendar[execution].date()),
                "first_return_date": str(calendar[j].date()),
                "monthly_rebalance": bool(monthly),
                "trend_change": bool(changed),
                "turnover_one_way": float(turnover[i]),
                "cost": float(turnover[i] * bps / 10000.0),
                **{f"before_{col}": float(before[k]) for k, col in enumerate(BOOK_COLS)},
                **{f"after_{col}": float(cur[k]) for k, col in enumerate(BOOK_COLS)},
            })
        held[i] = cur
        target_hist[i] = cur
        day_ret = rets.iloc[j][list(BOOK_COLS)].to_numpy(dtype=float)
        if not np.isfinite(day_ret).all():
            raise RuntimeError(f"Non-finite CDN return on {calendar[j].date()}: {day_ret}")
        port = float(cur @ day_ret) - turnover[i] * bps / 10000.0
        equity[i] = equity[i - 1] * (1.0 + port)
        grown = cur * (1.0 + day_ret)
        cur = grown / grown.sum()
    eq = pd.Series(equity, index=idx, name=name)
    tu = pd.Series(turnover, index=idx, name="turnover")
    held_df = pd.DataFrame(held, index=idx, columns=list(BOOK_COLS))
    target_df = pd.DataFrame(target_hist, index=idx, columns=list(BOOK_COLS))
    monthly = monthly_from_equity(eq)
    stats = _metrics(eq, tu)
    live = live_allocation(px, window)
    result = CdnBacktestResult(
        name=name,
        equity_curve=eq,
        monthly_returns=monthly,
        daily_returns=eq.pct_change().fillna(0.0),
        turnover=tu,
        held_weights=held_df,
        target_weights=target_df,
        rebalances=pd.DataFrame(log),
        signals=signals,
        live=live,
        annual_return=stats["annual_return"],
        volatility=stats["volatility"],
        sharpe_ratio=stats["sharpe_ratio"],
        sortino_ratio=stats["sortino_ratio"],
        max_drawdown=stats["max_drawdown"],
        calmar_ratio=stats["calmar_ratio"],
        win_rate=stats["win_rate"],
        total_return=stats["total_return"],
        turnover_ann=stats["turnover_ann"],
        start_date=str(eq.index[0].date()),
        end_date=str(eq.index[-1].date()),
        metrics=stats,
    )
    return result


def slice_metrics(result: CdnBacktestResult, start: str, end: str) -> dict:
    eq = result.equity_curve
    window = eq[(eq.index >= pd.Timestamp(start)) & (eq.index <= pd.Timestamp(end))]
    if len(window) < 2:
        return {}
    rebased = window / float(window.iloc[0])
    tu = result.turnover.reindex(window.index).fillna(0.0)
    tu.iloc[0] = 0.0
    stats = _metrics(rebased, tu)
    monthly = monthly_from_equity(rebased)
    annual = ((1.0 + monthly).groupby(monthly.index.year).prod() - 1.0)
    stats["annual"] = {int(year): float(value) for year, value in annual.items()}
    stats["start"] = str(window.index[0].date())
    stats["end"] = str(window.index[-1].date())
    return stats
