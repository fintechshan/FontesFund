"""Read-only Path B diagnostic clipped to the official Vegas as_of.

This module does not download data and does not write the published books.
``aggressive_equity_curve.csv``, ``aggressive_monthly_returns.csv``, and
``lag_honesty.csv`` stay the official Path B record.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

DIAGNOSTIC_DIRNAME = "path_b_asof_align"
DIAGNOSTIC_FILES = (
    "summary.json",
    "monthly_returns.csv",
    "diagnostic_equity_curve.csv",
)
PUBLISHED_BOOK_NAMES = {
    "aggressive_equity_curve.csv",
    "aggressive_monthly_returns.csv",
    "lag_honesty.csv",
    "20yr_comparison.csv",
    "all_equity_curves.csv",
    "overlay_cost_ledger.json",
}
OFFICIAL_RELATIVE = (
    "data/backtest_results/aggressive_equity_curve.csv",
    "data/backtest_results/aggressive_monthly_returns.csv",
    "data/backtest_results/lag_honesty.csv",
    "data/backtest_results/20yr_comparison.csv",
    "data/backtest_results/all_equity_curves.csv",
    "data/backtest_results/overlay_cost_ledger.json",
    "data/qqq_vegas/summary.json",
    "data/qqq_vegas/equity_curve.csv",
    "data/qqq_vegas/signal_current.json",
    "data/qqq_vegas/rebalances.csv",
    "config/regime_rules.py",
)
VEGAS_SUMMARY_RELATIVE = "data/qqq_vegas/summary.json"
SLEEVE = ("QQQ", "SOXX", "SPY", "IEF", "GLD", "DBMF", "AIPO")
DISCLAIMER = (
    "Diagnostic only. Not the published Path B book and not a live alert. "
    "Do not shorten CPI+1 or GDP+4, do not open apply_equity_cut, and do not "
    "treat Path A as a tradable upper bound because of this file. "
    "A single month, including November, is not a reason to change the clock."
)


def read_vegas_as_of(path: Path) -> str:
    """Official Vegas pack as_of. Empty or missing is an error, not a guess."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} is not a Vegas summary object")
    as_of = str(payload.get("as_of") or "").strip()
    if not as_of:
        raise ValueError(f"{path} has no as_of")
    parsed = pd.Timestamp(as_of)
    if pd.isna(parsed):
        raise ValueError(f"{path} as_of is not a date")
    return str(parsed.normalize().date())


def snapshot_official(root: Path) -> dict:
    """Bytes of published artifacts. Used to prove a diagnostic run did not write them."""
    root = Path(root)
    found = {}
    for rel in OFFICIAL_RELATIVE:
        path = root / rel
        found[rel] = path.read_bytes() if path.is_file() else None
    return found


def assert_official_unchanged(before: dict, after: dict) -> None:
    changed = [rel for rel in before if before[rel] != after.get(rel)]
    if changed:
        raise RuntimeError("official artifacts changed: " + ", ".join(changed))


