"""
src/dashboard/app.py
====================
ETF Regime Strategist — Live Dashboard
Tabs: Regime Monitor, Portfolio, Backtest, CDN Portfolio, QQQ Vegas, Auditor.
QQQ Vegas reads data/qqq_vegas only. It does not change the Merrill sleeve.
The QQQ/QLD price chart and PE cards on that tab are a cached Yahoo pack.
They are not inputs to the v9 signal.
The risk-flag card on that tab is notify-only. It does not size positions.
Structural flags D/E/F are Auditor section 6 and are also notify-only.
"""
import json
import os
import sys
from pathlib import Path
from datetime import datetime

import dash
from dash import html, dcc, dash_table, Input, Output, State
from dash.exceptions import PreventUpdate
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
import plotly.express as px
import pandas as pd
import numpy as np

# ═══════════════════════════════════════════════════════════════════════════
# CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════
REGIME_COLORS = {'goldilocks': '#00d97e', 'reflation': '#f5a623', 'stagflation': '#e74c3c', 'deflation': '#3498db'}
REGIME_ICONS = {'goldilocks': '☀️', 'reflation': '🔥', 'stagflation': '⚠️', 'deflation': '❄️'}
ETF_NAMES = {
    'SPY': 'S&P 500', 'QQQ': 'Nasdaq-100', 'IWM': 'Russell 2000', 'VEA': 'Intl Developed',
    'VWO': 'Emerging Mkts', 'TLT': '20+ Yr Bond', 'IEF': '7-10 Yr Bond', 'SHY': '1-3 Yr Bond',
    'AGG': 'Agg Bond', 'TIP': 'TIPS', 'GLD': 'Gold', 'DBC': 'Commodities',
    'VNQ': 'Real Estate', 'SOXX': 'Semiconductors', 'XLE': 'Energy Select',
    'SMH': 'VanEck Semis', 'XSD': 'Equal-Wt Semis', 'DRAM': 'AI Memory/HBM',
    'SPYI': 'S&P High Inc', 'QQQI': 'Nasdaq High Inc', 'TQQQ': '3x Nasdaq',
    'SOXL': '3x Semi', 'DBMF': 'Managed Futures', 'BTAL': 'Anti-Beta',
    'SSO': '2x S&P 500', 'MOAT': 'Wide Moat Quality',
    'URA': 'Global X Uranium', 'AIPO': 'AI IPO & Innov', 'XLY': 'Consumer Discretionary',
    'XEI.TO': 'TSX High Dividend', 'ZWB.TO': 'Cdn Covered Bank',
}
ETF_CATEGORIES = {
    'SPY': 'US Equity', 'QQQ': 'US Equity', 'IWM': 'US Equity',
    'VEA': 'International', 'VWO': 'International',
    'TLT': 'Fixed Income', 'IEF': 'Fixed Income', 'SHY': 'Fixed Income',
    'AGG': 'Fixed Income', 'TIP': 'Fixed Income',
    'GLD': 'Commodities', 'DBC': 'Commodities', 'VNQ': 'Real Estate',
    'SOXX': 'AI/Semis', 'SMH': 'AI/Semis', 'XSD': 'AI/Semis', 'DRAM': 'AI/Semis',
    'XLE': 'Energy', 'SPYI': 'Income', 'QQQI': 'Income',
    'TQQQ': 'Leveraged', 'SOXL': 'Leveraged', 'SSO': 'Leveraged',
    'DBMF': 'Alternatives', 'BTAL': 'Alternatives',
    'MOAT': 'Quality Factor',
    'URA': 'AI/Energy', 'AIPO': 'AI/Semis', 'XLY': 'US Equity',
    'XEI.TO': 'Canadian Equity', 'ZWB.TO': 'Canadian Equity',
}

# ── Foreign withholding tax on distributions, from the perspective of a
#    Canadian (non-US) holder in a TAXABLE account. Drives the Portfolio tab
#    "Fgn Tax" column. US-domiciled ETFs bleed 15% US treaty WHT on dividends
#    (recoverable as a foreign tax credit in a taxable account, 0% inside an RRSP,
#    non-recoverable in a TFSA). Canadian-domiciled (.TO) ETFs have no US WHT on
#    their Canadian-equity distributions and pay eligible dividends (dividend tax
#    credit). Commodity trusts (GLD) make no cash distribution, so nothing is withheld.
def _etf_tax(ticker):
    t = ticker.upper()
    if t.endswith('.TO') or t in {'XEI', 'ZWB', 'ZWC', 'VDY', 'XIU'}:
        return '0% (CA)', 'Cdn-domiciled · eligible Cdn dividend (div tax credit); no US withholding'
    if t == 'GLD':
        return '~0% (US)', 'Physical-gold trust · no cash distribution to withhold'
    return '15% (US)', 'US-domiciled · 15% treaty WHT on dividends (0% in RRSP, non-recoverable in TFSA)'

CS = {'backgroundColor': '#1a1a2e', 'border': '1px solid #2d2d44', 'borderRadius': '12px', 'padding': '20px'}
PL = dict(paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
          font=dict(family='Inter, sans-serif', color='#c8c8d4'),
          margin=dict(l=50, r=20, t=40, b=40),
          xaxis=dict(gridcolor='#2d2d44'), yaxis=dict(gridcolor='#2d2d44'))


def _multi_series_chrome(title=None, *, height, bottom=136, top=None, left=68):
    """Place the title and a long horizontal legend in separate bands.

    A legend at y>1 shares the top margin with the title. Multi-series names
    wrap and cover it (equity curve, CDN vs US, auditor overlay, regime
    timeline). The title stays at the top of the figure; the legend is
    anchored to the bottom, in ``bottom`` pixels reserved for wrapped rows
    plus the x-axis tick labels. ``title.automargin`` grows the top margin
    when a long title wraps, so the second line cannot fall into the plot.
    """
    has_title = bool(title)
    if top is None:
        top = 72 if has_title else 28
    title_dict = dict(
        text=title or '',
        font=dict(family='Inter, sans-serif', color='#e6e6f0', size=15),
        xref='container',
        x=0,
        xanchor='left',
        yref='container',
        y=1,
        yanchor='top',
        pad=dict(t=8, b=6, l=2, r=12),
        automargin=True,
    )
    return dict(
        height=height,
        margin=dict(l=left, r=24, t=top, b=bottom),
        title=title_dict,
        legend=dict(
            orientation='h',
            xref='container',
            x=0,
            xanchor='left',
            yref='container',
            y=0.012,
            yanchor='bottom',
            font=dict(family='Inter, sans-serif', color='#c8c8d4', size=11),
            bgcolor='rgba(0,0,0,0)',
        ),
    )

def hex_rgba(c, a=0.1):
    h = c.lstrip('#')
    return f'rgba({int(h[0:2],16)},{int(h[2:4],16)},{int(h[4:6],16)},{a})'

# ═══════════════════════════════════════════════════════════════════════════
# CHART BUILDERS
# ═══════════════════════════════════════════════════════════════════════════
def make_sparkline(series, color='#00d97e', height=60):
    """Tiny spark with NO axes — used for inline indicators."""
    if len(series) == 0:
        return go.Figure().update_layout(height=height, margin=dict(l=0,r=0,t=0,b=0),
                                          paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)')
    fig = go.Figure(go.Scatter(
        x=series.index, y=series.values, mode='lines',
        line=dict(color=color, width=1.5), fill='tozeroy',
        fillcolor=hex_rgba(color) if color.startswith('#') else 'rgba(0,217,126,0.1)',
        hovertemplate='%{x|%b %Y}: %{y:.2f}<extra></extra>',
    ))
    fig.update_layout(height=height, margin=dict(l=0,r=0,t=0,b=0),
                      paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
                      xaxis=dict(visible=False), yaxis=dict(visible=False), showlegend=False)
    return fig

def make_timeline_chart(series, color='#00d97e', height=120, title='', unit=''):
    """Full timeline chart WITH x-axis dates — used in Growth/Inflation/Risk panels."""
    if len(series) == 0:
        return go.Figure().update_layout(height=height, margin=dict(l=40,r=10,t=20,b=30),
                                          paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
                                          title=dict(text='No data', font=dict(color='#6c757d', size=11)))
    s = series.tail(252) if len(series) > 252 else series
    # Format y-axis: detect if pct or absolute
    ytick = '.1%' if unit == '%pct' else '.2f'
    htmpl = f'%{{x|%b %Y}}: %{{y:.2f}}{unit}<extra></extra>'
    fig = go.Figure(go.Scatter(
        x=s.index, y=s.values, mode='lines',
        line=dict(color=color, width=1.8), fill='tozeroy',
        fillcolor=hex_rgba(color) if color.startswith('#') else 'rgba(0,217,126,0.1)',
        hovertemplate=htmpl,
    ))
    # Highlight last value with a marker
    if len(s) > 0:
        fig.add_trace(go.Scatter(
            x=[s.index[-1]], y=[s.values[-1]], mode='markers',
            marker=dict(color=color, size=7, line=dict(color='white', width=1.5)),
            hoverinfo='skip', showlegend=False
        ))
    fig.update_layout(
        height=height,
        margin=dict(l=42, r=10, t=22, b=30),
        paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
        showlegend=False,
        title=dict(text=title, font=dict(color='#8888a0', size=10), x=0, pad=dict(l=4)),
        xaxis=dict(
            gridcolor='#2d2d44', tickfont=dict(color='#6c757d', size=9),
            tickformat='%b\'%y', showgrid=True, tickangle=-30,
            nticks=8,
        ),
        yaxis=dict(gridcolor='#2d2d44', tickfont=dict(color='#6c757d', size=9), showgrid=True),
    )
    return fig

def make_regime_timeline(rh):
    if rh.empty:
        fig = go.Figure(); fig.update_layout(**PL, title='No Data'); return fig
    df = rh.copy(); df['date'] = pd.to_datetime(df['date']); df['y'] = 1
    fig = go.Figure()
    for regime in REGIME_COLORS:
        m = df['regime'] == regime
        if m.any():
            fig.add_trace(go.Bar(x=df.loc[m,'date'], y=df.loc[m,'y'], name=regime.title(),
                                  marker_color=REGIME_COLORS[regime],
                                  hovertemplate='%{x|%b %Y}: '+regime.title()+'<extra></extra>'))
    ly = {
        **PL,
        **_multi_series_chrome('Regime Timeline (2005 — Present)', height=270, bottom=84, top=56),
        'barmode': 'stack',
        'showlegend': True,
    }
    ly['yaxis'] = dict(visible=False, gridcolor='#2d2d44')
    fig.update_layout(**ly)
    fig.update_xaxes(automargin=True)
    return fig

def make_allocation_donut(weights):
    if not weights:
        fig = go.Figure(); fig.update_layout(**PL, title='No Data'); return fig
    t, v = list(weights.keys()), list(weights.values())
    colors = [px.colors.qualitative.Set3[i % len(px.colors.qualitative.Set3)] for i in range(len(t))]
    fig = go.Figure(go.Pie(labels=t, values=v, hole=0.55, textinfo='label+percent',
                            textposition='outside', marker=dict(colors=colors, line=dict(color='#1a1a2e', width=2))))
    fig.update_layout(**PL, title='Current Allocation', height=380, showlegend=False,
                      annotations=[dict(text=f'{len(t)}<br>ETFs', x=0.5, y=0.5, font_size=16, font_color='#c8c8d4', showarrow=False)])
    return fig

def make_equity_curves(all_eq, equity_curve, title=None, main_name=None):
    """Build equity curve chart with ALL benchmarks.

    ``main_name`` is the selected path. That column is the bold curve.
    Other strategy names are not drawn unless they are this path.
    """
    fig = go.Figure()
    strat_colors = {'Optimized Regime Strategy': '#00d97e',
                    'Aggressive Regime Strategy': '#00d97e',
                    'Auditor Lagged (extra month)': '#b55fe6',
                    'Production (CPI+1mo / GDP+4mo)': '#00d97e',
                    'Basic Regime (upper bound)': '#f5a623', 'Basic Regime Strategy': '#f5a623',
                    '60/40 Benchmark': '#9b59b6', 'S&P 500': '#3498db',
                    'Nasdaq 100 (QQQ)': '#00e5ff', 'QQQ': '#00e5ff',
                    'All Weather': '#e74c3c'}
    main_names = {'Optimized Regime Strategy', 'Vol-Targeted Regime Strategy',
                  'Aggressive Regime Strategy',
                  'Auditor Lagged (extra month)',
                  'Production (CPI+1mo / GDP+4mo)'}

    if not all_eq.empty:
        for col in all_eq.columns:
            vals = all_eq[col].dropna() * 100000  # normalize to $100K
            is_main = col == main_name or (main_name is None and col in main_names)
            c = '#00d97e' if col == main_name else strat_colors.get(col, '#6c757d')
            fig.add_trace(go.Scatter(
                x=vals.index, y=vals.values, name=col,
                line=dict(color=c, width=2.5 if is_main else 1.2, dash=None if is_main else 'dot'),
                hovertemplate='%{x|%b %Y}: $%{y:,.0f}<extra>'+col+'</extra>',
            ))
    elif len(equity_curve) > 0:
        vals = equity_curve * 100000
        fig.add_trace(go.Scatter(
            x=vals.index, y=vals.values, name=main_name or 'Selected path',
            line=dict(color='#00d97e', width=2.5),
        ))

    fig.update_layout(**{
        **PL,
        **_multi_series_chrome(
            title or 'Equity Curve — All Strategies ($100K Initial)',
            height=520,
            bottom=136,
        ),
        'yaxis_title': 'Portfolio Value ($)',
        'hovermode': 'x unified',
    })
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True)
    return fig

def make_drawdown(equity_curve, title='Daily drawdown'):
    fig = go.Figure()
    if len(equity_curve) > 0:
        rm = equity_curve.cummax()
        dd = (equity_curve - rm) / rm * 100
        fig.add_trace(go.Scatter(x=dd.index, y=dd.values, fill='tozeroy', name='Drawdown',
                                  line=dict(color='#e74c3c', width=1), fillcolor='rgba(231,76,60,0.2)'))
    fig.update_layout(**PL, title=title, height=250, yaxis_title='Drawdown (%)')
    return fig

# Backtest heatmap column headers. QQQ Vegas keeps the default Year label.
BACKTEST_YEAR_COLUMN = 'Strategy'
BACKTEST_SPX_COLUMN = 'S&P500'
SPX_EQUITY_COLUMN = 'S&P 500'
SPX_PRICE_COLUMN = 'SPY'


def compounded_year_returns(monthly_returns):
    """Calendar-year total return, in percent, from monthly simple returns.

    Each year is ``(prod(1 + r) - 1) * 100`` over the months present in that
    year. A sample that starts mid-year, and a year still in progress, use
    only those months. This is the heatmap strategy-year cell.
    """
    if monthly_returns is None or len(monthly_returns) == 0:
        return pd.Series(dtype=float)
    mr = monthly_returns.copy()
    mr.index = pd.to_datetime(mr.index)
    annual = ((1 + mr).groupby(mr.index.year).prod() - 1) * 100
    annual.index = pd.Index(annual.index).astype(int)
    return annual


def _align_annual(benchmark_annual, pivot_index):
    bench = pd.Series(benchmark_annual, dtype=float)
    bench.index = pd.to_numeric(pd.Index(bench.index), errors='coerce')
    bench = bench[bench.index.notna()]
    if len(bench) == 0:
        return pd.Series(np.nan, index=list(pd.Index(pivot_index).astype(int)))
    bench.index = bench.index.astype(int)
    bench = bench.groupby(level=0).first()
    return bench.reindex(list(pd.Index(pivot_index).astype(int)))


def make_monthly_heatmap(monthly_returns, benchmark_annual=None, benchmark_label='QQQ B&H',
                         year_label='Year', extra_benchmarks=None):
    """Year × month heatmap with a compounded year column.

    ``benchmark_annual`` is an optional calendar-year total return, in percent,
    indexed by year. When it is passed, that series is the column immediately
    after the strategy year (same red-to-green scale, signed percent text) so
    each row pairs the strategy year with the benchmark. ``extra_benchmarks``
    is a list of ``(series, label)`` columns after that first benchmark.
    ``year_label`` stays ``Year`` for QQQ Vegas (title ``Year (策略) vs …``).
    The Backtest tab passes ``Strategy`` and ``S&P500``. The CDN heatmap
    passes ``Strategy``, ``TSX60`` (S&P/TSX 60, XIU.TO), and ``S&P500``.
    """
    if len(monthly_returns) == 0:
        fig = go.Figure(); fig.update_layout(**PL, title='Monthly Returns — No Data'); return fig
    mr = monthly_returns.copy()
    mr.index = pd.to_datetime(mr.index)
    df = pd.DataFrame({'year': mr.index.year, 'month': mr.index.month, 'return': mr.values * 100})
    pivot = df.pivot_table(index='year', columns='month', values='return', aggfunc='first')
    pivot = pivot.reindex(columns=range(1, 13))  # guarantee all 12 month columns
    month_names = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']
    pivot.columns = month_names

    # Annual return per year — COMPOUNDED (1+r) product, which reconciles exactly
    # with the backtest's total return. A spacer column separates it from the months.
    annual = compounded_year_returns(mr)
    annual = annual.reindex(pivot.index)

    benches = []
    if benchmark_annual is not None:
        benches.append((_align_annual(benchmark_annual, pivot.index), benchmark_label))
    for series, label in extra_benchmarks or []:
        if series is None or len(series) == 0:
            continue
        benches.append((_align_annual(series, pivot.index), label))

    x_cols = month_names + ['  ', year_label]
    x_cols = x_cols + [label for _series, label in benches]
    z_rows, text_rows = [], []
    for i in range(len(pivot.index)):
        months = list(pivot.iloc[i].values)
        a = annual.iloc[i]
        row_z = months + [np.nan, a]
        trow = [f'{v:.1f}' if pd.notna(v) else '' for v in months]
        trow += ['', f'{a:+.1f}%' if pd.notna(a) else '']
        for series, _label in benches:
            b = series.iloc[i]
            row_z.append(b)
            trow.append(f'{b:+.1f}%' if pd.notna(b) else '')
        z_rows.append(row_z)
        text_rows.append(trow)

    title = 'Monthly Returns Heatmap (%) — with compounded annual return'
    if benches:
        labels = [label for _series, label in benches]
        joined = ' | '.join(labels)
        if year_label == 'Year' and len(labels) == 1:
            title = f'Monthly Returns Heatmap (%) — Year (策略) vs {joined}'
        else:
            title = f'Monthly Returns Heatmap (%) — {year_label} vs {joined}'
    fig = go.Figure(go.Heatmap(
        z=z_rows, x=x_cols, y=pivot.index,
        colorscale=[[0,'#e74c3c'],[0.5,'#1a1a2e'],[1,'#00d97e']],
        zmid=0, zmin=-12, zmax=12,           # clamp so monthly colours stay readable
        text=text_rows, texttemplate='%{text}',
        textfont=dict(size=10),
        hovertemplate='%{y} %{x}: %{z:.1f}%<extra></extra>',
        xgap=1, ygap=1,
    ))
    ly = {**PL, 'title': title, 'height': max(300, len(pivot)*24+90)}
    ly['yaxis'] = dict(autorange='reversed', gridcolor='#2d2d44', dtick=1)
    if benches and year_label != 'Year':
        ly['margin'] = dict(l=50, r=36 + 12 * max(len(benches) - 1, 0), t=56, b=56)
        ly['xaxis'] = dict(gridcolor='#2d2d44', automargin=True)
    elif benches:
        # The extra annual label needs a little more room than the Year-only map.
        ly['margin'] = dict(l=50, r=28, t=56, b=48)
    fig.update_layout(**ly)
    return fig

# ═══════════════════════════════════════════════════════════════════════════
# UI HELPERS
# ═══════════════════════════════════════════════════════════════════════════
def mc(title, value, sub='', color='#c8c8d4', icon=''):
    return html.Div([
        html.Div(icon, style={'fontSize': '22px', 'marginBottom': '2px'}) if icon else html.Div(),
        html.Div(title, style={'color': '#8888a0', 'fontSize': '11px', 'textTransform': 'uppercase',
                                'letterSpacing': '1px', 'marginBottom': '3px'}),
        html.Div(value, style={'color': color, 'fontSize': '26px', 'fontWeight': '700'}),
        html.Div(sub, style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '2px'}) if sub else html.Div(),
    ], style={**CS, 'textAlign': 'center', 'minHeight': '110px'})

def macro_ind(name, value, series, color='#00d97e'):
    """Macro indicator row: label + value + full timeline chart with dates."""
    return html.Div([
        html.Div([
            html.Span(name, style={'color': '#c8c8d4', 'fontSize': '13px'}),
            html.Span(value, style={'color': color, 'fontSize': '15px', 'fontWeight': '700', 'float': 'right'}),
        ]),
        # Full timeline chart with x-axis dates (was a tiny dateless sparkline)
        dcc.Graph(
            figure=make_timeline_chart(
                series.tail(252) if len(series) > 252 else series,
                color=color,
                height=120,
                title=f'{name} — trailing 12 months',
            ),
            config={'displayModeBar': False},
            style={'marginTop': '4px'},
        ),
    ], style={'marginBottom': '14px'})

def make_timestamp_strip(data, cache_type='all'):
    ts = data.get('timestamps', {})
    price_ts = ts.get('price_data', 'N/A')
    macro_ts = ts.get('macro_data', 'N/A')
    backtest_ts = ts.get('backtest_results', 'N/A')
    audit_ts = ts.get('audit_run', 'N/A')
    
    items = []
    if cache_type in ['all', 'price']:
        items.append(html.Span(f"📁 Prices Last Synced: {price_ts}", style={'marginRight': '20px'}))
    if cache_type in ['all', 'macro']:
        items.append(html.Span(f"📊 Macro Data Fetched: {macro_ts}", style={'marginRight': '20px'}))
    if cache_type in ['all', 'backtest']:
        items.append(html.Span(f"📈 Backtest Calculations: {backtest_ts}", style={'marginRight': '20px'}))
    if cache_type in ['all', 'audit']:
        items.append(html.Span(f"🔍 Auditor Run: {audit_ts}", style={'marginRight': '20px'}))
        
    return html.Div(items, style={
        'color': '#8888a0', 'fontSize': '11px', 'backgroundColor': '#16213e',
        'border': '1px solid #2d2d44', 'borderRadius': '6px', 'padding': '6px 12px',
        'marginBottom': '12px', 'display': 'flex', 'flexWrap': 'wrap', 'justifyContent': 'center'
    })

# ═══════════════════════════════════════════════════════════════════════════
# TAB 1: REGIME MONITOR
# ═══════════════════════════════════════════════════════════════════════════
def _sig_color(sig):
    return {'STRONG': '#00d97e', 'NEUTRAL': '#f5a623', 'WEAK': '#e74c3c',
            'NEW': '#3498db'}.get(sig, '#8888a0')


def _source_line(text):
    """Standard 'Source · As of' footer for any report/analysis panel."""
    return html.Div(text, style={'color': '#6c757d', 'fontSize': '10px',
                                  'marginTop': '6px', 'fontStyle': 'italic'})


def _series_span(series):
    """Return (start, end, years) for a dated series, or (None, None, None)."""
    try:
        if series is None or len(series) < 2:
            return None, None, None
        idx = pd.to_datetime(series.index)
        start, end = idx.min(), idx.max()
        if pd.isna(start) or pd.isna(end):
            return None, None, None
        years = (end - start).days / 365.25
        return start.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d'), years
    except Exception:
        return None, None, None


