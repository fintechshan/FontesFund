"""CDN Monthly 200MA 40/35/10/15 engine: T+1 execution and one published series."""
from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.backtester.cdn_monthly import (
    cash_returns,
    live_allocation,
    monthly_from_equity,
    monthly_trend_signal,
    run_cdn_monthly_backtest,
)
from src.dashboard.app import monthly_from_equity as dash_monthly


def _trend_book():
    """A short synthetic book with a known month-end SMA cut and T+1 fill."""
    idx = pd.bdate_range("2019-01-02", "2020-06-30")
    n = len(idx)
    # Rising tape, then a drop through the 200-day window near the end.
    xiu = pd.Series(np.linspace(100.0, 140.0, n), index=idx)
    vfv = pd.Series(np.linspace(50.0, 80.0, n), index=idx)
    gold = pd.Series(np.linspace(20.0, 22.0, n), index=idx)
    cmr = pd.Series(np.linspace(10.0, 10.4, n), index=idx)
    cbil = pd.Series(np.nan, index=idx)
    # Force XIU below its SMA on the last session of 2020-03 by collapsing March.
    march = (idx >= "2020-03-01") & (idx <= "2020-03-31")
    xiu.loc[march] = 80.0
    frame = pd.DataFrame({
        "XIU.TO": xiu,
        "VFV.TO": vfv,
        "CGL-C.TO": gold,
        "CMR.TO": cmr,
        "CBIL.TO": cbil,
    })
    return frame


class CdnMonthlyEngineTests(unittest.TestCase):
    def test_cash_splice_uses_cmr_through_cbil_first_close(self):
        idx = pd.to_datetime(["2023-04-13", "2023-04-14", "2023-04-17", "2023-04-18"])
        px = pd.DataFrame({
            "CMR.TO": [10.0, 10.1, 10.2, 10.3],
            "CBIL.TO": [np.nan, 20.0, 20.2, 20.4],
        }, index=idx)
        cash = cash_returns(px)
        self.assertAlmostEqual(float(cash.loc["2023-04-14"]), 0.01, places=6)
        self.assertAlmostEqual(float(cash.loc["2023-04-17"]), 0.01, places=6)

    def test_month_end_signal_does_not_trade_the_same_close(self):
        px = _trend_book()
        result = run_cdn_monthly_backtest(px, start="2019-11-01")
        log = result.rebalances
        self.assertFalse(log.empty)
        march = log[log["decision_date"] == "2020-03-31"]
        self.assertEqual(len(march), 1)
        row = march.iloc[0]
        self.assertEqual(row["execution_date"], "2020-04-01")
        self.assertEqual(row["first_return_date"], "2020-04-02")
        # Decision close and the T+1 execution-day return still use the old book.
        # New weights first earn the close t+1 to close t+2 return.
        held_decision = result.held_weights.loc["2020-03-31"]
        held_exec = result.held_weights.loc["2020-04-01"]
        held_first = result.held_weights.loc["2020-04-02"]
        self.assertAlmostEqual(float(row["after_XIU.TO"]), 0.20, places=6)
        self.assertGreater(float(held_decision["XIU.TO"]), 0.30)
        self.assertGreater(float(held_exec["XIU.TO"]), 0.30)
        self.assertAlmostEqual(float(held_first["XIU.TO"]), 0.20, places=6)

    def test_cgl_is_not_trend_filtered(self):
        px = _trend_book()
        signal = monthly_trend_signal(px, "CGL-C.TO")
        self.assertFalse(bool(signal.any()))
        result = run_cdn_monthly_backtest(px, start="2019-11-01")
        after = result.rebalances.iloc[-1]
        self.assertAlmostEqual(float(after["after_CGL-C.TO"]), 0.10, places=6)

    def test_initial_entry_is_not_charged(self):
        px = _trend_book()
        result = run_cdn_monthly_backtest(px, start="2019-11-01")
        self.assertEqual(float(result.turnover.iloc[0]), 0.0)
        self.assertEqual(float(result.equity_curve.iloc[0]), 1.0)

    def test_monthly_file_matches_equity_curve_to_zero_pp(self):
        px = _trend_book()
        result = run_cdn_monthly_backtest(px, start="2019-11-01")
        derived = dash_monthly(result.equity_curve)
        engine = monthly_from_equity(result.equity_curve)
        aligned = derived.align(engine, join="inner")
        gap = (aligned[0] - aligned[1]).abs().max() * 100
        self.assertLessEqual(float(gap), 0.00 + 1e-12)
        stored = result.monthly_returns
        gap_stored = (stored.align(derived, join="inner")[0] - stored.align(derived, join="inner")[1]).abs().max() * 100
        self.assertLessEqual(float(gap_stored), 0.00 + 1e-12)

    def test_live_cash_leg_is_cbil(self):
        px = _trend_book()
        live = live_allocation(px)
        self.assertIn("CBIL.TO", live["weights"])
        self.assertNotIn("CASH", live["weights"])
        self.assertAlmostEqual(sum(live["weights"].values()), 1.0, places=9)


class PublishedCdnSeriesTests(unittest.TestCase):
    def test_published_curve_starts_on_vfv_inception(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        eq = pd.read_csv(root / "data/backtest_results/cdn_equity_curve.csv", index_col=0, parse_dates=True).iloc[:, 0]
        self.assertEqual(str(eq.index.min().date()), "2012-11-08")
        monthly = pd.read_csv(root / "data/backtest_results/cdn_monthly_returns.csv", index_col=0, parse_dates=True).iloc[:, 0]
        derived = dash_monthly(eq)
        joined = derived.align(monthly, join="inner")
        gap_pp = float((joined[0] - joined[1]).abs().max() * 100)
        self.assertLessEqual(gap_pp, 0.00 + 1e-9)

    def test_us_and_vegas_artifacts_are_unchanged_from_main_hashes(self):
        import hashlib
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        expected = {
            "data/backtest_results/20yr_comparison.csv": "feb60abd4d8d8e00f0a3d3f6b51c99d06947cae351e7640cc39256aec37d5cc0",
            "data/backtest_results/aggressive_equity_curve.csv": "747ebdc1e29558cf9e13a84df86fc64638720011ab0d5fb632dc0837d0248ad9",
            "data/backtest_results/aggressive_monthly_returns.csv": "7f42aafc765bbce6b9694d5a682825feca9b4c325b5855493302ad22c77f6406",
            "data/backtest_results/all_equity_curves.csv": "f124cb2a9b69b84649322539efa2264062d31013c353528eae14a367579290b5",
            "data/qqq_vegas/equity_curve.csv": "2b21ef6abc6f87b7e41a51675ef414954091720e99201b932ee5df417d7af79e",
            "data/qqq_vegas/monthly_returns.csv": "0d0949aac84a946188704b67dade42319fdd77204d8285951fe9da1028dbda41",
            "config/regime_rules.py": "72cf7202e6f8c414f3d85c181ecb1a42b80bae2ae8f795c277a4b09872cc9cc8",
            "src/backtester/engine.py": "b973502195793abd1982334d7e347fcb554df86e0563740b3bcb2fb9639b66ce",
        }
        for rel, digest in expected.items():
            got = hashlib.sha256((root / rel).read_bytes()).hexdigest()
            self.assertEqual(got, digest, rel)


if __name__ == "__main__":
    unittest.main()
