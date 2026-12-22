"""Fill versus model-open ledger. The 11-02 seed is a drill record, n=1."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.append_execution_ledger import main  # noqa: E402
from src.execution_ledger import (  # noqa: E402
    OFFICIAL_CASH_LEG,
    SEED_EVENT_ID,
    append_event,
    bps_versus_open,
    empty_ledger,
    load_ledger,
    seed_event,
    seed_ledger,
)


def _future_event():
    return {
        "event_id": "test-enter-2027-01-04",
        "source": "operator-entry",
        "source_detail": "unit test only",
        "broker_api": False,
        "action": "ENTER",
        "confirm_date": "2027-01-03",
        "execution_date": "2027-01-04",
        "fills": [{
            "account": "A",
            "ticker": "QQQ",
            "side": "buy",
            "shares": "1",
            "fill_price": "101.00",
            "timestamp_et": "2027-01-04 09:31:00 ET",
            "model_open": "100.00",
            "model_open_source": "unit test",
        }],
        "cash_legs": [],
    }


class SchemaTests(unittest.TestCase):
    def test_seed_matches_the_drill_record(self):
        ledger = seed_ledger()
        self.assertEqual(ledger["schema_version"], 1)
        self.assertEqual(ledger["n_events"], 1)
        self.assertIsNone(ledger["conclusion"])
        self.assertIsNone(ledger["slippage_model"])
        self.assertFalse(ledger["emits_live_alerts"])
        self.assertFalse(ledger["changes_official_cash_leg"])
        self.assertFalse(ledger["changes_execution_rules"])
        self.assertFalse(ledger["changes_cost_assumption"])
        self.assertEqual(ledger["official_cash_leg"], "BIL")
        self.assertEqual(ledger["official_cost_bps"], "4.0")
        self.assertEqual(ledger["execution_rule"], "close confirm, next-open execution")
        self.assertIn("6-12 months", ledger["judgment_window"])
        event = ledger["events"][0]
        self.assertEqual(event["event_id"], SEED_EVENT_ID)
        self.assertEqual(event["source"], "drill-record")
        self.assertIn("not a broker API", event["source_detail"])
        self.assertFalse(event["broker_api"])
        self.assertEqual(event["action"], "EXIT")
        self.assertEqual(event["confirm_date"], "2026-10-30")
        self.assertEqual(event["execution_date"], "2026-11-02")
        self.assertEqual(event["official_cash_accrual_start"], "2026-11-02")
        fills = {(row["account"], row["ticker"]): row for row in event["fills"]}
        expected = {
            ("A", "QQQ"): ("697.00", "695.315", "24.2", "2026-11-02 09:54:14 ET", "10"),
            ("A", "QLD"): ("84.50", "83.701", "95.5", "2026-11-02 09:55:22 ET", "35"),
            ("B/1696", "QQQ"): ("698.00", "695.315", "38.6", "2026-11-02 10:23:13 ET", "16"),
            ("B/1696", "QLD"): ("84.35", "83.701", "77.5", "2026-11-02 10:23:32 ET", "57"),
        }
        self.assertEqual(set(fills), set(expected))
        for key, (fill, opened, rounded, stamp, shares) in expected.items():
            row = fills[key]
            self.assertEqual(row["side"], "sell")
            self.assertEqual(row["fill_price"], fill)
            self.assertEqual(row["model_open"], opened)
            self.assertEqual(row["bps_vs_model_open_rounded_1dp"], rounded)
            self.assertEqual(row["timestamp_et"], stamp)
            self.assertEqual(row["shares"], shares)
            exact, again = bps_versus_open(fill, opened)
            self.assertEqual(row["bps_vs_model_open"], exact)
            self.assertEqual(again, rounded)
        cash = {(row["account"], row["instrument"]): row for row in event["cash_legs"]}
        self.assertEqual(set(cash), {("A", "SGOV"), ("B/1696", "SGOV")})
        for row in cash.values():
            self.assertEqual(row["fill_price"], "100.45")
            self.assertEqual(row["entry_date"], "2026-11-04")
            self.assertIsNone(row["model_open"])
            self.assertIsNone(row["bps_vs_model_open"])
            self.assertEqual(row["official_cash_leg"], OFFICIAL_CASH_LEG)

    def test_append_adds_one_event_and_keeps_the_contract(self):
        updated = append_event(seed_ledger(), _future_event())
        self.assertEqual(updated["n_events"], 2)
        self.assertEqual(updated["events"][1]["fills"][0]["bps_vs_model_open_rounded_1dp"], "100.0")
        self.assertIsNone(updated["conclusion"])
        self.assertEqual(updated["official_cash_leg"], "BIL")
        self.assertEqual(updated["official_cost_bps"], "4.0")
        with self.assertRaises(ValueError):
            append_event(updated, _future_event())

    def test_seed_rules_cannot_be_overwritten(self):
        event = seed_event()
        event["official_cash_leg"] = "SGOV"
        with self.assertRaises(ValueError):
            append_event(empty_ledger(), event)
        event = seed_event()
        event["model_rule"] = "same-day close"
        with self.assertRaises(ValueError):
            append_event(empty_ledger(), event)
        event = seed_event()
        event["broker_api"] = True
        with self.assertRaises(ValueError):
            append_event(empty_ledger(), event)
        event = seed_event()
        event["fills"][0]["bps_vs_model_open"] = "1.0"
        with self.assertRaises(ValueError):
            append_event(empty_ledger(), event)

    def test_script_appends_without_touching_the_committed_ledger(self):
        committed = ROOT / "data" / "execution_ledger" / "ledger.json"
        before = committed.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(main(["--directory", str(directory), "--seed"]), 0)
            self.assertEqual(main(["--directory", str(directory), "--seed"]), 0)
            event_path = directory / "event.json"
            event_path.write_text(json.dumps(_future_event()), encoding="utf-8")
            self.assertEqual(main(["--directory", str(directory), "--event", str(event_path)]), 0)
            loaded = load_ledger(directory / "ledger.json")
            text = (directory / "fills.csv").read_text(encoding="utf-8")
        self.assertEqual(loaded["n_events"], 2)
        self.assertIn("test-enter-2027-01-04", text)
        self.assertIn("24.2", text)
        self.assertIn("SGOV", text)
        self.assertEqual(committed.read_bytes(), before)
        stored = load_ledger(committed)
        self.assertEqual(stored["events"][0]["event_id"], seed_ledger()["events"][0]["event_id"])
        self.assertEqual(stored["n_events"], 1)
        self.assertEqual(stored["events"][0]["source"], "drill-record")

    def test_notify_and_panel_do_not_make_the_ledger_a_signal(self):
        notify = (ROOT / "scripts" / "notify_regime.py").read_text(encoding="utf-8")
        self.assertNotIn("execution_ledger", notify)
        self.assertNotIn("path_b_asof_align", notify)
        from src.dashboard.execution_ledger_panel import build_execution_ledger_panel

        panel = build_execution_ledger_panel(seed_ledger())
        blob = "\n".join(_texts(panel))
        self.assertEqual(panel.id, "execution-ledger-obs")
        self.assertIn("不是交易信号", blob)
        self.assertIn("Not a live trading alert", blob)
        self.assertIn("不下单", blob)
        self.assertIn("BIL", blob)
        self.assertIn("drill-record", blob)
        self.assertIn("+24.2 bp", blob)
        self.assertIn("SGOV", blob)
        self.assertIn("n=1", blob)


def _texts(node):
    acc = []

    def walk(item):
        if item is None or isinstance(item, (int, float, bool)):
            return
        if isinstance(item, str):
            acc.append(item)
            return
        data = getattr(item, "data", None)
        if isinstance(data, list):
            for row in data:
                if isinstance(row, dict):
                    acc.extend(str(value) for value in row.values())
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