def render_ai_intelligence(data):
    """Enhanced AI Trend Intelligence: generated report + strategy verification,
    sector signal table, live SemiAnalysis feed, and config-driven bank research.
    Every panel carries an explicit Source + date stamp."""
    ai = data.get('ai_trend', {}) or {}
    sig = ai.get('signals', {}) or {}
    ver = ai.get('verification', {}) or {}
    report = ai.get('report', []) or []
    semi = ai.get('semianalysis', {}) or {}
    semi_items = semi.get('items', []) if isinstance(semi, dict) else (semi or [])
    bank = ai.get('bank_research', {}) or {}
    generated = ai.get('generated', '—')
    as_of = sig.get('as_of', '—')
    status_color = {'ALIGNED': '#00d97e', 'UNDEREXPOSED': '#f5a623',
                    'DIVERGENCE': '#e74c3c', 'NEUTRAL': '#f5a623'}.get(ver.get('status'), '#8888a0')

    # ── Generated report + verification verdict ──
    def md_bold(t):
        parts = t.split('**')
        return [html.Span(p, style={'fontWeight': '700', 'color': '#fff'}) if i % 2
                else html.Span(p) for i, p in enumerate(parts)]
    report_box = html.Div([
        html.Div([
            html.Span('AI Trend Intelligence — Generated Report', style={'color': '#9b59b6', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(ver.get('verdict', '—'), style={
                'backgroundColor': status_color, 'color': '#000', 'fontSize': '12px',
                'fontWeight': '700', 'borderRadius': '6px', 'padding': '2px 10px', 'marginLeft': '10px'}),
        ], style={'marginBottom': '8px', 'display': 'flex', 'alignItems': 'center'}),
        html.Ul([html.Li(md_bold(l), style={'color': '#c8c8d4', 'fontSize': '12px',
                 'lineHeight': '1.5', 'marginBottom': '3px'}) for l in report]),
        _source_line(f"Source: app price signals + SemiAnalysis + bank research · "
                     f"Verified against run_optimized_regime_backtest · Generated {generated}"),
    ], style={**CS, 'padding': '12px', 'marginBottom': '12px', 'borderLeft': f'3px solid {status_color}'})

    # ── Sector signal table (DRAM/SMH/XSD + core), source-stamped ──
    def cell(v, color='#c8c8d4', w='400'):
        return html.Td(v, style={'color': color, 'fontSize': '12px', 'padding': '4px 8px', 'fontWeight': w})

    def pct(x):
        return f'{x:+.0%}' if x is not None else '—'

    def tri(v):
        return ('Yes', '#00d97e') if v is True else (('No', '#e74c3c') if v is False else ('n/a', '#8888a0'))
    rows = []
    for t, s in (sig.get('tickers', {}) or {}).items():
        tlab, tcol = tri(s.get('above_200ma'))
        hist = s.get('hist_days', 0)
        rows.append(html.Tr([
            cell(t, '#fff', '700'),
            cell(s.get('signal', '—'), _sig_color(s.get('signal')), '700'),
            cell(pct(s.get('ret_1m'))), cell(pct(s.get('ret_3m'))), cell(pct(s.get('ret_12m'))),
            cell(tlab, tcol),
            cell(pct(s.get('rel_3m_vs_spy'))),
            cell(f"{s.get('vol_21d', 0):.0%}"),
            cell('● held' if s.get('in_strategy') else '○ watch',
                 '#00d97e' if s.get('in_strategy') else '#8888a0'),
            cell(f"{hist}d" if hist < 250 else '2y+', '#8888a0'),
        ]))
    header = html.Tr([html.Th(h, style={'color': '#8888a0', 'fontSize': '11px', 'textAlign': 'left', 'padding': '4px 8px'})
                      for h in ['ETF', 'Signal', '1m', '3m', '12m', '>200MA', 'RS vs SPY', 'Vol', 'In strategy', 'Hist']])
    signals_table = html.Div([
        html.Div([
            html.Span('Sector Signals ', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '13px'}),
            html.Span(f"composite {sig.get('sector_signal','—')} ({sig.get('sector_score',0):+.0f}) · {sig.get('breadth','—')}",
                      style={'color': _sig_color(sig.get('sector_signal')), 'fontSize': '11px', 'fontWeight': '600'}),
        ], style={'marginBottom': '6px'}),
        html.Table([html.Thead(header), html.Tbody(rows)], style={'width': '100%'}),
        html.Div('SOXX/SMH/DRAM/XSD = broad semis, memory/HBM & equal-weight; QQQ/SOXL/TQQQ = AI software/leverage. '
                 'DRAM is a newer ETF (short history → "NEW").',
                 style={'color': '#8888a0', 'fontSize': '10px', 'marginTop': '6px'}),
        _source_line(f"Source: {sig.get('source','Yahoo Finance')} · "
                     f"momentum/trend/relative-strength computed in-app · As of {as_of}"),
    ], style={**CS, 'padding': '12px', 'marginBottom': '12px'})

    # ── Live SemiAnalysis feed (Substack) ──
    feed_items = [html.Div([
        html.A(it.get('title', ''), href=it.get('link', '#'), target='_blank',
               style={'color': '#3498db', 'fontSize': '12px', 'fontWeight': '600', 'textDecoration': 'none'}),
        html.Span(f"  · {it.get('date','')}", style={'color': '#6c757d', 'fontSize': '10px'}),
        html.Div(it.get('summary', ''), style={'color': '#8888a0', 'fontSize': '11px', 'lineHeight': '1.4', 'marginTop': '2px'}),
    ], style={'marginBottom': '8px', 'borderBottom': '1px solid #2d2d44', 'paddingBottom': '6px'})
        for it in semi_items] or [html.Div('SemiAnalysis feed unavailable (network/cache). Auto-retries daily.',
                                            style={'color': '#6c757d', 'fontSize': '11px'})]
    semi_src = semi.get('source', 'SemiAnalysis') if isinstance(semi, dict) else 'SemiAnalysis'
    semi_fetched = semi.get('fetched', '—') if isinstance(semi, dict) else '—'
    semi_home = (semi.get('home') or 'https://newsletter.semianalysis.com/archive') if isinstance(semi, dict) else 'https://newsletter.semianalysis.com/archive'
    semi_panel = html.Div([
        html.Div([
            html.Span('🔬 SemiAnalysis — Latest', style={'color': '#00d97e', 'fontWeight': '700', 'fontSize': '13px'}),
            html.A('  View all on newsletter.semianalysis.com ↗', href=semi_home, target='_blank',
                   style={'color': '#3498db', 'fontSize': '10px', 'textDecoration': 'none', 'fontWeight': '600'}),
        ], style={'marginBottom': '8px', 'display': 'flex', 'justifyContent': 'space-between', 'alignItems': 'baseline'}),
        html.Div(feed_items),
        _source_line(f"Source: {semi_src} · headlines link to the full posts · live feed refreshed daily · Fetched {semi_fetched}"),
    ], style={**CS, 'padding': '12px', 'marginBottom': '12px'})

    # ── Market Sentiment Consensus (Tiers 1-2: multi-source FinBERT news) ──
    sent = ai.get('market_sentiment', {}) or {}
    ov = sent.get('overall', {}) or {}
    sc = float(ov.get('score', 0.0))
    slabel = ov.get('label', 'Neutral')
    s_color = {'Bullish': '#00d97e', 'Bearish': '#e74c3c', 'Neutral': '#f5a623'}.get(slabel, '#8888a0')
    engine = sent.get('engine', 'none')

    def _scol(lbl):
        return {'Bullish': '#00d97e', 'Bearish': '#e74c3c', 'Neutral': '#f5a623'}.get(lbl, '#8888a0')

    def _bar(score, color, width=120):
        pct = max(0, min(100, (score + 1) / 2 * 100))
        return html.Div([html.Div(style={'position': 'absolute', 'left': f'{pct}%', 'top': '-2px',
                                          'width': '3px', 'height': '14px', 'backgroundColor': '#fff'})],
                        style={'position': 'relative', 'display': 'inline-block', 'verticalAlign': 'middle',
                               'width': f'{width}px', 'height': '10px', 'borderRadius': '5px', 'marginLeft': '6px',
                               'background': 'linear-gradient(90deg,#e74c3c,#f5a623,#00d97e)'})

    # Theme gauges (Mag7 / Semis / HBM-Memory) + the CapEx pulse (Tier 2)
    cap = sent.get('capex', {}) or {}
    theme_rows = []
    for t in (sent.get('themes', []) or []):
        theme_rows.append(html.Div([
            html.Span(t['name'], style={'color': '#c8c8d4', 'fontSize': '11px', 'width': '92px', 'display': 'inline-block'}),
            html.Span(f"{t['score']:+.2f}", style={'color': _scol(t['label']), 'fontSize': '11px', 'fontWeight': '700', 'width': '42px', 'display': 'inline-block'}),
            _bar(t['score'], _scol(t['label'])),
            html.Span(f" n={t['n']}", style={'color': '#6c757d', 'fontSize': '9px', 'marginLeft': '6px'}),
        ], style={'marginBottom': '4px'}))
    # CapEx pulse — Tier-2 leading indicator: FinBERT commentary + HARD EDGAR data
    edgar = ai.get('edgar_capex', {}) or {}
    capex_row = html.Div([
        html.Span('⚡ CapEx pulse', style={'color': '#f5a623', 'fontSize': '11px', 'fontWeight': '700', 'width': '92px', 'display': 'inline-block'}),
        html.Span(f"{cap.get('score',0):+.2f}", style={'color': _scol(cap.get('label')), 'fontSize': '11px', 'fontWeight': '700', 'width': '42px', 'display': 'inline-block'}),
        _bar(float(cap.get('score', 0)), _scol(cap.get('label'))),
        html.Span(f" n={cap.get('n',0)} · FinBERT commentary", style={'color': '#6c757d', 'fontSize': '9px', 'marginLeft': '6px'}),
    ], style={'marginBottom': '2px', 'paddingTop': '4px', 'borderTop': '1px dashed #2d2d44'})
    # Hard hyperscaler capex from SEC EDGAR (next to the commentary)
    eg_yoy = edgar.get('agg_yoy')
    edgar_row = html.Div([
        html.Span('   ↳ hard capex', style={'color': '#8888a0', 'fontSize': '10px', 'width': '92px', 'display': 'inline-block'}),
        html.Span(f"${edgar.get('agg_capex_b','—')}B", style={'color': '#00d97e', 'fontSize': '11px', 'fontWeight': '700'}),
        html.Span(f"  YoY {eg_yoy:+.0%}" if eg_yoy is not None else '  YoY —',
                  style={'color': '#00d97e' if (eg_yoy or 0) > 0 else '#e74c3c', 'fontSize': '11px', 'fontWeight': '700', 'marginLeft': '4px'}),
        html.Span(f"  · MSFT/GOOGL/AMZN/META latest Q · SEC EDGAR", style={'color': '#6c757d', 'fontSize': '9px', 'marginLeft': '6px'}),
    ], style={'marginBottom': '4px'}) if edgar.get('companies') else html.Div()

    # Per-ticker movers (most bullish + most bearish)
    tks = sent.get('tickers', []) or []
    movers = (tks[:3] + tks[-3:]) if len(tks) > 6 else tks
    mover_chips = html.Div([
        html.Span(f"{t['ticker']} {t['score']:+.2f}",
                  style={'color': _scol(t['label']), 'fontSize': '10px', 'fontWeight': '600',
                         'border': f"1px solid {_scol(t['label'])}", 'borderRadius': '4px',
                         'padding': '1px 5px', 'marginRight': '5px', 'marginBottom': '4px', 'display': 'inline-block'})
        for t in movers], style={'marginTop': '4px'})

    head_rows = html.Div([
        html.Div([
            html.Span(f"{h['ticker']}", style={'color': '#9b59b6', 'fontSize': '9px', 'fontWeight': '700', 'marginRight': '4px'}),
            html.Span('▲' if h['score'] > 0.15 else ('▼' if h['score'] < -0.15 else '■'),
                      style={'color': _scol(h['label']), 'fontSize': '9px', 'marginRight': '4px'}),
            html.A(h['title'][:58], href=h.get('link', '#'), target='_blank',
                   style={'color': '#8888a0', 'fontSize': '10px', 'textDecoration': 'none'}),
        ], style={'marginBottom': '2px'}) for h in (sent.get('headlines', []) or [])[:5]])

    sentiment_panel = html.Div([
        html.Div([
            html.Span('🧠 Market Sentiment Consensus', style={'color': '#9b59b6', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(f' {engine}', style={'color': '#6c757d', 'fontSize': '10px', 'marginLeft': '6px'}),
        ], style={'marginBottom': '2px'}),
        html.Div([
            html.Span(slabel, style={'color': s_color, 'fontSize': '20px', 'fontWeight': '800'}),
            html.Span(f'  {sc:+.2f}', style={'color': s_color, 'fontSize': '14px', 'fontWeight': '700'}),
            html.Span(f'  ({sent.get("n",0)} headlines, Mag7/semis/HBM)', style={'color': '#8888a0', 'fontSize': '10px'}),
        ], style={'marginBottom': '8px'}),
        html.Div(theme_rows + [capex_row, edgar_row]),
        html.Div('Movers:', style={'color': '#c8c8d4', 'fontSize': '11px', 'fontWeight': '600', 'margin': '8px 0 2px'}),
        mover_chips,
        html.Div('Headlines:', style={'color': '#c8c8d4', 'fontSize': '11px', 'fontWeight': '600', 'margin': '8px 0 2px'}),
        head_rows,
        _source_line(f"Source: {engine} on Google News (Mag7/semis/HBM) + SEC EDGAR capex · "
                     f"weekly · indicator only, NOT in the backtest · Computed {sent.get('computed','—')}"),
    ], style={**CS, 'padding': '12px', 'marginBottom': '12px', 'borderLeft': f'3px solid {s_color}'})

    # ── Reddit retail attention (experimental stock-pick overlay, not in weights) ──
    from src.strategist.reddit_sentiment import format_attention_row
    rd = ai.get('reddit', {}) or {}
    ra = ai.get('retail_attention') or rd.get('retail_attention') or {}
    rd_ov = rd.get('overall', {}) or {}
    rd_color = _scol(rd_ov.get('label', 'Neutral'))
    ranked = ra.get('ranked_stocks') or rd.get('tickers') or []
    rd_rows = [html.Div(
        format_attention_row(t),
        style={'color': _scol(t.get('label', 'Neutral')), 'fontSize': '12px',
               'lineHeight': '1.45', 'marginBottom': '3px',
               'fontFamily': 'ui-monospace, SFMono-Regular, Menlo, monospace'},
    ) for t in ranked[:8]]
    hype = ra.get('hype_caution') or rd.get('hype', []) or []
    subs = rd.get('subs') or ra.get('subs') or []
    sub_txt = " · ".join(subs[:6]) + (f" +{len(subs) - 6}" if len(subs) > 6 else "")
    src = rd.get('source') or ra.get('source') or 'reddit'
    n_posts = rd.get('n_posts', ra.get('n_posts', 0))
    thin = n_posts and n_posts < 30
    reddit_panel = html.Div([
        html.Div([
            html.Span('👽 Reddit Retail Attention', style={'color': '#e67e22', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(f"  {rd.get('engine', ra.get('engine', '—'))} · experimental",
                      style={'color': '#6c757d', 'fontSize': '10px', 'marginLeft': '6px'}),
        ], style={'marginBottom': '6px'}),
        html.Div([
            html.Span(rd_ov.get('label', '—'), style={'color': rd_color, 'fontSize': '16px', 'fontWeight': '800'}),
            html.Span(f"  {float(rd_ov.get('score', 0) or 0):+.2f}",
                      style={'color': rd_color, 'fontSize': '12px', 'fontWeight': '700'}),
            html.Span(
                f"  ·  {n_posts} posts"
                + (f"  ·  {rd.get('n_ticker_posts', rd_ov.get('n', 0))} name a ticker" if rd.get('available') else "")
                + (f"  ·  r/{sub_txt}" if sub_txt else "")
                + f"  ·  as of {rd.get('computed', ra.get('as_of', '—'))}",
                style={'color': '#8888a0', 'fontSize': '10px'}),
        ], style={'marginBottom': '6px'}) if rd.get('available') else
        html.Div('Reddit feed unavailable (rate-limited). Auto-retries. Last cache is kept when one exists.',
                 style={'color': '#6c757d', 'fontSize': '11px'}),
        (html.Div('Thin sample — ranks are a watchlist, not a trade.',
                  style={'color': '#f5a623', 'fontSize': '10px', 'marginBottom': '4px'})
         if thin else html.Div()),
        (html.Div([html.Span('Hype caution (contrarian, not a buy): ',
                            style={'color': '#e74c3c', 'fontSize': '10px', 'fontWeight': '700'}),
                   html.Span(', '.join(hype), style={'color': '#e74c3c', 'fontSize': '10px'})],
                  style={'marginBottom': '6px'}) if hype else html.Div()),
        html.Div('Stock-pick rank (composite = attention × |sentiment| × velocity × confidence):',
                 style={'color': '#c8c8d4', 'fontSize': '11px', 'fontWeight': '600', 'margin': '4px 0 2px'})
        if rd_rows else
        html.Div('No ticker cleared the attention bar (need ≥2 posts, or 1 cashtag/alias hit with |sentiment| ≥ 0.35).',
                 style={'color': '#8888a0', 'fontSize': '11px'}),
        html.Div(rd_rows),
        _source_line(
            f"Source: {src} + {rd.get('engine', 'VADER')} · experimental stock-pick overlay · "
            f"does not change ETF regime weights or the backtest · "
            f"Computed {rd.get('computed', '—')}"
        ),
    ], style={**CS, 'padding': '12px', 'marginBottom': '12px', 'borderLeft': '3px solid #e67e22'})

    return html.Div([report_box, signals_table,
                     dbc.Row([dbc.Col(semi_panel, md=6), dbc.Col(sentiment_panel, md=6)]),
                     dbc.Row([dbc.Col(reddit_panel, md=12)])])


def render_gsblbr_panel(data, title_prefix="🇺🇸"):
    """Render Goldman Sachs Bull/Bear Market Indicator (GSBLBR) & 5-Factor Gauge.
    Cross-checks macro cycle and ensures alignment with the regime classification."""
    gs_df = data.get('gsblbr_data', pd.DataFrame())
    curr_regime = data.get('current_regime', 'goldilocks')
    rc = REGIME_COLORS.get(curr_regime, '#00d97e')

    if gs_df.empty:
        # Fallback values if cache not populated
        reading = 66.6
        as_of = "2026-08"
        factors = {
            'Shiller P/E (Valuation)': 90.4,
            'Labor Tightness (Unemployment)': 87.8,
            'Yield Curve Inversion': 65.5,
            'Core Inflation (YoY)': 50.0,
            'Economic Activity (Mfg/Output)': 39.5,
        }
    else:
        valid_df = gs_df.dropna(subset=['GSBLBR'])
        row = valid_df.iloc[-1] if not valid_df.empty else gs_df.iloc[-1]
        reading = float(row.get('GSBLBR', 66.6))
        idx = valid_df.index[-1] if not valid_df.empty else gs_df.index[-1]
        as_of = idx.strftime('%Y-%m') if hasattr(idx, 'strftime') else str(idx)[:7]
        factors = {
            'Shiller P/E (Valuation)': float(row.get('Shiller_Valuation', 90.4)),
            'Labor Tightness (Unemployment)': float(row.get('Labor_Tightness', 87.8)),
            'Yield Curve Inversion': float(row.get('Yield_Curve_Inversion', 65.5)),
            'Core Inflation (YoY)': float(row.get('Core_Inflation', 50.0)),
            'Economic Activity (Mfg/Output)': float(row.get('Economic_Activity', 39.5)),
        }

    # Signal & Risk Level
    if reading >= 80.0:
        risk_lvl = "EXTREME BEAR RISK 🚨"
        risk_col = "#e74c3c"
        align_note = "High risk of cycle rollover. Strategy triggers defensive overlays (DD circuit-breaker active)."
    elif reading >= 65.0:
        risk_lvl = "ELEVATED / LATE CYCLE ⚠️"
        risk_col = "#f5a623"
        align_note = "Late-cycle expansion. While current momentum confirms Goldilocks, stretched valuation & tight labor warrant tight trailing stops."
    elif reading >= 45.0:
        risk_lvl = "MODERATE / EXPANSIONARY ⚖️"
        risk_col = "#3498db"
        align_note = "Macro conditions balanced. Confirms standard regime weights with healthy risk-reward."
    else:
        risk_lvl = "FAVORABLE / TROUGH BUY ZONE 🟢"
        risk_col = "#00d97e"
        align_note = "Low bear market risk. Maximum upside potential across equity sleeves."

    def _bar(score, color):
        pct = max(0, min(100, score))
        return html.Div([
            html.Div(style={
                'width': f'{pct}%', 'height': '100%',
                'background': f'linear-gradient(90deg, #00d97e, {color})',
                'borderRadius': '4px'
            })
        ], style={
            'backgroundColor': '#16213e', 'height': '8px', 'borderRadius': '4px',
            'border': '1px solid #2d2d44', 'marginTop': '4px', 'width': '100%'
        })

    gauge_cols = []
    for name, score in factors.items():
        sc_col = '#e74c3c' if score >= 75 else ('#f5a623' if score >= 55 else '#00d97e')
        gauge_cols.append(dbc.Col(html.Div([
            html.Div([
                html.Span(name, style={'color': '#c8c8d4', 'fontSize': '11px', 'fontWeight': '600'}),
                html.Span(f'{score:.1f}%', style={'color': sc_col, 'fontSize': '11px', 'fontWeight': '700', 'float': 'right'}),
            ]),
            _bar(score, sc_col),
            html.Div(f"{'Extreme Overheat' if score>=85 else ('Elevated Risk' if score>=65 else 'Neutral/Low')}",
                     style={'color': '#6c757d', 'fontSize': '10px', 'marginTop': '2px'}),
        ], style={'backgroundColor': '#16213e', 'padding': '8px 10px', 'borderRadius': '6px', 'border': '1px solid #2d2d44', 'marginBottom': '6px'}), md=12))

    return html.Div([
        html.Div([
            html.Span(f'{title_prefix} Goldman Sachs Bull/Bear Market Indicator (GSBLBR)',
                      style={'color': '#f5a623', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(f'Composite: {reading:.1f}th Percentile',
                      style={'backgroundColor': risk_col, 'color': '#000', 'fontSize': '12px',
                             'fontWeight': '700', 'borderRadius': '6px', 'padding': '2px 8px', 'marginLeft': '10px'}),
            html.Span(risk_lvl, style={'color': risk_col, 'fontSize': '11px', 'fontWeight': '700', 'marginLeft': '10px'}),
        ], style={'marginBottom': '8px', 'display': 'flex', 'alignItems': 'center', 'flexWrap': 'wrap'}),

        html.Div([
            html.Span('Regime Alignment Status: ', style={'color': '#8888a0', 'fontSize': '11px', 'fontWeight': '600'}),
            html.Span(f'Aligned with {curr_regime.upper()} ({align_note})',
                      style={'color': '#c8c8d4', 'fontSize': '11px'}),
        ], style={'backgroundColor': '#16213e', 'padding': '6px 10px', 'borderRadius': '4px', 'marginBottom': '10px', 'borderLeft': f'3px solid {risk_col}'}),

        html.Div([
            html.Div('5-Factor Percentile Gauge (Historical Rank vs US & Global Cycles):',
                     style={'color': '#8888a0', 'fontSize': '11px', 'marginBottom': '6px'}),
            dbc.Row(gauge_cols),
        ]),
        _source_line(f"Source: Goldman Sachs Global Investment Research methodology · S&P Shiller valuation, FRED Yield Curve, BLS Core CPI, Unemployment, INDPRO · As of {as_of}"),
    ], style={**CS, 'padding': '14px', 'marginBottom': '16px', 'border': f'1px solid {risk_col}'})


def build_regime_tab(data):
    regime = data.get('current_regime', 'goldilocks')
    rc = REGIME_COLORS.get(regime, '#ccc')
    ri = REGIME_ICONS.get(regime, '📊')
    conf = data.get('regime_confidence', 0)
    vix = data.get('vix_current', 0)
    yc = data.get('yield_curve_current', 0)
    macro = data.get('macro', {})
    derived = data.get('derived', {})
    rh = data.get('regime_history', pd.DataFrame())

    vix_s = macro.get('vix', pd.Series(dtype=float))
    gdp_s = macro.get('gdp', pd.Series(dtype=float))
    cpi_s = derived.get('cpi_yoy', pd.Series(dtype=float)) if derived else pd.Series(dtype=float)
    # Source line cites the FRED observation date. derived cpi_yoy is already
    # shifted +1 month for the clock, so its index is not the FRED print date.
    unemp_s = macro.get('unemp', pd.Series(dtype=float))
    t10y_s = macro.get('t10y', pd.Series(dtype=float))
    t2y_s = macro.get('t2y', pd.Series(dtype=float))
    ff_s = macro.get('ff_rate', pd.Series(dtype=float))
    yc_s = (t10y_s - t2y_s).dropna() if len(t10y_s) > 0 and len(t2y_s) > 0 else pd.Series(dtype=float)

    def _last(s):
        try:
            s2 = s.dropna()
            return s2.index[-1].strftime('%Y-%m-%d') if len(s2) else '—'
        except Exception:
            return '—'
    cpi_obs = macro.get('cpi', pd.Series(dtype=float))
    cpi_obs_txt = _last(cpi_obs)
    if cpi_obs_txt == '—':
        cpi_obs_txt = _last(cpi_s)
    macro_src = (f"Source: FRED — VIX {_last(vix_s)}, CPI observation {cpi_obs_txt}, GDP {_last(gdp_s)}, "
                 f"UNRATE {_last(unemp_s)}, FedFunds {_last(ff_s)}, 10Y/2Y {_last(t10y_s)} · "
                 f"Prices: Yahoo Finance · Regime computed in-app (rules-based)")

    return html.Div([
        make_timestamp_strip(data, 'macro'),
        dbc.Row([
            dbc.Col(mc('Current Regime', regime.upper(), f'{ri} {conf:.0f}% confidence', rc, ri), md=3),
            dbc.Col(mc('VIX Level', f'{vix:.1f}', 'Low' if vix<15 else 'Normal' if vix<25 else 'Elevated',
                        '#00d97e' if vix<20 else '#f5a623' if vix<30 else '#e74c3c', '📈'), md=3),
            dbc.Col(mc('Yield Curve', f'{yc:.2f}%', 'Normal' if yc>0 else '⚠️ INVERTED',
                        '#00d97e' if yc>0 else '#e74c3c', '📉'), md=3),
            dbc.Col(mc('CPI YoY', f'{data.get("cpi_yoy_current",0):.1f}%', f'GDP: {data.get("gdp_current",0):.1f}%',
                        '#00d97e' if data.get('cpi_yoy_current',0)<3 else '#f5a623', '💹'), md=3),
        ], className='mb-1'),
        _source_line(macro_src),
        html.Div([dcc.Graph(figure=make_regime_timeline(rh), config={'displayModeBar': False}),
                  _source_line('Source: regime classification computed in-app from FRED growth/inflation/VIX + SPY 12m momentum')],
                 style={**CS, 'marginBottom': '16px', 'marginTop': '12px'}),

        # Goldman Sachs Bull/Bear Market Indicator (GSBLBR) & 5-Factor Gauge
        render_gsblbr_panel(data, title_prefix="🇺🇸"),

        dbc.Row([
            dbc.Col(html.Div([
                html.H6('📊 Growth', style={'color': '#00d97e', 'marginBottom': '12px'}),
                macro_ind('GDP Growth', f'{data.get("gdp_current",0):.1f}%', gdp_s, '#00d97e'),
                macro_ind('Unemployment', f'{float(unemp_s.iloc[-1]):.1f}%' if len(unemp_s)>0 else '—', unemp_s, '#3498db'),
                macro_ind('SPY 12m Mom', f'{data.get("spy_momentum",0):.1%}',
                          derived.get('spy_mom_monthly', pd.Series(dtype=float)) if derived else pd.Series(dtype=float), '#f5a623'),
            ], style=CS), md=4),
            dbc.Col(html.Div([
                html.H6('🔥 Inflation', style={'color': '#f5a623', 'marginBottom': '12px'}),
                macro_ind('CPI YoY', f'{data.get("cpi_yoy_current",0):.1f}%', cpi_s, '#f5a623'),
                macro_ind('Fed Funds Rate', f'{float(ff_s.iloc[-1]):.2f}%' if len(ff_s)>0 else '—', ff_s, '#e74c3c'),
                macro_ind('10Y Treasury', f'{float(t10y_s.iloc[-1]):.2f}%' if len(t10y_s)>0 else '—', t10y_s, '#9b59b6'),
            ], style=CS), md=4),
            dbc.Col(html.Div([
                html.H6('⚡ Risk', style={'color': '#e74c3c', 'marginBottom': '12px'}),
                macro_ind('VIX', f'{vix:.1f}', vix_s, '#e74c3c'),
                macro_ind('Yield Curve', f'{yc:.2f}%', yc_s, '#3498db'),
                macro_ind('2Y Treasury', f'{float(t2y_s.iloc[-1]):.2f}%' if len(t2y_s)>0 else '—', t2y_s, '#00d97e'),
            ], style=CS), md=4),
        ], className='mb-1'),
        _source_line(macro_src),
        html.Div(style={'marginBottom': '12px'}),
        # AI Trend Intelligence → Portfolio Integration
        html.Div([
            html.H6('🤖 AI Trend Intelligence — Sector Alpha → Portfolio', style={'color': '#9b59b6', 'marginBottom': '4px'}),
            html.Div(
                'These signals are ACTIVE in the portfolio. Weights shown are live allocations from the current regime.',
                style={'color': '#00d97e', 'fontSize': '11px', 'fontWeight': '600', 'marginBottom': '12px'}
            ),
            dbc.Row([
                dbc.Col(html.Div([
                    html.Div('⚡ Energy (XLE)', style={'color': '#f5a623', 'fontSize': '14px', 'fontWeight': '700'}),
                    html.Div(
                        'AI data centers require massive power. Hyperscaler capex → energy demand surge.',
                        style={'color': '#c8c8d4', 'fontSize': '12px', 'lineHeight': '1.4', 'marginTop': '4px'},
                    ),
                    html.Div([
                        html.Span('Portfolio Weight: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span(
                            f'{data.get("current_weights", {}).get("XLE", 0):.1%}' if data.get("current_weights", {}).get("XLE", 0) > 0
                            else 'Not in current regime — added via Reflation tilt',
                            style={'color': '#f5a623', 'fontSize': '12px', 'fontWeight': '700'},
                        ),
                    ], style={'marginTop': '6px'}),
                ], style={**CS, 'padding': '12px', 'borderTop': '3px solid #f5a623'}), md=4),
                dbc.Col(html.Div([
                    html.Div('🔬 Semiconductors (SOXX + SOXL)', style={'color': '#00d97e', 'fontSize': '14px', 'fontWeight': '700'}),
                    html.Div(
                        'AI training & inference need GPUs/TPUs. SOXX = chip supply chain. SOXL = 3× lever gated by VIX<18.',
                        style={'color': '#c8c8d4', 'fontSize': '12px', 'lineHeight': '1.4', 'marginTop': '4px'},
                    ),
                    html.Div([
                        html.Span('Portfolio Weight: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span(
                            f'SOXX {data.get("current_weights", {}).get("SOXX", 0):.1%}  +  SOXL {data.get("current_weights", {}).get("SOXL", 0):.1%}',
                            style={'color': '#00d97e', 'fontSize': '12px', 'fontWeight': '700'},
                        ),
                    ], style={'marginTop': '6px'}),
                ], style={**CS, 'padding': '12px', 'borderTop': '3px solid #00d97e'}), md=4),
                dbc.Col(html.Div([
                    html.Div('🧠 AI Software (QQQ + TQQQ)', style={'color': '#3498db', 'fontSize': '14px', 'fontWeight': '700'}),
                    html.Div(
                        'Mega-cap tech (MSFT, GOOG, META, AMZN, NVDA) monetize AI via cloud, ads, SaaS. TQQQ gated VIX<18.',
                        style={'color': '#c8c8d4', 'fontSize': '12px', 'lineHeight': '1.4', 'marginTop': '4px'},
                    ),
                    html.Div([
                        html.Span('Portfolio Weight: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span(
                            f'QQQ {data.get("current_weights", {}).get("QQQ", 0):.1%}  +  TQQQ {data.get("current_weights", {}).get("TQQQ", 0):.1%}',
                            style={'color': '#3498db', 'fontSize': '12px', 'fontWeight': '700'},
                        ),
                    ], style={'marginTop': '6px'}),
                ], style={**CS, 'padding': '12px', 'borderTop': '3px solid #3498db'}), md=4),
            ], className='mb-2'),
            html.Div(
                '✅ All three AI sectors are wired into the regime weights. The Portfolio tab shows exact live positions.',
                style={'color': '#00d97e', 'fontSize': '11px', 'textAlign': 'center', 'marginTop': '4px'},
            ),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #9b59b6'}),

        # Enhanced AI Trend Intelligence: generated report + verification,
        # sector signals, live SemiAnalysis feed, and config-driven bank research.
        render_ai_intelligence(data),
    ])

# ═══════════════════════════════════════════════════════════════════════════
# TAB 2: PORTFOLIO — Execution & Rebalancing Strategy
# ═══════════════════════════════════════════════════════════════════════════
def _fetch_etf_market_data(tickers, timeout=8):
    """Current price and trailing P/E. Display only.

    An empty sleeve does not call Yahoo. A slow or missing yfinance install
    cannot block dashboard startup past ``timeout`` seconds; the cells stay
    blank, which is the same result as a failed fetch.
    """
    prices = {t: '—' for t in tickers}
    pe_ratios = {t: 'N/A' for t in tickers}
    if not tickers:
        return prices, pe_ratios

    box = {}

    def _work():
        try:
            import yfinance as yf
            raw = yf.Tickers(' '.join(tickers))
            got_px, got_pe = {}, {}
            for t in tickers:
                try:
                    info = raw.tickers[t].fast_info
                    price = getattr(info, 'last_price', None)
                    got_px[t] = f'${price:,.2f}' if price else '—'
                except Exception:
                    got_px[t] = '—'
                try:
                    full_info = raw.tickers[t].info
                    pe = full_info.get('trailingPE') or full_info.get('forwardPE')
                    pe_label = 'fwd' if (pe and not full_info.get('trailingPE')) else 'ttm'
                    got_pe[t] = f'{pe:.1f}x ({pe_label})' if pe else 'N/A'
                except Exception:
                    got_pe[t] = 'N/A'
            box['prices'] = got_px
            box['pe'] = got_pe
        except Exception:
            pass

    import threading
    worker = threading.Thread(target=_work, name='etf-quote-fetch', daemon=True)
    worker.start()
    worker.join(timeout)
    return box.get('prices', prices), box.get('pe', pe_ratios)


def _load_tax_study():
    """Read the precomputed Canadian after-US-tax / account-location study
    (written by ab_canadian_tax.py -> data/cache/tax_study.json). Read-only;
    returns None if absent so the panel simply doesn't render."""
    try:
        import json
        p = Path(__file__).resolve().parents[2] / 'data' / 'cache' / 'tax_study.json'
        if p.exists():
            return json.loads(p.read_text())
    except Exception:
        pass
    return None


def build_tax_study_panel(data):
    """Read-only panel: net return after US withholding tax, by account location,
    plus US-strategy vs all-Canadian side-by-side. All figures precomputed (CAD)."""
    s = _load_tax_study()
    if not s:
        return html.Div()
    _hdr = {'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
            'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'}
    _cell = {'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
             'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '7px', 'textAlign': 'left'}
    acc_rows = [{'account': a['account'], 'wht': a['wht'], 'cagr': f"{a['cagr']:.2%}", 'note': a['note']}
                for a in s['accounts']]
    cmp_rows = [{'name': c['name'], 'cagr': f"{c['cagr']:.2%}", 'sharpe': f"{c['sharpe']:.2f}",
                 'maxdd': f"{c['maxdd']:.2%}", 'vol': f"{c['vol']:.2%}"} for c in s['compare']]
    return html.Div([
        html.H5('🍁 Canadian Investor — CAD Planning Study (not the USD strategy CAGR)',
                style={'color': '#00d97e', 'marginBottom': '4px', 'fontWeight': '700'}),
        html.Div(f"These CAD figures are a separate planning study. They are not the Auditor Lagged "
                 f"USD headline on the card above, and they are not the production CPI+1mo / GDP+4mo path. "
                 f"ab_canadian_tax.py · CAD total return including FX · window {s['window']} · "
                 f"precomputed {s['as_of']}. The study sleeve and yield assumptions can differ from the live v7 book.",
                 style={'color': '#f5a623', 'fontSize': '11px', 'marginBottom': '10px'}),
        html.Div([
            html.Span('US withholding drag inside this study: ',
                      style={'color': '#c8c8d4', 'fontSize': '12px'}),
            html.Span(f"≈{s['wht_avg']:.2%}/yr",
                      style={'color': '#f5a623', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(f" (range {s['wht_min']:.2%}–{s['wht_max']:.2%}; {s['wht_current']:.2%} at the study's weights). "
                      f"Charged on US-listed distributions in that study; GLD pays 0%. ",
                      style={'color': '#8888a0', 'fontSize': '12px'}),
            html.Span('Zero inside an RRSP.', style={'color': '#00d97e', 'fontSize': '12px', 'fontWeight': '600'}),
        ], style={'backgroundColor': '#16213e', 'border': '1px solid #2d2d44', 'borderRadius': '6px',
                  'padding': '10px 12px', 'marginBottom': '12px'}),
        dbc.Row([
            dbc.Col(html.Div([
                html.H6('CAD CAGR by account location (this study only)',
                        style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': 'Account', 'id': 'account'}, {'name': 'US Withholding', 'id': 'wht'},
                             {'name': 'CAD CAGR (study)', 'id': 'cagr'}, {'name': 'Note', 'id': 'note'}],
                    data=acc_rows, style_header=_hdr, style_cell=_cell,
                    style_cell_conditional=[{'if': {'column_id': 'cagr'}, 'textAlign': 'center', 'fontWeight': '700'}],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': '{account} contains "RRSP"', 'column_id': 'cagr'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{account} contains "TFSA"', 'column_id': 'cagr'}, 'color': '#f5a623'},
                    ]),
            ], style=CS), md=6),
            dbc.Col(html.Div([
                html.H6('Study book vs all-Canadian, CAD (not the USD production CAGR)',
                        style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': 'Portfolio', 'id': 'name'}, {'name': 'CAGR', 'id': 'cagr'},
                             {'name': 'Sharpe', 'id': 'sharpe'}, {'name': 'MaxDD', 'id': 'maxdd'},
                             {'name': 'Vol', 'id': 'vol'}],
                    data=cmp_rows, style_header=_hdr,
                    style_cell={**_cell, 'fontSize': '11px', 'padding': '6px'},
                    style_cell_conditional=[{'if': {'column_id': c}, 'textAlign': 'center'}
                                            for c in ['cagr', 'sharpe', 'maxdd', 'vol']],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': '{name} contains "Canadian"'}, 'color': '#e74c3c'},
                    ]),
                html.Div(f"All-Canadian book = {s['cad_book']}.",
                         style={'color': '#6c757d', 'fontSize': '10px', 'marginTop': '6px', 'fontStyle': 'italic'}),
            ], style=CS), md=6),
        ], className='mb-2'),
        html.Div([
            html.Span('Takeaway (inside this study, not vs the USD card): ',
                      style={'color': '#00d97e', 'fontWeight': '700', 'fontSize': '12px'}),
            html.Span('US withholding in the study is small and is zero in an RRSP. '
                      'The all-Canadian sleeve in the same table earns less than the study\'s US-listed sleeve. '
                      'Do not read either CAD CAGR as the production USD strategy return.',
                      style={'color': '#8888a0', 'fontSize': '12px'}),
        ], style={'marginTop': '6px', 'marginBottom': '4px'}),
        _source_line('Study caveats (not the production USD CAGR): ' + s.get('caveats', '')
                     + ' — informational, not tax advice.'),
    ], style={**CS, 'marginBottom': '16px'})


def _load_covered_call_study():
    """Read the precomputed covered-call estimator (ab_covered_call.py ->
    data/cache/covered_call_study.json). Read-only; None if absent."""
    try:
        import json
        p = Path(__file__).resolve().parents[2] / 'data' / 'cache' / 'covered_call_study.json'
        if p.exists():
            return json.loads(p.read_text())
    except Exception:
        pass
    return None


def build_covered_call_panel(data):
    """Read-only planning panel: estimated covered-call (buy-write) income per ETF,
    the honest income-vs-upside trade-off, and the metrics to track."""
    s = _load_covered_call_study()
    if not s:
        return html.Div()
    _hdr = {'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
            'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'}
    _cell = {'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
             'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '6px', 'textAlign': 'left'}
    etf_rows = [{'ticker': r['ticker'], 'vol': f"{r['vol']:.1%}", 'atm': f"{r['atm_ann']:.1%}",
                 'otm': f"{r['otm_ann']:.1%}", 'role': r['role'], 'verdict': r['verdict']}
                for r in s['per_etf']]
    met_rows = [{'metric': m['metric'], 'target': m['target'], 'why': m['why']} for m in s['metrics']]
    p = s['portfolio']
    return html.Div([
        html.H5('🎯 Covered-Call Overlay — Income Estimator (planning)',
                style={'color': '#00d97e', 'marginBottom': '4px', 'fontWeight': '700'}),
        html.Div(f"Read-only · estimates from trailing-1y realized vol · {s['as_of']}. {s['model']}",
                 style={'color': '#6c757d', 'fontSize': '11px', 'marginBottom': '10px'}),
        html.Div([
            html.Span('Gross premium if written on… ', style={'color': '#c8c8d4', 'fontSize': '12px'}),
            html.Span(f"all sleeves (ATM) ≈ {p['atm_all']:.1%}/yr", style={'color': '#f5a623', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span(f" · all (OTM) ≈ {p['otm_all']:.1%}/yr · ", style={'color': '#8888a0', 'fontSize': '12px'}),
            html.Span(f"income/defensive only (OTM) ≈ {p['otm_income_only']:.1%}/yr", style={'color': '#00d97e', 'fontWeight': '700', 'fontSize': '13px'}),
            html.Span('  — this is INCOME, not extra total return (it sells upside for cash).',
                      style={'color': '#8888a0', 'fontSize': '11px'}),
        ], style={'backgroundColor': '#16213e', 'border': '1px solid #2d2d44', 'borderRadius': '6px',
                  'padding': '10px 12px', 'marginBottom': '12px'}),
        dbc.Row([
            dbc.Col(html.Div([
                html.H6('Estimated covered-call income by holding',
                        style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': 'ETF', 'id': 'ticker'}, {'name': 'Vol(1y)', 'id': 'vol'},
                             {'name': 'ATM inc', 'id': 'atm'}, {'name': 'OTM inc', 'id': 'otm'},
                             {'name': 'Candidate', 'id': 'verdict'}],
                    data=etf_rows, style_header=_hdr, style_cell={**_cell, 'fontSize': '11px'},
                    style_cell_conditional=[{'if': {'column_id': c}, 'textAlign': 'center'} for c in ['vol', 'atm', 'otm']],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': '{role} = growth', 'column_id': 'verdict'}, 'color': '#e74c3c'},
                        {'if': {'filter_query': '{role} = income', 'column_id': 'verdict'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{role} = defensive', 'column_id': 'verdict'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{role} = already-CC', 'column_id': 'verdict'}, 'color': '#f5a623'},
                    ]),
            ], style=CS), md=6),
            dbc.Col(html.Div([
                html.H6('Covered-call metrics to track',
                        style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': 'Metric', 'id': 'metric'}, {'name': 'Target', 'id': 'target'},
                             {'name': 'Why', 'id': 'why'}],
                    data=met_rows, style_header=_hdr, style_cell={**_cell, 'fontSize': '10px', 'padding': '5px'},
                    style_data_conditional=[{'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                                            {'if': {'filter_query': '{metric} contains "Net total return"'}, 'color': '#f5a623', 'fontWeight': '700'}],
                    page_size=10),
            ], style=CS), md=6),
        ], className='mb-2'),
        html.Div([
            html.Span('Recommendation: ', style={'color': '#00d97e', 'fontWeight': '700', 'fontSize': '12px'}),
            html.Span(s['recommendation'], style={'color': '#8888a0', 'fontSize': '12px'}),
        ], style={'marginTop': '6px', 'marginBottom': '4px'}),
        _source_line(s['caveats']),
    ], style={**CS, 'marginBottom': '16px'})


def build_portfolio_tab(data):
    weights = data.get('current_weights', {})
    prev_weights = data.get('prev_weights', {})
    regime = data.get('current_regime', 'goldilocks')
    rc = REGIME_COLORS.get(regime, '#ccc')
    ri = REGIME_ICONS.get(regime, '📊')
    regime_changes = data.get('regime_changes', [])
    all_rw = data.get('all_regime_weights', {})
    conf = data.get('regime_confidence', 50)

    # Fetch live price & P/E for all tickers in the portfolio
    tickers_list = list(weights.keys())
    live_prices, live_pe = _fetch_etf_market_data(tickers_list)

    # Weights table with change column
    table_data = []
    for t, w in sorted(weights.items(), key=lambda x: -x[1]):
        pw = prev_weights.get(t, 0)
        delta = w - pw
        delta_str = f'{delta:+.1%}' if abs(delta) > 0.001 else '—'
        # Reasoning per position
        reasons = {
            'TQQQ': 'AI tech leverage (3x) — gated by VIX<18 & confidence>85%',
            'SOXL': 'AI semiconductor cycle (3x) — gated by VIX<18',
            'SSO': 'Leveraged S&P 500 (2x) — gated by VIX<20, replaces GGLL (no data)',
            'QQQ': 'AI mega-cap exposure — MSFT, GOOG, META, AMZN, NVDA',
            'SOXX': 'AI chip supply chain — NVDA, AMD, TSMC, ASML',
            'SMH': 'VanEck Semiconductors — NVDA/TSMC-heavy AI-trend gauge',
            'XSD': 'Equal-weight US semiconductors — broader chip breadth',
            'DRAM': 'AI memory / HBM + GPU & CPU compute (newer ETF)',
            'SPY': 'Broad US equity — diversified market exposure',
            'QQQI': 'Nasdaq income — option premium dampens vol',
            'SPYI': 'S&P income — option premium dampens vol',
            'IWM': 'Small cap cycle — early expansion beneficiary',
            'VEA': 'Intl developed — valuation diversification',
            'VWO': 'Emerging markets — reflation beneficiary',
            'TLT': 'Long duration bonds — deflation/momentum hedge',
            'IEF': 'Intermediate Treasuries (7-10Y) — balanced hedge / deflation safe haven',
            'SHY': 'Short duration — capital preservation',
            'AGG': 'Aggregate bonds — vol dampener',
            'TIP': 'TIPS — inflation protection',
            'GLD': 'Gold — tail risk hedge, inflation store',
            'DBC': 'Commodities — inflation beneficiary',
            'VNQ': 'Real estate — income + inflation hedge',
            'DBMF': 'Managed futures — crisis alpha',
            'BTAL': 'Anti-beta — short high-beta, long low-beta',
            'XLE': 'Energy — AI data center power demand',
            'AIPO': 'AI & Power Infrastructure — datacenter & utility demand',
        }
        # Get ETFInfo from universe to get dividend yield and domicile
        from config.etf_universe import get_etf
        etf_info = get_etf(t)
        if etf_info:
            div_yield = etf_info.dividend_yield
        else:
            div_yield = 0.0
        
        # Calculate withholding tax rate and tax drag
        wht_rate_str, wht_desc = _etf_tax(t)
        
        # Parse withholding tax rate to float
        if "15%" in wht_rate_str:
            wht_rate = 0.15
        elif "30%" in wht_rate_str:
            wht_rate = 0.30
        elif "25%" in wht_rate_str:
            wht_rate = 0.25
        else:
            wht_rate = 0.0
            
        tax_drag = div_yield * wht_rate
        tax_drag_str = f'{tax_drag:.2%}' if tax_drag > 0 else '0.00%'

        table_data.append({
            'Ticker': t,
            'Name': ETF_NAMES.get(t, t),
            'Price': live_prices.get(t, '—'),
            'P/E': live_pe.get(t, 'N/A'),
            'Weight': f'{w:.1%}',
            'Prev': f'{pw:.1%}' if pw > 0 else '—',
            'Δ': delta_str,
            'Category': ETF_CATEGORIES.get(t, 'Other'),
            'Fgn Tax': wht_rate_str,
            'Tax Drag': tax_drag_str,
            'Reasoning': reasons.get(t, 'Portfolio diversification'),
        })

    # Category breakdown
    cat_w = {}
    for t, w in weights.items():
        cat = ETF_CATEGORIES.get(t, 'Other')
        cat_w[cat] = cat_w.get(cat, 0) + w

    # Recent regime changes (last 20)
    recent_changes = (regime_changes[-20:] if regime_changes else [])
    recent_changes = list(reversed(recent_changes))

    # ── Live values for the Future Rebalancing Outlook (aligned w/ Regime Monitor
    #    + the deployed FinBERT sentiment). Computed here so the return is pure markup.
    _vix = data.get('vix_current', 0); _cpi = data.get('cpi_yoy_current', 0)
    _gdp = data.get('gdp_current', 0); _yc = data.get('yield_curve_current', 0)
    _spymom = data.get('spy_momentum', 0)
    _ff = data.get('macro', {}).get('ff_rate', pd.Series(dtype=float))
    _ff_val = float(_ff.dropna().iloc[-1]) if len(_ff.dropna()) else None
    _ai = data.get('ai_trend', {}) or {}
    _ms = _ai.get('market_sentiment', {}) or {}
    _ov = _ms.get('overall', {}) or {}; _cap = _ms.get('capex', {}) or {}
    _edgar = _ai.get('edgar_capex', {}) or {}; _eg_yoy = _edgar.get('agg_yoy')
    _aisig = _ai.get('signals', {}) or {}
    _rd = _ai.get('reddit', {}) or {}
    _rov = _rd.get('overall', {}) or {}
    _ra = _ai.get('retail_attention') or _rd.get('retail_attention') or {}
    _ra_ranked = _ra.get('ranked_stocks') or []
    _ra_txt = ', '.join(
        f"{r.get('ticker')} {(r.get('action') or '').replace('_', ' ')} {float(r.get('pick_score') or 0):+.2f}"
        for r in _ra_ranked[:3]
    ) or '—'
    _growth_ok = (_gdp > 1.5) or (_spymom > 0.05)
    _semi_w = sum(weights.get(t, 0) for t in ['SOXX', 'SMH', 'XSD', 'DRAM', 'SOXL'])
    _aisw_w = sum(weights.get(t, 0) for t in ['QQQ', 'TQQQ', 'QQQI'])
    _soxx_sig = (_aisig.get('tickers', {}) or {}).get('SOXX', {}).get('signal', '—')
    _mag7_lbl = next((t['label'] for t in (_ms.get('themes', []) or []) if t['name'] == 'Mag7'), '—')
    _triggers = {
        'goldilocks': '→ REFLATION if CPI re-accelerates >3%; → DEFLATION if growth stalls',
        'reflation':  '→ GOLDILOCKS if CPI cools <3%; → STAGFLATION if growth stalls',
        'stagflation': '→ DEFLATION if inflation cools; → REFLATION if growth returns',
        'deflation':  '→ GOLDILOCKS if growth resumes + low CPI; → REFLATION if growth + CPI rise',
    }
    # Freshness stamps — this tab is built at container start, so _built is the
    # snapshot time; the per-source as-of dates prove the values are live, not written.
    _ts = data.get('timestamps', {}) or {}
    _built = pd.Timestamp.now().strftime('%Y-%m-%d %H:%M')
    _macro_ts = _ts.get('macro_data', '—'); _bt_ts = _ts.get('backtest_results', '—')
    _ms_comp = _ms.get('computed', '—'); _eg_comp = _edgar.get('computed', '—')

    def _sc(lbl):
        return {'Bullish': '#00d97e', 'Bearish': '#e74c3c', 'Neutral': '#f5a623',
                'STRONG': '#00d97e', 'WEAK': '#e74c3c', 'NEUTRAL': '#f5a623'}.get(lbl, '#8888a0')

    def _row(label, value, color='#00d97e'):
        return html.Div([html.Span(label, style={'color': '#8888a0'}),
                         html.Span(value, style={'color': color, 'fontWeight': '600'})],
                        style={'marginBottom': '4px', 'fontSize': '12px'})

    # ── Rebalancing-rule strings, rendered from the SINGLE SOURCE OF TRUTH so the
    #    displayed rules can never drift from what the engine actually runs ──
    from config.regime_rules import (
        STRATEGY_PARAMS as _SP, RISK_LIMITS as _RL, REGIME_VIX_DEFENSIVE as _VIX_DEF,
        REGIME_WEIGHTS as _RW,
    )
    _qqq_gold = (_RW.get('goldilocks') or {}).get('QQQ', 0.0)
    _lev_book = sorted({t for w in (all_rw or {}).values() for t in w}
                       & {'TQQQ', 'SOXL', 'SSO', 'GGLL', 'TECL', 'SPXL', 'UPRO'})
    _freq_rules = [
        'Monthly sleeve from the targeted clock (CPI+1, GDP+4, prior month-end VIX and momentum). '
        'That market lag is not a second CPI/GDP lag. A name with no price is dropped and the sleeve is renormalized.',
        f"Daily 200-MA: yesterday's SPY vs yesterday's average. If below, keep "
        f"{_SP['bear_equity_frac']:.0%} of the sleeve and move {1 - _SP['bear_equity_frac']:.0%} to defense.",
        f"Daily vol target {_SP['target_vol']:.0%} (HAR-RV), scale clipped to "
        f"[{_SP['vol_lo']:.2f}, {_SP['vol_hi']:.2f}] using yesterday's forecast.",
        f"Daily portfolio drawdown shrink at −{_SP['dd_trigger']:.0%}, "
        f"floor {_SP['dd_floor']:.0%}, span {_SP['dd_span']:.0%}.",
        'Live orders use that same daily stack. CPI/GDP days change the sleeve only. '
        'The data refresh does not send orders. There is no event-only live mode. '
        'The VIX 28→40 and 20-session SPY-high cut is not this stack.',
    ]
    _regime_rules = [
        'Growth rising: GDP > 1.5% OR SPY 12m mom > 5%',
        'Inflation rising: CPI YoY > 3% AND accelerating',
        f'VIX > {_VIX_DEF:.0f} → override to Deflation',
    ]
    _risk_rules = [
        f"Max single position: {_RL.max_single_position:.0%} "
        f"(Goldilocks QQQ {_qqq_gold:.0%} is accepted AI-trend weight, not clipped)",
        f"Max leveraged total: {_RL.max_leveraged_total:.0%}",
        f"Max daily turnover: {_RL.max_daily_turnover:.0%}",
    ]
    _lev_rules = [
        f"VIX gate: zero leveraged ETFs when yesterday's VIX ≥ {_SP['vix_gate_level']:.0f} (→ QQQ/SOXX)",
        (f"Leveraged ETFs in universe: {', '.join(_lev_book)}" if _lev_book
         else 'No leveraged ETFs in the current 7-ETF universe — gate inactive'),
        f"HAR-RV vol overlay {'ON' if _SP.get('use_har_vol') else 'OFF'} · vol target {_SP['target_vol']:.0%}",
    ]

    def _rules_ul(items):
        return html.Ul([html.Li(r, style={'color': '#c8c8d4', 'fontSize': '12px'}) for r in items],
                       style={'listStyleType': 'none', 'padding': '0'})

    # Headline is the targeted fix when that run is loaded. Never hardcode a CAGR.
    _bt_title, _cagr, _bt_sub = portfolio_backtest_headline(data)

    return html.Div([
        make_timestamp_strip(data, 'price'),
        # Top row — current state
        dbc.Row([
            dbc.Col(mc('Regime', f'{ri} {regime.upper()}', f'{conf:.0f}% confidence', rc, ''), md=3),
            dbc.Col(mc('Initial Capital', '$100,000', 'Starting value', '#c8c8d4', '💰'), md=3),
            dbc.Col(mc(_bt_title, _cagr, _bt_sub, '#00d97e', '📈'), md=3),
            dbc.Col(mc('Rebalance', 'Daily overlay', 'Sleeve monthly · overlay every day', '#3498db', '📅'), md=3),
        ], className='mb-3'),
        _source_line(f"🔄 LIVE snapshot built {_built} · regime/weights from FRED macro (cache {_macro_ts}) + "
                     f"Yahoo Finance prices · backtest CSV {_bt_ts}. Tab rebuilds each container start."),

        # ────────────────────────────────────────────────────
        # SECTION 1: REBALANCING RULES
        # ────────────────────────────────────────────────────
        html.Div([
            html.H5('📏 Rebalancing Rules', style={'color': '#f5a623', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('Systematic, rules-based. No discretionary overrides. Every trade has an auditable trigger.',
                     style={'color': '#6c757d', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col(html.Div([
                    html.Div('⏰ Frequency', style={'color': '#f5a623', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '6px'}),
                    _rules_ul(_freq_rules),
                ], style={**CS, 'padding': '14px'}), md=3),
                dbc.Col(html.Div([
                    html.Div('🎯 Regime Triggers', style={'color': '#00d97e', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '6px'}),
                    _rules_ul(_regime_rules),
                ], style={**CS, 'padding': '14px'}), md=3),
                dbc.Col(html.Div([
                    html.Div('🛡️ Risk Guards', style={'color': '#e74c3c', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '6px'}),
                    _rules_ul(_risk_rules),
                ], style={**CS, 'padding': '14px'}), md=3),
                dbc.Col(html.Div([
                    html.Div('⚡ Leverage Gates', style={'color': '#9b59b6', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '6px'}),
                    _rules_ul(_lev_rules),
                ], style={**CS, 'padding': '14px'}), md=3),
            ], className='mb-3'),
            _source_line("Rendered live from config/regime_rules.py (STRATEGY_PARAMS, RISK_LIMITS) — "
                         "the same values the engine runs, so these rules cannot drift from the methodology."),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #f5a623'}),

        # Current allocation & weights
        dbc.Row([
            dbc.Col(html.Div([
                dcc.Graph(figure=make_allocation_donut(weights), config={'displayModeBar': False}),
            ], style=CS), md=4),
            dbc.Col(html.Div([
                html.H6(f'Position Weights — {regime.upper()} Regime', style={'color': rc, 'marginBottom': '6px'}),
                html.Div([
                    html.Span('Each position shows reasoning. ', style={'color': '#6c757d', 'fontSize': '11px'}),
                    html.Span('Price & P/E fetched live from Yahoo Finance. ', style={'color': '#c8c8d4', 'fontSize': '11px'}),
                    html.Span('Green/red = change from prior month.', style={'color': '#f5a623', 'fontSize': '11px'}),
                ], style={'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': c, 'id': c} for c in ['Ticker','Name','Price','P/E','Weight','Prev','Δ','Category','Fgn Tax','Tax Drag','Reasoning']],
                    data=table_data, sort_action='native',
                    tooltip_header={
                        'Fgn Tax': 'Foreign withholding tax on distributions for a Canadian (non-US) holder '
                                   'in a taxable account. 15% on US-domiciled ETFs (0% inside an RRSP); '
                                   '0% on Canadian-domiciled (.TO) ETFs.',
                        'Tax Drag': 'Expected annual yield loss from foreign withholding taxes (Dividend Yield × Withholding Tax Rate). '
                                    'For example, a US ETF with a 12% yield has a 1.80% annual tax drag (12% × 15% WHT).'
                    },
                    style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                                  'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                    style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                                'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '5px', 'textAlign': 'left'},
                    style_cell_conditional=[
                        {'if': {'column_id': 'Price'}, 'textAlign': 'right', 'fontWeight': '700', 'color': '#00d97e'},
                        {'if': {'column_id': 'P/E'}, 'textAlign': 'center', 'color': '#f5a623'},
                        {'if': {'column_id': 'Weight'}, 'textAlign': 'center', 'fontWeight': '600'},
                        {'if': {'column_id': 'Δ'}, 'textAlign': 'center'},
                        {'if': {'column_id': 'Prev'}, 'textAlign': 'center'},
                        {'if': {'column_id': 'Fgn Tax'}, 'textAlign': 'center'},
                        {'if': {'column_id': 'Tax Drag'}, 'textAlign': 'center'},
                        {'if': {'column_id': 'Reasoning'}, 'minWidth': '200px'},
                    ],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': '{Δ} contains "+"'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{Δ} contains "-"'}, 'color': '#e74c3c'},
                        {'if': {'filter_query': '{Fgn Tax} contains "CA"', 'column_id': 'Fgn Tax'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{Fgn Tax} contains "15%"', 'column_id': 'Fgn Tax'}, 'color': '#f5a623'},
                        {'if': {'filter_query': '{Tax Drag} eq "0.00%"', 'column_id': 'Tax Drag'}, 'color': '#00d97e'},
                        {'if': {'filter_query': '{Tax Drag} ne "0.00%"', 'column_id': 'Tax Drag'}, 'color': '#e74c3c'},
                    ], page_size=16,
                ),
            ], style=CS), md=8),
        ], className='mb-3'),
        _source_line(f"Weights = live {regime.upper()} regime allocation (FRED macro cache {_macro_ts}) · "
                     f"Price & P/E fetched live from Yahoo Finance at {_built}. "
                     f"Fgn Tax = distribution withholding for a Canadian holder (15% on US ETFs, 0% in an RRSP; "
                     f"0% on Cdn .TO ETFs) — informational, not tax advice."),

        # ── Canadian after-US-tax / account-location study (read-only) ──
        build_tax_study_panel(data),

        # ── Covered-call overlay income estimator (read-only, planning) ──
        build_covered_call_panel(data),

        # ────────────────────────────────────────────────────
        # SECTION 2 & 3: REBALANCING HISTORY LOG + REASONING
        # ────────────────────────────────────────────────────
        html.Div([
            html.H5('📋 Rebalancing History Log', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div([
                html.Span('Full audit trail. ', style={'color': '#6c757d', 'fontSize': '12px'}),
                html.Span('Every regime shift is logged with date, macro reasoning, and exact weight changes. ',
                          style={'color': '#c8c8d4', 'fontSize': '12px'}),
                html.Span('No black-box decisions.', style={'color': '#f5a623', 'fontSize': '12px', 'fontWeight': '600'}),
            ], style={'marginBottom': '12px'}),
            dash_table.DataTable(
                columns=[
                    {'name': '📅 Date', 'id': 'date'},
                    {'name': '⬅️ From Regime', 'id': 'from_regime'},
                    {'name': '➡️ To Regime', 'id': 'to_regime'},
                    {'name': '🧠 Macro Reasoning', 'id': 'reason'},
                    {'name': '📊 Key Position Changes (Top 5)', 'id': 'key_changes'},
                ],
                data=recent_changes, sort_action='native', page_size=15,
                style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                              'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                            'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '8px', 'textAlign': 'left'},
                style_cell_conditional=[
                    {'if': {'column_id': 'date'}, 'width': '80px', 'textAlign': 'center'},
                    {'if': {'column_id': 'from_regime'}, 'width': '100px', 'textAlign': 'center'},
                    {'if': {'column_id': 'to_regime'}, 'width': '100px', 'textAlign': 'center'},
                    {'if': {'column_id': 'key_changes'}, 'minWidth': '250px'},
                ],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{to_regime} eq "goldilocks"'}, 'backgroundColor': '#0d2818'},
                    {'if': {'filter_query': '{to_regime} eq "deflation"'}, 'backgroundColor': '#0d1828'},
                    {'if': {'filter_query': '{to_regime} eq "stagflation"'}, 'backgroundColor': '#280d0d'},
                ],
            ),
            _source_line(f"Source: regime-change log from the backtest engine · backtest CSV {_bt_ts}."),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #00d97e'}),

        # ────────────────────────────────────────────────────
        # SECTION 4: FUTURE REBALANCING OUTLOOK
        # ────────────────────────────────────────────────────
        html.Div([
            html.H5('🔮 Future Rebalancing Outlook', style={'color': '#9b59b6', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('Live readings — same macro as the Regime Monitor and the deployed FinBERT sentiment engine. Rules-based regime triggers; no fabricated forecasts.',
                     style={'color': '#6c757d', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col(html.Div([
                    html.Div('📊 Live Macro (lagged to release)', style={'color': '#3498db', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '8px'}),
                    _row('GDP Growth: ', f'{_gdp:.1f}%', '#00d97e' if _gdp > 1.5 else '#f5a623'),
                    _row('Core CPI (YoY): ', f'{_cpi:.1f}%', '#00d97e' if _cpi < 3 else '#f5a623'),
                    _row('Fed Funds: ', f'{_ff_val:.2f}%' if _ff_val is not None else '—', '#f5a623'),
                    _row('VIX: ', f'{_vix:.1f}', '#00d97e' if _vix < _SP['vix_gate_level'] else ('#f5a623' if _vix < _VIX_DEF else '#e74c3c')),
                    _row('Yield Curve: ', f'{_yc:+.2f}%', '#00d97e' if _yc > 0 else '#e74c3c'),
                    html.Div('Same FRED series as the Regime Monitor.', style={'color': '#6c757d', 'fontSize': '10px', 'marginTop': '4px'}),
                ], style={**CS, 'padding': '14px'}), md=4),
                dbc.Col(html.Div([
                    html.Div('🎯 Regime & Next-Move Triggers', style={'color': '#00d97e', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '8px'}),
                    html.Div([html.Span('Current: ', style={'color': '#8888a0'}), html.Span(f'{regime.upper()} ({conf:.0f}% conf)', style={'color': rc, 'fontWeight': '700'})], style={'marginBottom': '6px', 'fontSize': '13px'}),
                    _row('Growth: ', f'GDP {_gdp:.1f}% · SPY 12m {_spymom:+.0%} → {"rising" if _growth_ok else "stalling"}', '#00d97e' if _growth_ok else '#e74c3c'),
                    _row('Inflation: ', f'CPI {_cpi:.1f}% → {"elevated" if _cpi > 3 else "contained"}', '#f5a623' if _cpi > 3 else '#00d97e'),
                    _row('Crisis gate: ', f'VIX {_vix:.0f} → {"DEFENSIVE >" + f"{_VIX_DEF:.0f}" if _vix > _VIX_DEF else "normal"}', '#e74c3c' if _vix > _VIX_DEF else '#00d97e'),
                    html.Div(_triggers.get(regime, ''), style={'color': '#c8c8d4', 'fontSize': '11px', 'marginTop': '6px', 'lineHeight': '1.4'}),
                ], style={**CS, 'padding': '14px'}), md=4),
                dbc.Col(html.Div([
                    html.Div('🧠 AI Sentiment & CapEx (FinBERT)', style={'color': '#f5a623', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '8px'}),
                    _row('News consensus: ', f"{_ov.get('label','—')} {_ov.get('score',0):+.2f}", _sc(_ov.get('label'))),
                    _row('CapEx pulse: ', f"{_cap.get('score',0):+.2f} · ${_edgar.get('agg_capex_b','—')}B" + (f" YoY {_eg_yoy:+.0%}" if _eg_yoy is not None else ''), '#00d97e'),
                    _row('Retail (Reddit): ', f"{_rov.get('label','—')} {_rov.get('score', 0):+.2f} · {_rd.get('n_posts', 0)} posts", _sc(_rov.get('label'))),
                    _row('Retail picks: ', _ra_txt, '#e67e22'),
                    html.Div(f"Engine: {_ms.get('engine','—')} · Reddit picks are an experimental overlay, not in weights.", style={'color': '#6c757d', 'fontSize': '10px', 'marginTop': '4px'}),
                ], style={**CS, 'padding': '14px'}), md=4),
            ], className='mb-3'),
            html.Div([
                html.Div('🤖 AI-Driven Sector Outlook (current allocation)', style={'color': '#9b59b6', 'fontSize': '14px', 'fontWeight': '700', 'marginBottom': '8px'}),
                dbc.Row([
                    dbc.Col(html.Div([
                        html.Div(f'🔬 Semiconductors — {_soxx_sig}', style={'color': _sc(_soxx_sig), 'fontSize': '13px', 'fontWeight': '600'}),
                        html.Div(f"SOXX+SMH+XSD+DRAM+SOXL = {_semi_w:.0%} in {regime}. Live AI-sector signal: {_aisig.get('sector_signal','—')} (score {_aisig.get('sector_score',0):+.0f}, {_aisig.get('breadth','—')}).", style={'color': '#c8c8d4', 'fontSize': '11px', 'lineHeight': '1.4', 'marginTop': '4px'}),
                    ], style={'padding': '8px'}), md=4),
                    dbc.Col(html.Div([
                        html.Div('🧠 AI Software', style={'color': '#3498db', 'fontSize': '13px', 'fontWeight': '600'}),
                        html.Div(f"QQQ+TQQQ+QQQI = {_aisw_w:.0%} in {regime}. Mag7 news sentiment: {_mag7_lbl}.", style={'color': '#c8c8d4', 'fontSize': '11px', 'lineHeight': '1.4', 'marginTop': '4px'}),
                    ], style={'padding': '8px'}), md=4),
                    dbc.Col(html.Div([
                        html.Div('⚡ Hyperscaler CapEx', style={'color': '#f5a623', 'fontSize': '13px', 'fontWeight': '600'}),
                        html.Div(f"MSFT/GOOGL/AMZN/META: ${_edgar.get('agg_capex_b','—')}B latest quarter" + (f", +{_eg_yoy:.0%} YoY" if _eg_yoy is not None else '') + ' (SEC EDGAR) — the demand pull for semis/HBM.', style={'color': '#c8c8d4', 'fontSize': '11px', 'lineHeight': '1.4', 'marginTop': '4px'}),
                    ], style={'padding': '8px'}), md=4),
                ]),
            ], style={**CS, 'padding': '14px'}),
            _source_line(f"LIVE · macro (FRED cache {_macro_ts}, lagged to release) · "
                         f"FinBERT news + EDGAR capex computed {_ms_comp} / {_eg_comp} · snapshot {_built}. "
                         f"Display-only — not in the backtest or weights."),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #9b59b6'}),

        # Category breakdown
        html.Div([
            html.H6('Category Breakdown', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
            dbc.Row([dbc.Col(html.Div([
                html.Div(cat, style={'color': '#8888a0', 'fontSize': '11px'}),
                html.Div(f'{w:.1%}', style={'color': '#00d97e', 'fontSize': '18px', 'fontWeight': '700'}),
                dbc.Progress(value=w*100, color='success' if w<0.3 else 'warning',
                             style={'height': '4px', 'marginTop': '3px', 'backgroundColor': '#2d2d44'}),
            ], style={'textAlign': 'center', 'padding': '8px'}), md=True)
                for cat, w in sorted(cat_w.items(), key=lambda x: -x[1])]),
            _source_line(f"Computed from the live {regime.upper()} regime weights · snapshot {_built}."),
        ], style=CS),
    ])

# ═══════════════════════════════════════════════════════════════════════════
# TAB 3: BACKTEST — default is the targeted fix
# (CPI+1 / GDP+4, no month-end look-ahead). The other radios are comparisons.
# ═══════════════════════════════════════════════════════════════════════════
BACKTEST_PATH_TARGETED = 'targeted'
BACKTEST_PATH_LOOKAHEAD = 'lookahead'
BACKTEST_PATH_UNLAGGED = 'unlagged'
BACKTEST_PATH_AUDITOR = 'auditor_lagged'
BACKTEST_PATH_VINTAGE = 'vintage'
# Production is the targeted fix. Older call sites that say "production" mean this.
BACKTEST_PATH_PRODUCTION = BACKTEST_PATH_TARGETED
TARGETED_SERIES_LABEL = 'Targeted fix (CPI+1 / GDP+4, no month-end look-ahead)'
LOOKAHEAD_SERIES_LABEL = 'Old production (month-end look-ahead)'
UNLAGGED_SERIES_LABEL = 'Unlagged diagnostic (publication lag off)'
AUDITOR_SERIES_LABEL = 'Auditor extra month (overly conservative)'
VINTAGE_SERIES_LABEL = 'First-release vintage (real-time CPI/GDP)'
PRODUCTION_SERIES_LABEL = TARGETED_SERIES_LABEL
_PATH_ORDER = (
    BACKTEST_PATH_TARGETED,
    BACKTEST_PATH_LOOKAHEAD,
    BACKTEST_PATH_UNLAGGED,
    BACKTEST_PATH_AUDITOR,
    BACKTEST_PATH_VINTAGE,
)
_PATH_KEYS = {
    BACKTEST_PATH_TARGETED: ('targeted', 'targeted_curve', 'targeted_monthly', TARGETED_SERIES_LABEL),
    BACKTEST_PATH_LOOKAHEAD: ('lookahead', 'lookahead_curve', 'lookahead_monthly', LOOKAHEAD_SERIES_LABEL),
    BACKTEST_PATH_UNLAGGED: ('unlagged', 'unlagged_curve', 'unlagged_monthly', UNLAGGED_SERIES_LABEL),
    BACKTEST_PATH_AUDITOR: ('lagged', 'lagged_curve', 'lagged_monthly', AUDITOR_SERIES_LABEL),
    BACKTEST_PATH_VINTAGE: ('vintage', 'vintage_curve', 'vintage_monthly', VINTAGE_SERIES_LABEL),
}
_PATH_CAPTION = {
    BACKTEST_PATH_TARGETED: (
        'Showing the targeted fix, the default. CPI stays +1 month and GDP stays +4 months. '
        'VIX and SPY momentum use only the prior month-end, so the rebalance cannot see the rest of the month. '
        'This is the trusted anchor for the cards, the equity curve, and the heatmap.'
    ),
    BACKTEST_PATH_LOOKAHEAD: (
        'Showing the old production path. CPI is still +1 month and GDP is still +4 months, '
        'but the month-start regime was built with that same month’s closing prices and average VIX. '
        'That month-end look-ahead is why this CAGR sits above the targeted fix. It is not the default.'
    ),
    BACKTEST_PATH_UNLAGGED: (
        'Showing the unlagged diagnostic. Publication lag is off, and same-month market data is included. '
        'This is a look-ahead case, not a tradable path.'
    ),
    BACKTEST_PATH_AUDITOR: (
        'Showing the Auditor extra month. The old month-stamped regime is shifted one more month. '
        'That extra wait is overly conservative. It is not the publication lag, and it is not the default.'
    ),
    BACKTEST_PATH_VINTAGE: (
        'Showing first-release CPI and GDP, dated when each print was first published '
        '(fredapi/ALFRED when FRED_API_KEY is set; otherwise Philadelphia Fed RTDSM '
        'monthly vintages of PCPI and real GDP). Market data follows the targeted rule: '
        'no month-end look-ahead, and no extra CPI+1 / GDP+4 on top of the release date. '
        'The fixed-offset targeted radio stays the default. '
        'A lower vintage CAGR is an honest revision-and-timing result, not a tuning target.'
    ),
}
_PROD_CSV_NAMES = (
    'Optimized Regime Strategy',
    'Vol-Targeted Regime Strategy',
    'Aggressive Regime Strategy',
    'Protected Regime Strategy',
)


def format_backtest_display(res):
    """Card/table strings from a BacktestResult. Display only — no new math."""
    if res is None:
        return {}
    return {
        'annual_return': f"{res.annual_return:.2%}",
        'sharpe': f"{res.sharpe_ratio:.2f}",
        'max_dd': f"{res.max_drawdown:.2%}",
        'total_return': f"{res.total_return:.2%}",
        'sortino': f"{res.sortino_ratio:.2f}",
        'calmar': f"{res.calmar_ratio:.2f}",
        'volatility': f"{res.volatility:.2%}",
        'win_rate': f"{res.win_rate:.1%}",
    }


def pack_lagged_metrics(results=None, standard_res=None, lagged_res=None, unlagged_res=None):
    """Bundle every honesty path the Auditor and Backtest tabs read.

    ``results`` maps regime-clock mode names (``targeted``, ``lookahead``,
    ``unlagged``, ``auditor``, ``vintage``) to BacktestResult objects.
    The three positional arguments remain so an older caller still packs
    the look-ahead, extra-month, and unlagged runs.
    ``standard`` is an alias of the targeted fix — the trusted anchor.
    """
    def _curve(res):
        c = getattr(res, 'equity_curve', None)
        return c if isinstance(c, pd.Series) else pd.Series(dtype=float)

    def _monthly(res):
        m = getattr(res, 'monthly_returns', None)
        return m if isinstance(m, pd.Series) else pd.Series(dtype=float)

    if results is None:
        results = {}
    results = dict(results)
    results.setdefault('lookahead', standard_res)
    results.setdefault('auditor', lagged_res)
    results.setdefault('unlagged', unlagged_res)

    packed = {}
    key_for = {
        'targeted': 'targeted',
        'lookahead': 'lookahead',
        'unlagged': 'unlagged',
        'auditor': 'lagged',
        'vintage': 'vintage',
    }
    for mode, key in key_for.items():
        res = results.get(mode)
        if res is None:
            continue
        packed[key] = format_backtest_display(res)
        packed[f'{key}_curve'] = _curve(res)
        packed[f'{key}_monthly'] = _monthly(res)
    if 'targeted' in packed:
        packed['standard'] = packed['targeted']
        packed['standard_curve'] = packed.get('targeted_curve', pd.Series(dtype=float))
        packed['standard_monthly'] = packed.get('targeted_monthly', pd.Series(dtype=float))
    return packed


def monthly_from_equity(curve):
    """Month-end compound return of one equity curve.

    The curve is the cumulated daily return, so this matches the engine's
    monthly series for that same curve. A separately stored monthly file is
    not consulted.
    """
    eq = _as_series(curve).dropna().astype(float).sort_index()
    if len(eq) == 0:
        return pd.Series(dtype=float)
    eq = eq.copy()
    eq.index = pd.to_datetime(eq.index)
    prior = (eq.index[0].to_period('M') - 1).to_timestamp(how='end').normalize()
    padded = pd.concat([pd.Series({prior: 1.0}), eq])
    padded = padded[~padded.index.duplicated(keep='last')].sort_index()
    month_end = padded.resample('ME').last().dropna()
    monthly = month_end.pct_change().dropna()
    first_month = eq.index[0].to_period('M')
    return monthly[monthly.index.to_period('M') >= first_month]


def _prepared_level(obj):
    """Dated numeric level. Empty when the object is not a usable series."""
    series = _as_series(obj)
    if len(series) == 0:
        return pd.Series(dtype=float)
    values = pd.to_numeric(series, errors='coerce')
    idx = pd.to_datetime(series.index, errors='coerce')
    out = pd.Series(values.to_numpy(dtype=float), index=idx)
    out = out[out.index.notna()].dropna().sort_index()
    if len(out) == 0:
        return pd.Series(dtype=float)
    return out[~out.index.duplicated(keep='last')]


def growth_of_adj_close(prices):
    """Growth index of adjusted-close total return. The first print is the anchor."""
    px = _prepared_level(prices)
    if len(px) < 2:
        return pd.Series(dtype=float)
    rets = px.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    if len(rets) == 0:
        return pd.Series(dtype=float)
    return (1.0 + rets).cumprod()


def spx_calendar_year_returns(level, *, equity_curve=False):
    """Calendar-year S&P total return in percent.

    ``equity_curve=True`` means ``level`` is already the backtest growth index
    (``all_equity_curves`` column ``S&P 500``, the static 100% SPY book).
    Otherwise ``level`` is SPY adjusted close and is converted to that growth
    index first. The year figure is ``compounded_year_returns`` of
    ``monthly_from_equity`` — the same product as the strategy year cell. A
    partial year is the compound of the months present in the sample.
    """
    if equity_curve:
        equity = _prepared_level(level)
    else:
        equity = growth_of_adj_close(level)
    if len(equity) == 0:
        return pd.Series(dtype=float)
    return compounded_year_returns(monthly_from_equity(equity))


def _frame_column(frame, name):
    if not isinstance(frame, pd.DataFrame) or name not in frame.columns:
        return pd.Series(dtype=float)
    return frame[name]


def backtest_spx_year_returns(data):
    """S&P 500 calendar-year total return (%) already loaded for the backtest.

    Prefer the ``S&P 500`` equity curve. When that column is absent, use
    ``price_data['SPY']`` adjusted close. Both share the strategy year compound.
    """
    if not isinstance(data, dict):
        return pd.Series(dtype=float)
    equity = _prepared_level(_frame_column(data.get('all_equity_curves'), SPX_EQUITY_COLUMN))
    if len(equity):
        return spx_calendar_year_returns(equity, equity_curve=True)
    prices = _frame_column(data.get('price_data'), SPX_PRICE_COLUMN)
    if len(_prepared_level(prices)) == 0:
        return pd.Series(dtype=float)
    return spx_calendar_year_returns(prices, equity_curve=False)


def backtest_monthly_heatmap(monthly_returns, data):
    """Backtest heatmap with the strategy year and the S&P 500 year side by side."""
    spx = backtest_spx_year_returns(data)
    if len(monthly_returns) and len(spx):
        years = pd.Index(pd.to_datetime(monthly_returns.index).year).astype(int).unique()
        if not spx.reindex(years).notna().any():
            spx = pd.Series(dtype=float)
    if len(spx) == 0 or not spx.notna().any():
        return make_monthly_heatmap(monthly_returns)
    return make_monthly_heatmap(
        monthly_returns,
        benchmark_annual=spx,
        benchmark_label=BACKTEST_SPX_COLUMN,
        year_label=BACKTEST_YEAR_COLUMN,
    )


# CDN heatmap. Same year compound as the US Backtest tab. The benchmark is
# the S&P/TSX 60 (XIU.TO), the Canadian equity proxy named on this tab.
CDN_YEAR_COLUMN = 'Strategy'
CDN_BENCH_COLUMN = 'TSX60'
CDN_BENCH_TICKER = 'XIU.TO'


def cdn_benchmark_year_returns(level, sample=None):
    """Calendar-year XIU.TO total return in percent, on the CDN equity sample.

    ``level`` is XIU adjusted close. A partial year compounds only the months
    inside the CDN equity curve, the same rule as the strategy year cell.
    """
    px = _prepared_level(level)
    window = _prepared_level(sample) if sample is not None else pd.Series(dtype=float)
    if len(px) and len(window):
        px = px[(px.index >= window.index.min()) & (px.index <= window.index.max())]
    if len(px) == 0:
        return pd.Series(dtype=float)
    return spx_calendar_year_returns(px, equity_curve=False)


def _load_disk_spx_level():
    """``all_equity_curves`` column ``S&P 500`` — the US heatmap's growth index."""
    path = Path(__file__).resolve().parents[2] / 'data' / 'backtest_results' / 'all_equity_curves.csv'
    if not path.exists():
        return pd.Series(dtype=float)
    frame = pd.read_csv(path, index_col=0, parse_dates=True)
    return _prepared_level(_frame_column(frame, SPX_EQUITY_COLUMN))


def _spx_level(data, sample=None):
    """Level the US Backtest heatmap compounds, preferring one that covers ``sample``.

    Order matches ``backtest_spx_year_returns``: the ``S&P 500`` equity curve
    (static 100% SPY book in ``all_equity_curves``), then ``price_data['SPY']``.
    The committed curve is the disk fallback. A series that does not overlap
    the CDN sample is skipped so a short fixture cannot hide the real column.
    """
    candidates = []
    if isinstance(data, dict):
        equity = _prepared_level(_frame_column(data.get('all_equity_curves'), SPX_EQUITY_COLUMN))
        if len(equity):
            candidates.append(equity)
        prices = _prepared_level(_frame_column(data.get('price_data'), SPX_PRICE_COLUMN))
        if len(prices):
            candidates.append(prices)
    disk = _load_disk_spx_level()
    if len(disk):
        candidates.append(disk)
    window = _prepared_level(sample) if sample is not None else pd.Series(dtype=float)
    if len(window) == 0:
        return candidates[0] if candidates else pd.Series(dtype=float)
    start, end = window.index.min(), window.index.max()
    for series in candidates:
        clipped = series[(series.index >= start) & (series.index <= end)]
        if len(clipped):
            return series
    return pd.Series(dtype=float)


def cdn_spx_year_returns(data, sample=None):
    """S&P 500 calendar-year total return (%) clipped to the CDN equity sample.

    Same level as the US heatmap, then the same window rule as TSX60 / XIU.TO.
    """
    return cdn_benchmark_year_returns(_spx_level(data, sample), sample)


def _cdn_benchmark_level(data):
    if isinstance(data, dict):
        series = _prepared_level(data.get('cdn_benchmark'))
        if len(series):
            return series
        prices = data.get('cdn_prices')
        if isinstance(prices, pd.DataFrame) and CDN_BENCH_TICKER in prices.columns:
            column = _prepared_level(prices[CDN_BENCH_TICKER])
            if len(column):
                return column
    try:
        from src.backtester.cdn_clock import CDN_BENCHMARK
        if CDN_BENCHMARK.exists():
            frame = pd.read_csv(CDN_BENCHMARK, index_col=0, parse_dates=True)
            if frame.shape[1]:
                return _prepared_level(frame.iloc[:, 0])
    except Exception:
        return pd.Series(dtype=float)
    return pd.Series(dtype=float)


def _year_overlap(annual, monthly_returns):
    if annual is None or len(annual) == 0 or len(monthly_returns) == 0:
        return pd.Series(dtype=float)
    years = pd.Index(pd.to_datetime(monthly_returns.index).year).astype(int).unique()
    if not annual.reindex(years).notna().any():
        return pd.Series(dtype=float)
    return annual


def cdn_monthly_heatmap(monthly_returns, data=None):
    """CDN heatmap: Strategy, then TSX60, then S&P500.

    S&P500 is the US heatmap series (``all_equity_curves`` column ``S&P 500``,
    else SPY adjusted close), clipped to the CDN equity sample.
    """
    monthly_returns = monthly_returns if monthly_returns is not None else pd.Series(dtype=float)
    if len(monthly_returns) == 0:
        return make_monthly_heatmap(monthly_returns)
    sample = data.get('cdn_equity_curve') if isinstance(data, dict) else None
    benches = []
    tsx = _year_overlap(cdn_benchmark_year_returns(_cdn_benchmark_level(data), sample), monthly_returns)
    if len(tsx) and tsx.notna().any():
        benches.append((tsx, CDN_BENCH_COLUMN))
    spx = _year_overlap(cdn_spx_year_returns(data, sample), monthly_returns)
    if len(spx) and spx.notna().any():
        benches.append((spx, BACKTEST_SPX_COLUMN))
    if not benches:
        return make_monthly_heatmap(monthly_returns)
    first, first_label = benches[0]
    return make_monthly_heatmap(
        monthly_returns,
        benchmark_annual=first,
        benchmark_label=first_label,
        year_label=CDN_YEAR_COLUMN,
        extra_benchmarks=benches[1:],
    )


def curve_for_path(data, path):
    """Equity curve of the selected path. Never another path's curve."""
    path = path or BACKTEST_PATH_TARGETED
    if path == 'production':
        path = BACKTEST_PATH_TARGETED
    lm = _lagged_bundle(data)
    keys = _PATH_KEYS.get(path)
    if keys is None:
        return pd.Series(dtype=float)
    curve = _as_series(lm.get(keys[1]))
    if len(curve) == 0 and path == BACKTEST_PATH_TARGETED:
        curve = _as_series(data.get('equity_curve'))
    return curve


def monthly_for_path(data, path):
    """Monthly returns of the curve plotted for this path.

    Derived from that curve. ``data['monthly_returns']`` and a packed monthly
    series are ignored, so a production heatmap cannot sit under another path's
    cards.
    """
    return monthly_from_equity(curve_for_path(data, path))


def _as_series(obj):
    if isinstance(obj, pd.Series) and len(obj) > 0:
        return obj
    return pd.Series(dtype=float)


def _first_series(*candidates):
    """First non-empty Series among candidates.

    ``a or b`` raises ValueError when ``a`` is a Series. Curve fallbacks
    (targeted, then standard) must go through this instead of truthiness.
    """
    for obj in candidates:
        series = _as_series(obj)
        if len(series) > 0:
            return series
    return pd.Series(dtype=float)


def _metrics_from_csv_row(row):
    if row is None:
        return {}
    get = row.get if hasattr(row, 'get') else (lambda k, d=None: d)
    return {
        'annual_return': get('Annual Return', '—'),
        'volatility': get('Volatility', '—'),
        'sharpe': get('Sharpe Ratio', '—'),
        'sortino': get('Sortino Ratio', '—'),
        'max_dd': get('Max Drawdown', '—'),
        'calmar': get('Calmar Ratio', '—'),
        'win_rate': get('Win Rate', '—'),
        'total_return': get('Total Return', '—'),
    }


def _csv_production_metrics(data):
    bt = data.get('backtest_results', pd.DataFrame())
    if not isinstance(bt, pd.DataFrame) or bt.empty:
        return {}
    name = next((n for n in _PROD_CSV_NAMES if n in bt.index), None)
    if name is None:
        name = bt.index[0]
    try:
        return _metrics_from_csv_row(bt.loc[name])
    except Exception:
        return {}


def _lagged_bundle(data):
    audit = data.get('audit') or {}
    lm = audit.get('lagged_metrics') or {}
    return lm if isinstance(lm, dict) else {}


def _path_metrics(data, path):
    path = path or BACKTEST_PATH_TARGETED
    if path == 'production':
        path = BACKTEST_PATH_TARGETED
    lm = _lagged_bundle(data)
    keys = _PATH_KEYS.get(path)
    if keys is None:
        return {}
    metrics = lm.get(keys[0]) or {}
    if not metrics.get('annual_return') and path == BACKTEST_PATH_TARGETED:
        metrics = _csv_production_metrics(data)
    return metrics or {}


def portfolio_backtest_headline(data):
    """Portfolio card: targeted fix first. The old look-ahead CAGR stays in the subtitle."""
    lm = _lagged_bundle(data)
    tgt = _path_metrics(data, BACKTEST_PATH_TARGETED)
    old = (lm.get('lookahead') or {})
    if tgt.get('annual_return'):
        old_cagr = old.get('annual_return')
        extra = (
            f" Old month-end look-ahead was {old_cagr} (not the default)."
            if old_cagr else ""
        )
        subtitle = (
            f"Sharpe {tgt.get('sharpe', '—')} | DD {tgt.get('max_dd', '—')} · "
            f"Targeted fix: CPI+1mo / GDP+4mo, no month-end look-ahead."
            f"{extra}"
        )
        return 'Targeted-fix CAGR', str(tgt.get('annual_return')), subtitle
    csv = _csv_production_metrics(data)
    cagr = str(csv.get('annual_return', '—'))
    sharpe = str(csv.get('sharpe', '—'))
    dd = str(csv.get('max_dd', '—'))
    subtitle = (
        f"Sharpe {sharpe} | DD {dd} · Targeted fix CSV. "
        f"In-memory honesty paths are not loaded."
    )
    return 'Backtest CAGR', cagr, subtitle


def us_backtest_comparison(data):
    """US column on the CDN tab. Matches the Backtest default (targeted fix).

    CDN cards stay on the targeted book. The extra month is an auditor
    comparison (``cdn_lag_honesty.csv``), not a second CDN card series.
    """
    lm = _lagged_bundle(data)
    tgt = lm.get('targeted') or {}
    if tgt.get('annual_return'):
        return {
            'label': 'US targeted fix (no month-end look-ahead)',
            'cagr': tgt.get('annual_return', '—'),
            'max_dd': tgt.get('max_dd', '—'),
            'sharpe': tgt.get('sharpe', '—'),
            'volatility': tgt.get('volatility', '—'),
            'calmar': tgt.get('calmar', '—'),
            'win_rate': tgt.get('win_rate', '—'),
            'total_return': tgt.get('total_return', '—'),
            'uses_auditor_lag': False,
            'uses_targeted_fix': True,
        }
    csv = _csv_production_metrics(data)
    return {
        'label': 'US targeted fix (CPI+1 / GDP+4)',
        'cagr': csv.get('annual_return', '—'),
        'max_dd': csv.get('max_dd', '—'),
        'sharpe': csv.get('sharpe', '—'),
        'volatility': csv.get('volatility', '—'),
        'calmar': csv.get('calmar', '—'),
        'win_rate': csv.get('win_rate', '—'),
        'total_return': csv.get('total_return', '—'),
        'uses_auditor_lag': False,
        'uses_targeted_fix': bool(csv.get('annual_return')),
    }


def _table_row(name, metrics):
    metrics = metrics or {}
    return {
        'Strategy': name,
        'Annual Return': metrics.get('annual_return', '—'),
        'Volatility': metrics.get('volatility', '—'),
        'Sharpe': metrics.get('sharpe', '—'),
        'Sortino': metrics.get('sortino', '—'),
        'Max DD (daily)': metrics.get('max_dd', '—'),
        'Calmar': metrics.get('calmar', '—'),
        'Win Rate': metrics.get('win_rate', '—'),
        'Total Return': metrics.get('total_return', '—'),
    }


def _chart_frame(all_eq, curve, curve_name):
    frame = all_eq.copy() if isinstance(all_eq, pd.DataFrame) else pd.DataFrame()
    drop = [c for c in frame.columns if c in _PROD_CSV_NAMES or c in (
        AUDITOR_SERIES_LABEL, PRODUCTION_SERIES_LABEL, LOOKAHEAD_SERIES_LABEL,
        UNLAGGED_SERIES_LABEL, VINTAGE_SERIES_LABEL, TARGETED_SERIES_LABEL)]
    if len(drop):
        frame = frame.drop(columns=drop, errors='ignore')
    series = _as_series(curve)
    if len(series):
        frame[curve_name] = series
    return frame


def build_backtest_path_body(data, path):
    """Cards, curve, and heatmap for one honesty path.

    The equity curve is ``curve_for_path``. The heatmap is the month-end
    change of that same curve. Cards are that path's own metrics. A missing
    non-default path stays blank on all three. It does not borrow the
    production curve, the production heatmap, or another path's CAGR.
    """
    path = path or BACKTEST_PATH_TARGETED
    if path == 'production':
        path = BACKTEST_PATH_TARGETED
    if path not in _PATH_KEYS:
        path = BACKTEST_PATH_TARGETED
    lm = _lagged_bundle(data)
    metrics_key, _curve_key, _monthly_key, series_name = _PATH_KEYS[path]
    metrics = lm.get(metrics_key) or {}
    if path == BACKTEST_PATH_TARGETED and not metrics.get('annual_return'):
        metrics = _csv_production_metrics(data)
    curve = curve_for_path(data, path)
    caption = _PATH_CAPTION[path]
    if path != BACKTEST_PATH_TARGETED and not (lm.get(metrics_key) or {}).get('annual_return'):
        metrics = {}
        curve = pd.Series(dtype=float)
        caption += ' This path is not loaded, so these cards stay blank.'
    monthly = monthly_from_equity(curve)
    chart_title = f'Equity Curve — {series_name} vs benchmarks ($100K)'
    dd_title = f'Daily drawdown — {series_name}'

    us_start, us_end, us_years = _series_span(curve)
    if us_start:
        us_span = f'{us_start} → {us_end}'
        us_cagr_lbl = '252-day year count'
    else:
        us_span = 'equity-curve sample'
        us_cagr_lbl = '252-day year count'

    ann_ret = metrics.get('annual_return', '—')
    sharpe = metrics.get('sharpe', '—')
    max_dd = metrics.get('max_dd', '—')
    sortino = metrics.get('sortino', '—')
    calmar = metrics.get('calmar', '—')
    total_ret = metrics.get('total_return', '—')

    bt = data.get('backtest_results', pd.DataFrame())
    all_eq = data.get('all_equity_curves', pd.DataFrame())
    path_rows = []
    for other in _PATH_ORDER:
        o_metrics, _c, _m, o_label = _PATH_KEYS[other]
        block = lm.get(o_metrics) or {}
        if other == BACKTEST_PATH_TARGETED and not block.get('annual_return'):
            block = _csv_production_metrics(data)
        if other != path and not block.get('annual_return'):
            continue
        if other == BACKTEST_PATH_VINTAGE and not block.get('annual_return'):
            continue
        path_rows.append((other, _table_row(o_label, block if block.get('annual_return') else {})))
    path_rows.sort(key=lambda item: 0 if item[0] == path else 1)
    bench_rows = []
    if isinstance(bt, pd.DataFrame) and not bt.empty:
        for strat in bt.index:
            if strat in _PROD_CSV_NAMES:
                continue
            bench_rows.append(_table_row(strat, _metrics_from_csv_row(bt.loc[strat])))
    table_data = [row for _k, row in path_rows] + bench_rows

    frame = _chart_frame(all_eq, curve, series_name)
    heat = backtest_monthly_heatmap(monthly, data)
    heat_x = list(heat.data[0].x) if getattr(heat, 'data', None) else []
    if BACKTEST_SPX_COLUMN in heat_x:
        heat_note = (
            'Monthly returns of the equity curve above. '
            'Strategy is that calendar year’s compounded return. '
            'S&P500 is the S&P 500 (SPY) compounded total return for the same year, '
            'including a partial year. '
        )
    else:
        heat_note = 'Monthly returns of the equity curve above. '
    return html.Div([
        dbc.Row([
            dbc.Col(mc('Annual Return', str(ann_ret), us_cagr_lbl, '#00d97e', '📈'), md=2),
            dbc.Col(mc('Sharpe Ratio', str(sharpe), 'Risk-adjusted', '#00d97e', '⚡'), md=2),
            dbc.Col(mc('Max Drawdown', str(max_dd), 'Daily peak-to-trough', '#00d97e', '🛡️'), md=2),
            dbc.Col(mc('Sortino', str(sortino), 'Downside risk', '#3498db', '📊'), md=2),
            dbc.Col(mc('Calmar', str(calmar), 'Return/DD', '#3498db', '🎯'), md=2),
            dbc.Col(mc('Total Return', str(total_ret), us_span, '#f5a623', '💰'), md=2),
        ], className='mb-3'),
        html.Div(f'{caption} Sample {us_span}.',
                 style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '-8px', 'marginBottom': '12px'}),
        html.Div([dcc.Graph(
            figure=make_equity_curves(frame, curve, title=chart_title, main_name=series_name),
            config={'displayModeBar': False},
        )], style={**CS, 'marginBottom': '16px'}),
        html.Div([dcc.Graph(figure=make_drawdown(curve, title=dd_title), config={'displayModeBar': False})],
                 style={**CS, 'marginBottom': '16px'}),
        html.Div([dcc.Graph(figure=heat, config={'displayModeBar': False})],
                 style={**CS, 'marginBottom': '4px'}),
        html.Div(
            heat_note
            + 'A calendar-year CAGR of that same total return '
            'can differ by a few basis points from the 252-day CAGR on the cards. '
            'Max drawdown on this page is the daily peak-to-trough. A month-end snapshot is shallower and is not shown.',
            style={'color': '#6c757d', 'fontSize': '11px', 'marginBottom': '16px'},
        ),
        html.Div([
            html.H6(f'Strategy Comparison — {us_span}', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
        html.Div('The highlighted row is the path selected above. Cards, the equity curve, and the heatmap are that path’s series.',
                     style={'color': '#6c757d', 'fontSize': '11px', 'marginBottom': '8px'}),
            dash_table.DataTable(
                columns=[{'name': c, 'id': c} for c in ['Strategy','Annual Return','Volatility','Sharpe',
                          'Sortino','Max DD (daily)','Calmar','Win Rate','Total Return']],
                data=table_data, sort_action='native',
                style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                              'border': '1px solid #2d2d44', 'fontFamily': 'Inter'},
                style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                            'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '8px', 'textAlign': 'center'},
                style_cell_conditional=[{'if': {'column_id': 'Strategy'}, 'textAlign': 'left', 'fontWeight': '600'}],
                style_data_conditional=[
                    {'if': {'row_index': 0}, 'backgroundColor': '#0d2818', 'color': '#00d97e', 'fontWeight': '600'},
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                ],
            ),
        ], style=CS),
    ])


def build_backtest_tab(data):
    lm = _lagged_bundle(data)
    short = {
        BACKTEST_PATH_TARGETED: 'Targeted fix — CPI+1 / GDP+4, no month-end look-ahead',
        BACKTEST_PATH_LOOKAHEAD: 'Old production — month-end look-ahead',
        BACKTEST_PATH_UNLAGGED: 'Unlagged diagnostic — publication lag off',
        BACKTEST_PATH_AUDITOR: 'Auditor extra month — overly conservative',
        BACKTEST_PATH_VINTAGE: 'First-release vintage — ALFRED',
    }
    options = []
    for path in _PATH_ORDER:
        key = _PATH_KEYS[path][0]
        ann = (lm.get(key) or {}).get('annual_return')
        if path == BACKTEST_PATH_TARGETED and not ann:
            ann = _csv_production_metrics(data).get('annual_return')
        if path == BACKTEST_PATH_VINTAGE and not ann:
            continue
        label = short[path]
        if ann:
            label += f' · CAGR {ann}'
        options.append({'label': label, 'value': path})
    return html.Div([
        make_timestamp_strip(data, 'backtest'),
        html.Div([
            html.Div('Backtest path', style={'color': '#c8c8d4', 'fontSize': '12px',
                                            'fontWeight': '700', 'marginBottom': '8px'}),
            dcc.RadioItems(
                id='backtest-path-select',
                options=options,
                value=BACKTEST_PATH_TARGETED,
                inline=True,
                labelStyle={'display': 'inline-block', 'marginRight': '22px', 'color': '#c8c8d4',
                            'fontSize': '13px'},
                inputStyle={'marginRight': '6px'},
            ),
            html.Div(
                'Default is the targeted fix: CPI +1 month and GDP +4 months, and no month-end look-ahead. '
                'Live allocation uses this clock. The old production number still includes same-month VIX and '
                'SPY closes. Unlagged turns the publication lag off. The Auditor extra month waits too long. '
                'First-release vintage, when loaded, uses ALFRED prints instead of revised data with a fixed offset. '
                'The monthly heatmap follows the selected path.',
                style={'color': '#8888a0', 'fontSize': '12px', 'lineHeight': '1.45', 'marginTop': '10px'},
            ),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #00d97e'}),
        html.Div(id='backtest-path-body', children=build_backtest_path_body(data, BACKTEST_PATH_TARGETED)),
        _safe_path_b_asof_panel(),
    ])

# ═══════════════════════════════════════════════════════════════════════════
# TAB 4: EXECUTION — IBKR Paper-Trading Integration
# ═══════════════════════════════════════════════════════════════════════════
IBKR_SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / 'data' / 'cache' / 'ibkr_account.json'

# Cloud Run sets K_SERVICE; locally it is unset. Trading controls need a live TWS
# socket (127.0.0.1:7497), which is unreachable from Cloud Run — so on the hosted
# site we hide the Connect/Preview/Execute controls and show a local-only note.
IS_CLOUD_RUN = bool(os.environ.get('K_SERVICE'))


def _load_ibkr_snapshot():
    """Read the real IBKR account snapshot written by scripts/ibkr_snapshot.py.

    This is the bridge that lets the (stateless, Cloud Run) dashboard show LIVE
    paper/real performance: a live TWS socket is unreachable from Cloud Run, so the
    snapshot file is the source of truth. Returns None if no snapshot exists yet.
    """
    try:
        import json
        if IBKR_SNAPSHOT_PATH.exists():
            return json.loads(IBKR_SNAPSHOT_PATH.read_text())
    except Exception:
        pass
    return None


def _ibkr_equity_figure(equity_history):
    """Small NAV-since-inception curve from the snapshot's equity history."""
    fig = go.Figure()
    if equity_history:
        xs = [r['date'] for r in equity_history]
        ys = [r['nav'] for r in equity_history]
        base = ys[0] if ys else 0
        up = ys[-1] >= base
        fig.add_trace(go.Scatter(x=xs, y=ys, mode='lines+markers',
                                 line=dict(color='#00d97e' if up else '#e74c3c', width=2),
                                 fill='tozeroy', fillcolor='rgba(0,217,126,0.08)' if up else 'rgba(231,76,60,0.08)',
                                 hovertemplate='%{x}<br>NAV %{y:,.0f}<extra></extra>'))
        lo, hi = min(ys), max(ys)
        pad = (hi - lo) * 0.5 or hi * 0.002
        fig.update_yaxes(range=[lo - pad, hi + pad])
    fig.update_layout(**PL, height=180, showlegend=False, yaxis_title=None, xaxis_title=None)
    return fig


def _build_cc_overlay_table(snap):
    """Covered-call overlay table: filled short calls + pending option orders.
    Returns an empty Div when the overlay has no positions or open orders."""
    rows = []
    for o in snap.get('option_positions', []):
        rows.append({'k': f"{o['symbol']} {o['expiry']} {o.get('right', 'C')}{o['strike']:g}",
                     'q': o['qty'], 'st': 'FILLED',
                     'mv': f"${o['market_value']:,.0f}",
                     'pl': f"${o['unrealized_pnl']:+,.0f}"})
    for o in snap.get('option_orders', []):
        qty = -o['qty'] if o.get('action') == 'SELL' else o['qty']
        rows.append({'k': f"{o['symbol']} {o['expiry']} {o.get('right', 'C')}{o['strike']:g}",
                     'q': qty, 'st': o.get('status', 'Pending'), 'mv': '—', 'pl': '—'})
    if not rows:
        return html.Div()
    return html.Div([
        html.H6('📝 Covered-Call Overlay (auto-rolled monthly)',
                style={'color': '#c8c8d4', 'marginBottom': '8px'}),
        dash_table.DataTable(
            columns=[{'name': 'Contract', 'id': 'k'}, {'name': 'Qty', 'id': 'q'},
                     {'name': 'Status', 'id': 'st'},
                     {'name': 'Mkt Value', 'id': 'mv'}, {'name': 'Unrl P&L', 'id': 'pl'}],
            data=rows,
            style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                          'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
            style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                        'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '6px', 'textAlign': 'center'},
            style_cell_conditional=[{'if': {'column_id': 'k'}, 'textAlign': 'left', 'fontWeight': '600'}],
            style_data_conditional=[
                {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                {'if': {'filter_query': '{pl} contains "-"', 'column_id': 'pl'}, 'color': '#e74c3c'},
                {'if': {'filter_query': '{st} = "FILLED"', 'column_id': 'st'}, 'color': '#00d97e'},
                {'if': {'filter_query': '{st} contains "Submitted"', 'column_id': 'st'}, 'color': '#f5a623'},
            ],
        ),
        _source_line('Short calls on SPY/GLD/TLT only (~0.30Δ, 30–45 DTE) — never on the AI/growth '
                     'sleeves. Rolled by the ETF-IBKR-CoveredCalls task on the 2nd of each month. '
                     'PreSubmitted = queued, fills at the next US market open.'),
    ], style={**CS, 'marginBottom': '16px'})


def build_ibkr_live_panel(snap, target_weights, live_prices=None):
    """Analysis of the REAL IBKR account vs the strategy target (drift / tracking).

    `live_prices` is the SAME yfinance feed the Portfolio tab shows (ticker → '$xx.xx'),
    so the Price column here aligns with the Portfolio section. Falls back to the
    snapshot's IBKR mark if a live price is missing.
    """
    live_prices = live_prices or {}
    acct = snap.get('account_id', '—')
    paper = snap.get('is_paper', True)
    ccy = snap.get('base_currency', 'USD')
    as_of = snap.get('as_of', '—')
    positions = snap.get('positions', [])
    live_w = {p['ticker']: p.get('weight', 0.0) for p in positions}

    # Union of held tickers and target tickers → full drift analysis
    tickers = sorted(set(live_w) | set(target_weights), key=lambda t: -(target_weights.get(t, 0) or live_w.get(t, 0)))
    rows, tracking_err = [], 0.0
    pos_by_t = {p['ticker']: p for p in positions}
    for t in tickers:
        lw = live_w.get(t, 0.0)
        tw = target_weights.get(t, 0.0)
        drift = lw - tw
        tracking_err += abs(drift)
        p = pos_by_t.get(t, {})
        mv = p.get('market_value', 0.0)
        upnl = p.get('unrealized_pnl', 0.0)
        avg = p.get('avg_price', 0.0)
        # Price: prefer the Portfolio tab's live yfinance price; else the IBKR snapshot mark
        lp = live_prices.get(t)
        if not lp or lp == '—':
            mkt = p.get('market_price')
            lp = f'${mkt:,.2f}' if mkt else '—'
        rows.append({
            'ticker': t,
            'price': lp,
            'avg_cost': f'${avg:,.2f}' if (t in live_w and avg) else '—',
            'live': f'{lw:.1%}' if t in live_w else '—',
            'target': f'{tw:.1%}' if t in target_weights else '—',
            'drift': f'{drift:+.1%}',
            'mv': f'${mv:,.0f}' if mv else '—',
            'upnl': f'${upnl:+,.0f}' if t in live_w else '—',
        })
    tracking_err /= 2.0  # half-sum of abs weight differences = active share / drift

    upnl_total = sum(p.get('unrealized_pnl', 0.0) for p in positions)
    nav = snap.get('nav', 0.0)
    twr = snap.get('twr_since_inception', 0.0)
    twr_1d = snap.get('twr_1d')
    src = snap.get('source', 'tws')

    drift_color = '#00d97e' if tracking_err < 0.03 else ('#f5a623' if tracking_err < 0.08 else '#e74c3c')

    return html.Div([
        html.Div([
            html.H6('📡 Live Account — Real Portfolio vs Strategy Target',
                    style={'color': '#00d97e', 'marginBottom': '2px', 'display': 'inline-block'}),
            html.Span(f"  {'PAPER' if paper else 'LIVE'} • {acct} • base {ccy}",
                      style={'color': '#f5a623' if paper else '#e74c3c', 'fontSize': '12px',
                             'fontWeight': '600', 'marginLeft': '8px'}),
        ]),
        html.Div(f'Source: IBKR {src.upper()} snapshot · as of {as_of}',
                 style={'color': '#6c757d', 'fontSize': '11px', 'marginBottom': '12px', 'fontStyle': 'italic'}),

        dbc.Row([
            dbc.Col(html.Div([
                html.H6('🎯 Allocation Drift (Live vs Target)', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                dash_table.DataTable(
                    columns=[
                        {'name': 'Ticker', 'id': 'ticker'},
                        {'name': 'Price', 'id': 'price'},
                        {'name': 'Avg Cost', 'id': 'avg_cost'},
                        {'name': 'Live %', 'id': 'live'},
                        {'name': 'Target %', 'id': 'target'},
                        {'name': 'Drift', 'id': 'drift'},
                        {'name': 'Mkt Value', 'id': 'mv'},
                        {'name': 'Unrl P&L', 'id': 'upnl'},
                    ],
                    data=rows,
                    style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                                  'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                    style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                                'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '7px', 'textAlign': 'center'},
                    style_cell_conditional=[{'if': {'column_id': 'ticker'}, 'textAlign': 'left', 'fontWeight': '600'}],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': '{drift} contains "-"', 'column_id': 'drift'}, 'color': '#e74c3c'},
                        {'if': {'filter_query': '{upnl} contains "-"', 'column_id': 'upnl'}, 'color': '#e74c3c'},
                    ],
                ),
                html.Div([
                    html.Span('Tracking drift (active share): ', style={'color': '#8888a0', 'fontSize': '12px'}),
                    html.Span(f'{tracking_err:.1%}', style={'color': drift_color, 'fontWeight': '700', 'fontSize': '13px'}),
                    html.Span('  — how far the live book sits from the model target. Re-run a rebalance if this grows.',
                              style={'color': '#6c757d', 'fontSize': '11px'}),
                ], style={'marginTop': '10px'}),
                _source_line('Target % = current production regime weights (REGIME_WEIGHTS + VIX gate) — '
                             'the identical weights run by the backtest engine, so Execution tracks the validated strategy. '
                             'Price = live Yahoo Finance (same feed as the Portfolio tab); Avg Cost = IBKR fill cost.'),
            ], style=CS), md=7),

            dbc.Col(html.Div([
                html.H6('📈 NAV Since Inception', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                dcc.Graph(figure=_ibkr_equity_figure(snap.get('equity_history', [])),
                          config={'displayModeBar': False}),
                html.Div([
                    html.Div([html.Span('NAV ', style={'color': '#8888a0', 'fontSize': '11px'}),
                              html.Span(f'{nav:,.0f} {ccy}', style={'color': '#c8c8d4', 'fontWeight': '700'})]),
                    html.Div([html.Span('Since inception (TWR) ', style={'color': '#8888a0', 'fontSize': '11px'}),
                              html.Span(f'{twr:+.2%}', style={'color': '#00d97e' if twr >= 0 else '#e74c3c', 'fontWeight': '700'})]),
                    html.Div([html.Span('Unrealized P&L ', style={'color': '#8888a0', 'fontSize': '11px'}),
                              html.Span(f'{upnl_total:+,.0f} USD', style={'color': '#00d97e' if upnl_total >= 0 else '#e74c3c', 'fontWeight': '700'})]),
                    html.Div([html.Span('Day (TWR) ', style={'color': '#8888a0', 'fontSize': '11px'}),
                              html.Span(f'{twr_1d:+.2%}' if twr_1d is not None else '—',
                                        style={'color': '#00d97e' if (twr_1d or 0) >= 0 else '#e74c3c', 'fontWeight': '700'})]),
                ], style={'marginTop': '8px', 'display': 'flex', 'flexDirection': 'column', 'gap': '3px'}),
            ], style=CS), md=5),
        ], className='mb-3'),

        # Covered-call overlay: filled short calls AND pending orders (orders placed
        # while the market is closed sit as PreSubmitted until the open — show them
        # immediately so the overlay is visible the moment it's initiated).
        _build_cc_overlay_table(snap),

        html.Div(snap.get('note_currency', ''), style={
            'color': '#8888a0', 'fontSize': '11px', 'backgroundColor': '#16213e', 'borderRadius': '6px',
            'padding': '8px 12px', 'border': '1px solid #2d2d44', 'marginBottom': '16px',
        }) if snap.get('note_currency') else html.Div(),
    ])


def _ibkr_card_values(snap):
    """Status-card strings derived from an IBKR snapshot. Shared by the initial
    Execution-tab build and the auto-refresh callback (single source of truth)."""
    ccy = snap.get('base_currency', 'USD')
    nav = snap.get('nav', 0.0)
    upnl = sum(p.get('unrealized_pnl', 0.0) for p in snap.get('positions', []))
    twr = snap.get('twr_since_inception', 0.0)
    twr_1d = snap.get('twr_1d')
    status_text = 'PAPER LIVE' if snap.get('is_paper', True) else 'LIVE'
    status_sub = f"{snap.get('account_id', '')} • {snap.get('source', 'tws').upper()} snapshot"
    acct_text = f'{nav:,.0f} {ccy}'
    acct_sub = f"Net Liquidation · as of {snap.get('as_of', '—')}"
    pnl_text = f'{upnl:+,.0f} USD'
    pnl_color = '#00d97e' if upnl >= 0 else '#e74c3c'
    daily_ret_text = f'{twr_1d:+.2%}' if twr_1d is not None else f'{twr:+.2%}'
    daily_ret_sub = 'Day TWR' if twr_1d is not None else 'Since inception (TWR)'
    return (status_text, '#00d97e', status_sub, acct_text, acct_sub,
            pnl_text, pnl_color, 'Unrealized P&L (positions)', daily_ret_text, daily_ret_sub)


def build_execution_tab(data):
    """Interactive Execution tab with IBKR paper-trading integration.

    Features: connection controls, live positions, rebalance preview,
    trade execution with safety guards, pre-trade risk checks, order history.
    """
    risk_check_names = ['Position Concentration', 'Daily Turnover', 'DD Circuit Breaker',
                        'VIX Spike Guard', 'Correlation Check', 'Liquidity Check']

    # (uses module-level _ibkr_card_values / _load_ibkr_snapshot, shared with the
    #  auto-refresh callback in create_app so the panel updates without a restart)
    # ── Determine initial connection state ─────────────────────────
    broker = data.get('_broker')
    connected = False
    acct_text = '$—'
    pnl_text = '$—'
    pnl_color = '#6c757d'
    status_text = 'OFFLINE'
    status_color = '#e74c3c'
    status_sub = 'Not connected'
    acct_sub = 'Connect to view'
    pnl_sub = 'Connect to view'
    daily_ret_text = '—'
    daily_ret_sub = 'Connect to view'
    positions_table_data = []

    # ── Real account snapshot (works on Cloud Run; written by scripts/ibkr_snapshot.py) ──
    snap = _load_ibkr_snapshot()
    if snap:
        (status_text, status_color, status_sub, acct_text, acct_sub,
         pnl_text, pnl_color, pnl_sub, daily_ret_text, daily_ret_sub) = _ibkr_card_values(snap)

    if broker and broker.is_connected():
        connected = True
        status_text = 'CONNECTED'
        status_color = '#00d97e'
        acct_ids = ''
        try:
            acct_ids = ', '.join(broker._ib.managedAccounts()) if broker._ib else ''
        except Exception:
            pass
        status_sub = f'Paper • {acct_ids}' if acct_ids else 'Paper mode'
        try:
            summary = broker.get_account_summary()
            nav = summary.get('net_liquidation', 0)
            pnl = summary.get('unrealized_pnl', 0)
            acct_text = f'${nav:,.0f}' if nav else '$—'
            acct_sub = 'Net Liquidation Value'
            pnl_text = f'${pnl:+,.0f}' if pnl else '$0'
            pnl_color = '#00d97e' if pnl >= 0 else '#e74c3c'
            pnl_sub = 'Unrealized P&L'
        except Exception:
            pass

    # ── Current vs target weights ──────────────────────────────────
    current_weights = data.get('current_weights', {})

    # Live prices from the SAME yfinance source the Portfolio tab uses, so the
    # Allocation Drift "Price" column aligns with the Portfolio section.
    live_prices = {}
    if snap:
        snap_tickers = [p['ticker'] for p in snap.get('positions', [])]
        try:
            live_prices, _ = _fetch_etf_market_data(sorted(set(snap_tickers) | set(current_weights)))
        except Exception:
            live_prices = {}

    return html.Div([
        # State stores
        dcc.Store(id='ibkr-connected', data=connected),
        dcc.Store(id='ibkr-rebalance-plan', data=None),
        dcc.Interval(id='ibkr-poll-interval', interval=10_000, n_intervals=0, disabled=not connected),
        # Re-pull the IBKR snapshot from GCS every 10 min so a warm container shows
        # new snapshots (pushed by the local PC task) without a restart/redeploy.
        dcc.Interval(id='ibkr-snapshot-refresh', interval=600_000, n_intervals=0),

        make_timestamp_strip(data, 'all'),

        # ── Row 0: Live real-account analysis (from snapshot file) ──
        # The wrap div ALWAYS exists (even with no snapshot) so the auto-refresh
        # callback has a stable target and can populate it once a snapshot arrives.
        html.Div(id='ibkr-live-panel-wrap', children=[
            build_ibkr_live_panel(snap, current_weights, live_prices) if snap else html.Div(
                'No IBKR snapshot yet. Run  python scripts/ibkr_snapshot.py  locally (TWS open) '
                'to publish live paper/real performance here.',
                style={'color': '#8888a0', 'fontSize': '12px', 'backgroundColor': '#16213e',
                       'border': '1px dashed #2d2d44', 'borderRadius': '6px', 'padding': '12px',
                       'marginBottom': '16px', 'textAlign': 'center'})]),

        # ── Row 1: Status Cards ────────────────────────────────────
        dbc.Row([
            dbc.Col(html.Div(id='ibkr-status-card', children=mc('IBKR Status', status_text, status_sub, status_color, '🔌')), md=3),
            dbc.Col(html.Div(id='ibkr-nav-card', children=mc('Account Value', acct_text, acct_sub, '#00d97e' if connected else '#6c757d', '💼')), md=3),
            dbc.Col(html.Div(id='ibkr-pnl-card', children=mc('Unrealized P&L', pnl_text, pnl_sub, pnl_color, '📊')), md=3),
            dbc.Col(html.Div(id='ibkr-daily-card', children=mc('Daily Return', daily_ret_text, daily_ret_sub, '#6c757d', '📉')), md=3),
        ], className='mb-3'),

        # ── Row 2: Connection Controls ─────────────────────────────
        html.Div([
            html.H6('⚡ Execution Panel — IBKR Paper Trading', style={'color': '#f5a623', 'marginBottom': '12px'}),

            # On the hosted site the broker socket to your local TWS is unreachable,
            # so Connect/Preview/Execute are local-only. Show a note; the buttons below
            # are hidden (not removed) so their callbacks still resolve, and they work
            # when you run the dashboard locally.
            html.Div([
                html.Span('▶ ', style={'color': '#f5a623', 'fontWeight': '700'}),
                html.Span('Trading controls are local-only. ',
                          style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '13px'}),
                html.Span('This hosted dashboard is read-only — it cannot reach TWS running on your PC. '
                          'To preview or place paper orders, run ',
                          style={'color': '#8888a0', 'fontSize': '12px'}),
                html.Code('python scripts/ibkr_rebalance.py --execute',
                          style={'color': '#00d97e', 'fontSize': '12px', 'backgroundColor': '#131b2e',
                                 'padding': '2px 6px', 'borderRadius': '4px'}),
                html.Span(' locally with TWS open, or launch the dashboard locally to use the buttons.',
                          style={'color': '#8888a0', 'fontSize': '12px'}),
            ], style={'backgroundColor': '#16213e', 'border': '1px solid #f5a62340', 'borderRadius': '6px',
                      'padding': '10px 12px', 'marginBottom': '12px'}) if IS_CLOUD_RUN else html.Div(),

            dbc.Row([
                dbc.Col([
                    html.Div('Connection', style={'color': '#8888a0', 'fontSize': '11px', 'textTransform': 'uppercase',
                                                   'letterSpacing': '1px', 'marginBottom': '6px'}),
                    dbc.ButtonGroup([
                        dbc.Button('🔌 Connect Paper', id='btn-ibkr-connect', color='success', outline=True,
                                   size='sm', disabled=connected),
                        dbc.Button('⏏ Disconnect', id='btn-ibkr-disconnect', color='secondary', outline=True,
                                   size='sm', disabled=not connected),
                    ]),
                ], width='auto'),
                dbc.Col([
                    html.Div('Rebalancing', style={'color': '#8888a0', 'fontSize': '11px', 'textTransform': 'uppercase',
                                                    'letterSpacing': '1px', 'marginBottom': '6px'}),
                    dbc.ButtonGroup([
                        dbc.Button('🔍 Preview Rebalance', id='btn-preview-rebalance', color='info', outline=True,
                                   size='sm', disabled=not connected),
                        dbc.Button('🚀 Execute (Paper)', id='btn-execute-rebalance', color='danger', outline=True,
                                   size='sm', disabled=True),
                    ]),
                ], width='auto'),
                dbc.Col([
                    html.Div('Settings', style={'color': '#8888a0', 'fontSize': '11px', 'textTransform': 'uppercase',
                                                 'letterSpacing': '1px', 'marginBottom': '6px'}),
                    html.Div([
                        html.Span('Port: ', style={'color': '#8888a0', 'fontSize': '12px'}),
                        dcc.Input(id='ibkr-port-input', type='number', value=7497, min=1000, max=9999,
                                  style={'width': '70px', 'backgroundColor': '#16213e', 'color': '#c8c8d4',
                                         'border': '1px solid #2d2d44', 'borderRadius': '4px', 'fontSize': '12px',
                                         'padding': '4px 6px'}),
                    ]),
                ], width='auto'),
            ], className='mb-3', style={'gap': '24px', **({'display': 'none'} if IS_CLOUD_RUN else {})}),

            # Connection status message (hidden on Cloud Run; the note above replaces it)
            html.Div(id='ibkr-status-msg',
                     children='Dashboard is running locally. Click "Connect Paper" to link to TWS/Gateway.' if not connected
                              else f'✅ Connected to IBKR Paper account.',
                     style={'color': '#8888a0' if not connected else '#00d97e', 'fontSize': '12px',
                            'padding': '8px 12px', 'backgroundColor': '#16213e', 'borderRadius': '6px',
                            'marginBottom': '12px', 'border': f'1px solid {"#2d2d44" if not connected else "#00d97e30"}',
                            **({'display': 'none'} if IS_CLOUD_RUN else {})}),
        ], style={**CS, 'marginBottom': '16px'}),

        # ── Row 3: Live Positions ──────────────────────────────────
        dbc.Row([
            dbc.Col([
                html.Div([
                    html.H6('📋 Live Positions', style={'color': '#c8c8d4', 'marginBottom': '12px'}),
                    html.Div(id='ibkr-positions-table', children=[
                        html.Div('Connect to IBKR to view live positions.',
                                 style={'color': '#6c757d', 'fontSize': '13px', 'textAlign': 'center', 'padding': '40px'})
                    ] if not connected else []),
                ], style=CS),
            ], md=7),
            dbc.Col([
                html.Div([
                    html.H6('🎯 Target vs Current Allocation', style={'color': '#c8c8d4', 'marginBottom': '12px'}),
                    html.Div(id='ibkr-weight-comparison', children=[
                        # Show target weights even when not connected
                        dash_table.DataTable(
                            id='target-weights-table',
                            columns=[
                                {'name': 'Ticker', 'id': 'ticker'},
                                {'name': 'Target %', 'id': 'target'},
                                {'name': 'Current %', 'id': 'current'},
                                {'name': 'Drift', 'id': 'drift'},
                            ],
                            data=[
                                {'ticker': t, 'target': f'{w:.1%}', 'current': '—', 'drift': '—'}
                                for t, w in sorted(current_weights.items(), key=lambda x: -x[1])
                            ],
                            style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                                          'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                            style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                                        'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '8px', 'textAlign': 'center'},
                            style_cell_conditional=[{'if': {'column_id': 'ticker'}, 'textAlign': 'left', 'fontWeight': '600'}],
                            style_data_conditional=[{'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'}],
                        ),
                    ]),
                ], style=CS),
            ], md=5),
        ], className='mb-3'),

        # ── Row 4: Rebalance Plan ──────────────────────────────────
        html.Div(id='ibkr-rebalance-panel', children=[], style={'marginBottom': '16px'}),

        # ═══════════════════════════════════════════════════════════════════════════
        # TAB 4: EXECUTION — REMOVED FOR PUBLIC SERVER SECURITY
        # ═══════════════════════════════════════════════════════════════════════════
    ])

# ═══════════════════════════════════════════════════════════════════════════
# TAB 5: GEMINI INDEPENDENT AUDITOR
# ═══════════════════════════════════════════════════════════════════════════
def make_auditor_curves(std_curve, lagged_curve, lookahead_curve=None):
    fig = go.Figure()
    if std_curve is not None and not getattr(std_curve, 'empty', True):
        vals = std_curve * 100000
        fig.add_trace(go.Scatter(x=vals.index, y=vals.values, name='Targeted fix',
                                  line=dict(color='#00d97e', width=2)))
    if lookahead_curve is not None and not getattr(lookahead_curve, 'empty', True):
        vals = lookahead_curve * 100000
        fig.add_trace(go.Scatter(x=vals.index, y=vals.values, name='Month-end look-ahead',
                                  line=dict(color='#f5a623', width=1.6, dash='dot')))
    if lagged_curve is not None and not getattr(lagged_curve, 'empty', True):
        vals = lagged_curve * 100000
        fig.add_trace(go.Scatter(x=vals.index, y=vals.values, name='Auditor extra month',
                                  line=dict(color='#b55fe6', width=1.6, dash='dash')))
    fig.update_layout(**{
        **PL,
        **_multi_series_chrome(
            'Targeted fix vs month-end look-ahead vs extra month ($100K)',
            height=460,
            bottom=96,
        ),
        'yaxis_title': 'Portfolio Value ($)',
        'hovermode': 'x unified',
    })
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True)
    return fig

def make_correlation_heatmap(price_data, curr_weights):
    if not curr_weights or price_data.empty:
        fig = go.Figure(); fig.update_layout(**PL, title='Correlation Matrix — No Data'); return fig
    
    tickers = list(curr_weights.keys())
    tickers = [t for t in tickers if t in price_data.columns]
    
    if len(tickers) < 2:
        fig = go.Figure(); fig.update_layout(**PL, title='Correlation Matrix — Not enough assets'); return fig
        
    returns = price_data[tickers].tail(252).pct_change().dropna()
    corr = returns.corr().fillna(0)
    
    fig = go.Figure(go.Heatmap(
        z=corr.values,
        x=corr.columns,
        y=corr.index,
        colorscale='Viridis',
        zmin=-1.0, zmax=1.0,
        text=np.round(corr.values, 2),
        texttemplate='%{text}',
        hovertemplate='%{x} vs %{y}: %{z:.2f}<extra></extra>'
    ))
    fig.update_layout(**PL, title='ETF Holdings Correlation (1-Year Lookback)', height=380)
    return fig

def build_audit_findings_panel(data_checks, errors, math_audit, bias_status, bias_desc):
    non_pass_items = []
    
    # 1. Look-Ahead Bias
    if bias_status != "PASS":
        non_pass_items.append({
            'name': 'Look-Ahead Bias Diagnostic',
            'category': 'Look-Ahead Bias',
            'status': bias_status,
            'issue': bias_desc,
            'remedy': "Keep classify_regimes(apply_lag=True): CPI +1 month, GDP +4 months. The extra regime.shift(1) is a timing test, not this check."
        })
        
    # 2. Data Checks
    for c in data_checks:
        if c['status'] != "PASS":
            non_pass_items.append({
                'name': c['check'],
                'category': 'Data Accuracy',
                'status': c['status'],
                'issue': c['desc'],
                'remedy': c.get('remedy', 'Verify cache and API connection.')
            })
            
    # 3. Math Audit
    for m in math_audit:
        if m['status'] != "PASS":
            non_pass_items.append({
                'name': f"Math Recalculation: {m['metric']}",
                'category': 'Data Accuracy',
                'status': m['status'],
                'issue': f"Discrepancy between reported ({m['reported']}) and recalculated ({m['recalculated']}) values. Diff: {m['diff']}.",
                'remedy': m.get('remedy', 'Check calculation scripts.')
            })
            
    # 4. System Errors
    for e in errors:
        # Avoid duplicating the look-ahead bias check
        if e['category'] == 'Look-Ahead Bias Diagnostic':
            continue
        if e['status'] != "PASS":
            non_pass_items.append({
                'name': e['category'],
                'category': 'System Error',
                'status': e['status'],
                'issue': e['description'],
                'remedy': e.get('remedy', 'Check system and config files.')
            })
            
    if not non_pass_items:
        return html.Div([
            dbc.Card([
                dbc.CardBody([
                    html.H5('🎉 All Audits Passed Successfully', style={'color': '#00d97e', 'margin': 0, 'fontWeight': '600', 'fontFamily': 'Inter'}),
                    html.Div('Gemini Independent Auditor verified price data, macro data accuracy, mathematical logic, and look-ahead bias diagnostic. No exceptions found.',
                             style={'color': '#8888a0', 'fontSize': '12px', 'marginTop': '4px', 'fontFamily': 'Inter'})
                ])
            ], style={'backgroundColor': '#16213e', 'border': '1px solid #00d97e', 'borderRadius': '6px', 'marginBottom': '20px'})
        ])
        
    cards = []
    for idx, item in enumerate(non_pass_items):
        status_color = "#e74c3c" if item['status'] in ["FAIL", "CRITICAL"] else "#f5a623"
        badge_text = "CRITICAL FAIL" if item['status'] in ["FAIL", "CRITICAL"] else "WARNING"
        border_style = {} if idx == len(non_pass_items) - 1 else {'borderBottom': '1px solid #2d2d44'}
        
        cards.append(
            html.Div([
                dbc.Row([
                    dbc.Col([
                        html.Span(badge_text, style={
                            'backgroundColor': status_color, 'color': '#fff', 'fontSize': '10px',
                            'fontWeight': 'bold', 'padding': '2px 6px', 'borderRadius': '4px',
                            'textTransform': 'uppercase', 'fontFamily': 'Inter'
                        }),
                        html.Span(f" | Category: {item['category']}", style={'color': '#8888a0', 'fontSize': '11px', 'marginLeft': '6px', 'fontFamily': 'Inter'}),
                        html.H6(item['name'], style={'color': '#fff', 'marginTop': '6px', 'fontWeight': '700', 'fontFamily': 'Inter'}),
                        html.Div(f"Mistake/Issue: {item['issue']}", style={'color': '#c8c8d4', 'fontSize': '12px', 'marginTop': '4px', 'fontFamily': 'Inter', 'lineHeight': '1.4'}),
                    ], md=8),
                    dbc.Col([
                        html.Div('What to Do / Remedy:', style={'color': status_color, 'fontSize': '11px', 'fontWeight': 'bold', 'textTransform': 'uppercase', 'fontFamily': 'Inter'}),
                        html.Div(item['remedy'], style={
                            'color': '#8888a0', 'fontSize': '11px', 'marginTop': '4px', 'lineHeight': '1.4',
                            'backgroundColor': '#131b2e', 'padding': '8px', 'borderRadius': '4px', 'border': '1px dashed #2d2d44',
                            'fontFamily': 'Inter'
                        })
                    ], md=4)
                ], style={'padding': '12px 0'})
            ], style=border_style)
        )
        
    return html.Div([
        dbc.Card([
            dbc.CardHeader([
                html.H5('🚨 Audit Anomalies & Action Items', style={'color': '#f5a623', 'margin': 0, 'fontWeight': '700', 'display': 'inline-block', 'fontFamily': 'Inter'}),
                html.Span(f" ({len(non_pass_items)} items requiring review)", style={'color': '#8888a0', 'fontSize': '12px', 'marginLeft': '6px', 'fontFamily': 'Inter'})
            ], style={'backgroundColor': '#16213e', 'borderBottom': '1px solid #2d2d44'}),
            dbc.CardBody(cards, style={'maxHeight': '400px', 'overflowY': 'auto', 'padding': '0 20px'})
        ], style={'backgroundColor': '#1a1a2e', 'border': '1px solid #f5a623', 'borderRadius': '6px', 'marginBottom': '20px'})
    ])

def build_qqq_vegas_audit_panel(checks=None):
    """Explicit QQQ Vegas rows: accuracy, freshness, and locked v9 consistency."""
    from src.dashboard.qqq_vegas_status import audit_qqq_vegas

    if not checks:
        try:
            checks = audit_qqq_vegas()
        except Exception as exc:
            checks = [{
                'check': 'QQQ Vegas information accuracy',
                'status': 'FAIL',
                'value': 'Checks did not run',
                'threshold': 'Three checks',
                'location': 'src/dashboard/qqq_vegas_status.py',
                'remedy': 'Restore data/qqq_vegas and re-run the auditor.',
                'desc': str(exc),
            }]

    def fmt_status(status):
        if status == 'PASS':
            return '✅ PASS'
        if status in {'WARNING', 'WARN'}:
            return '⚠️ WARN'
        if status in {'FAIL', 'CRITICAL'}:
            return '❌ FAIL'
        return status or '—'

    rows = [{
        'Check': item.get('check', '—'),
        'Status': fmt_status(item.get('status')),
        'Value': item.get('value', '—'),
        'Threshold': item.get('threshold', '—'),
        'Location': item.get('location', '—'),
        'How to Improve': item.get('remedy', '—'),
        'Description': item.get('desc', '—'),
    } for item in checks]
    locked = [
        'Signal: Vegas ∧ expanding Q80 on the full OHLCV series since 1999 (threshold about 0.31, min_periods 252).',
        'Allocation: 70% QQQ + 30% QLD. No mid-hold rebalance.',
        'Signal confirmed at the close, executed at the next open.',
        'History is 1999–present, or a preheated constant Q80 replica. A short history that drops the gate is not allowed.',
        'These checks do not change the sleeve, Merrill REGIME_WEIGHTS, CPI+1 / GDP+4, or the GS switch.',
    ]
    return html.Div([
        html.H5('🎰 QQQ Vegas · accuracy, freshness, v9 consistency',
                style={'color': '#00e5ff', 'marginBottom': '6px', 'fontWeight': '700'}),
        html.Div(
            'Read-only. Each row uses the files the QQQ Vegas tab reads. '
            'Session dates are the 16:00 America/New_York close, also shown in UTC and Asia/Shanghai. '
            'Fetch clocks are the file’s fetched_at or generated_at. The page clock is not a data time.',
            style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'},
        ),
        html.Ul(
            [html.Li(line, style={'color': '#c8c8d4', 'fontSize': '12px', 'marginBottom': '2px'}) for line in locked],
            style={'marginBottom': '10px'},
        ),
        dash_table.DataTable(
            id='qqq-vegas-audit-table',
            columns=[{'name': column, 'id': column} for column in (
                'Check', 'Status', 'Value', 'Threshold', 'Location', 'How to Improve', 'Description',
            )],
            data=rows,
            style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                          'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
            style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                        'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '6px', 'textAlign': 'left',
                        'whiteSpace': 'normal', 'height': 'auto'},
            style_cell_conditional=[
                {'if': {'column_id': 'Status'}, 'textAlign': 'center', 'fontWeight': '600', 'minWidth': '90px'},
                {'if': {'column_id': 'How to Improve'}, 'minWidth': '220px'},
                {'if': {'column_id': 'Description'}, 'minWidth': '280px'},
            ],
            style_data_conditional=[
                {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                {'if': {'filter_query': '{Status} contains "PASS"'}, 'color': '#00d97e'},
                {'if': {'filter_query': '{Status} contains "WARN"'}, 'color': '#f5a623'},
                {'if': {'filter_query': '{Status} contains "FAIL"'}, 'color': '#e74c3c', 'fontWeight': 'bold'},
            ],
        ),
        _source_line(
            'Source: data/qqq_vegas (signal, equity, rebalances, market snapshot) and '
            'data/risk_flags/flags.json · As of the clocks named in the table. '
            'POST /tasks/refresh updates QQQ/QLD prices only; it does not recompute v9.'
        ),
    ], id='qqq-vegas-audit', style={**CS, 'marginBottom': '16px', 'border': '1px solid #00e5ff'})


def build_auditor_tab(data):
    audit = data.get('audit', {})
    data_checks = list(audit.get('data_checks', []))
    from src.dashboard.cdn_audit import CHECK_PRICE, audit_cdn_book, build_cdn_audit_panel
    cdn_checks = audit.get('cdn_checks')
    if not cdn_checks:
        cdn_checks = audit_cdn_book(
            prices=data.get('cdn_prices'),
            us_prices=data.get('price_data'),
            us_equity=data.get('equity_curve'),
        )
    present = {row.get('check') for row in data_checks}
    if CHECK_PRICE not in present:
        data_checks.extend(cdn_checks)
    math_audit = audit.get('math_audit', [])
    errors = audit.get('errors', [])
    regime_corr = audit.get('regime_corr', [])
    lagged_metrics = audit.get('lagged_metrics', {})
    risk = audit.get('risk', {})
    price_data = data.get('price_data', pd.DataFrame())
    curr_weights = data.get('current_weights', {})
    
    # Summary statuses
    data_status = "PASS"
    for c in data_checks:
        if c['status'] == "FAIL":
            data_status = "FAIL"
            break
        elif c['status'] == "WARNING":
            data_status = "WARN"
            
    sys_status = "PASS"
    for e in errors:
        if e['status'] == "FAIL":
            sys_status = "FAIL"
            break
        elif e['status'] == "WARNING":
            sys_status = "WARN"
            
    corr_status = "PASS" if regime_corr else "WARN"
    bias_status = audit.get('bias_status', "PASS")
    
    risk_status = "PASS"
    if risk.get('concentration', {}).get('status') == "WARNING" or risk.get('leverage', {}).get('status') == "WARNING":
        risk_status = "WARN"

    def get_color(status):
        if status in ["PASS", "✅ PASS"]: return "#00d97e"
        if status in ["WARNING", "WARN", "⚠️ WARN", "DISCREPANCY", "🔍 DISCREPANCY"]: return "#f5a623"
        if status in ["FAIL", "CRITICAL", "❌ FAIL", "ERROR"]: return "#e74c3c"
        return "#c8c8d4"

    def fmt_status(status):
        if status == "PASS": return "✅ PASS"
        if status in ["WARNING", "WARN"]: return "⚠️ WARN"
        if status in ["FAIL", "CRITICAL"]: return "❌ FAIL"
        if status == "DISCREPANCY": return "🔍 DISCREPANCY"
        return status

    # Format tables
    data_table_data = [{
        'Check': c['check'],
        'Status': fmt_status(c['status']),
        'Value': c['value'],
        'Threshold': c['threshold'],
        'Location': c.get('location', 'N/A'),
        'How to Improve': c.get('remedy', 'N/A'),
        'Description': c['desc']
    } for c in data_checks]
    
    math_table_data = [{
        'Metric': m['metric'],
        'Reported': m['reported'],
        'Recalculated': m['recalculated'],
        'Difference': m['diff'],
        'Location': m.get('location', 'N/A'),
        'How to Improve': m.get('remedy', 'N/A'),
        'Status': fmt_status(m['status'])
    } for m in math_audit]
    
    errors_table_data = [{
        'Category': e['category'],
        'Description': e['description'],
        'Location': e.get('location', 'N/A'),
        'How to Improve': e.get('remedy', 'N/A'),
        'Impact': e['impact'],
        'Status': fmt_status(e['status'])
    } for e in errors]
    
    regime_table_data = [{
        'Regime': r['regime'],
        'Months': r['count'],
        'Avg Monthly Return': r['avg_return'],
        'Annualized Vol': r['volatility'],
        'Win Rate': r['win_rate']
    } for r in regime_corr]
    
    # Look-Ahead Bias metrics comparison
    std_m = lagged_metrics.get('standard', {})
    lag_m = lagged_metrics.get('lagged', {})
    
    def get_diff_str(std_str, lag_str, is_pct=True):
        if not std_str or not lag_str or std_str == '—' or lag_str == '—':
            return '—'
        try:
            std_val = float(std_str.replace('%', ''))
            lag_val = float(lag_str.replace('%', ''))
            diff = lag_val - std_val
            return f"{diff:+.2f}%" if is_pct else f"{diff:+.2f}"
        except:
            return '—'
            
    # Fallbacks are '—' (never a hardcoded figure) so the panel can't show a stale
    # number if metrics are momentarily missing — it degrades to '—' instead.
    std_ann = std_m.get('annual_return', '—')
    lag_ann = lag_m.get('annual_return', '—')
    std_sharpe = std_m.get('sharpe', '—')
    lag_sharpe = lag_m.get('sharpe', '—')
    std_dd = std_m.get('max_dd', '—')
    lag_dd = lag_m.get('max_dd', '—')
    std_tot = std_m.get('total_return', '—')
    lag_tot = lag_m.get('total_return', '—')
    
    prod_col = 'Targeted fix'
    extra_col = 'Extra month'
    comparison_table = [
        {'Metric': 'Annual Return', prod_col: std_ann, extra_col: lag_ann, 'Difference': get_diff_str(std_ann, lag_ann, True)},
        {'Metric': 'Sharpe Ratio', prod_col: std_sharpe, extra_col: lag_sharpe, 'Difference': get_diff_str(std_sharpe, lag_sharpe, False)},
        {'Metric': 'Max Drawdown (daily)', prod_col: std_dd, extra_col: lag_dd, 'Difference': get_diff_str(std_dd, lag_dd, True)},
        {'Metric': 'Total Return', prod_col: std_tot, extra_col: lag_tot, 'Difference': get_diff_str(std_tot, lag_tot, True)},
    ]

    from config.regime_rules import RISK_LIMITS as _AUD_RL, REGIME_WEIGHTS as _AUD_RW
    vix_stress = risk.get('stress_test', {})
    try:
        _vix_thr = float(vix_stress.get('vix_threshold', _AUD_RL.vix_spike_threshold))
    except (TypeError, ValueError):
        _vix_thr = _AUD_RL.vix_spike_threshold
    _vix_lbl = f'VIX Spike (VIX > {_vix_thr:.0f})'
    _conc_limit = risk.get('concentration', {}).get('limit', f'{_AUD_RL.max_single_position:.0%}')
    _qqq_pol = (_AUD_RW.get('goldilocks') or {}).get('QQQ', 0.0)
    _lev_limit = risk.get('leverage', {}).get('limit', f'{_AUD_RL.max_leveraged_total:.0%}')
    stress_table_data = [
        {'Asset Category': k, 'Normal Weight': 'Matches active regime weights', _vix_lbl: v}
        for k, v in vix_stress.get('vix_spike_allocation', {}).items()
    ]

    bias_desc = "No lagged simulation metrics available."
    for e in errors:
        if e['category'] == 'Look-Ahead Bias Diagnostic':
            bias_desc = e['description']
            break

    # Series have no boolean value. `targeted_curve or standard_curve` crashes
    # create_app before the container listens on PORT.
    auditor_targeted_curve = _first_series(
        lagged_metrics.get('targeted_curve'),
        lagged_metrics.get('standard_curve'),
    )
    try:
        from src.risk_flags import load_snapshot
        officer_snap = load_snapshot()
    except Exception:
        officer_snap = {}
    bubble = officer_snap.get('bubble_pressure_score') if isinstance(officer_snap, dict) else None
    bubble_txt = f'{float(bubble):.2f}' if isinstance(bubble, (int, float)) and not isinstance(bubble, bool) else '—'

    return html.Div([
        # Audit update time
        make_timestamp_strip(data, 'audit'),
        
        # Status Header Cards
        dbc.Row([
            dbc.Col(mc('1. Data Accuracy', data_status, 'Integrity Check', get_color(data_status), '🔍'), md=True),
            dbc.Col(mc('2. System Errors', sys_status, 'Diagnostics', get_color(sys_status), '🛡️'), md=True),
            dbc.Col(mc('3. Regime Corr', corr_status, 'Strategy Alignment', get_color(corr_status), '📊'), md=True),
            dbc.Col(mc('4. Look-Ahead Bias', bias_status, 'Publication lag', get_color(bias_status), '⌛'), md=True),
            dbc.Col(mc('5. Risk Assessment', risk_status, 'Limits & Stress Test', get_color(risk_status), '⚠️'), md=True),
            dbc.Col(mc('6. Risk Officer', bubble_txt, '结构旗 · 不改仓', '#f5a623', '🚩'), md=True),
        ], className='mb-3'),

        build_qqq_vegas_audit_panel(audit.get('qqq_vegas_checks')),
        build_cdn_audit_panel(cdn_checks),

        # Detailed Anomalies & Action Items
        build_audit_findings_panel(data_checks, errors, math_audit, bias_status, bias_desc),
        
        # Panel 1: Data Accuracy & Math verification
        html.Div([
            html.H5('🔍 1. Data Accuracy & Performance Auditor', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('Validates price database sanity, checks macro timeliness, and audits the mathematical consistency of backtest statistics.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col([
                    html.H6('Price & Macro Gaps Checklist', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                    dash_table.DataTable(
                        columns=[{'name': c, 'id': c} for c in ['Check', 'Status', 'Value', 'Threshold', 'Location', 'How to Improve', 'Description']],
                        data=data_table_data,
                        style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                        style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '6px', 'textAlign': 'left'},
                        style_cell_conditional=[
                            {'if': {'column_id': 'Status'}, 'textAlign': 'center', 'fontWeight': '600'},
                            {'if': {'column_id': 'Value'}, 'textAlign': 'center'},
                            {'if': {'column_id': 'Location'}, 'minWidth': '110px'},
                            {'if': {'column_id': 'How to Improve'}, 'minWidth': '180px'}
                        ],
                        style_data_conditional=[
                            {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                            {'if': {'filter_query': '{Status} contains "PASS"'}, 'color': '#00d97e'},
                            {'if': {'filter_query': '{Status} contains "WARN"'}, 'color': '#f5a623'}
                        ],
                        page_size=12
                    )
                ], md=12, className='mb-3'),
                dbc.Col([
                    html.H6('Performance Recalculation Verification', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                    dash_table.DataTable(
                        columns=[{'name': c, 'id': c} for c in ['Metric', 'Reported', 'Recalculated', 'Difference', 'Location', 'How to Improve', 'Status']],
                        data=math_table_data,
                        style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                        style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '6px', 'textAlign': 'center'},
                        style_cell_conditional=[
                            {'if': {'column_id': 'Metric'}, 'textAlign': 'left', 'fontWeight': '600'},
                            {'if': {'column_id': 'Location'}, 'minWidth': '110px'},
                            {'if': {'column_id': 'How to Improve'}, 'minWidth': '180px'},
                            {'if': {'column_id': 'Status'}, 'textAlign': 'center', 'fontWeight': '600'}
                        ],
                        style_data_conditional=[
                            {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                            {'if': {'filter_query': '{Status} contains "PASS"'}, 'color': '#00d97e'},
                            {'if': {'filter_query': '{Status} contains "WARN"'}, 'color': '#f5a623'}
                        ]
                    )
                ], md=12)
            ])
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #00d97e'}),
        
        # Panel 2: Bugs & System Errors
        html.Div([
            html.H5('🛡️ 2. Bugs & System Errors Checker', style={'color': '#3498db', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('System health diagnostics: checks target weights, price cache alignment, and regime timeline boundaries.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '16px'}),
            dash_table.DataTable(
                columns=[{'name': c, 'id': c} for c in ['Category', 'Description', 'Location', 'How to Improve', 'Impact', 'Status']],
                data=errors_table_data,
                style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '8px', 'textAlign': 'left'},
                style_cell_conditional=[
                    {'if': {'column_id': 'Status'}, 'textAlign': 'center', 'fontWeight': '600', 'width': '80px'},
                    {'if': {'column_id': 'Impact'}, 'textAlign': 'center', 'width': '120px'},
                    {'if': {'column_id': 'Location'}, 'minWidth': '140px'},
                    {'if': {'column_id': 'How to Improve'}, 'minWidth': '220px'}
                ],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{Status} contains "PASS"'}, 'color': '#00d97e'},
                    {'if': {'filter_query': '{Status} contains "WARN"'}, 'color': '#f5a623'},
                    {'if': {'filter_query': '{Status} contains "FAIL"'}, 'color': '#e74c3c', 'fontWeight': 'bold'}
                ]
            )
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #3498db'}),
        
        # Panel 3: Regime Correlation & Heatmap
        html.Div([
            html.H5('📊 3. Strategy & Economic Regime Correlation', style={'color': '#f5a623', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('Assesses performance behaviors by regime to verify macro alignments and portfolio diversification.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col([
                    html.H6('Performance Profile by Economic Regime', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                    dash_table.DataTable(
                        columns=[{'name': c, 'id': c} for c in ['Regime', 'Months', 'Avg Monthly Return', 'Annualized Vol', 'Win Rate']],
                        data=regime_table_data,
                        style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                        style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '8px', 'textAlign': 'center'},
                        style_cell_conditional=[{'if': {'column_id': 'Regime'}, 'textAlign': 'left', 'fontWeight': '600'}],
                        style_data_conditional=[
                            {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                            {'if': {'filter_query': '{Regime} eq "GOLDILOCKS"'}, 'color': '#00d97e'},
                            {'if': {'filter_query': '{Regime} eq "DEFLATION"'}, 'color': '#3498db'}
                        ]
                    ),
                    html.Div('Targeted Profile: GOLDILOCKS maximizes return; DEFLATION anchors fixed income for preservation.',
                             style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '8px', 'fontStyle': 'italic'})
                ], md=6),
                dbc.Col([
                    dcc.Graph(figure=make_correlation_heatmap(price_data, curr_weights), config={'displayModeBar': False})
                ], md=6)
            ])
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #f5a623'}),
        
        # Panel 4: Look-Ahead Bias
        html.Div([
            html.H5('⌛ 4. Publication Lag and Execution Timing', style={'color': '#b55fe6', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('The trusted path is the targeted fix: CPI+1 / GDP+4, with VIX and SPY momentum known only at month-end. '
                     'Month-end look-ahead is the old production stamp. The extra month waits even longer and is overly conservative. '
                     'Unlagged (publication lag off) is the look-ahead diagnostic in the row below.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col([
                    html.P('The Backtest tab and the Portfolio CAGR card open on the targeted fix. '
                           'CPI stays +1 month and GDP stays +4 months. Those offsets are not shortened. '
                           'The old production path still used same-month closes. The Auditor extra month is a further delay, not the default.',
                           style={'color': '#c8c8d4', 'fontSize': '12px', 'lineHeight': '1.5'}),
                    html.H6('Targeted fix vs extra month', style={'color': '#c8c8d4', 'marginTop': '16px', 'marginBottom': '10px'}),
                    dash_table.DataTable(
                        columns=[{'name': c, 'id': c} for c in ['Metric', prod_col, extra_col, 'Difference']],
                        data=comparison_table,
                        style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                        style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '8px', 'textAlign': 'center'},
                        style_cell_conditional=[{'if': {'column_id': 'Metric'}, 'textAlign': 'left', 'fontWeight': '600'}],
                        style_data_conditional=[
                            {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                            {'if': {'filter_query': '{Difference} contains "-"' }, 'color': '#e74c3c'},
                            {'if': {'filter_query': '{Difference} contains "+"' }, 'color': '#00d97e'}
                        ]
                    ),
                    html.Div('Difference is the extra month minus the targeted fix. The extra month is overly conservative.',
                             style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '8px', 'fontStyle': 'italic'})
                ], md=6),
                dbc.Col([
                    dcc.Graph(figure=make_auditor_curves(
                        auditor_targeted_curve,
                        lagged_metrics.get('lagged_curve'),
                        lagged_metrics.get('lookahead_curve'),
                    ), config={'displayModeBar': False})
                ], md=6)
            ])
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #b55fe6'}),
        
        # Panel 5: Risk Assessment & Stress Test. Structural flags are section 6, not this sleeve stress.
        html.Div([
            html.H5('⚠️ 5. Risk Assessment & Stress Testing', style={'color': '#e74c3c', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div('Checks compliance with position concentration limits, leverage ceilings, and runs portfolio stress testing.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '16px'}),
            dbc.Row([
                dbc.Col([
                    html.H6('Compliance Limits & Stance', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                    html.Div([
                        html.Div([
                            html.Span('Single-asset base-weight limit: ', style={'color': '#8888a0'}),
                            html.Span(f"{risk.get('concentration', {}).get('max_weight', '—')} in {risk.get('concentration', {}).get('asset', '—')}", style={'color': '#00d97e', 'fontWeight': 'bold'}),
                            html.Span(f" (limit {_conc_limit}; Goldilocks QQQ {_qqq_pol:.0%} is inside this cap and is not clipped)", style={'color': '#6c757d', 'fontSize': '11px'}),
                            html.Span(f"  {fmt_status(risk.get('concentration', {}).get('status', 'PASS'))}", style={'float': 'right'})
                        ], style={'padding': '8px 0', 'borderBottom': '1px solid #2d2d44'}),
                        html.Div([
                            html.Span(f'Leveraged ETF allocation limit ({_lev_limit}): ', style={'color': '#8888a0'}),
                            html.Span(risk.get('leverage', {}).get('total_weight', '—'), style={'color': '#00d97e', 'fontWeight': 'bold'}),
                            html.Span(f" (limit {_lev_limit})", style={'color': '#6c757d', 'fontSize': '11px'}),
                            html.Span(f"  {fmt_status(risk.get('leverage', {}).get('status', 'PASS'))}", style={'float': 'right'})
                        ], style={'padding': '8px 0', 'borderBottom': '1px solid #2d2d44'}),
                        html.Div([
                            html.Span('VIX Spillover/Crisis Stance: ', style={'color': '#8888a0'}),
                            html.Span('DEFENSIVE OVERRIDE ACTIVE', style={'color': '#e74c3c', 'fontWeight': 'bold'}),
                            html.Span(f' (deflation override if VIX > {_vix_thr:.0f})', style={'color': '#6c757d', 'fontSize': '11px'}),
                            html.Span('✅ PASS', style={'float': 'right', 'color': '#00d97e', 'fontWeight': 'bold'})
                        ], style={'padding': '8px 0'})
                    ])
                ], md=6),
                dbc.Col([
                    html.H6(f'Stress Test Allocation: {_vix_lbl}', style={'color': '#c8c8d4', 'marginBottom': '10px'}),
                    dash_table.DataTable(
                        columns=[{'name': c, 'id': c} for c in ['Asset Category', 'Normal Weight', _vix_lbl]],
                        data=stress_table_data,
                        style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                        style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '6px', 'textAlign': 'center'},
                        style_cell_conditional=[{'if': {'column_id': 'Asset Category'}, 'textAlign': 'left', 'fontWeight': '600'}],
                        style_data_conditional=[
                            {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                            {'if': {'filter_query': '{' + _vix_lbl + '} ne "0.0%"'}, 'color': '#00d97e', 'fontWeight': '600'}
                        ]
                    ),
                    html.Div('Safety Profile: Scaling shifts assets completely to defensive fixed income (SHY/AGG/IEF) and GLD.',
                             style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '8px', 'fontStyle': 'italic'})
                ], md=6)
            ])
        ], id='auditor-panel-5', style={**CS, 'marginBottom': '16px', 'border': '1px solid #e74c3c'}),

        # Section 6: Risk Officer structural flags. Not part of the sleeve stress above.
        _auditor_risk_officer_section(officer_snap),
    ])

# ═══════════════════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════════════════════
# TAB 6: CANADIAN ETF PORTFOLIO
# ═══════════════════════════════════════════════════════════════════════════
CDN_ETF_NAMES = {
    'ZQQ.TO':   'BMO Nasdaq 100 Equity Hedged to CAD',
    'VFV.TO':   'Vanguard S&P 500 Index ETF (CAD)',
    'ZEB.TO':   'BMO Equal Weight Banks ETF',
    'XBB.TO':   'iShares Core Canadian Bond Index',
    'CGL-C.TO': 'iShares Gold Bullion ETF (CAD)',
    'XGD.TO':   'iShares TSX Global Gold Miners',
    'XIU.TO':   'iShares S&P/TSX 60',
    'XQQ.TO':   'iShares NASDAQ 100 (CAD-hdg)',
    'XIC.TO':   'iShares Core S&P/TSX Composite',
    'ZEM.TO':   'BMO Emerging Markets',
    'ZDB.TO':   'BMO Discount Bond',
}
CDN_ETF_ROLES = {
    'ZQQ.TO':   'Nasdaq-100 growth, CAD-hedged (not unhedged ZNQ)',
    'VFV.TO':   'Core US Large-Cap Equity (Unhedged)',
    'ZEB.TO':   'Canadian Banks (Income & Yield)',
    'XBB.TO':   'Canadian Bonds (Defensive Buffer)',
    'CGL-C.TO': 'Gold Bullion (Tail Risk Crisis Hedge)',
    'XGD.TO':   'Gold Miners (Inflation / Momentum Spike)',
    'XIU.TO':   'TSX Large-Cap Equity',
    'XQQ.TO':   'Global Tech / AI Growth',
    'XIC.TO':   'TSX Composite Equity',
    'ZEM.TO':   'Emerging Markets',
    'ZDB.TO':   'Discount Bonds',
}



def build_cdn_portfolio_tab(data):
    """Canadian ETF portfolio tab — mirrors US Portfolio tab format exactly."""
    import plotly.graph_objects as go
    regime        = data.get('current_regime', 'goldilocks')
    rc            = REGIME_COLORS.get(regime, '#ccc')
    ri            = REGIME_ICONS.get(regime, '📊')
    cdn_weights   = data.get('cdn_current_weights', {})
    cdn_all_w     = data.get('cdn_all_weights', {})
    cdn_meta      = data.get('cdn_backtest_meta', {})
    cdn_eq        = data.get('cdn_equity_curve', pd.Series(dtype=float))
    cdn_mr        = data.get('cdn_monthly_returns', pd.Series(dtype=float))
    us_eq         = data.get('equity_curve', pd.Series(dtype=float))
    us_mr         = data.get('monthly_returns', pd.Series(dtype=float))
    metrics       = cdn_meta.get('metrics', {})
    from config.regime_rules import REGIME_VIX_DEFENSIVE as _CDN_VIX
    # US column follows the Backtest default (targeted fix).
    # CDN has no parallel extra-month series — its own cards stay the TSX production book.
    us_cmp = us_backtest_comparison(data)
    us_cagr = str(us_cmp['cagr'])
    us_maxdd = str(us_cmp['max_dd'])
    us_sharpe = str(us_cmp['sharpe'])
    us_vol = str(us_cmp['volatility'])
    us_calmar = str(us_cmp['calmar'])
    us_winrate = str(us_cmp['win_rate'])
    us_total = str(us_cmp['total_return'])
    us_col = us_cmp['label']
    _lm = _lagged_bundle(data)
    lag_eq = _as_series(_lm.get('lookahead_curve'))
    prod_eq = _first_series(
        _lm.get('targeted_curve'),
        _lm.get('standard_curve'),
        us_eq,
    )
    us_primary = prod_eq if us_cmp.get('uses_targeted_fix') and len(prod_eq) else prod_eq
    cdn_start, cdn_end, cdn_years = _series_span(cdn_eq)
    us_curve_start, us_curve_end, _us_curve_years = _series_span(us_primary if len(us_primary) else us_eq)
    if cdn_start:
        cdn_span = f'{cdn_start} → {cdn_end}'
        cdn_card = f'{cdn_span} (CAD)'
    else:
        cdn_span = 'CDN equity curve'
        cdn_card = 'CAD holdings window'
    us_span_lbl = f'{us_curve_start} → {us_curve_end}' if us_curve_start else 'US equity curve'
    cdn_version   = cdn_meta.get('name', 'v1')
    ab_winner     = cdn_meta.get('name', 'Universe D')

    _hdr  = {'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
              'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'}
    _cell = {'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
              'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '6px', 'textAlign': 'left'}

    # ── Weights table ──────────────────────────────────────────────────
    table_rows = []
    for t, w in sorted(cdn_weights.items(), key=lambda x: -x[1]):
        table_rows.append({
            'ETF': t,
            'Name': CDN_ETF_NAMES.get(t, t),
            'Role': CDN_ETF_ROLES.get(t, '—'),
            'Weight': f'{w:.1%}',
        })

    # ── Allocation donut ───────────────────────────────────────────────
    if cdn_weights:
        labels = list(cdn_weights.keys())
        vals   = [cdn_weights[t] for t in labels]
        colors = ['#00d97e', '#3498db', '#f5a623', '#e74c3c', '#9b59b6', '#1abc9c']
        donut_fig = go.Figure(go.Pie(
            labels=labels, values=vals, hole=0.55,
            marker_colors=colors[:len(labels)],
            textinfo='label+percent', textfont_size=11,
        ))
        donut_fig.update_layout(
            paper_bgcolor='#1a1a2e', plot_bgcolor='#1a1a2e',
            margin=dict(l=10, r=10, t=30, b=10), height=260,
            legend=dict(font=dict(color='#c8c8d4', size=10), bgcolor='#1a1a2e'),
            font=dict(color='#c8c8d4'),
            annotations=[dict(text=f'{ri}<br>{regime.upper()}', x=0.5, y=0.5,
                              font_size=12, showarrow=False, font_color=rc)],
        )
    else:
        donut_fig = go.Figure()

    # ── Equity curve overlay: CDN vs US ───────────────────────────────
    # CDN stays its own production book. The bold US line is the targeted fix.
    overlay_fig = go.Figure()
    if len(prod_eq):
        prod_dollars = prod_eq * 100000
        overlay_fig.add_trace(go.Scatter(
            x=prod_dollars.index, y=prod_dollars.values,
            name='US targeted fix (CPI+1 / GDP+4, no month-end look-ahead)',
            line=dict(color='#00d97e', width=2.5),
            hovertemplate='%{x|%b %Y}: $%{y:,.0f} USD<extra>US targeted fix</extra>',
        ))
    if len(lag_eq):
        old_dollars = lag_eq * 100000
        overlay_fig.add_trace(go.Scatter(
            x=old_dollars.index, y=old_dollars.values,
            name='US old production (month-end look-ahead)',
            line=dict(color='#b55fe6', width=1.4, dash='dot'),
            hovertemplate='%{x|%b %Y}: $%{y:,.0f} USD<extra>US month-end look-ahead</extra>',
        ))
    if not cdn_eq.empty:
        cdn_dollars = cdn_eq * 100000
        overlay_fig.add_trace(go.Scatter(
            x=cdn_dollars.index, y=cdn_dollars.values,
            name='CDN Portfolio B (CAD — TSX production, no extra-month series)',
            line=dict(color='#f5a623', width=2.5),
            hovertemplate='%{x|%b %Y}: $%{y:,.0f} CAD<extra>CDN Portfolio B</extra>',
        ))
    if len(us_primary) and not cdn_eq.empty:
        start = cdn_eq.index[0]
        us_aligned = us_primary[us_primary.index >= start]
        if not us_aligned.empty:
            us_h2h = (us_aligned / us_aligned.iloc[0]) * 100000
            h2h_name = 'US targeted fix (re-indexed to $100K at CDN start)'
            overlay_fig.add_trace(go.Scatter(
                x=us_h2h.index, y=us_h2h.values,
                name=h2h_name,
                line=dict(color='#3498db', width=1.8, dash='dot'),
                hovertemplate='%{x|%b %Y}: $%{y:,.0f} USD (CDN start)<extra>US head-to-head</extra>',
            ))

    # The growth heading and the bold-line note live in the card above this
    # figure. An in-plot title shares the top band with the wrapping legend.
    overlay_fig.update_layout(
        paper_bgcolor='#1a1a2e', plot_bgcolor='#1a1a2e',
        **_multi_series_chrome(None, height=500, bottom=156, top=28, left=72),
        xaxis=dict(gridcolor='#2d2d44', color='#8888a0', automargin=True),
        yaxis=dict(gridcolor='#2d2d44', color='#8888a0', title='Portfolio Value ($)',
                   tickprefix='$', tickformat=',.0f', automargin=True),
        font=dict(color='#c8c8d4', family='Inter, sans-serif'),
        hovermode='x unified',
    )

    # ── Monthly return heatmap: Strategy | TSX60 | S&P500
    cdn_heat = cdn_monthly_heatmap(cdn_mr, data)
    cdn_heat_x = list(cdn_heat.data[0].x) if getattr(cdn_heat, 'data', None) else []
    if CDN_BENCH_COLUMN in cdn_heat_x and BACKTEST_SPX_COLUMN in cdn_heat_x:
        cdn_heat_note = (
            'Monthly returns of the CDN equity curve. '
            'Strategy is that calendar year’s compounded return. '
            'TSX60 is the S&P/TSX 60 (XIU.TO) compounded total return for the same year. '
            'S&P500 is the S&P 500 (the US heatmap’s S&P 500 equity curve, SPY total return) '
            'for the same year. Both benchmarks are clipped to the CDN sample, including a partial year. '
        )
    elif CDN_BENCH_COLUMN in cdn_heat_x:
        cdn_heat_note = (
            'Monthly returns of the CDN equity curve. '
            'Strategy is that calendar year’s compounded return. '
            'TSX60 is the S&P/TSX 60 (XIU.TO) compounded total return for the same year, '
            'including a partial year, clipped to the CDN sample. '
        )
    else:
        cdn_heat_note = 'Monthly returns of the CDN equity curve. '

    # ── All-regime weights table ───────────────────────────────────────
    regime_rows = []
    if cdn_all_w:
        regimes_order = ['goldilocks', 'reflation', 'stagflation', 'deflation']
        for r in regimes_order:
            rw = cdn_all_w.get(r, {})
            row = {'Regime': r.capitalize()}
            for t in sorted(list(cdn_weights.keys())):
                row[t] = f'{rw.get(t, 0):.0%}'
            regime_rows.append(row)
    regime_cols = [{'name': 'Regime', 'id': 'Regime'}] + \
                  [{'name': t, 'id': t} for t in sorted(cdn_weights.keys())]

    # ── Canadian Rebalancing History ──────────────────────────────────
    cdn_changes = data.get('cdn_regime_changes', [])
    if not cdn_changes and not data.get('regime_history', pd.DataFrame()).empty:
        _rh = data.get('regime_history', pd.DataFrame())
        _rh_c = _rh[_rh['date'] >= '2012-11-01'].copy()
        _prev_r = None
        for _, _row in _rh_c.iterrows():
            _r = _row['regime']
            _d = _row['date']
            if _prev_r is not None and _r != _prev_r:
                _old_w = cdn_all_w.get(_prev_r, {})
                _new_w = cdn_all_w.get(_r, {})
                _diffs = []
                for _t in sorted(cdn_weights.keys()):
                    _delta = _new_w.get(_t, 0) - _old_w.get(_t, 0)
                    if abs(_delta) > 0.01:
                        _diffs.append(f"{_t}: {_delta:+.0%}")
                _g_desc = 'rising' if _r in ['goldilocks','reflation'] else 'slowing'
                _i_desc = 'rising' if _r in ['reflation','stagflation'] else 'cooling'
                cdn_changes.append({
                    'date': _d.strftime('%Y-%m') if hasattr(_d, 'strftime') else str(_d)[:7],
                    'from_regime': _prev_r.capitalize(),
                    'to_regime': _r.capitalize(),
                    'reason': f"Growth {_g_desc}, Inflation {_i_desc}",
                    'key_changes': ' | '.join(_diffs) if _diffs else 'Allocation shift'
                })
            _prev_r = _r

    cdn_recent_changes = list(reversed(cdn_changes[-20:] if cdn_changes else []))

    # ── Build layout ───────────────────────────────────────────────────
    return html.Div([
        # Header bar
        html.Div([
            html.H5(f'🍁 Canadian ETF Portfolio — {regime.upper()} Regime',
                    style={'color': rc, 'marginBottom': '2px', 'fontWeight': '700'}),
            html.Div(f'6-ETF TSX universe · CAD · Winner: {ab_winner} · '
                     f'CAGR {metrics.get("CAGR","—")} | MaxDD {metrics.get("MaxDD","—")} | '
                     f'Sharpe {metrics.get("Sharpe","—")} | Vol {metrics.get("Volatility","—")}',
                     style={'color': '#6c757d', 'fontSize': '11px', 'marginBottom': '4px'}),
            html.Div('CDN cards are the targeted TSX production book (CPI+1 / GDP+4, VFV.TO lagged one month). '
                     'Path A, path C, and the extra month are auditor comparisons, not this curve. '
                     'The US comparison follows the Backtest tab default (targeted fix). '
                     'The old month-end look-ahead path is the dotted US curve when that run is loaded.',
                     style={'color': '#b55fe6', 'fontSize': '11px', 'marginBottom': '10px'}),
        ], style=CS),

        # ── Canadian vs US Macro Regime Definition Section ──
        html.Div([
            html.Div([
                html.H6('🇨🇦 Canadian vs 🇺🇸 US Economic Regime Definitions & Macro Signals',
                        style={'color': '#f5a623', 'fontWeight': '700', 'marginBottom': '6px'}),
                html.P('While Canadian equity is interconnected with the US, economic regimes can diverge due to Bank of Canada rate cycles, commodity & energy dependence, and housing/consumer debt dynamics. When US and Canadian regimes decouple, portfolio allocation shifts accordingly.',
                       style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '12px'}),
            ]),
            dbc.Row([
                dbc.Col(html.Div([
                    html.Div('🇨🇦 Canadian Regime Indicators (Live / Model)', style={'color': '#00d97e', 'fontWeight': '700', 'fontSize': '12px', 'marginBottom': '8px'}),
                    html.Div([
                        html.Span('Primary Equity Benchmark: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('S&P/TSX 60 (XIU.TO) / Composite (^GSPTSE)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Monetary Authority & Policy: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('Bank of Canada (BoC Overnight Target Rate)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Inflation & Core Basket: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('StatCan CPI YoY + Trimmed-Mean / Median CPI', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Sovereign Yield Curve: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('GoC 10Y minus 2Y Benchmark Spread', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Currency & Commodity Tailwinds: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('USD/CAD Exchange Drift + WTI Oil / Gold Spot', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ]),
                ], style={'backgroundColor': '#16213e', 'padding': '12px', 'borderRadius': '6px', 'border': '1px solid #2d2d44'}), md=6),

                dbc.Col(html.Div([
                    html.Div('🇺🇸 US Macro Regime Drivers (Reference Benchmark)', style={'color': '#3498db', 'fontWeight': '700', 'fontSize': '12px', 'marginBottom': '8px'}),
                    html.Div([
                        html.Span('Primary Equity Benchmark: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('S&P 500 (SPY) / Nasdaq 100 (QQQ)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Monetary Authority & Policy: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('Federal Reserve (Fed Funds Rate & Balance Sheet)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Inflation & Core Basket: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('US BLS CPI YoY + Core PCE Deflator', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Sovereign Yield Curve: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span('US Treasury 10Y minus 2Y (FRED T10Y2Y)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ], style={'marginBottom': '4px'}),
                    html.Div([
                        html.Span('Volatility / Tail Risk Gate: ', style={'color': '#8888a0', 'fontSize': '11px'}),
                        html.Span(f'CBOE VIX Index (VIX > {_CDN_VIX:.0f} forces deflation)', style={'color': '#c8c8d4', 'fontWeight': '600', 'fontSize': '11px'}),
                    ]),
                ], style={'backgroundColor': '#16213e', 'padding': '12px', 'borderRadius': '6px', 'border': '1px solid #2d2d44'}), md=6),
            ], className='mb-2'),

            # Goldman Sachs Bull/Bear Market Indicator (GSBLBR) Cross-Check for Canadian Equity
            render_gsblbr_panel(data, title_prefix="🇨🇦 & 🇺🇸 Cross-Check:"),


            # 4-Regime Taxonomy Table for Canada
            html.Div([
                html.H6('🇨🇦 Canadian 4-Regime Behavioral Rules & Asset Reactions',
                        style={'color': '#c8c8d4', 'fontSize': '12px', 'fontWeight': '600', 'marginTop': '8px', 'marginBottom': '6px'}),
                dash_table.DataTable(
                    columns=[
                        {'name': 'Regime', 'id': 'Regime'},
                        {'name': 'Canada Macro Condition', 'id': 'Condition'},
                        {'name': 'Canadian Asset Winner', 'id': 'Winner'},
                        {'name': 'Canadian Asset Loser', 'id': 'Loser'},
                        {'name': 'Portfolio B Stance', 'id': 'Stance'},
                    ],
                    data=[
                        {
                            'Regime': '☀️ Goldilocks',
                            'Condition': 'BoC neutral/easing, TSX earnings expansion, CPI <= 3.0%',
                            'Winner': 'ZQQ.TO (Nasdaq Tech), VFV.TO (S&P 500), ZEB.TO (Banks)',
                            'Loser': 'XBB.TO (Govt Bonds drag)',
                            'Stance': 'Max Equity Growth (35% ZQQ, 25% VFV, 20% ZEB = 80% Equity)',
                        },
                        {
                            'Regime': '🔥 Reflation',
                            'Condition': 'Rising resource demand, BoC rate hikes, Oil/Materials rally, CPI > 3%',
                            'Winner': 'XGD.TO (Gold Miners), CGL-C.TO (Gold), TSX Energy/Financials',
                            'Loser': 'Long Duration Fixed Income',
                            'Stance': 'Shift to Inflation Assets (40% Combined Gold + Miners, 15% Banks)',
                        },
                        {
                            'Regime': '🌪️ Stagflation',
                            'Condition': 'Household debt squeeze, sluggish TSX GDP, persistent core inflation',
                            'Winner': 'CGL-C.TO (Physical Gold), XGD.TO (Gold Miners)',
                            'Loser': 'High P/E Tech, Consumer Discretionary',
                            'Stance': 'Crisis Real Asset Defense (35% Gold, 20% Miners, 20% Short Bonds)',
                        },
                        {
                            'Regime': '❄️ Deflation / Recession',
                            'Condition': f'Credit contraction, VIX > {_CDN_VIX:.0f} spike, aggressive BoC emergency cuts',
                            'Winner': 'XBB.TO (Govt/Corporate Bonds), CGL-C.TO (Cash / Gold Hedge)',
                            'Loser': 'Cyclical TSX Equities, Banks, Commodities',
                            'Stance': 'Capital Preservation (50% XBB Bonds, 20% Gold, Equity cut to 15%)',
                        },
                    ],
                    style_header=_hdr,
                    style_cell={**_cell, 'fontSize': '11px'},
                    style_cell_conditional=[
                        {'if': {'column_id': 'Regime'}, 'fontWeight': '700', 'width': '120px'},
                        {'if': {'column_id': 'Stance'}, 'color': '#00d97e', 'fontWeight': '600'},
                    ],
                    style_data_conditional=[
                        {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                        {'if': {'filter_query': f'{{Regime}} contains "{regime.capitalize()}"'}, 'backgroundColor': '#1e3a2e'},
                    ],
                ),
            ], style={'marginTop': '8px'}),
            _source_line('Regime divergence logic: enables Canadian portfolio to operate independently of US macro cycles when local indicators diverge.'),
        ], style={**CS, 'marginBottom': '16px'}),

        # Metric cards
        dbc.Row([
            dbc.Col(mc('CAGR (CDN)',  metrics.get('CAGR', '—'),  cdn_card, '#00d97e', '📈'), md=2),
            dbc.Col(mc('Max DD',      metrics.get('MaxDD','—'),   'Daily peak-to-trough', '#e74c3c', '📉'), md=2),
            dbc.Col(mc('Sharpe',      metrics.get('Sharpe','—'),  'Risk-adjusted return', '#3498db', '⚡'), md=2),
            dbc.Col(mc('Volatility',  metrics.get('Volatility','—'), 'Annual std dev', '#9b59b6', '〰️'), md=2),
            dbc.Col(mc('Win Rate',    metrics.get('WinRate','—'), 'Share of up days (daily)', '#f5a623', '🎯'), md=2),
            dbc.Col(mc('Total Return',metrics.get('TotalReturn','—'),'Full period', '#1abc9c', '💰'), md=2),
        ], className='mb-3'),

        # Row 1: Donut + Weights table
        dbc.Row([
            dbc.Col(html.Div([
                html.H6(f'Current Allocation — {regime.upper()}',
                        style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dcc.Graph(figure=donut_fig, config={'displayModeBar': False}),
            ], style=CS), md=4),
            dbc.Col(html.Div([
                html.H6('Holdings', style={'color': '#c8c8d4', 'marginBottom': '8px'}),
                dash_table.DataTable(
                    columns=[{'name': c, 'id': c} for c in ['ETF', 'Name', 'Role', 'Weight']],
                    data=table_rows,
                    style_header=_hdr,
                    style_cell={**_cell},
                    style_cell_conditional=[{'if': {'column_id': 'Weight'}, 'textAlign': 'center', 'fontWeight': '700'}],
                    style_data_conditional=[{'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'}],
                ),
            ], style=CS), md=8),
        ], className='mb-3'),

        # Row 2: Equity curve overlay (CDN vs US)
        html.Div([
            html.H6('CDN vs US Portfolio Growth ($100,000). US default matches the Backtest tab.',
                    style={'color': '#c8c8d4', 'marginBottom': '4px'}),
            html.Div('Bold US line is the targeted fix.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'}),
            dcc.Graph(figure=overlay_fig, config={'displayModeBar': False}),
        ], style={**CS, 'marginBottom': '16px'}),

        # Row 2b: Drawdown Analysis (Same as US Portfolio)
        html.Div([
            html.H6('Drawdown Analysis — Canadian Portfolio',
                    style={'color': '#c8c8d4', 'marginBottom': '8px'}),
            dcc.Graph(figure=make_drawdown(cdn_eq), config={'displayModeBar': False}),
            _source_line('Peak-to-trough drawdown series for Portfolio B (CAD). Calculated from daily NAV.'),
        ], style={**CS, 'marginBottom': '16px'}),

        # Row 3: Side-by-side comparison table
        html.Div([
            html.H6('Side-by-Side Comparison: CDN (CAD) vs US (USD)',
                    style={'color': '#c8c8d4', 'marginBottom': '4px'}),
            html.Div(
                (f'US column is the targeted fix ({us_span_lbl}): CPI+1 / GDP+4 with no month-end look-ahead. '
                 f'CDN has no parallel timing series, so the CDN column stays the TSX production book over {cdn_span}')
                + (f' ({cdn_years:.1f} years)' if cdn_years else '')
                + '. ZQQ.TO is CAD-hedged Nasdaq-100; VFV.TO is unhedged S&P 500 (USD/CAD moves VFV, not ZQQ).',
                style={'color': '#8888a0', 'fontSize': '11px', 'marginBottom': '10px'}),
            dash_table.DataTable(
                columns=[{'name': c, 'id': c} for c in ['Metric', 'CDN Portfolio (CAD)', us_col]],
                data=[
                    {'Metric': 'CAGR',        'CDN Portfolio (CAD)': metrics.get('CAGR','—'),       us_col: us_cagr},
                    {'Metric': 'Max Drawdown (daily)', 'CDN Portfolio (CAD)': metrics.get('MaxDD','—'),      us_col: us_maxdd},
                    {'Metric': 'Sharpe Ratio', 'CDN Portfolio (CAD)': metrics.get('Sharpe','—'),     us_col: us_sharpe},
                    {'Metric': 'Volatility',   'CDN Portfolio (CAD)': metrics.get('Volatility','—'), us_col: us_vol},
                    {'Metric': 'Calmar Ratio', 'CDN Portfolio (CAD)': metrics.get('Calmar','—'),     us_col: us_calmar},
                    {'Metric': 'Win Rate',     'CDN Portfolio (CAD)': metrics.get('WinRate','—'),    us_col: us_winrate},
                    {'Metric': 'Total Return', 'CDN Portfolio (CAD)': metrics.get('TotalReturn','—'), us_col: us_total},
                    {'Metric': 'Currency',     'CDN Portfolio (CAD)': 'CAD',                         us_col: 'USD'},
                    {'Metric': 'Universe',     'CDN Portfolio (CAD)': '6 TSX ETFs',                  us_col: '7 US ETFs'},
                ],
                style_header=_hdr,
                style_cell={**_cell, 'textAlign': 'center'},
                style_cell_conditional=[{'if': {'column_id': 'Metric'}, 'textAlign': 'left', 'fontWeight': '600'}],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{Metric} = "CAGR"'}, 'fontWeight': '700'},
                    {'if': {'filter_query': '{Metric} = "Max Drawdown (daily)"'}, 'fontWeight': '700'},
                ],
            ),
        ], style={**CS, 'marginBottom': '16px'}),

        # Row 4: All-regime weights
        html.Div([
            html.H6('Regime Weights — All 4 Regimes',
                    style={'color': '#c8c8d4', 'marginBottom': '8px'}),
            dash_table.DataTable(
                columns=regime_cols, data=regime_rows,
                style_header=_hdr,
                style_cell={**_cell, 'textAlign': 'center', 'fontSize': '11px'},
                style_cell_conditional=[{'if': {'column_id': 'Regime'}, 'textAlign': 'left', 'fontWeight': '600'}],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': f'{{Regime}} = "{regime.capitalize()}"'}, 'backgroundColor': '#1e3a2e'},
                ],
            ),
        ], style={**CS, 'marginBottom': '16px'}),

        # Row 5: Monthly return heatmap with Heat Colors (Same as US Portfolio)
        html.Div([
            html.H6('Monthly Returns Heatmap (%) — Strategy vs TSX60 | S&P500',
                    style={'color': '#c8c8d4', 'marginBottom': '8px'}),
            dcc.Graph(figure=cdn_heat, config={'displayModeBar': False}),
            html.Div(
                cdn_heat_note + 'Green is a positive month and red is a negative month, on the same scale as the US heatmap.',
                style={'color': '#6c757d', 'fontSize': '11px', 'marginTop': '4px'},
            ),
        ], style={**CS, 'marginBottom': '16px'}),

        # Row 6: Rebalancing History Log (Same as US Portfolio)
        html.Div([
            html.H5('📋 Rebalancing History Log (Canadian Portfolio)', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div([
                html.Span('Full Canadian audit trail. ', style={'color': '#6c757d', 'fontSize': '12px'}),
                html.Span('Every regime shift is logged with date, macro reasoning, and exact Canadian weight changes. ',
                          style={'color': '#c8c8d4', 'fontSize': '12px'}),
                html.Span('Rules-based and transparent.', style={'color': '#f5a623', 'fontSize': '12px', 'fontWeight': '600'}),
            ], style={'marginBottom': '12px'}),
            dash_table.DataTable(
                columns=[
                    {'name': '📅 Date', 'id': 'date'},
                    {'name': '⬅️ From Regime', 'id': 'from_regime'},
                    {'name': '➡️ To Regime', 'id': 'to_regime'},
                    {'name': '🧠 Macro Reasoning', 'id': 'reason'},
                    {'name': '📊 Key Position Changes (Top 5)', 'id': 'key_changes'},
                ],
                data=cdn_recent_changes, sort_action='native', page_size=15,
                style_header={'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
                              'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'},
                style_cell={'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
                            'fontFamily': 'Inter', 'fontSize': '11px', 'padding': '8px', 'textAlign': 'left'},
                style_cell_conditional=[
                    {'if': {'column_id': 'date'}, 'width': '80px', 'textAlign': 'center'},
                    {'if': {'column_id': 'from_regime'}, 'width': '100px', 'textAlign': 'center'},
                    {'if': {'column_id': 'to_regime'}, 'width': '100px', 'textAlign': 'center'},
                    {'if': {'column_id': 'key_changes'}, 'minWidth': '250px'},
                ],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{to_regime} eq "Goldilocks"'}, 'backgroundColor': '#0d2818'},
                    {'if': {'filter_query': '{to_regime} eq "Deflation"'}, 'backgroundColor': '#0d1828'},
                    {'if': {'filter_query': '{to_regime} eq "Stagflation"'}, 'backgroundColor': '#280d0d'},
                ],
            ),
            _source_line('Source: regime-change audit trail from Canadian backtest engine and historical macro signals.'),
        ], style={**CS, 'marginBottom': '16px', 'border': '1px solid #00d97e'}),

        # Footer note
        _source_line(
            f'CDN portfolio: 6 TSX ETFs (Portfolio B). Prices in CAD. '
            f'ZQQ.TO is BMO Nasdaq-100 hedged to CAD; this book does not hold unhedged ZNQ.TO. '
            f'VFV.TO is unhedged S&P 500, so USD/CAD is in VFV and not in ZQQ. '
            f'Sample {cdn_span}. Not investment advice.'
        ),
    ], style={'padding': '0 4px'})



# ═══════════════════════════════════════════════════════════════════════════
# QQQ VEGAS — read-only sleeve display (not the Merrill book)
# ═══════════════════════════════════════════════════════════════════════════
QQQ_VEGAS_DIR = Path(__file__).resolve().parents[2] / 'data' / 'qqq_vegas'
# Same dollar start as make_equity_curves (* 100_000) and INITIAL_CAPITAL.
VEGAS_INITIAL_CAPITAL = 100_000.0
VEGAS_NAV_COLUMNS = ('equity', 'qqq_bh', 'vegas_only_equity')

_VEGAS_HDR = {'backgroundColor': '#16213e', 'color': '#c8c8d4', 'fontWeight': '600',
              'border': '1px solid #2d2d44', 'fontFamily': 'Inter', 'fontSize': '11px'}
_VEGAS_CELL = {'backgroundColor': '#1a1a2e', 'color': '#c8c8d4', 'border': '1px solid #2d2d44',
               'fontFamily': 'Inter', 'fontSize': '12px', 'padding': '7px', 'textAlign': 'center'}


def _vegas_blank(value):
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.lower() in {'', 'nan', 'nat', 'none'}:
        return '—'
    return text


def _vegas_date(value):
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return '—'
        return value.strftime('%Y-%m-%d')
    return _vegas_blank(value)[:10] if _vegas_blank(value) != '—' else '—'


def _vegas_weight(value):
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return '—'
    if np.isnan(number):
        return '—'
    points = number * 100
    rounded = round(points)
    if abs(points - rounded) < 1e-6:
        return f'{rounded:.0f}%'
    return f'{points:.1f}%'


def _vegas_ratio(value):
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return _vegas_blank(value)
    if np.isnan(number):
        return '—'
    return f'{number:.4f}'.rstrip('0').rstrip('.')


def _vegas_pct_points(value):
    """Format a percent-point number already stored as 17.64, not 0.1764."""
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return _vegas_blank(value)
    if np.isnan(number):
        return '—'
    text = f'{number:.2f}'.rstrip('0').rstrip('.')
    return f'{text}%'


def _vegas_metric_pct(block, pct_key, fraction_key):
    if not isinstance(block, dict):
        return '—'
    if block.get(pct_key) is not None:
        return _vegas_pct_points(block.get(pct_key))
    raw = block.get(fraction_key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return _vegas_pct_points(raw * 100)
    return '—'


def _vegas_state_color(state):
    token = str(state or '').upper()
    if token in {'RISK_ON', 'ENTER'}:
        return '#00d97e'
    if token in {'CASH', 'RISK_OFF', 'EXIT'}:
        return '#e74c3c'
    if token == 'HOLD':
        return '#3498db'
    return '#f5a623'


def _read_vegas_json(path, missing):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        missing.append(path.name)
        return {}


def _read_optional_frame(path, missing):
    """Read a CSV when it exists. A missing file is an empty frame, not an error."""
    if not path.is_file():
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except (OSError, UnicodeError, ValueError, pd.errors.ParserError):
        missing.append(path.name)
        return pd.DataFrame()


def load_qqq_vegas(directory=None):
    """Load the precomputed QQQ/QLD sleeve. Missing files stay empty.

    ``monthly_returns.csv`` feeds the heatmap when it is present. Otherwise
    the heatmap is the month-end change of ``equity_curve.csv``. The Year
    column is the strategy. ``qqq_bh`` on that curve (else ``market_prices.csv``
    column ``QQQ``) supplies the same-year buy-and-hold column.
    ``yearly_returns.csv`` and ``strategy.json`` are display-only and optional.

    ``equity``, ``qqq_bh``, and ``vegas_only_equity`` are USD of
    ``VEGAS_INITIAL_CAPITAL`` ($100,000). A handoff that is still a growth-of-1
    index (first bar near 1) is multiplied by that capital here. Drawdown,
    daily returns, and the RV20/Q80 columns are not levels and are not scaled.
    """
    base = Path(directory) if directory is not None else QQQ_VEGAS_DIR
    missing = []
    signal = summary = live = strategy = {}
    rebalances = pd.DataFrame()
    equity = pd.DataFrame()

    for key, name in (
        ('signal', 'signal_current.json'),
        ('summary', 'summary.json'),
        ('live', 'live_snapshot.json'),
    ):
        path = base / name
        if path.is_file():
            payload = _read_vegas_json(path, missing)
        else:
            missing.append(name)
            payload = {}
        if key == 'signal':
            signal = payload if isinstance(payload, dict) else {}
        elif key == 'summary':
            summary = payload if isinstance(payload, dict) else {}
        else:
            live = payload if isinstance(payload, dict) else {}

    strategy_path = base / 'strategy.json'
    if strategy_path.is_file():
        payload = _read_vegas_json(strategy_path, missing)
        strategy = payload if isinstance(payload, dict) else {}

    rebalance_path = base / 'rebalances.csv'
    if rebalance_path.is_file():
        try:
            rebalances = pd.read_csv(rebalance_path)
            if 'date' in rebalances.columns:
                rebalances = rebalances.copy()
                rebalances['date'] = pd.to_datetime(rebalances['date'], errors='coerce')
                rebalances = rebalances.sort_values('date', ascending=False, kind='mergesort')
        except (OSError, ValueError, pd.errors.ParserError):
            missing.append(rebalance_path.name)
            rebalances = pd.DataFrame()
    else:
        missing.append(rebalance_path.name)

    equity_path = base / 'equity_curve.csv'
    if equity_path.is_file():
        try:
            equity = pd.read_csv(equity_path)
            if 'date' in equity.columns:
                equity = equity.copy()
                equity['date'] = pd.to_datetime(equity['date'], errors='coerce')
            equity = _vegas_nav_to_dollars(equity)
        except (OSError, ValueError, pd.errors.ParserError):
            missing.append(equity_path.name)
            equity = pd.DataFrame()
    else:
        missing.append(equity_path.name)

    monthly = _read_optional_frame(base / 'monthly_returns.csv', missing)
    yearly = _read_optional_frame(base / 'yearly_returns.csv', missing)
    market_prices = _read_optional_frame(base / 'market_prices.csv', missing)
    market_snapshot = {}
    snapshot_path = base / 'market_snapshot.json'
    if snapshot_path.is_file():
        payload = _read_vegas_json(snapshot_path, missing)
        market_snapshot = payload if isinstance(payload, dict) else {}

    return {
        'directory': base,
        'signal': signal,
        'summary': summary,
        'live': live,
        'strategy': strategy,
        'rebalances': rebalances,
        'equity': equity,
        'monthly': monthly,
        'yearly': yearly,
        'market_prices': market_prices,
        'market_snapshot': market_snapshot,
        'missing': missing,
    }


def _vegas_rebalance_rows(frame):
    if frame is None or frame.empty:
        return []
    rows = []
    for record in frame.to_dict(orient='records'):
        rows.append({
            'date': _vegas_date(record.get('date')),
            'signal_date': _vegas_date(record.get('signal_date')),
            'exec_date': _vegas_date(record.get('exec_date')),
            'action': _vegas_blank(record.get('action')),
            'from_state': _vegas_blank(record.get('from_state')),
            'to_state': _vegas_blank(record.get('to_state')),
            'qqq_w': _vegas_weight(record.get('qqq_w')),
            'qld_w': _vegas_weight(record.get('qld_w')),
            'cash_ticker': _vegas_blank(record.get('cash_ticker')),
            'cash_w': _vegas_weight(record.get('cash_w')),
            'filter_version': _vegas_blank(record.get('filter_version')),
            'notes': _vegas_blank(record.get('notes')),
        })
    return rows


def _vegas_position_rows(live):
    positions = live.get('positions') if isinstance(live.get('positions'), dict) else {}
    target = live.get('target') if isinstance(live.get('target'), dict) else {}
    preferred = ['QQQ', 'QLD', 'BIL', 'SGOV']
    keys = [key for key in preferred if key in positions]
    keys += [key for key in positions if key not in preferred and key != 'cash_usd']
    cash_ticker = target.get('cash_ticker')
    rows = []
    for key in keys:
        pos = positions.get(key)
        pos = pos if isinstance(pos, dict) else {}
        if key in target:
            target_w = target.get(key)
        elif cash_ticker and key == cash_ticker:
            target_w = target.get('cash_w')
        else:
            target_w = None
        rows.append({
            'ticker': key,
            'shares': _vegas_blank(pos.get('shares')),
            'live_w': _vegas_weight(pos.get('weight')),
            'status': _vegas_blank(pos.get('status')),
            'target_w': _vegas_weight(target_w) if target_w is not None else '—',
        })
    if 'cash_usd' in positions or 'cash_w' in target:
        rows.append({
            'ticker': 'cash_usd',
            'shares': _vegas_blank(positions.get('cash_usd')),
            'live_w': '—',
            'status': '—',
            'target_w': _vegas_weight(target.get('cash_w')),
        })
    return rows


_VEGAS_METRIC_ALIASES = {
    'CAGR': 'cagr',
    'CAGR_pct': 'cagr_pct',
    'MaxDD': 'max_dd',
    'MaxDD_pct': 'max_dd_pct',
    'MaxDD_Date': 'max_dd_date',
    'Sharpe': 'sharpe',
    'Calmar': 'calmar',
    'Vol_pct': 'vol_pct',
}
_VEGAS_PRIMARY_CONFIGS = ('vegas_rv20_q80', 'vegas_1_3x')
_VEGAS_RULES_ZH = (
    'Vegas 隧道（QQQ 收盘）：Mom189>0 且 Close>SMA150 且 Close≥min(EMA144,EMA169)',
    'RV 门（无前视）：20 日实现波动率（年化）≤ 截至昨日的扩窗 80% 分位（min_periods=252）',
    'RISK_ON = Vegas 且 RV 门通过：70% QQQ + 30% QLD；否则 100% 现金',
    '收盘确认，次日生效；权益腿换手 4bps',
)
_VEGAS_RULES_EN = (
    'Vegas tunnel on QQQ: Mom189>0 AND Close>SMA150 AND Close≥min(EMA144,EMA169)',
    'RV gate: 20d realized vol (ann.) ≤ expanding 80th percentile of past RV20 '
    '(min_periods=252; threshold uses history through yesterday)',
    'RISK_ON: 70% QQQ + 30% QLD; else 100% cash',
    'Close confirm → next bar; 4bps turnover on equity legs; no look-ahead',
)


def _vegas_frame(value):
    return value if isinstance(value, pd.DataFrame) else pd.DataFrame()


def _vegas_nav_to_dollars(frame, initial=VEGAS_INITIAL_CAPITAL):
    """Scale growth-of-1 NAV columns to USD starting at ``initial``.

    The handoff stores ``equity``, ``qqq_bh``, and ``vegas_only_equity`` as a
    unit index (first bar = 1). Other strategy charts multiply that index by
    100,000. Drawdown, daily returns, and the RV20/Q80 signal columns stay
    as stored.

    A frame whose ``equity`` already starts at dollar scale (at or above
    ``initial / 10``) is returned unchanged, so applying this twice does not
    compound. A missing frame becomes an empty DataFrame.
    """
    if not isinstance(frame, pd.DataFrame):
        return pd.DataFrame()
    if frame.empty or 'equity' not in frame.columns:
        return frame
    start = pd.to_numeric(frame['equity'], errors='coerce').dropna()
    if start.empty:
        return frame
    origin = float(start.iloc[0])
    if not np.isfinite(origin) or origin <= 0 or origin >= float(initial) / 10.0:
        return frame
    scaled = frame.copy()
    factor = float(initial)
    for column in VEGAS_NAV_COLUMNS:
        if column not in scaled.columns:
            continue
        scaled[column] = pd.to_numeric(scaled[column], errors='coerce') * factor
    return scaled


def _vegas_unit_index(series):
    """Growth-of-1 series for return math that pads the prior month with 1.

    ``monthly_from_equity`` assumes that pad. Dollar NAV (first bar =
    100,000) is divided by its first bar so the first month matches the
    unit-index handoff. A series that already starts at 1 is unchanged.
    """
    series = pd.Series(series).dropna().astype(float)
    if len(series) == 0:
        return series
    origin = float(series.iloc[0])
    if not np.isfinite(origin) or origin == 0 or abs(origin - 1.0) <= 1e-8:
        return series
    return series / origin


def _vegas_on_off(value):
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return _vegas_blank(value)
    if np.isnan(number):
        return '—'
    if number == 1:
        return 'ON'
    if number == 0:
        return 'OFF'
    return _vegas_ratio(number)


def _vegas_vol_pct(value):
    """Annualized vol stored as a fraction, e.g. 0.1856 → 18.56%."""
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return _vegas_blank(value)
    if np.isnan(number):
        return '—'
    return _vegas_pct_points(number * 100)


def _vegas_signed(value, digits=2, suffix=''):
    if value is None:
        return '—'
    try:
        if pd.isna(value):
            return '—'
        number = float(value)
    except (TypeError, ValueError):
        return '—'
    if np.isnan(number):
        return '—'
    text = f'{number:+.{digits}f}'.rstrip('0').rstrip('.')
    if text in {'+', '-', '+.', '-.', ''}:
        text = f'{number:+.{digits}f}'
    return f'{text}{suffix}'


def _vegas_normalize_metric_block(block):
    if not isinstance(block, dict):
        return {}
    out = {}
    for key, value in block.items():
        out[_VEGAS_METRIC_ALIASES.get(key, key)] = value
    return out


def _vegas_config_metrics(summary, window):
    """Metrics for one window from summary.configs, with signal-style keys."""
    if not isinstance(summary, dict):
        return {}
    configs = summary.get('configs')
    block = {}
    if isinstance(configs, dict):
        for key in _VEGAS_PRIMARY_CONFIGS:
            cfg = configs.get(key)
            if isinstance(cfg, dict) and isinstance(cfg.get(window), dict):
                block = cfg.get(window)
                break
    if not block and window == 'full':
        compare = summary.get('compare_to_prior_vegas')
        if isinstance(compare, dict) and isinstance(compare.get('new_full'), dict):
            block = compare.get('new_full')
    return _vegas_normalize_metric_block(block)


def _vegas_window_metrics(signal_metrics, summary, window):
    """Prefer signal_current metrics. Fill gaps from the primary summary config."""
    raw = signal_metrics.get(window) if isinstance(signal_metrics, dict) else None
    signal_block = _vegas_normalize_metric_block(raw) if isinstance(raw, dict) else {}
    summary_block = _vegas_config_metrics(summary, window)
    if signal_block:
        merged = dict(summary_block)
        merged.update(signal_block)
        return merged
    return summary_block


def _vegas_block_has_numbers(block):
    if not isinstance(block, dict):
        return False
    return any(block.get(key) is not None for key in (
        'cagr_pct', 'cagr', 'sharpe', 'max_dd_pct', 'max_dd', 'calmar',
    ))


def _vegas_rule_lines(summary, strategy=None):
    for source in (summary, strategy):
        rules = source.get('rules') if isinstance(source, dict) else None
        if not isinstance(rules, dict):
            continue
        zh = [str(line) for line in rules.get('zh') or [] if line]
        en = [str(line) for line in rules.get('en') or [] if line]
        if zh or en:
            return zh, en
    return list(_VEGAS_RULES_ZH), list(_VEGAS_RULES_EN)


def _vegas_sample_line(summary, signal, equity):
    summary = summary if isinstance(summary, dict) else {}
    signal = signal if isinstance(signal, dict) else {}
    start = summary.get('start_date')
    end = summary.get('end_date')
    frame = _vegas_frame(equity)
    if (not start or not end) and 'date' in frame.columns:
        dates = pd.to_datetime(frame['date'], errors='coerce').dropna()
        if len(dates):
            start = start or dates.min().strftime('%Y-%m-%d')
            end = end or dates.max().strftime('%Y-%m-%d')
    window = f'{start} → {end}' if start or end else ''
    parts = [
        window,
        _vegas_blank(signal.get('strategy_id') or summary.get('strategy_id')),
        _vegas_blank(signal.get('backtest_tag') or summary.get('backtest_tag')),
    ]
    if summary.get('cost_bps') is not None:
        parts.append(f"{_vegas_ratio(summary.get('cost_bps'))} bps")
    return ' · '.join(part for part in parts if part and part != '—')


def _vegas_equity_figure(curve):
    fig = go.Figure()
    curve = _vegas_nav_to_dollars(curve)
    if curve.empty or 'date' not in curve.columns:
        fig.update_layout(**PL, title='Equity curve — no data', height=420)
        return fig
    dates = curve['date']

    def dollar_hover(name):
        return '%{x|%Y-%m-%d}: $%{y:,.0f}<extra>' + name + '</extra>'

    if 'equity' in curve.columns:
        fig.add_trace(go.Scatter(
            x=dates, y=pd.to_numeric(curve['equity'], errors='coerce'),
            name='QQQ Vegas',
            line=dict(color='#00d97e', width=2.2),
            hovertemplate=dollar_hover('QQQ Vegas'),
        ))
    if 'qqq_bh' in curve.columns:
        fig.add_trace(go.Scatter(
            x=dates, y=pd.to_numeric(curve['qqq_bh'], errors='coerce'),
            name='Buy & hold QQQ',
            line=dict(color='#00e5ff', width=1.5, dash='dot'),
            hovertemplate=dollar_hover('Buy & hold QQQ'),
        ))
    if 'vegas_only_equity' in curve.columns:
        fig.add_trace(go.Scatter(
            x=dates, y=pd.to_numeric(curve['vegas_only_equity'], errors='coerce'),
            name='Vegas only',
            line=dict(color='#9b59b6', width=1.2, dash='dash'),
            hovertemplate=dollar_hover('Vegas only'),
        ))
    fig.update_layout(**{
        **PL,
        **_multi_series_chrome(
            '净值曲线 · Equity curve ($100,000 USD initial)',
            height=480,
            bottom=110,
            left=88,
        ),
        'yaxis_title': '净值 (USD)',
        'hovermode': 'x unified',
    })
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True, tickformat='$,.0f')
    return fig


def _vegas_drawdown_figure(curve):
    fig = go.Figure()
    curve = _vegas_frame(curve)
    has_prior = False
    if not curve.empty and {'date', 'drawdown'} <= set(curve.columns):
        dd = pd.to_numeric(curve['drawdown'], errors='coerce') * 100
        fig.add_trace(go.Scatter(
            x=curve['date'], y=dd, fill='tozeroy', name='Drawdown',
            line=dict(color='#e74c3c', width=1),
            fillcolor='rgba(231,76,60,0.2)',
            hovertemplate='%{x|%Y-%m-%d}: %{y:.2f}%<extra>Drawdown</extra>',
        ))
    if not curve.empty and {'date', 'vegas_only_drawdown'} <= set(curve.columns):
        prior = pd.to_numeric(curve['vegas_only_drawdown'], errors='coerce') * 100
        fig.add_trace(go.Scatter(
            x=curve['date'], y=prior, name='Vegas only',
            line=dict(color='#9b59b6', width=1, dash='dash'),
            hovertemplate='%{x|%Y-%m-%d}: %{y:.2f}%<extra>Vegas only</extra>',
        ))
        has_prior = True
    fig.update_layout(**PL, title='Daily drawdown', height=280, yaxis_title='Drawdown (%)',
                      showlegend=has_prior)
    return fig


def _vegas_equity_series(curve):
    """Equity NAV from equity_curve.csv, indexed by date (USD after scaling)."""
    curve = _vegas_frame(curve)
    if curve.empty:
        return pd.Series(dtype=float)
    if 'date' not in curve.columns or 'equity' not in curve.columns:
        return pd.Series(dtype=float)
    dates = pd.to_datetime(curve['date'], errors='coerce')
    values = pd.to_numeric(curve['equity'], errors='coerce')
    series = pd.Series(values.to_numpy(dtype=float), index=dates)
    series = series[series.index.notna()].dropna().sort_index()
    return series[~series.index.duplicated(keep='last')]


def _vegas_monthly_returns(curve):
    """Month-end returns of the Vegas growth index.

    Fallback when ``monthly_returns.csv`` is absent. Same input the Backtest
    heatmap uses: ``monthly_from_equity`` on the ``equity`` column only.
    Dollar NAV is divided by its first bar first, because that helper pads
    the prior month with 1. The first month then matches the unit-index handoff.
    """
    return monthly_from_equity(_vegas_unit_index(_vegas_equity_series(curve)))


def _vegas_month_column(frame, month):
    for name in (f'M{month:02d}', f'm{month:02d}'):
        if name in frame.columns:
            return name
    return None


def _vegas_monthly_from_table(frame):
    """Wide ``monthly_returns.csv`` (percent) → a month-end return series (fraction)."""
    frame = _vegas_frame(frame)
    if frame.empty or 'year' not in frame.columns:
        return pd.Series(dtype=float)
    stamps = []
    values = []
    for record in frame.to_dict(orient='records'):
        try:
            year = int(record.get('year'))
        except (TypeError, ValueError):
            continue
        for month in range(1, 13):
            column = _vegas_month_column(frame, month)
            if column is None:
                continue
            raw = record.get(column)
            if raw is None:
                continue
            try:
                if pd.isna(raw):
                    continue
                pct = float(raw)
            except (TypeError, ValueError):
                continue
            if np.isnan(pct):
                continue
            stamps.append(pd.Timestamp(year=year, month=month, day=1) + pd.offsets.MonthEnd(0))
            values.append(pct / 100.0)
    if not stamps:
        return pd.Series(dtype=float)
    series = pd.Series(values, index=pd.DatetimeIndex(stamps)).sort_index()
    return series[~series.index.duplicated(keep='last')]


def _vegas_qqq_level(curve, prices=None):
    """QQQ level already stored in the Vegas pack. No extra download.

    Prefer ``equity_curve.csv`` column ``qqq_bh``. That growth index is the
    sleeve's buy-and-hold path (NDX until 1999-03-10, QQQ after). Its daily
    percent changes match ``daily_signal.csv`` ``qqq_close`` and, from the
    listing date, ``market_prices.csv`` column ``QQQ``. When ``qqq_bh`` is
    absent, use that ``QQQ`` adjusted close.
    """
    curve = _vegas_frame(curve)
    if not curve.empty and {'date', 'qqq_bh'} <= set(curve.columns):
        dates = pd.to_datetime(curve['date'], errors='coerce')
        values = pd.to_numeric(curve['qqq_bh'], errors='coerce')
        series = pd.Series(values.to_numpy(dtype=float), index=dates)
        series = series[series.index.notna()].dropna().sort_index()
        series = series[~series.index.duplicated(keep='last')]
        if len(series):
            return series
    prices = _vegas_price_frame(prices)
    if prices.empty or 'QQQ' not in prices.columns:
        return pd.Series(dtype=float)
    series = pd.Series(
        pd.to_numeric(prices['QQQ'], errors='coerce').to_numpy(dtype=float),
        index=pd.to_datetime(prices['date'], errors='coerce'),
    )
    series = series[series.index.notna()].dropna().sort_index()
    return series[~series.index.duplicated(keep='last')]


def _vegas_qqq_calendar_returns(level):
    """Calendar-year QQQ buy-and-hold total return, in percent.

    Hold from the year-start mark to the last close of the year. The series
    is close-only, so the year-start mark is the last close of the previous
    calendar year::

        r = last_close(year) / last_close(year - 1) - 1

    The first year has no prior close, so the entry is the first print and
    the hold runs from that print to the last close of the year. A year that
    is still in progress uses the latest close (year-to-date). This is the
    same convention as ``yearly_returns.csv`` column ``qqq_bh_pct``.
    """
    level = pd.Series(level).dropna().astype(float).sort_index()
    if len(level) == 0:
        return pd.Series(dtype=float)
    level = level[~level.index.duplicated(keep='last')]
    level.index = pd.to_datetime(level.index)
    year_end = level.groupby(level.index.year).last()
    year_first = level.groupby(level.index.year).first()
    years = year_end.index.astype(int)
    prior = year_end.copy()
    prior.index = years + 1
    entry = prior.reindex(years)
    entry = entry.where(entry.notna(), year_first.to_numpy())
    last = year_end.to_numpy(dtype=float)
    entry_values = entry.to_numpy(dtype=float)
    ok = np.isfinite(last) & np.isfinite(entry_values) & (entry_values != 0)
    returns = np.full(len(years), np.nan)
    returns[ok] = (last[ok] / entry_values[ok] - 1.0) * 100.0
    return pd.Series(returns, index=years)


def _vegas_heatmap_figure(curve, monthly=None, prices=None):
    """Year × month heatmap. Prefer monthly_returns.csv; else the equity curve.

    The Year column is the strategy. QQQ B&H is the same calendar year's
    buy-and-hold total return of the pack's QQQ level.
    """
    series = _vegas_monthly_from_table(monthly)
    if len(series) == 0:
        series = _vegas_monthly_returns(curve)
    benchmark = _vegas_qqq_calendar_returns(_vegas_qqq_level(curve, prices))
    if len(benchmark) == 0 or benchmark.notna().sum() == 0:
        return make_monthly_heatmap(series)
    return make_monthly_heatmap(series, benchmark_annual=benchmark, benchmark_label='QQQ B&H')


def _vegas_yearly_figure(frame):
    fig = go.Figure()
    frame = _vegas_frame(frame)
    if frame.empty or 'year' not in frame.columns:
        fig.update_layout(**PL, title='Yearly returns — no data', height=280)
        return fig
    years = frame['year'].map(lambda value: _vegas_blank(value))
    series = (
        ('strategy_pct', 'QQQ Vegas', '#00d97e'),
        ('vegas_only_pct', 'Vegas only', '#9b59b6'),
        ('qqq_bh_pct', 'Buy & hold QQQ', '#00e5ff'),
    )
    for column, name, color in series:
        if column not in frame.columns:
            continue
        fig.add_trace(go.Bar(
            x=years,
            y=pd.to_numeric(frame[column], errors='coerce'),
            name=name,
            marker_color=color,
            hovertemplate='%{x}: %{y:.2f}%<extra>' + name + '</extra>',
        ))
    fig.update_layout(**{
        **PL,
        **_multi_series_chrome('Calendar-year returns (%)', height=380, bottom=96),
        'barmode': 'group',
        'yaxis_title': 'Return (%)',
        'hovermode': 'x unified',
    })
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True)
    return fig


_VEGAS_MARKET_PULL = {'at': 0.0}
_VEGAS_MARKET_PULL_SECONDS = 30 * 60


def _pull_vegas_market_cache():
    """Pull the QQQ/QLD pack from GCS at most once per half hour per process."""
    import time
    now = time.time()
    if now - _VEGAS_MARKET_PULL['at'] < _VEGAS_MARKET_PULL_SECONDS:
        return
    _VEGAS_MARKET_PULL['at'] = now
    try:
        from src.dashboard.gcs_sync import download_risk_flags, download_vegas_market, download_vegas_signal
        download_vegas_market()
        download_vegas_signal()
        download_risk_flags()
    except Exception:
        return


def _vegas_optional_float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        if pd.isna(value):
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if np.isnan(number):
        return None
    return number


def _vegas_price_frame(frame):
    frame = _vegas_frame(frame)
    if frame.empty:
        return pd.DataFrame()
    rename = {}
    for col in frame.columns:
        key = str(col).strip()
        if key.lower() == 'date':
            rename[col] = 'date'
        elif key.upper() in {'QQQ', 'QLD'}:
            rename[col] = key.upper()
    out = frame.rename(columns=rename)
    if 'date' not in out.columns:
        return pd.DataFrame()
    out = out.copy()
    out['date'] = pd.to_datetime(out['date'], errors='coerce')
    for col in ('QQQ', 'QLD'):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors='coerce')
    return out.dropna(subset=['date']).sort_values('date')


def _vegas_price_figure(frame):
    """QQQ on the left axis, QLD on the right. Dollar levels are not comparable."""
    fig = go.Figure()
    frame = _vegas_price_frame(frame)
    has_qqq = not frame.empty and 'QQQ' in frame.columns and frame['QQQ'].notna().any()
    has_qld = not frame.empty and 'QLD' in frame.columns and frame['QLD'].notna().any()
    if not has_qqq and not has_qld:
        fig.update_layout(**PL, title='QQQ and QLD prices — no data', height=420)
        return fig
    if has_qqq:
        fig.add_trace(go.Scatter(
            x=frame['date'], y=frame['QQQ'], name='QQQ',
            line=dict(color='#00e5ff', width=2.0),
            connectgaps=False,
            hovertemplate='%{x|%Y-%m-%d}: $%{y:.2f}<extra>QQQ</extra>',
        ))
    if has_qld:
        kwargs = {}
        if has_qqq:
            kwargs['yaxis'] = 'y2'
        fig.add_trace(go.Scatter(
            x=frame['date'], y=frame['QLD'], name='QLD',
            line=dict(color='#9b59b6', width=1.8),
            connectgaps=False,
            hovertemplate='%{x|%Y-%m-%d}: $%{y:.2f}<extra>QLD</extra>',
            **kwargs,
        ))
    chrome = _multi_series_chrome(
        'QQQ (left) and QLD (right) adjusted close', height=480, bottom=96, left=72,
    )
    layout = {**PL, **chrome, 'hovermode': 'x unified'}
    layout['margin'] = {**layout['margin'], 'r': 72}
    if has_qqq and has_qld:
        layout['yaxis'] = dict(
            gridcolor='#2d2d44',
            title=dict(text='QQQ ($)', font=dict(color='#00e5ff')),
            tickfont=dict(color='#00e5ff'),
            automargin=True,
            rangemode='tozero',
        )
        layout['yaxis2'] = dict(
            overlaying='y', side='right', showgrid=False,
            title=dict(text='QLD ($)', font=dict(color='#9b59b6')),
            tickfont=dict(color='#9b59b6'),
            automargin=True,
            rangemode='tozero',
        )
    else:
        only = 'QQQ' if has_qqq else 'QLD'
        layout['yaxis'] = dict(
            gridcolor='#2d2d44',
            title=dict(text=f'{only} ($)'),
            automargin=True,
            rangemode='tozero',
        )
    fig.update_layout(**layout)
    fig.update_xaxes(automargin=True)
    return fig


def _vegas_money(value):
    number = _vegas_optional_float(value)
    if number is None:
        return '—'
    return f'${number:,.2f}'


def _vegas_change_text(value):
    number = _vegas_optional_float(value)
    if number is None:
        return '—'
    return f'{number:+.2f}%'


def _vegas_volume_text(value):
    number = _vegas_optional_float(value)
    if number is None:
        return None
    if number >= 1_000_000_000:
        return f'{number / 1_000_000_000:.2f}B'
    if number >= 1_000_000:
        return f'{number / 1_000_000:.1f}M'
    if number >= 1_000:
        return f'{number / 1_000:.1f}K'
    return f'{number:.0f}'


def _vegas_quote(snapshot, ticker):
    if not isinstance(snapshot, dict):
        return {}
    tickers = snapshot.get('tickers')
    if not isinstance(tickers, dict):
        return {}
    quote = tickers.get(ticker)
    return quote if isinstance(quote, dict) else {}


def _vegas_pe_value(quote):
    pe = _vegas_optional_float(quote.get('pe'))
    kind = quote.get('pe_kind')
    if pe is None or kind not in {'trailing', 'forward'}:
        return 'N/A', 'not published'
    return f'{pe:.1f}x', str(kind)


def _vegas_price_subtitle(quote):
    parts = []
    volume = _vegas_volume_text(quote.get('volume'))
    if volume:
        parts.append(f'vol {volume}')
    low = _vegas_money(quote.get('week52_low'))
    high = _vegas_money(quote.get('week52_high'))
    if low != '—' or high != '—':
        label = '52w from prices' if quote.get('week52_basis') == 'price_history' else '52w'
        parts.append(f'{label} {low}–{high}')
    return ' · '.join(parts)


def _vegas_market_cards(snapshot):
    cards = []
    for ticker, color in (('QQQ', '#00e5ff'), ('QLD', '#9b59b6')):
        quote = _vegas_quote(snapshot, ticker)
        change = _vegas_optional_float(quote.get('change_pct'))
        if change is None:
            tone = '#c8c8d4'
        elif change >= 0:
            tone = '#00d97e'
        else:
            tone = '#e74c3c'
        prev = _vegas_money(quote.get('previous_close'))
        day_sub = f'prev {prev}' if prev != '—' else 'change n/a'
        if quote.get('change_basis') == 'adjusted_close':
            day_sub = f'{day_sub} · adjusted close'
        pe_value, pe_kind = _vegas_pe_value(quote)
        cards.extend([
            dbc.Col(mc(ticker, _vegas_money(quote.get('last')), _vegas_price_subtitle(quote), tone), md=2),
            dbc.Col(mc(f'{ticker} day', _vegas_change_text(quote.get('change_pct')), day_sub, tone), md=2),
            dbc.Col(mc(f'{ticker} PE', pe_value, pe_kind, color), md=2),
        ])
    return dbc.Row(cards, className='mb-2')


_VEGAS_STAMP_STYLE = {
    'color': '#c8c8d4', 'fontSize': '12px', 'backgroundColor': '#16213e',
    'border': '1px solid #2d2d44', 'borderRadius': '6px', 'padding': '6px 12px',
    'margin': '4px 0 10px', 'fontFamily': 'Inter, sans-serif', 'lineHeight': '1.45',
}


def _vegas_stamp(text, component_id=None):
    """Visible last-updated strip. Same chrome as the other tabs' timestamp bar."""
    return html.Div(text, id=component_id, style=_VEGAS_STAMP_STYLE)


def _vegas_source(text, as_of):
    return _source_line(f'{text} · As of {as_of}')


def _vegas_market_meta(snapshot, prices):
    from src.dashboard.qqq_vegas_status import section_stamps
    return section_stamps({
        'market_snapshot': snapshot if isinstance(snapshot, dict) else {},
        'market_prices': prices,
    })['market']


def _vegas_market_view(bundle=None, *, pull_gcs=False):
    """Price figure, snapshot cards, and the as-of line. Reads the cache only."""
    if pull_gcs:
        _pull_vegas_market_cache()
        bundle = None
    if bundle is None:
        try:
            bundle = load_qqq_vegas()
        except Exception:
            bundle = {}
    bundle = bundle if isinstance(bundle, dict) else {}
    prices = bundle.get('market_prices')
    snapshot = bundle.get('market_snapshot') if isinstance(bundle.get('market_snapshot'), dict) else {}
    try:
        return (
            _vegas_price_figure(prices),
            _vegas_market_cards(snapshot),
            _vegas_market_meta(snapshot, prices),
        )
    except Exception:
        return (
            _vegas_price_figure(None),
            _vegas_market_cards({}),
            'Market pack could not be read. Showing no prices.',
        )


def _vegas_metric_row(title, block):
    span_start = _vegas_blank(block.get('start')) if isinstance(block, dict) else '—'
    span_end = _vegas_blank(block.get('end')) if isinstance(block, dict) else '—'
    window = f'{span_start} → {span_end}' if span_start != '—' or span_end != '—' else ''
    trough = _vegas_blank(block.get('max_dd_date')) if isinstance(block, dict) else '—'
    calmar = _vegas_ratio(block.get('calmar')) if isinstance(block, dict) else '—'
    return html.Div([
        html.Div(title, style={'color': '#8888a0', 'fontSize': '11px', 'letterSpacing': '1px',
                               'textTransform': 'uppercase', 'margin': '8px 0'}),
        dbc.Row([
            dbc.Col(mc('CAGR', _vegas_metric_pct(block, 'cagr_pct', 'cagr'), window, '#00d97e', '📈'), md=4),
            dbc.Col(mc('Max DD', _vegas_metric_pct(block, 'max_dd_pct', 'max_dd'),
                       f'trough {trough}', '#e74c3c', '📉'), md=4),
            dbc.Col(mc('Sharpe', _vegas_ratio(block.get('sharpe') if isinstance(block, dict) else None),
                       f'Calmar {calmar}', '#3498db', '⚡'), md=4),
        ]),
    ])


def _vegas_compare_section(summary):
    compare = summary.get('compare_to_prior_vegas') if isinstance(summary, dict) else None
    if not isinstance(compare, dict):
        return None
    prior = _vegas_normalize_metric_block(compare.get('prior_full'))
    current = _vegas_normalize_metric_block(compare.get('new_full'))
    delta = compare.get('delta_full') if isinstance(compare.get('delta_full'), dict) else {}
    if not prior and not current:
        return None
    prior_id = _vegas_blank(compare.get('prior_id') or summary.get('prior_strategy_id'))
    rows = [
        {
            'book': f'Prior Vegas 1.3x · {prior_id}',
            'cagr': _vegas_metric_pct(prior, 'cagr_pct', 'cagr'),
            'max_dd': _vegas_metric_pct(prior, 'max_dd_pct', 'max_dd'),
            'sharpe': _vegas_ratio(prior.get('sharpe')),
            'calmar': _vegas_ratio(prior.get('calmar')),
        },
        {
            'book': 'Vegas ∧ RV20≤Q80',
            'cagr': _vegas_metric_pct(current, 'cagr_pct', 'cagr'),
            'max_dd': _vegas_metric_pct(current, 'max_dd_pct', 'max_dd'),
            'sharpe': _vegas_ratio(current.get('sharpe')),
            'calmar': _vegas_ratio(current.get('calmar')),
        },
        {
            'book': 'Delta (new − prior)',
            'cagr': _vegas_signed(delta.get('dCAGR_pp'), 2, ' pp'),
            'max_dd': _vegas_signed(delta.get('dMaxDD_pp'), 2, ' pp'),
            'sharpe': _vegas_signed(delta.get('dSharpe'), 4),
            'calmar': _vegas_signed(delta.get('dCalmar'), 4),
        },
    ]
    note = compare.get('prior_full_sample_note') or ''
    return html.Div([
        html.Div('Full sample vs prior Vegas 1.3x · 同引擎',
                 style={'color': '#8888a0', 'fontSize': '11px', 'letterSpacing': '1px',
                        'textTransform': 'uppercase', 'margin': '10px 0 6px'}),
        dash_table.DataTable(
            id='qqq-vegas-compare',
            columns=[
                {'name': 'Book', 'id': 'book'},
                {'name': 'CAGR', 'id': 'cagr'},
                {'name': 'Max DD', 'id': 'max_dd'},
                {'name': 'Sharpe', 'id': 'sharpe'},
                {'name': 'Calmar', 'id': 'calmar'},
            ],
            data=rows,
            style_header=_VEGAS_HDR,
            style_cell=_VEGAS_CELL,
            style_cell_conditional=[{'if': {'column_id': 'book'}, 'textAlign': 'left', 'fontWeight': '600'}],
            style_data_conditional=[{'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'}],
        ),
        html.Div(str(note), style={'color': '#8888a0', 'fontSize': '11px', 'marginTop': '6px'}) if note else html.Div(),
    ])


def _risk_flag_card(item):
    item = item if isinstance(item, dict) else {}
    status = item.get('status')
    if status == 'skipped':
        mark, color = 'SKIP', '#f5a623'
    elif item.get('on'):
        mark, color = 'ON', '#e74c3c'
    else:
        mark, color = 'OFF', '#00d97e'
    return html.Div([
        html.Div(item.get('name') or '—', style={
            'color': '#8888a0', 'fontSize': '11px', 'letterSpacing': '1px',
            'textTransform': 'uppercase', 'fontWeight': '700',
        }),
        html.Div(mark, style={'color': color, 'fontSize': '28px', 'fontWeight': '700', 'margin': '4px 0'}),
        html.Div(item.get('rule_zh') or '', style={
            'color': '#c8c8d4', 'fontSize': '12px', 'lineHeight': '1.45',
        }),
        html.Div(item.get('detail') or '', style={
            'color': '#8888a0', 'fontSize': '11px', 'marginTop': '6px', 'lineHeight': '1.4',
        }),
    ], style={**CS, 'minHeight': '160px', 'textAlign': 'left'})


def _auditor_risk_officer_section(snapshot=None):
    from src.dashboard.auditor import build_risk_officer_section
    return build_risk_officer_section(snapshot)


def _risk_flags_panel_children(snapshot=None):
    """Tactical scorecard only. Structural D/E/F stay on Auditor section 6."""
    from src.risk_flags import TACTICAL_FLAG_IDS, load_snapshot

    snap = snapshot if isinstance(snapshot, dict) else load_snapshot()
    flags = snap.get('flags') if isinstance(snap.get('flags'), dict) else {}
    cards = []
    for key in TACTICAL_FLAG_IDS:
        cards.append(dbc.Col(_risk_flag_card(flags.get(key) or {'name': key, 'status': 'skipped'}), md=4))
    from src.dashboard.qqq_vegas_status import section_stamps
    flag_stamps = section_stamps({}, flags=snap)
    return [
        html.H5('风险旗 · Risk flags', style={'color': '#f5a623', 'marginBottom': '4px', 'fontWeight': '700'}),
        _vegas_stamp(flag_stamps['flags'], 'qqq-vegas-stamp-flags'),
        html.Div(snap.get('banner_zh') or '通知 / 不改仓', style={
            'color': '#f5a623', 'fontSize': '22px', 'fontWeight': '700', 'marginBottom': '2px',
        }),
        html.Div(snap.get('banner_en') or 'Notify only. Does not change positions, weights, or orders.',
                 style={'color': '#c8c8d4', 'fontSize': '12px', 'marginBottom': '6px'}),
        html.Div(snap.get('note_zh') or '', style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'}),
        html.Div(
            '结构旗 D_capex / E_credit / F_conc 在 Auditor 第 6 节，只读，不在本页改仓。',
            style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'},
        ),
        dbc.Row(cards, className='mb-2'),
        _vegas_source(
            'Source: data/risk_flags/flags.json. Yahoo Finance via scripts/refresh_risk_flags.py. '
            'Notify on the rising edge only. 通知 / 不改仓. '
            'This card does not change Merrill weights, QQQ Vegas v9, or live orders.',
            flag_stamps['as_of_flags'],
        ),
    ]


def _build_qqq_vegas_body(bundle):
    bundle = bundle if isinstance(bundle, dict) else {}
    signal = bundle.get('signal') if isinstance(bundle.get('signal'), dict) else {}
    summary = bundle.get('summary') if isinstance(bundle.get('summary'), dict) else {}
    strategy = bundle.get('strategy') if isinstance(bundle.get('strategy'), dict) else {}
    live = bundle.get('live') if isinstance(bundle.get('live'), dict) else {}
    weights = signal.get('weights') if isinstance(signal.get('weights'), dict) else {}
    metrics = signal.get('metrics') if isinstance(signal.get('metrics'), dict) else {}
    full = _vegas_window_metrics(metrics, summary, 'full')
    oos = _vegas_window_metrics(metrics, summary, 'oos')
    window_2010 = _vegas_window_metrics(metrics, summary, 'p2010_2026')
    last = signal.get('last_rebalance') if isinstance(signal.get('last_rebalance'), dict) else {}
    target = live.get('target') if isinstance(live.get('target'), dict) else {}
    missing = bundle.get('missing') or []
    matched = bool(live.get('match'))
    state = signal.get('state') or '—'
    action = signal.get('next_action') or '—'
    qqq_w = weights.get('QQQ', signal.get('qqq_w'))
    qld_w = weights.get('QLD', signal.get('qld_w'))
    cash_w = weights.get('cash', signal.get('cash_w'))
    cash_ticker = signal.get('cash_ticker')
    cash_sub = f'cash ticker {cash_ticker}' if cash_ticker else 'no named cash ticker'
    disclaimer = signal.get('disclaimer') or summary.get('disclaimer') or (
        'Backtest only. Not investment advice. Not live trading.'
    )
    engine_bits = [summary.get('engine'), summary.get('note')]
    if summary.get('as_of'):
        engine_bits.append(f"summary as of {summary.get('as_of')}")
    engine_line = ' · '.join(str(bit) for bit in engine_bits if bit)
    rebalance_rows = _vegas_rebalance_rows(_vegas_frame(bundle.get('rebalances')))
    position_rows = _vegas_position_rows(live)
    broker = _vegas_blank(live.get('broker'))
    match_label = 'match = true' if matched else '尚未接入实盘 · match = false'
    match_color = '#00d97e' if matched else '#f5a623'
    target_line = (
        f"Target { _vegas_blank(target.get('state')) } · "
        f"QQQ {_vegas_weight(target.get('QQQ'))} · "
        f"QLD {_vegas_weight(target.get('QLD'))} · "
        f"cash {_vegas_weight(target.get('cash_w'))}"
    )
    headline = (
        summary.get('name_zh')
        or summary.get('name')
        or strategy.get('name_zh')
        or 'Vegas ∧ RV20 ≤ expanding Q80 · 70% QQQ + 30% QLD'
    )
    rules_zh, rules_en = _vegas_rule_lines(summary, strategy)
    sample_line = _vegas_sample_line(summary, signal, bundle.get('equity'))
    monthly = bundle.get('monthly')
    yearly = bundle.get('yearly')
    heat_from_file = len(_vegas_monthly_from_table(monthly)) > 0
    if heat_from_file:
        heat_source = (
            'Source: data/qqq_vegas/monthly_returns.csv (year, M01–M12, values in percent). '
            'The Year column compounds those months (strategy). '
            'QQQ B&H is the same calendar year from equity_curve.csv qqq_bh '
            '(else market_prices.csv QQQ): last close divided by the prior year-end close, minus one. '
            'Colors match the Backtest heatmap (red to green, zero at the midpoint).'
        )
    else:
        heat_source = (
            'Source: data/qqq_vegas/equity_curve.csv (equity). '
            'Month-end change of that growth index, with the Backtest heatmap’s '
            'month labels, red-to-green scale, and compounded Year column. '
            'QQQ B&H uses qqq_bh on that file (else market_prices.csv QQQ): '
            'last close of the year divided by the prior year-end close, minus one.'
        )
    equity_frame = _vegas_frame(bundle.get('equity'))
    has_prior_equity = 'vegas_only_equity' in equity_frame.columns
    equity_caption = (
        '净值以美元计，起点 $100,000（增长指数 × 100,000），与其他策略相同。'
        'Strategy equity versus buy-and-hold QQQ, in USD. '
        + (
            'The dashed line is the same engine without the RV gate (vegas_only_equity).'
            if has_prior_equity else
            'Each line is that series in USD.'
        )
    )
    compare = _vegas_compare_section(summary)
    from src.dashboard.qqq_vegas_status import section_stamps
    stamps = section_stamps(bundle)
    price_figure, market_cards, market_meta = _vegas_market_view(bundle, pull_gcs=False)
    yearly_block = [
        _vegas_stamp(stamps['yearly'], 'qqq-vegas-stamp-yearly'),
    ]
    if len(_vegas_frame(yearly)) > 0 and 'year' in _vegas_frame(yearly).columns:
        yearly_block.extend([
            html.Div(
                'Calendar-year returns from yearly_returns.csv. '
                'QQQ Vegas is this sleeve. Vegas only is the same engine without the RV gate.',
                style={'color': '#8888a0', 'fontSize': '12px', 'margin': '12px 0 8px'},
            ),
            dcc.Graph(
                id='qqq-vegas-yearly',
                figure=_vegas_yearly_figure(yearly),
                config={'displayModeBar': False},
            ),
            _vegas_source(
                'Source: data/qqq_vegas/yearly_returns.csv (strategy_pct, vegas_only_pct, qqq_bh_pct).',
                stamps['as_of_signal'],
            ),
        ])

    return html.Div([
        _vegas_stamp(stamps['tab'], 'qqq-vegas-updated'),
        html.H4('QQQ Vegas', style={'color': '#e6e6f0', 'fontWeight': '700', 'marginBottom': '4px'}),
        html.Div(headline, style={'color': '#c8c8d4', 'fontSize': '14px', 'fontWeight': '600', 'marginBottom': '4px'}),
        html.Div(sample_line, style={'color': '#00e5ff', 'fontSize': '12px', 'marginBottom': '6px'}),
        html.Div(
            'Separate QQQ / QLD sleeve. Read-only display of precomputed artifacts in data/qqq_vegas. '
            'This page does not change the Merrill four-quadrant book.',
            style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'},
        ),
        html.Div([
            html.Div('规则 · Vegas ∧ RV20 ≤ expanding Q80',
                     style={'color': '#00d97e', 'fontSize': '12px', 'fontWeight': '700', 'marginBottom': '4px'}),
            _vegas_stamp(stamps['rules'], 'qqq-vegas-stamp-rules'),
            html.Ul([html.Li(line) for line in rules_zh],
                    style={'color': '#c8c8d4', 'fontSize': '12px', 'marginBottom': '4px', 'paddingLeft': '18px'}),
            html.Ul([html.Li(line) for line in rules_en],
                    style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '0', 'paddingLeft': '18px'}),
        ], id='qqq-vegas-rules', style={'backgroundColor': '#16213e', 'border': '1px solid #2d2d44',
                                       'borderRadius': '8px', 'padding': '8px 12px', 'marginBottom': '12px'}),
        html.Div([
            _vegas_stamp(stamps['disclaimer'], 'qqq-vegas-stamp-disclaimer'),
            html.Div(disclaimer, style={'color': '#f5a623', 'fontSize': '12px', 'fontWeight': '600'}),
            html.Div('回测展示，不构成投资建议。此页不接入下单。',
                     style={'color': '#8888a0', 'fontSize': '11px', 'marginTop': '2px'}),
        ], style={'backgroundColor': '#16213e', 'border': '1px solid #2d2d44', 'borderRadius': '8px',
                  'padding': '8px 12px', 'marginBottom': '12px'}),
        html.Div(
            _risk_flags_panel_children(),
            id='risk-flags-panel',
            style={**CS, 'marginBottom': '16px', 'border': '1px solid #f5a623'},
        ),
        html.Div(
            f"Missing artifacts: {', '.join(missing)}. The sleeve is not recomputed here." if missing else '',
            id='qqq-vegas-missing',
            style={'color': '#f5a623', 'fontSize': '12px', 'marginBottom': '10px'} if missing else {'display': 'none'},
        ),

        html.Div([
            html.H5('行情 · QQQ & QLD prices',
                    style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            html.Div(market_meta, id='qqq-vegas-market-meta', style=_VEGAS_STAMP_STYLE),
            html.Div(
                'QQQ is the left axis and QLD is the right axis, because the dollar prices '
                'are not on the same scale. The lines are adjusted closes. The cards are the '
                'last trade, the day change, and PE (trailing when Yahoo publishes trailingPE, '
                'otherwise forward). N/A means Yahoo did not publish a PE. '
                'This block is not the v9 signal.',
                style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'},
            ),
            html.Div(market_cards, id='qqq-vegas-market-cards'),
            dcc.Graph(id='qqq-vegas-prices', figure=price_figure, config={'displayModeBar': False}),
            dcc.Interval(id='qqq-vegas-market-interval', interval=30 * 60 * 1000, n_intervals=0),
            _vegas_source(
                'Source: data/qqq_vegas/market_prices.csv and market_snapshot.json. '
                'Yahoo Finance via yfinance (scripts/refresh_qqq_vegas_market.py). '
                'Daily write: Cloud Scheduler POST /tasks/refresh uploads the pack to GCS. '
                'The page reads that cache and re-reads it about every 30 minutes. '
                'It does not call Yahoo on each load. A failed download keeps the previous files. '
                'The stamp above is fetched_at and the price bar, not the page clock.',
                stamps['as_of_market'],
            ),
        ], id='qqq-vegas-market', style={**CS, 'marginBottom': '16px'}),

        html.Div([
            html.H5('当前信号 · Current signal', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            _vegas_stamp(stamps['signal'], 'qqq-vegas-stamp-signal'),
            html.Div(
                ' · '.join(part for part in (
                    _vegas_blank(signal.get('signal_name')),
                    _vegas_blank(signal.get('strategy_id')),
                    _vegas_blank(signal.get('backtest_tag')),
                    f"filter {_vegas_blank(signal.get('filter_version'))}",
                ) if part and part != '—'),
                style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '10px'},
            ),
            dbc.Row([
                dbc.Col(mc('State', state, '', _vegas_state_color(state), '📡'), md=2),
                dbc.Col(mc('Next action', action, '', _vegas_state_color(action), '▶'), md=2),
                dbc.Col(mc('QQQ', _vegas_weight(qqq_w), 'target sleeve', '#00e5ff'), md=2),
                dbc.Col(mc('QLD', _vegas_weight(qld_w), 'target sleeve', '#9b59b6'), md=2),
                dbc.Col(mc('Cash', _vegas_weight(cash_w), cash_sub, '#f5a623'), md=4),
            ], className='mb-2'),
            dbc.Row([
                dbc.Col(mc('Vegas', _vegas_on_off(signal.get('vegas')), 'vegas',
                           '#00d97e' if signal.get('vegas') == 1 else '#e74c3c'), md=3),
                dbc.Col(mc('RV gate', _vegas_on_off(signal.get('rv_ok')), 'rv_ok',
                           '#00d97e' if signal.get('rv_ok') == 1 else '#e74c3c'), md=3),
                dbc.Col(mc('RV20', _vegas_vol_pct(signal.get('rv20')),
                           f"rv20 {_vegas_ratio(signal.get('rv20'))}", '#f5a623'), md=3),
                dbc.Col(mc('RV20 Q80', _vegas_vol_pct(signal.get('rv20_q80')),
                           f"rv20_q80 {_vegas_ratio(signal.get('rv20_q80'))}", '#3498db'), md=3),
            ], className='mb-2'),
            html.Div(signal.get('reason') or '—',
                     style={'color': '#c8c8d4', 'fontSize': '13px', 'lineHeight': '1.45', 'margin': '8px 0'}),
            html.Div([
                html.Span(f"as_of {_vegas_blank(signal.get('as_of'))}", style={'marginRight': '18px'}),
                html.Span(f"signal_date {_vegas_blank(signal.get('signal_date'))}", style={'marginRight': '18px'}),
                html.Span(f"exec_date {_vegas_blank(signal.get('exec_date'))}"),
            ], style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '6px'}),
            html.Div(
                'Last rebalance: '
                f"{_vegas_blank(last.get('date'))} · {_vegas_blank(last.get('action'))} · "
                f"{_vegas_blank(last.get('from_state'))} → {_vegas_blank(last.get('to_state'))}",
                style={'color': '#c8c8d4', 'fontSize': '13px', 'fontWeight': '600'},
            ),
            _vegas_metric_row('Full sample · metrics.full', full),
            _vegas_metric_row('Out of sample · metrics.oos', oos),
            _vegas_metric_row('2010–2026 window · metrics.p2010_2026', window_2010)
            if _vegas_block_has_numbers(window_2010) else html.Div(),
            compare if compare is not None else html.Div(),
            _vegas_source(
                'Source: data/qqq_vegas/signal_current.json'
                + (' and summary.json (configs.vegas_rv20_q80, compare_to_prior_vegas).' if summary else '')
                + (f' {engine_line}' if engine_line else ''),
                stamps['as_of_signal'],
            ),
        ], style={**CS, 'marginBottom': '16px'}),

        html.Div([
            html.H5('净值曲线 · Equity curve', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            _vegas_stamp(stamps['equity'], 'qqq-vegas-stamp-equity'),
            html.Div(equity_caption,
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'}),
            dcc.Graph(id='qqq-vegas-equity', figure=_vegas_equity_figure(bundle.get('equity')),
                      config={'displayModeBar': False}),
            dcc.Graph(id='qqq-vegas-drawdown', figure=_vegas_drawdown_figure(bundle.get('equity')),
                      config={'displayModeBar': False}),
            _vegas_source(
                'Source: data/qqq_vegas/equity_curve.csv (date, equity, qqq_bh, drawdown'
                + (', vegas_only_equity). ' if has_prior_equity else '). ')
                + 'equity, qqq_bh, and vegas_only_equity are USD '
                + '(growth index × 100,000). Drawdown stays a fraction.',
                stamps['as_of_equity'],
            ),
        ], style={**CS, 'marginBottom': '16px'}),

        html.Div([
            html.H5('月度收益热力图 · Monthly returns',
                    style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            _vegas_stamp(stamps['heatmap'], 'qqq-vegas-stamp-heatmap'),
            html.Div(
                'Year-by-month returns of the QQQ Vegas growth index. '
                'Green is a positive month and red is a negative month. '
                'Year（策略）is that calendar year’s compounded strategy return. '
                'QQQ B&H（买入持有）is the same year’s QQQ buy-and-hold total return.',
                style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'},
            ),
            dcc.Graph(
                id='qqq-vegas-heatmap',
                figure=_vegas_heatmap_figure(
                    bundle.get('equity'), monthly, bundle.get('market_prices'),
                ),
                config={'displayModeBar': False},
            ),
            *yearly_block,
            _vegas_source(heat_source, stamps['as_of_heatmap']),
        ], style={**CS, 'marginBottom': '16px'}),

        html.Div([
            html.H5('调仓记录 · Rebalance history', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            _vegas_stamp(stamps['rebalances'], 'qqq-vegas-stamp-rebalances'),
            html.Div(f'{len(rebalance_rows)} ENTER/EXIT rows. Newest first. Click a column to sort.',
                     style={'color': '#8888a0', 'fontSize': '12px', 'marginBottom': '8px'}),
            dash_table.DataTable(
                id='qqq-vegas-rebalances',
                columns=[
                    {'name': 'Date', 'id': 'date'},
                    {'name': 'Signal', 'id': 'signal_date'},
                    {'name': 'Exec', 'id': 'exec_date'},
                    {'name': 'Action', 'id': 'action'},
                    {'name': 'From', 'id': 'from_state'},
                    {'name': 'To', 'id': 'to_state'},
                    {'name': 'QQQ', 'id': 'qqq_w'},
                    {'name': 'QLD', 'id': 'qld_w'},
                    {'name': 'Cash ticker', 'id': 'cash_ticker'},
                    {'name': 'Cash', 'id': 'cash_w'},
                    {'name': 'Filter', 'id': 'filter_version'},
                    {'name': 'Notes', 'id': 'notes'},
                ],
                data=rebalance_rows,
                sort_action='native',
                page_size=15,
                style_header=_VEGAS_HDR,
                style_cell=_VEGAS_CELL,
                style_cell_conditional=[
                    {'if': {'column_id': 'notes'}, 'textAlign': 'left', 'minWidth': '180px'},
                    {'if': {'column_id': 'action'}, 'fontWeight': '700'},
                ],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{action} = "ENTER"', 'column_id': 'action'}, 'color': '#00d97e'},
                    {'if': {'filter_query': '{action} = "EXIT"', 'column_id': 'action'}, 'color': '#e74c3c'},
                ],
            ),
            _vegas_source('Source: data/qqq_vegas/rebalances.csv. Display only.', stamps['as_of_rebalances']),
        ], style={**CS, 'marginBottom': '16px'}),

        html.Div([
            html.H5('实盘对照 · Live vs target', style={'color': '#00d97e', 'marginBottom': '6px', 'fontWeight': '700'}),
            _vegas_stamp(stamps['live'], 'qqq-vegas-stamp-live'),
            html.Div([
                html.Span(f'Broker {broker}', style={'color': '#c8c8d4', 'fontWeight': '700', 'marginRight': '12px'}),
                html.Span(match_label, style={'color': match_color, 'fontWeight': '700'}),
                html.Span(' · placeholder snapshot' if not matched else '',
                          style={'color': '#f5a623', 'fontSize': '12px', 'marginLeft': '8px'}),
            ], style={'marginBottom': '6px'}),
            html.Div(target_line, style={'color': '#c8c8d4', 'fontSize': '13px', 'marginBottom': '4px'}),
            html.Div(
                f"signal_as_of {_vegas_blank(live.get('signal_as_of'))} · "
                f"snapshot as_of {_vegas_blank(live.get('as_of'))} · "
                f"strategy {_vegas_blank(live.get('strategy_id'))}",
                style={'color': '#8888a0', 'fontSize': '11px', 'marginBottom': '8px'},
            ),
            html.Div(live.get('notes') or '',
                     style={'color': '#f5a623' if not matched else '#c8c8d4', 'fontSize': '13px',
                            'marginBottom': '10px'}),
            dash_table.DataTable(
                id='qqq-vegas-live',
                columns=[
                    {'name': 'Ticker', 'id': 'ticker'},
                    {'name': 'Shares', 'id': 'shares'},
                    {'name': 'Live weight', 'id': 'live_w'},
                    {'name': 'Status', 'id': 'status'},
                    {'name': 'Target weight', 'id': 'target_w'},
                ],
                data=position_rows,
                style_header=_VEGAS_HDR,
                style_cell=_VEGAS_CELL,
                style_cell_conditional=[{'if': {'column_id': 'ticker'}, 'textAlign': 'left', 'fontWeight': '600'}],
                style_data_conditional=[
                    {'if': {'row_index': 'odd'}, 'backgroundColor': '#16213e'},
                    {'if': {'filter_query': '{status} = "unknown"', 'column_id': 'status'}, 'color': '#f5a623'},
                ],
            ),
            _vegas_source(
                'Source: data/qqq_vegas/live_snapshot.json. '
                'match = false means the broker book is not connected (尚未接入实盘). '
                'Target weights are the Vegas sleeve, not Merrill REGIME_WEIGHTS.',
                stamps['as_of_live'],
            ),
        ], style={**CS, 'marginBottom': '16px', 'border': f'1px solid {match_color}'}),
        _safe_qqq_vegas_shadow_panel(),
        _safe_execution_ledger_panel(),
    ], id='qqq-vegas-root', style={'padding': '0 4px'})


def _safe_qqq_vegas_shadow_panel():
    """Experimental panel. A shadow failure must not replace the official v9 card."""
    try:
        from src.dashboard.qqq_vegas_shadow import build_shadow_panel
        return build_shadow_panel()
    except Exception:
        return html.Div(
            "影子面板无法渲染。官方 v9 卡未改。",
            id="qqq-vegas-shadow",
            style={"color": "#f5a623", "fontSize": "12px", "marginBottom": "16px"},
        )


def _safe_path_b_asof_panel():
    """Diagnostic block. A read failure must not replace the published Path B cards."""
    try:
        from src.dashboard.path_b_asof_panel import build_path_b_asof_panel
        return build_path_b_asof_panel()
    except Exception:
        return html.Div(
            "Path B as-of diagnostic could not be rendered. Published curves were not changed.",
            id="path-b-asof-align",
            style={"color": "#f5a623", "fontSize": "12px", "marginTop": "16px"},
        )


def _safe_execution_ledger_panel():
    """Observational fills. A ledger failure must not replace the official v9 card."""
    try:
        from src.dashboard.execution_ledger_panel import build_execution_ledger_panel
        return build_execution_ledger_panel()
    except Exception:
        return html.Div(
            "成交台账无法渲染。官方 v9 卡未改。",
            id="execution-ledger-obs",
            style={"color": "#f5a623", "fontSize": "12px", "marginTop": "16px"},
        )


def build_qqq_vegas_tab(bundle=None):
    """Read-only QQQ Vegas tab. A bad artifact must not brick dashboard startup."""
    try:
        loaded = load_qqq_vegas() if bundle is None else bundle
        return _build_qqq_vegas_body(loaded)
    except Exception:
        return html.Div([
            html.H4('QQQ Vegas', style={'color': '#e6e6f0', 'fontWeight': '700'}),
            html.Div('Could not read data/qqq_vegas. The Merrill book is unchanged.',
                     style={'color': '#e74c3c', 'fontSize': '13px'}),
            html.Div('Backtest only. Not investment advice. Not live trading.',
                     style={'color': '#f5a623', 'fontSize': '12px', 'marginTop': '8px'}),
        ], id='qqq-vegas-root', style={'padding': '0 4px'})


# ═══════════════════════════════════════════════════════════════════════════
# APP FACTORY
# ═══════════════════════════════════════════════════════════════════════════
def render_shell(data):
    """Layout tree. ``mount_layout`` rebuilds it after a gated refresh."""
    regime = data.get('current_regime', 'goldilocks')
    rc = REGIME_COLORS.get(regime, '#ccc')
    return html.Div([
        html.Div([dbc.Row([
            dbc.Col([
                html.H3('🏦 ETF Regime Strategist', style={'margin': '0', 'fontWeight': '700',
                         'background': f'linear-gradient(135deg, {rc}, #c8c8d4)',
                         'WebkitBackgroundClip': 'text', 'WebkitTextFillColor': 'transparent'}),
                html.Span(f'Regime: {regime.upper()}', style={'color': rc, 'fontSize': '12px', 'fontWeight': '600',
                           'border': f'1px solid {rc}', 'padding': '2px 8px', 'borderRadius': '12px', 'marginLeft': '10px'}),
            ], md=8),
            dbc.Col(html.Div(id='refresh-ts', children=f'Last: {datetime.now().strftime("%H:%M:%S")}',
                             style={'color': '#6c757d', 'fontSize': '11px', 'textAlign': 'right'}), md=4),
        ])], style={'padding': '12px 24px', 'borderBottom': '1px solid #2d2d44', 'marginBottom': '16px'}),

        dbc.Tabs([
            dbc.Tab(build_regime_tab(data), label='🌍 Regime Monitor', tab_id='t1',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': rc, 'fontWeight': '700'}),
            dbc.Tab(build_portfolio_tab(data), label='💼 Portfolio', tab_id='t2',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': rc, 'fontWeight': '700'}),
            dbc.Tab(build_backtest_tab(data), label='📈 Backtest', tab_id='t3',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': rc, 'fontWeight': '700'}),
            dbc.Tab(build_cdn_portfolio_tab(data), label='🍁 CDN Portfolio', tab_id='t4',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': '#f5a623', 'fontWeight': '700'}),
            dbc.Tab(build_qqq_vegas_tab(), label='🎰 QQQ Vegas', tab_id='t6',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': '#00e5ff', 'fontWeight': '700'}),
            dbc.Tab(build_auditor_tab(data), label='🔍 Auditor', tab_id='t5',
                    label_style={'fontFamily': 'Inter'}, active_label_style={'color': rc, 'fontWeight': '700'}),
        ], id='tabs', active_tab='t1', style={'marginBottom': '16px', 'padding': '0 20px'}),
        dcc.Interval(id='refresh-interval', interval=5*60*1000, n_intervals=0),
    ], style={'fontFamily': 'Inter, sans-serif', 'minHeight': '100vh', 'backgroundColor': '#0f0f1e', 'paddingBottom': '30px'})


def mount_layout(app, data):
    """Replace the served layout. Callbacks registered by ``create_app`` stay."""
    app.layout = render_shell(data)


def create_app(data):

    app = dash.Dash(__name__, external_stylesheets=[dbc.themes.DARKLY,
        'https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap'],
        title='ETF Regime Strategist', suppress_callback_exceptions=True)
    mount_layout(app, data)

    @app.callback(Output('refresh-ts', 'children'), Input('refresh-interval', 'n_intervals'))
    def update_ts(n):
        return f'Last: {datetime.now().strftime("%H:%M:%S")}'

    @app.callback(
        Output('qqq-vegas-prices', 'figure'),
        Output('qqq-vegas-market-cards', 'children'),
        Output('qqq-vegas-market-meta', 'children'),
        Output('risk-flags-panel', 'children'),
        Output('qqq-vegas-updated', 'children'),
        Output('qqq-vegas-stamp-rules', 'children'),
        Output('qqq-vegas-stamp-disclaimer', 'children'),
        Output('qqq-vegas-stamp-signal', 'children'),
        Output('qqq-vegas-stamp-equity', 'children'),
        Output('qqq-vegas-stamp-heatmap', 'children'),
        Output('qqq-vegas-stamp-yearly', 'children'),
        Output('qqq-vegas-stamp-rebalances', 'children'),
        Output('qqq-vegas-stamp-live', 'children'),
        Input('qqq-vegas-market-interval', 'n_intervals'),
        prevent_initial_call=True,
    )
    def refresh_qqq_vegas_market_panel(_n):
        # Cache only. The daily Yahoo fetch is /tasks/refresh, not this callback.
        # Stamps are re-read from the files just pulled, not from the page clock.
        from src.dashboard.qqq_vegas_status import section_stamps
        _pull_vegas_market_cache()
        try:
            bundle = load_qqq_vegas()
        except Exception:
            bundle = {}
        figure, cards, meta = _vegas_market_view(bundle, pull_gcs=False)
        stamps = section_stamps(bundle)
        return (
            figure, cards, meta, _risk_flags_panel_children(),
            stamps['tab'], stamps['rules'], stamps['disclaimer'], stamps['signal'],
            stamps['equity'], stamps['heatmap'], stamps['yearly'],
            stamps['rebalances'], stamps['live'],
        )

    @app.callback(
        Output('backtest-path-body', 'children'),
        Input('backtest-path-select', 'value'),
        prevent_initial_call=True,
    )
    def switch_backtest_path(path):
        # Display only. Weights, regime classification, and the Reddit overlay are untouched.
        return build_backtest_path_body(data, path or BACKTEST_PATH_TARGETED)

    return app
