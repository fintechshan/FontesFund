"""Backtest-tab block for the Path B as-of diagnostic. Not a live alert."""
from __future__ import annotations

import json
from pathlib import Path

DIAGNOSTIC_SUMMARY = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "backtest_results"
    / "path_b_asof_align"
    / "summary.json"
)


def load_path_b_diagnostic(path=None):
    target = Path(path or DIAGNOSTIC_SUMMARY)
    if not target.is_file():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _pct(value):
    if value is None:
        return "UNVERIFIED"
    try:
        return f"{float(value) * 100:+.3f}%"
    except (TypeError, ValueError):
        return "UNVERIFIED"


def build_path_b_asof_panel(summary=None):
    """Amber diagnostic block. Published Path B cards are not built here."""
    from dash import html

    payload = summary if isinstance(summary, dict) else load_path_b_diagnostic()
    box = {
        "backgroundColor": "#1a1208",
        "border": "1px dashed #f5a623",
        "borderRadius": "12px",
        "padding": "16px",
        "marginTop": "16px",
    }
    title = html.H5(
        "诊断 / 观测 · Path B as-of alignment",
        style={"color": "#f5a623", "marginBottom": "6px", "fontWeight": "700"},
    )
    banner = html.Div(
        "这不是已发布的 Path B 账面，也不是实盘提醒。不改 CPI+1 / GDP+4，"
        "不打开 apply_equity_cut，不把 Path A 当成可交易上界。"
        " Diagnostic only. Not a live alert and not a trading signal.",
        style={"color": "#f5a623", "fontSize": "13px", "fontWeight": "700", "marginBottom": "8px"},
    )
    if not payload:
        return html.Div([
            title,
            banner,
            html.Div(
                "诊断包尚未生成。运行 python scripts/path_b_asof_align.py。"
                " 官方 aggressive_equity_curve.csv、lag_honesty.csv、aggressive_monthly_returns.csv 不会被这个面板改写。",
                style={"color": "#c8c8d4", "fontSize": "12px"},
            ),
        ], id="path-b-asof-align", style=box)

    alignment = payload.get("as_of_alignment") if isinstance(payload.get("as_of_alignment"), dict) else {}
    november = payload.get("november_2026") if isinstance(payload.get("november_2026"), dict) else {}
    ytd = payload.get("ytd_2026") if isinstance(payload.get("ytd_2026"), dict) else {}
    external = payload.get("external_audit_november_2026") if isinstance(payload.get("external_audit_november_2026"), dict) else {}
    published = payload.get("published_path_b") if isinstance(payload.get("published_path_b"), dict) else {}
    months = payload.get("months_2026") if isinstance(payload.get("months_2026"), list) else []
    month_bits = []
    for row in months:
        if not isinstance(row, dict):
            continue
        label = row.get("month_end_label") or "—"
        text = _pct(row.get("return"))
        if row.get("partial"):
            text += f" partial through {row.get('last_session')}"
        month_bits.append(f"{label} {text}")
    published_end = published.get("end") or "—"
    lines = [
        (
            f"Vegas as_of {alignment.get('vegas_as_of') or '—'} · "
            f"diagnostic as_of {alignment.get('diagnostic_as_of') or '—'} · "
            f"aligned {alignment.get('aligned')}"
        ),
        f"Price source: {payload.get('price_source') or 'UNVERIFIED'}",
        (
            f"2026 YTD through Vegas as_of {_pct(ytd.get('return'))} "
            f"({ytd.get('status') or 'UNVERIFIED'}). "
            f"This run through October {_pct(payload.get('ytd_2026_through_october_this_run'))}. "
            f"Published monthly file through October {_pct(payload.get('published_monthly_file_2026_through_october'))}."
        ),
        (
            f"November {_pct(november.get('return'))} ({november.get('status') or 'UNVERIFIED'}"
            + (", partial" if november.get("partial") else "")
            + "). "
            f"External figure {external.get('figure_not_used') or 'about -5.64%'} is "
            f"{external.get('status') or 'UNVERIFIED'} and is not this panel's number."
        ),
        "2026 diagnostic months: " + ("; ".join(month_bits) if month_bits else "—"),
        (
            f"Published Path B in lag_honesty.csv still ends {published_end}. "
            "Source: data/backtest_results/path_b_asof_align/. "
            "Official curves were not overwritten."
        ),
        payload.get("disclaimer") or "",
    ]
    return html.Div([
        title,
        banner,
        html.Div(
            [html.Div(line, style={"marginBottom": "6px"}) for line in lines if line],
            style={"color": "#c8c8d4", "fontSize": "12px", "lineHeight": "1.45"},
        ),
    ], id="path-b-asof-align", style=box)
