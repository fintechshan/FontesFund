"""Path B as-of diagnostic. No network. Official books are only read."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtester.path_b_asof_align import (  # noqa: E402
    DIAGNOSTIC_FILES,
    OFFICIAL_RELATIVE,
    assert_official_unchanged,
    build_diagnostic_payload,
    read_vegas_as_of,
    snapshot_official,
    write_diagnostic,
)

OFFICIAL_BYTES = snapshot_official(ROOT)


def _sample(last="2026-11-27"):
    index = pd.bdate_range("2026-10-01", last)
    equity = pd.Series(1.01, index=index)
    monthly = pd.Series(
        [0.01, -0.02],
        index=pd.to_datetime(["2026-10-31", "2026-11-30"]),
    )
    return equity, monthly


def _payload(vegas_as_of="2026-11-27", mode="targeted"):
    equity, monthly = _sample()
    return build_diagnostic_payload(
        equity=equity,
        monthly=monthly,
        vegas_as_of=vegas_as_of,
        price_source="unit-test prices",
        clock_info={"mode": mode, "cpi_lag_months": 1, "gdp_lag_months": 4},
        published_headline={"source": "lag_honesty.csv", "end": "2026-10-30", "cagr": 0.131},
    )


class AlignmentTests(unittest.TestCase):
    def test_vegas_as_of_is_explicit_and_at_least_the_known_pack(self):
        as_of = read_vegas_as_of(ROOT / "data" / "qqq_vegas" / "summary.json")
        self.assertGreaterEqual(pd.Timestamp(as_of), pd.Timestamp("2026-11-27"))

    def test_matching_as_of_marks_november_computed_and_partial(self):
        payload = _payload()
        alignment = payload["as_of_alignment"]
        self.assertEqual(alignment["vegas_summary"], "data/qqq_vegas/summary.json")
        self.assertEqual(alignment["vegas_as_of"], "2026-11-27")
        self.assertEqual(alignment["diagnostic_as_of"], "2026-11-27")
        self.assertTrue(alignment["aligned"])
        self.assertEqual(payload["november_2026"]["status"], "computed")
        self.assertTrue(payload["november_2026"]["partial"])
        self.assertAlmostEqual(payload["november_2026"]["return"], -0.02)
        self.assertEqual(payload["ytd_2026"]["status"], "computed")
        self.assertAlmostEqual(payload["ytd_2026"]["return"], (1.01 * 0.98) - 1.0)
        self.assertEqual(payload["external_audit_november_2026"]["status"], "UNVERIFIED")
        self.assertFalse(payload["external_audit_november_2026"]["used_as_this_diagnostic"])
        self.assertNotEqual(payload["november_2026"]["return"], payload["external_audit_november_2026"]["figure_not_used"])
        self.assertFalse(payload["changes_official_equity"])
        self.assertFalse(payload["emits_live_alerts"])
        self.assertFalse(payload["strategy_params_touched"])
        self.assertFalse(payload["apply_equity_cut"])
        self.assertEqual(payload["turnover_basis"], "legacy")
        self.assertEqual(payload["clock"]["cpi_lag_months"], 1)
        self.assertEqual(payload["clock"]["gdp_lag_months"], 4)

    def test_a_shorter_curve_leaves_november_and_ytd_unverified(self):
        payload = _payload(vegas_as_of="2026-11-28")
        self.assertFalse(payload["as_of_alignment"]["aligned"])
        self.assertEqual(payload["as_of_alignment"]["diagnostic_as_of"], "2026-11-27")
        self.assertEqual(payload["as_of_alignment"]["vegas_as_of"], "2026-11-28")
        self.assertEqual(payload["november_2026"]["status"], "UNVERIFIED")
        self.assertIsNone(payload["november_2026"]["return"])
        self.assertEqual(payload["ytd_2026"]["status"], "UNVERIFIED")
        self.assertIsNone(payload["ytd_2026"]["return"])

    def test_other_clocks_are_rejected(self):
        with self.assertRaises(ValueError):
            _payload(mode="lookahead")


class OfficialFileTests(unittest.TestCase):
    def test_writer_rejects_the_official_results_directory(self):
        before = snapshot_official(ROOT)
        payload = _payload()
        equity, monthly = _sample()
        with self.assertRaises(ValueError):
            write_diagnostic(ROOT / "data" / "backtest_results", payload, [], equity)
        assert_official_unchanged(before, snapshot_official(ROOT))
        self.assertEqual(before, OFFICIAL_BYTES)

    def test_writer_keeps_official_bytes_and_uses_diagnostic_names(self):
        before = snapshot_official(ROOT)
        payload = _payload()
        equity, _monthly = _sample()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "path_b_asof_align"
            write_diagnostic(output, payload, payload["months_2026"], equity)
            names = sorted(path.name for path in output.iterdir())
        self.assertEqual(names, sorted(DIAGNOSTIC_FILES))
        for name in DIAGNOSTIC_FILES:
            self.assertNotIn(f"data/backtest_results/{name}", OFFICIAL_RELATIVE)
        assert_official_unchanged(before, snapshot_official(ROOT))
        self.assertTrue((ROOT / "data" / "backtest_results" / "aggressive_equity_curve.csv").is_file())
        self.assertTrue((ROOT / "data" / "backtest_results" / "lag_honesty.csv").is_file())

    def test_script_and_notify_do_not_treat_the_diagnostic_as_a_signal(self):
        script = (ROOT / "scripts" / "path_b_asof_align.py").read_text(encoding="utf-8")
        notify = (ROOT / "scripts" / "notify_regime.py").read_text(encoding="utf-8")
        self.assertIn("path_b_asof_align", script)
        self.assertNotIn("apply_equity_cut=True", script)
        self.assertNotIn('turnover_basis="book"', script)
        self.assertNotIn("turnover_basis='book'", script)
        self.assertNotIn("path_b_asof_align", notify)
        self.assertNotIn("execution_ledger", notify)

    def test_production_params_file_is_unchanged_by_this_contract(self):
        from config.regime_rules import REGIME_WEIGHTS, STRATEGY_PARAMS

        self.assertEqual(STRATEGY_PARAMS["dd_trigger"], 0.07)
        self.assertEqual(STRATEGY_PARAMS["vol_hi"], 1.50)
        self.assertEqual(STRATEGY_PARAMS["vix_gate_level"], 20.0)
        self.assertEqual(STRATEGY_PARAMS["bear_equity_frac"], 0.70)
        self.assertEqual(STRATEGY_PARAMS["mf_alloc"], 0.0)
        self.assertTrue(STRATEGY_PARAMS["use_har_vol"])
        self.assertNotIn("apply_equity_cut", STRATEGY_PARAMS)
        self.assertEqual(REGIME_WEIGHTS["goldilocks"]["QQQ"], 0.30)
        self.assertEqual(REGIME_WEIGHTS["deflation"]["IEF"], 0.35)

    def test_dashboard_block_is_diagnostic_and_not_an_alert(self):
        from src.dashboard.path_b_asof_panel import build_path_b_asof_panel

        panel = build_path_b_asof_panel(_payload())
        blob = "\n".join(_texts(panel))
        self.assertEqual(panel.id, "path-b-asof-align")
        self.assertIn("诊断", blob)
        self.assertIn("不是实盘提醒", blob)
        self.assertIn("Not a live alert", blob)
        self.assertIn("2026-11-27", blob)
        self.assertIn("UNVERIFIED", blob)
        self.assertIn("-5.64%", blob)
        self.assertNotIn("apply_equity_cut=True", blob)


class CommittedDiagnosticTests(unittest.TestCase):
    def test_committed_summary_matches_the_official_vegas_as_of(self):
        path = ROOT / "data" / "backtest_results" / "path_b_asof_align" / "summary.json"
        self.assertTrue(path.is_file(), "run python scripts/path_b_asof_align.py")
        body = json.loads(path.read_text(encoding="utf-8"))
        vegas = json.loads((ROOT / "data" / "qqq_vegas" / "summary.json").read_text(encoding="utf-8"))
        alignment = body["as_of_alignment"]
        self.assertEqual(alignment["vegas_as_of"], vegas["as_of"])
        self.assertEqual(alignment["diagnostic_as_of"], vegas["as_of"])
        self.assertTrue(alignment["aligned"])
        self.assertEqual(body["november_2026"]["status"], "computed")
        self.assertEqual(body["ytd_2026"]["status"], "computed")
        self.assertIsNotNone(body["november_2026"]["return"])
        self.assertIsNotNone(body["ytd_2026"]["return"])
        self.assertTrue(body["november_2026"]["partial"])
        self.assertEqual(body["external_audit_november_2026"]["status"], "UNVERIFIED")
        self.assertFalse(body["external_audit_november_2026"]["used_as_this_diagnostic"])
        self.assertFalse(body["changes_official_equity"])
        self.assertFalse(body["emits_live_alerts"])
        self.assertEqual(body["clock"]["mode"], "targeted")
        self.assertEqual(body["clock"]["missing_etf_policy"], "renormalize_drop")
        self.assertIn("Yahoo Finance", body["price_source"])
        self.assertTrue((path.parent / "monthly_returns.csv").is_file())
        self.assertTrue((path.parent / "diagnostic_equity_curve.csv").is_file())
        official = pd.read_csv(
            ROOT / "data" / "backtest_results" / "aggressive_equity_curve.csv",
            index_col=0,
            parse_dates=True,
        )
        self.assertEqual(str(official.index.max().date()), "2026-10-30")


def _texts(node):
    acc = []

    def walk(item):
        if item is None or isinstance(item, (int, float, bool)):
            return
        if isinstance(item, str):
            acc.append(item)
            return
        children = getattr(item, "children", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                walk(child)
        else:
            walk(children)

    walk(node)
    return acc


if __name__ == "__main__":
    unittest.main()
