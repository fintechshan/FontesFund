"""QQQ Vegas block for the fill ledger. Observational. Not a trading alert."""
from __future__ import annotations

import json
from pathlib import Path

LEDGER_PATH = Path(__file__).resolve().parents[2] / "data" / "execution_ledger" / "ledger.json"


def load_execution_ledger(path=None):
    target = Path(path or LEDGER_PATH)
    if not target.is_file():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _signed_bp(value):
    if value is None or value == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:+.1f} bp"


def build_execution_ledger_panel(ledger=None):
    """Amber observational block. Does not emit an ENTER or EXIT alert."""
    from dash import dash_table, html

    payload = ledger if isinstance(ledger, dict) else load_execution_ledger()
    box = {
        "backgroundColor": "#1a1208",
        "border": "1px dashed #f5a623",
        "borderRadius": "12px",
        "padding": "16px",
        "marginTop": "16px",
    }
    title = html.H5(
        "观测 / 不是交易信号 · Fill vs model open",
        style={"color": "#f5a623", "marginBottom": "6px", "fontWeight": "700"},
    )
    banner = html.Div(
        "测量台账。不下单，不发实盘 ENTER/EXIT 提醒，不改官方现金腿 BIL，不改 4 bp，"
        "不改收盘确认 / 次日开盘。n=1 不下结论，不写成滑点模型。"
        " Observational ledger only. Not a live trading alert.",
        style={"color": "#f5a623", "fontSize": "13px", "fontWeight": "700", "marginBottom": "8px"},
    )
    if not payload:
        return html.Div([
            title,
            banner,
            html.Div(
                "台账尚未生成。运行 python scripts/append_execution_ledger.py --seed。官方 v9 文件不会被这个面板改写。",
                style={"color": "#c8c8d4", "fontSize": "12px"},
            ),
        ], id="execution-ledger-obs", style=box)

    fill_rows = []
    cash_rows = []
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        for fill in event.get("fills") or []:
            if not isinstance(fill, dict):
                continue
            fill_rows.append({
                "event": event.get("event_id"),
                "source": event.get("source"),
                "account": fill.get("account"),
                "ticker": fill.get("ticker"),
                "side": fill.get("side"),
                "shares": fill.get("shares"),
                "fill": fill.get("fill_price"),
                "time": fill.get("timestamp_et"),
                "model_open": fill.get("model_open"),
                "bp": _signed_bp(fill.get("bps_vs_model_open_rounded_1dp")),
            })
        for leg in event.get("cash_legs") or []:
            if not isinstance(leg, dict):
                continue
            cash_rows.append({
                "account": leg.get("account"),
                "bought": leg.get("instrument"),
                "entry": leg.get("entry_date"),
                "fill": leg.get("fill_price") or "—",
                "official": f"{leg.get('official_cash_leg') or payload.get('official_cash_leg')} from {leg.get('official_cash_accrual_start') or '—'}",
            })
    cell = {
        "backgroundColor": "#1a1208",
        "color": "#c8c8d4",
        "fontSize": "12px",
        "border": "1px solid #3a2a14",
        "textAlign": "left",
    }
    header = {**cell, "color": "#f5a623", "fontWeight": "700"}
    lines = [
        (
            f"n_events {payload.get('n_events')} · official cash {payload.get('official_cash_leg')} · "
            f"official cost {payload.get('official_cost_bps')} bp · {payload.get('execution_rule')}"
        ),
        payload.get("judgment_window") or "",
        "Seed source tag stays on the event. A drill-record is screenshots + oral, not a broker API.",
        "Source: data/execution_ledger/ledger.json. notify_regime.py does not read this file.",
    ]
    children = [
        title,
        banner,
        html.Div(
            [html.Div(line, style={"marginBottom": "6px"}) for line in lines if line],
            style={"color": "#c8c8d4", "fontSize": "12px", "lineHeight": "1.45", "marginBottom": "8px"},
        ),
        dash_table.DataTable(
            id="execution-ledger-fills",
            columns=[
                {"name": "Event", "id": "event"},
                {"name": "Source", "id": "source"},
                {"name": "Account", "id": "account"},
                {"name": "Ticker", "id": "ticker"},
                {"name": "Side", "id": "side"},
                {"name": "Shares", "id": "shares"},
                {"name": "Fill", "id": "fill"},
                {"name": "Time", "id": "time"},
                {"name": "Model open", "id": "model_open"},
                {"name": "vs open", "id": "bp"},
            ],
            data=fill_rows,
            style_header=header,
            style_cell=cell,
        ),
    ]
    if cash_rows:
        children.append(html.Div(
            "Cash leg actually bought, next to the official BIL accrual. This does not change the official cash leg.",
            style={"color": "#c8c8d4", "fontSize": "12px", "margin": "10px 0 6px"},
        ))
        children.append(dash_table.DataTable(
            id="execution-ledger-cash",
            columns=[
                {"name": "Account", "id": "account"},
                {"name": "Bought", "id": "bought"},
                {"name": "Entry", "id": "entry"},
                {"name": "Fill", "id": "fill"},
                {"name": "Official cash", "id": "official"},
            ],
            data=cash_rows,
            style_header=header,
            style_cell=cell,
        ))
    return html.Div(children, id="execution-ledger-obs", style=box)
