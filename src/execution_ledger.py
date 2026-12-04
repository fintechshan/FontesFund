"""Measurement ledger: model open versus fill, and the cash leg that was bought.

Official cash stays BIL. The 4 bp assumption and close-confirm / next-open
rule are not inputs this module is allowed to change. One drill-record EXIT
is not a slippage model.
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

SCHEMA_VERSION = 1
OFFICIAL_CASH_LEG = "BIL"
OFFICIAL_COST_BPS = Decimal("4.0")
LOCKED_MODEL_RULE = "close confirm, next-open execution"
SEED_EVENT_ID = "vegas-v9-exit-2026-11-02"
JUDGMENT_WINDOW = (
    "Same observation window as the 2-day shadow: 6-12 months of future "
    "observations, or a pre-registered event count. No conclusion at n=1. "
    "Do not infer a slippage model from one EXIT."
)
HOW_TO_APPEND = "python scripts/append_execution_ledger.py --event path/to/event.json"

_EVENT_KEYS = {
    "event_id",
    "source",
    "source_detail",
    "broker_api",
    "action",
    "confirm_date",
    "execution_date",
    "model_rule",
    "official_cash_leg",
    "official_cash_accrual_start",
    "fills",
    "cash_legs",
    "notes",
}
_FILL_KEYS = {
    "account",
    "ticker",
    "side",
    "shares",
    "fill_price",
    "timestamp_et",
    "model_open",
    "model_open_source",
    "notes",
    "bps_vs_model_open",
    "bps_vs_model_open_rounded_1dp",
}
_CASH_KEYS = {
    "account",
    "instrument",
    "side",
    "shares",
    "fill_price",
    "entry_date",
    "timestamp_et",
    "model_open",
    "model_open_source",
    "notes",
    "bps_vs_model_open",
}


def _decimal(value, label: str) -> Decimal:
    if value is None or value == "":
        raise ValueError(f"{label} is required")
    try:
        number = Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{label} is not a number") from exc
    if not number.is_finite():
        raise ValueError(f"{label} is not finite")
    return number


def _optional_decimal(value):
    if value is None or value == "":
        return None
    return _decimal(value, "number")


def bps_versus_open(fill_price, model_open) -> tuple[str, str]:
    """Basis points of fill versus model open. Positive means a higher price."""
    fill = _decimal(fill_price, "fill_price")
    opened = _decimal(model_open, "model_open")
    if opened <= 0 or fill <= 0:
        raise ValueError("prices must be positive")
    exact = (fill - opened) / opened * Decimal("10000")
    rounded = exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    exact_text = format(exact.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f")
    return exact_text, format(rounded, "f")


def _reject_unknown(payload: dict, allowed: set[str], label: str) -> None:
    extra = set(payload) - allowed
    if extra:
        raise ValueError(f"unknown {label} fields: {', '.join(sorted(extra))}")


def _check_supplied_bps(payload: dict, exact: str, rounded: str) -> None:
    supplied = payload.get("bps_vs_model_open")
    if supplied is None or supplied == "":
        return
    supplied_exact = _decimal(supplied, "bps_vs_model_open")
    if supplied_exact != Decimal(exact):
        raise ValueError("supplied bps does not match fill versus model open")
    supplied_rounded = payload.get("bps_vs_model_open_rounded_1dp")
    if supplied_rounded not in (None, "") and Decimal(str(supplied_rounded)) != Decimal(rounded):
        raise ValueError("supplied rounded bps does not match fill versus model open")


def normalize_fill(fill: dict) -> dict:
    if not isinstance(fill, dict):
        raise ValueError("fill must be an object")
    _reject_unknown(fill, _FILL_KEYS, "fill")
    for key in ("account", "ticker", "side", "timestamp_et"):
        if not str(fill.get(key) or "").strip():
            raise ValueError(f"fill.{key} is required")
    side = str(fill["side"]).strip().lower()
    if side not in {"buy", "sell"}:
        raise ValueError("fill.side must be buy or sell")
    shares = _decimal(fill.get("shares"), "shares")
    if shares <= 0:
        raise ValueError("shares must be positive")
    exact, rounded = bps_versus_open(fill.get("fill_price"), fill.get("model_open"))
    _check_supplied_bps(fill, exact, rounded)
    price = _decimal(fill.get("fill_price"), "fill_price")
    opened = _decimal(fill.get("model_open"), "model_open")
    return {
        "account": str(fill["account"]).strip(),
        "ticker": str(fill["ticker"]).strip().upper(),
        "side": side,
        "shares": format(shares, "f"),
        "fill_price": format(price, "f"),
        "timestamp_et": str(fill["timestamp_et"]).strip(),
        "model_open": format(opened, "f"),
        "model_open_source": str(fill.get("model_open_source") or "").strip(),
        "bps_vs_model_open": exact,
        "bps_vs_model_open_rounded_1dp": rounded,
        "notes": str(fill.get("notes") or "").strip(),
    }


def normalize_cash_leg(leg: dict, official_accrual_start: str) -> dict:
    if not isinstance(leg, dict):
        raise ValueError("cash leg must be an object")
    _reject_unknown(leg, _CASH_KEYS, "cash leg")
    if not str(leg.get("account") or "").strip():
        raise ValueError("cash leg account is required")
    instrument = str(leg.get("instrument") or "").strip().upper()
    if not instrument:
        raise ValueError("cash leg instrument is required")
    entry = str(leg.get("entry_date") or "").strip()
    if not entry:
        raise ValueError("cash leg entry_date is required")
    model_open = _optional_decimal(leg.get("model_open"))
    fill_price = _optional_decimal(leg.get("fill_price"))
    if model_open is not None and fill_price is not None:
        exact, _rounded = bps_versus_open(fill_price, model_open)
        _check_supplied_bps(leg, exact, _rounded)
        bps = exact
    else:
        if leg.get("bps_vs_model_open") not in (None, ""):
            raise ValueError("cash-leg bps requires both fill_price and model_open")
        bps = None
    shares = _optional_decimal(leg.get("shares"))
    return {
        "account": str(leg["account"]).strip(),
        "instrument": instrument,
        "side": str(leg.get("side") or "buy").strip().lower(),
        "shares": None if shares is None else format(shares, "f"),
        "fill_price": None if fill_price is None else format(fill_price, "f"),
        "entry_date": entry,
        "timestamp_et": str(leg.get("timestamp_et") or "").strip(),
        "model_open": None if model_open is None else format(model_open, "f"),
        "model_open_source": str(leg.get("model_open_source") or "").strip(),
        "bps_vs_model_open": bps,
        "official_cash_leg": OFFICIAL_CASH_LEG,
        "official_cash_accrual_start": official_accrual_start,
        "notes": str(leg.get("notes") or "").strip(),
    }


def normalize_event(event: dict) -> dict:
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    _reject_unknown(event, _EVENT_KEYS, "event")
    event_id = str(event.get("event_id") or "").strip()
    source = str(event.get("source") or "").strip()
    if not event_id or not source:
        raise ValueError("event_id and source are required")
    if not isinstance(event.get("broker_api"), bool):
        raise ValueError("broker_api must be true or false")
    if source == "drill-record" and event["broker_api"]:
        raise ValueError("a drill-record is not a broker API")
    official_cash = event.get("official_cash_leg", OFFICIAL_CASH_LEG)
    if official_cash != OFFICIAL_CASH_LEG:
        raise ValueError("official cash leg stays BIL")
    model_rule = event.get("model_rule", LOCKED_MODEL_RULE)
    if model_rule != LOCKED_MODEL_RULE:
        raise ValueError("official execution rule stays close confirm, next-open")
    if "cost_bps" in event or "transaction_cost_bps" in event:
        raise ValueError("the 4 bp assumption is not editable from a ledger row")
    fills = event.get("fills")
    if not isinstance(fills, list) or not fills:
        raise ValueError("at least one fill is required")
    accrual = str(event.get("official_cash_accrual_start") or "").strip()
    cash_legs = event.get("cash_legs") or []
    if not isinstance(cash_legs, list):
        raise ValueError("cash_legs must be a list")
    return {
        "event_id": event_id,
        "source": source,
        "source_detail": str(event.get("source_detail") or "").strip(),
        "broker_api": bool(event["broker_api"]),
        "action": str(event.get("action") or "").strip().upper(),
        "confirm_date": str(event.get("confirm_date") or "").strip(),
        "execution_date": str(event.get("execution_date") or "").strip(),
        "model_rule": LOCKED_MODEL_RULE,
        "official_cash_leg": OFFICIAL_CASH_LEG,
        "official_cost_bps": format(OFFICIAL_COST_BPS, "f"),
        "official_cash_accrual_start": accrual,
        "fills": [normalize_fill(fill) for fill in fills],
        "cash_legs": [normalize_cash_leg(leg, accrual) for leg in cash_legs],
        "notes": str(event.get("notes") or "").strip(),
    }


def empty_ledger() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "role": "observational fill versus model-open ledger",
        "diagnostic_only": True,
        "emits_live_alerts": False,
        "changes_official_cash_leg": False,
        "changes_execution_rules": False,
        "changes_cost_assumption": False,
        "official_cash_leg": OFFICIAL_CASH_LEG,
        "official_cost_bps": format(OFFICIAL_COST_BPS, "f"),
        "execution_rule": LOCKED_MODEL_RULE,
        "slippage_model": None,
        "conclusion": None,
        "judgment_window": JUDGMENT_WINDOW,
        "how_to_append": HOW_TO_APPEND,
        "n_events": 0,
        "events": [],
    }


def seed_event() -> dict:
    """2026-11-02 EXIT. Drill record (screenshots + oral), not a broker API. n=1."""
    nasdaq = "Nasdaq official open 2026-11-02, as recorded in the 2026-11-30 observational brief. Not a broker API."
    cash_note = (
        "Drill record bought SGOV. Official cash leg remains BIL, accrued from "
        "2026-11-02. SGOV model open is not in the verified record and is not invented."
    )
    return {
        "event_id": SEED_EVENT_ID,
        "source": "drill-record",
        "source_detail": "screenshots + oral, not a broker API",
        "broker_api": False,
        "action": "EXIT",
        "confirm_date": "2026-10-30",
        "execution_date": "2026-11-02",
        "model_rule": LOCKED_MODEL_RULE,
        "official_cash_leg": OFFICIAL_CASH_LEG,
        "official_cash_accrual_start": "2026-11-02",
        "notes": "Seeded sample. n=1. No slippage conclusion.",
        "fills": [
            {
                "account": "A",
                "ticker": "QQQ",
                "side": "sell",
                "shares": "10",
                "fill_price": "697.00",
                "timestamp_et": "2026-11-02 09:54:14 ET",
                "model_open": "695.315",
                "model_open_source": nasdaq,
            },
            {
                "account": "A",
                "ticker": "QLD",
                "side": "sell",
                "shares": "35",
                "fill_price": "84.50",
                "timestamp_et": "2026-11-02 09:55:22 ET",
                "model_open": "83.701",
                "model_open_source": nasdaq,
            },
            {
                "account": "B/1696",
                "ticker": "QQQ",
                "side": "sell",
                "shares": "16",
                "fill_price": "698.00",
                "timestamp_et": "2026-11-02 10:23:13 ET",
                "model_open": "695.315",
                "model_open_source": nasdaq,
            },
            {
                "account": "B/1696",
                "ticker": "QLD",
                "side": "sell",
                "shares": "57",
                "fill_price": "84.35",
                "timestamp_et": "2026-11-02 10:23:32 ET",
                "model_open": "83.701",
                "model_open_source": nasdaq,
            },
        ],
        "cash_legs": [
            {
                "account": "A",
                "instrument": "SGOV",
                "side": "buy",
                "fill_price": "100.45",
                "entry_date": "2026-11-04",
                "notes": cash_note,
            },
            {
                "account": "B/1696",
                "instrument": "SGOV",
                "side": "buy",
                "fill_price": "100.45",
                "entry_date": "2026-11-04",
                "notes": cash_note,
            },
        ],
    }


def _lock_ledger_contract(ledger: dict) -> dict:
    ledger["schema_version"] = SCHEMA_VERSION
    ledger["diagnostic_only"] = True
    ledger["emits_live_alerts"] = False
    ledger["changes_official_cash_leg"] = False
    ledger["changes_execution_rules"] = False
    ledger["changes_cost_assumption"] = False
    ledger["official_cash_leg"] = OFFICIAL_CASH_LEG
    ledger["official_cost_bps"] = format(OFFICIAL_COST_BPS, "f")
    ledger["execution_rule"] = LOCKED_MODEL_RULE
    ledger["slippage_model"] = None
    ledger["conclusion"] = None
    ledger["judgment_window"] = JUDGMENT_WINDOW
    ledger["how_to_append"] = HOW_TO_APPEND
    ledger["n_events"] = len(ledger.get("events") or [])
    return ledger


def append_event(ledger: dict, event: dict) -> dict:
    """Return a new ledger with one validated event. Does not write a file."""
    if not isinstance(ledger, dict) or not isinstance(ledger.get("events"), list):
        raise ValueError("ledger.events must be a list")
    if ledger.get("schema_version") not in (None, SCHEMA_VERSION):
        raise ValueError("unsupported ledger schema")
    normalized = normalize_event(event)
    ids = [row.get("event_id") for row in ledger["events"]]
    if normalized["event_id"] in ids:
        raise ValueError(f"duplicate event_id {normalized['event_id']}")
    updated = dict(ledger)
    updated["events"] = list(ledger["events"]) + [normalized]
    return _lock_ledger_contract(updated)


def ensure_seed(ledger: dict) -> tuple[dict, bool]:
    """Append the 11-02 seed only when that event id is absent."""
    ids = [row.get("event_id") for row in ledger.get("events") or []]
    if SEED_EVENT_ID in ids:
        return _lock_ledger_contract(dict(ledger)), False
    return append_event(ledger, seed_event()), True


def seed_ledger() -> dict:
    ledger, _added = ensure_seed(empty_ledger())
    return ledger


def ledger_to_rows(ledger: dict) -> list[dict]:
    rows = []
    for event in ledger.get("events") or []:
        base = {
            "event_id": event.get("event_id"),
            "source": event.get("source"),
            "broker_api": event.get("broker_api"),
            "action": event.get("action"),
            "confirm_date": event.get("confirm_date"),
            "execution_date": event.get("execution_date"),
            "model_rule": event.get("model_rule"),
            "official_cash_leg": event.get("official_cash_leg"),
            "official_cash_accrual_start": event.get("official_cash_accrual_start"),
        }
        for fill in event.get("fills") or []:
            rows.append({
                **base,
                "row_type": "fill",
                "account": fill.get("account"),
                "ticker": fill.get("ticker"),
                "side": fill.get("side"),
                "shares": fill.get("shares"),
                "fill_price": fill.get("fill_price"),
                "timestamp_et": fill.get("timestamp_et"),
                "model_open": fill.get("model_open"),
                "bps_vs_model_open": fill.get("bps_vs_model_open"),
                "bps_vs_model_open_rounded_1dp": fill.get("bps_vs_model_open_rounded_1dp"),
                "cash_instrument": "",
                "cash_entry_date": "",
            })
        for leg in event.get("cash_legs") or []:
            rows.append({
                **base,
                "row_type": "cash_leg",
                "account": leg.get("account"),
                "ticker": leg.get("instrument"),
                "side": leg.get("side"),
                "shares": leg.get("shares") or "",
                "fill_price": leg.get("fill_price") or "",
                "timestamp_et": leg.get("timestamp_et") or "",
                "model_open": leg.get("model_open") or "",
                "bps_vs_model_open": leg.get("bps_vs_model_open") or "",
                "bps_vs_model_open_rounded_1dp": "",
                "cash_instrument": leg.get("instrument"),
                "cash_entry_date": leg.get("entry_date"),
            })
    return rows


def write_ledger(directory: Path, ledger: dict) -> Path:
    """Write ledger.json and the flat fills.csv derived from it."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if ledger.get("changes_official_cash_leg") or ledger.get("emits_live_alerts"):
        raise ValueError("ledger must stay observational")
    if ledger.get("official_cash_leg") != OFFICIAL_CASH_LEG:
        raise ValueError("official cash leg stays BIL")
    if Decimal(str(ledger.get("official_cost_bps"))) != OFFICIAL_COST_BPS:
        raise ValueError("official cost assumption stays 4 bps")
    if ledger.get("conclusion") not in (None, ""):
        raise ValueError("n=1 and later rows do not store a slippage conclusion")
    body = _lock_ledger_contract(dict(ledger))
    json_path = directory / "ledger.json"
    csv_path = directory / "fills.csv"
    json_path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    rows = ledger_to_rows(body)
    columns = [
        "row_type", "event_id", "source", "broker_api", "action", "confirm_date",
        "execution_date", "account", "ticker", "side", "shares", "fill_price",
        "timestamp_et", "model_open", "bps_vs_model_open", "bps_vs_model_open_rounded_1dp",
        "cash_instrument", "cash_entry_date", "model_rule", "official_cash_leg",
        "official_cash_accrual_start",
    ]
    lines = [",".join(columns)]
    for row in rows:
        cells = []
        for column in columns:
            text = "" if row.get(column) is None else str(row.get(column))
            if any(char in text for char in ",\"\n"):
                text = '"' + text.replace('"', '""') + '"'
            cells.append(text)
        lines.append(",".join(cells))
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path


def load_ledger(path: Path) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("ledger must be an object")
    return payload