def _normalize_index(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def _business_month_end(month_label: pd.Timestamp) -> pd.Timestamp:
    start = pd.Timestamp(month_label).to_period("M").to_timestamp(how="start")
    return pd.Timestamp(start + pd.offsets.BMonthEnd(0)).normalize()


def monthly_rows(equity: pd.Series, monthly: pd.Series) -> list[dict]:
    """One row per engine month. The final bucket is partial when it ends early."""
    equity_index = _normalize_index(equity.index)
    sample_end = equity_index.max() if len(equity_index) else pd.NaT
    rows = []
    for label, value in monthly.items():
        label_ts = pd.Timestamp(label)
        if label_ts.tzinfo is not None:
            label_ts = label_ts.tz_localize(None)
        label_ts = label_ts.normalize()
        month_start = label_ts.replace(day=1)
        in_month = equity_index[(equity_index >= month_start) & (equity_index <= label_ts)]
        if len(in_month) == 0:
            in_month = equity_index[
                (equity_index >= month_start)
                & (equity_index < month_start + pd.offsets.MonthBegin(1))
            ]
        last = pd.Timestamp(in_month.max()).normalize() if len(in_month) else pd.NaT
        bme = _business_month_end(label_ts)
        partial = bool(
            pd.notna(last)
            and pd.notna(sample_end)
            and last == sample_end
            and last < bme
        )
        rows.append({
            "month_end_label": str(label_ts.date()),
            "last_session": None if pd.isna(last) else str(last.date()),
            "return": None if pd.isna(value) else float(value),
            "partial": partial,
        })
    return rows


def _compound(values) -> float | None:
    nums = [float(value) for value in values if value is not None and pd.notna(value)]
    if not nums:
        return None
    product = 1.0
    for value in nums:
        product *= 1.0 + value
    return product - 1.0


def _year_rows(rows: list[dict], year: int, *, through_month: int | None = None) -> list[dict]:
    chosen = []
    for row in rows:
        label = row.get("month_end_label") or ""
        if not label.startswith(f"{year}-"):
            continue
        month = int(label[5:7])
        if through_month is not None and month > through_month:
            continue
        chosen.append(row)
    return chosen


def _max_abs_gap(left: pd.Series, right: pd.Series) -> dict:
    if left is None or right is None or len(left) == 0 or len(right) == 0:
        return {"overlap": 0, "max_abs_gap": None}
    a = left.copy()
    b = right.copy()
    a.index = _normalize_index(a.index)
    b.index = _normalize_index(b.index)
    both = a.index.intersection(b.index)
    if len(both) == 0:
        return {"overlap": 0, "max_abs_gap": None}
    gap = (a.loc[both].astype(float) - b.loc[both].astype(float)).abs().max()
    return {"overlap": int(len(both)), "max_abs_gap": float(gap)}


def build_diagnostic_payload(
    *,
    equity: pd.Series,
    monthly: pd.Series,
    vegas_as_of: str,
    price_source: str,
    clock_info: dict,
    published_monthly: pd.Series | None = None,
    published_equity: pd.Series | None = None,
    published_headline: dict | None = None,
    metrics: dict | None = None,
    regime_on_as_of: str | None = None,
    price_columns: list | None = None,
    strategy_params: dict | None = None,
    generated_at: str | None = None,
) -> dict:
    """Assemble the diagnostic summary. Does not write any file."""
    if not isinstance(clock_info, dict):
        raise ValueError("clock_info is required")
    if clock_info.get("mode") != "targeted":
        raise ValueError("Path B diagnostic requires mode=targeted")
    if int(clock_info.get("cpi_lag_months", -1)) != 1 or int(clock_info.get("gdp_lag_months", -1)) != 4:
        raise ValueError("Path B diagnostic keeps CPI+1 and GDP+4")

    vegas_day = str(pd.Timestamp(vegas_as_of).normalize().date())
    equity = equity.dropna().sort_index()
    if equity.empty:
        raise ValueError("equity curve is empty")
    equity_index = _normalize_index(equity.index)
    diagnostic_as_of = str(equity_index.max().date())
    aligned = diagnostic_as_of == vegas_day
    rows = monthly_rows(equity, monthly)
    rows_2026 = _year_rows(rows, 2026)
    through_october = _year_rows(rows, 2026, through_month=10)
    november = [row for row in rows_2026 if (row.get("month_end_label") or "").startswith("2026-11")]
    november_row = november[-1] if november else None

    if aligned and november_row and november_row.get("return") is not None:
        november_block = {
            "status": "computed",
            "return": november_row["return"],
            "partial": bool(november_row["partial"]),
            "last_session": november_row["last_session"],
            "month_end_label": november_row["month_end_label"],
            "note": (
                "Engine month bucket through the Vegas as_of. "
                "Partial when that session is before the business month-end. "
                "Not a full calendar month and not an official published month."
            ),
        }
        ytd_status = "computed"
        ytd_return = _compound(row["return"] for row in rows_2026)
    else:
        reason = (
            "diagnostic end does not equal the official Vegas as_of"
            if not aligned
            else "no November return was produced through the Vegas as_of"
        )
        november_block = {
            "status": "UNVERIFIED",
            "return": None,
            "partial": None,
            "last_session": None if not november_row else november_row.get("last_session"),
            "month_end_label": None if not november_row else november_row.get("month_end_label"),
            "reason": reason,
        }
        ytd_status = "UNVERIFIED"
        ytd_return = None

    published_oct = None
    published_gap = {"overlap": 0, "max_abs_gap": None}
    if published_monthly is not None and len(published_monthly):
        published_frame = published_monthly.dropna().copy()
        published_frame.index = _normalize_index(published_frame.index)
        published_2026 = published_frame[published_frame.index.year == 2026]
        published_oct = _compound(published_2026[published_2026.index.month <= 10])
        diag_month = pd.Series(
            {pd.Timestamp(row["month_end_label"]): row["return"] for row in rows if row.get("return") is not None}
        )
        published_gap = _max_abs_gap(diag_month, published_frame)

    equity_gap = _max_abs_gap(equity, published_equity) if published_equity is not None else {
        "overlap": 0,
        "max_abs_gap": None,
    }
    params = dict(strategy_params or {})
    payload = {
        "role": "observational Path B as-of alignment",
        "diagnostic_only": True,
        "emits_live_alerts": False,
        "changes_official_equity": False,
        "changes_live_positions": False,
        "strategy_params_touched": False,
        "apply_equity_cut": False,
        "turnover_basis": "legacy",
        "disclaimer": DISCLAIMER,
        "generated_at": generated_at,
        "price_source": price_source,
        "as_of_alignment": {
            "vegas_summary": VEGAS_SUMMARY_RELATIVE,
            "vegas_as_of": vegas_day,
            "diagnostic_as_of": diagnostic_as_of,
            "aligned": aligned,
            "price_index_clipped_to_vegas_as_of": aligned,
        },
        "clock": {
            "mode": "targeted",
            "cpi_lag_months": 1,
            "gdp_lag_months": 4,
            "market_lag": "lag_vix_and_momentum_one_month",
            "missing_etf_policy": "renormalize_drop",
            "sleeve": list(SLEEVE),
            "weights_source": "config.regime_rules.REGIME_WEIGHTS",
            "strategy_params_source": "config.regime_rules.STRATEGY_PARAMS",
            "regime_on_as_of": regime_on_as_of,
        },
        "production_params_read_only": {
            key: params.get(key)
            for key in (
                "risk_parity",
                "target_vol",
                "vol_lo",
                "vol_hi",
                "bear_equity_frac",
                "dd_trigger",
                "dd_floor",
                "dd_span",
                "transaction_cost_bps",
                "borrow_spread",
                "vix_gate_level",
                "mf_alloc",
                "use_har_vol",
            )
        },
        "price_frame": {
            "columns": list(price_columns or []),
            "sessions": int(len(equity_index)),
            "first_session": str(equity_index.min().date()),
            "last_session": diagnostic_as_of,
        },
        "published_path_b": published_headline,
        "published_monthly_file_2026_through_october": published_oct,
        "diagnostic_recompute": {
            "label": (
                "This run of run_optimized_regime_backtest. "
                "Not a replacement for lag_honesty.csv or aggressive_equity_curve.csv."
            ),
            **(metrics or {}),
        },
        "ytd_2026": {
            "status": ytd_status,
            "return": ytd_return,
            "includes_partial_final_month": bool(
                aligned and any(row["partial"] for row in rows_2026)
            ),
            "through": vegas_day if aligned else None,
            "note": (
                "Compound of this diagnostic's 2026 monthly buckets, including a partial "
                "final month when the Vegas as_of is mid-month. Not the published YTD."
            ),
        },
        "ytd_2026_through_october_this_run": _compound(
            row["return"] for row in through_october
        ),
        "months_2026": rows_2026,
        "november_2026": november_block,
        "external_audit_november_2026": {
            "status": "UNVERIFIED",
            "figure_not_used": "about -5.64%",
            "used_as_official": False,
            "used_as_this_diagnostic": False,
            "note": (
                "An external November figure of about -5.64% is not an official month "
                "and is not copied into november_2026.return."
            ),
        },
        "vs_published_files": {
            "monthly_overlap": published_gap["overlap"],
            "max_abs_monthly_gap": published_gap["max_abs_gap"],
            "equity_overlap": equity_gap["overlap"],
            "max_abs_equity_gap": equity_gap["max_abs_gap"],
            "note": (
                "Gaps are this fresh recompute minus the published files on shared dates. "
                "A gap means this file is not a substitute for the published CAGR. "
                "The published files were not rewritten."
            ),
        },
    }
    return payload


def assert_output_dir(output_dir: Path) -> Path:
    """Refuse any directory that is not the named diagnostic folder."""
    output_dir = Path(output_dir).resolve()
    if output_dir.name != DIAGNOSTIC_DIRNAME:
        raise ValueError(
            f"refusing to write Path B diagnostic outside a {DIAGNOSTIC_DIRNAME} directory"
        )
    if "qqq_vegas" in output_dir.parts:
        raise ValueError("refusing to write the Path B diagnostic inside data/qqq_vegas")
    for name in DIAGNOSTIC_FILES:
        if name in PUBLISHED_BOOK_NAMES:
            raise ValueError(f"diagnostic filename collides with a published book: {name}")
    return output_dir


def write_diagnostic(
    output_dir: Path,
    payload: dict,
    monthly_rows_list: list[dict],
    equity: pd.Series,
) -> Path:
    """Write only the three diagnostic files. Never an official published CSV."""
    output_dir = assert_output_dir(output_dir)
    if payload.get("changes_official_equity") or payload.get("emits_live_alerts"):
        raise ValueError("diagnostic payload is not allowed to change books or emit alerts")
    if payload.get("strategy_params_touched"):
        raise ValueError("diagnostic payload must not touch STRATEGY_PARAMS")
    alignment = payload.get("as_of_alignment") or {}
    if not alignment.get("vegas_as_of") or "diagnostic_as_of" not in alignment or "aligned" not in alignment:
        raise ValueError("as_of alignment must be explicit")
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "summary.json"
    monthly_path = output_dir / "monthly_returns.csv"
    equity_path = output_dir / "diagnostic_equity_curve.csv"
    destinations = {summary_path.name, monthly_path.name, equity_path.name}
    if destinations & PUBLISHED_BOOK_NAMES:
        raise ValueError("refusing to write a published book filename")
    summary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    frame = pd.DataFrame(monthly_rows_list)
    frame.to_csv(monthly_path, index=False)
    curve = equity.dropna().sort_index().copy()
    curve.index = _normalize_index(curve.index)
    curve.index.name = "Date"
    curve.to_csv(equity_path, header=["equity"])
    return output_dir
