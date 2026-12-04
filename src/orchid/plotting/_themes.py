"""Theme definitions for the DashPlotter.

Each theme is a flat dict consumed by two layers kept in lock-step:

1. DOM chrome — ``#lp-root`` carries a ``theme-<key>`` className.  The
   matching block in ``assets/style.css`` sets CSS custom properties
   (``--surface``, ``--panel``, ``--accent``, ``--trace-*``, …).

2. Plotly figures — ``plotly_template(theme)`` returns a layout dict
   merged into each figure when it is built or re-themed.

To add a new theme: add an entry here **and** a matching
``.theme-<key> { … }`` block in ``assets/style.css``.
"""

from __future__ import annotations

import plotly.colors

THEMES: dict[str, dict] = {
    # the default: the warm palette (docs/orchid_theme/orchid-theme-warm.md; the same values as liveplot.css
    # .theme-orchid and viewer.css #lp-root.theme-orchid). Gold is for attention only: it is no colour of the plots.
    "orchid": {
        "name": "Orchid",
        "sub": "Default · warm",
        "mode": "light",
        "font": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --mono in liveplot.css: tick labels
        "surface": "#EEECE6",          # bg: brand cream
        "panel": "#FFFFFF",            # brand white
        "panel_border": "#DEDBD3",     # border
        "hairline": "#ECE9E2",         # hair: gridlines, dividers
        "axis": "#A8A49B",             # axis lines
        "ink": "#0B0B0B",              # text: brand near-black
        "ink_mute": "#52514E",         # muted: brand warm grey
        "ink_faint": "#52514E",
        "accent": "#1F4D3A",           # brand deep green: active, selected; never a data trace
        "accent_soft": "#E4ECE7",      # accent-tint
        "on_accent": "#FFFFFF",
        "ok": "#2F7A55",               # live
        "live": "#2F7A55",             # the live row of a sweep plot, a line's newest point
        "err": "#B3412E",              # danger
        "traces": ["#0B0B0B", "#2f6f8f", "#7A5A12"],      # single traces in near-black
        "swatches": ["#1F4D3A", "#F3D27F", "#EEECE6"],    # the Appearance picker's preview: green, gold, cream
        # heatmaps: green–cream–gold, for all data (Colours picks another); centred on 0 when the data has both signs
        # (figures._signed decides from the data), else spread over the data's range
        "centre_signed": True,
        "colorscale": [
            [0.00, "#0F2E22"], [0.17, "#1F4D3A"], [0.33, "#7FA08D"], [0.50, "#F2F0EA"],
            [0.67, "#E6C77A"], [0.83, "#B8913A"], [1.00, "#6E5418"],
        ],
        "plot_bg": "#FFFFFF",
        # a line plot's one trace per outer value: lightness runs along it (dark to light; dim to bright on a dark
        # theme) and its hue stays clear of the live colour, which marks the row being measured
        "sweep_colorscale": [[0.0, "#14324f"], [0.33, "#2f6f8f"], [0.67, "#5fa8a0"], [1.0, "#a8d5b8"]],
    },
    # Dark Orchid: the same palette on black (liveplot.css .theme-orchid-dark, viewer.css #lp-root.theme-orchid-dark).
    # Gold is the accent here (13:1 on black); the live colour is a lighter green (the deep green is 2:1 on black);
    # attention is amber, so it never looks like a selected state.
    "orchid-dark": {
        "name": "Dark Orchid",
        "sub": "Dark · gold accent",
        "mode": "dark",
        "font": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --mono in liveplot.css: tick labels
        "surface": "#0B0B0B",
        "panel": "#171715",
        "panel_border": "#31312E",
        "hairline": "#262624",
        "axis": "#6E6B64",
        "ink": "#EEECE6",
        "ink_mute": "#A8A49B",
        "ink_faint": "#A8A49B",
        "accent": "#F3D27F",
        "accent_soft": "#363124",
        "on_accent": "#0B0B0B",
        "ok": "#6FB08F",
        "live": "#6FB08F",
        "err": "#E07A65",
        "traces": ["#EEECE6", "#7FB6D9", "#B9A3D9"],      # single traces in cream
        "swatches": ["#0B0B0B", "#F3D27F", "#6FB08F"],
        # heatmaps: green–dark–gold, the dark middle near the card's colour (0 recedes, both signs stand out); for all
        # data, centred on 0 when it has both signs
        "centre_signed": True,
        "colorscale": [
            [0.00, "#C2E3D1"], [0.17, "#6FB08F"], [0.33, "#2F5E47"], [0.50, "#2A2926"],
            [0.67, "#7A5E1E"], [0.83, "#C9A54F"], [1.00, "#F7E2A8"],
        ],
        "plot_bg": "#171715",
        # dim to bright blue: clear of the live green and the gold accent
        "sweep_colorscale": [[0.0, "#23415E"], [0.33, "#3E7CA6"], [0.67, "#7FB6D9"], [1.0, "#C9E3F2"]],
    },
    "t1000": {
        "name": "T1000",
        "sub": "Braun homage · warm cream",
        "mode": "light",
        "font": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --mono in liveplot.css: tick labels
        "surface": "#e8e2d4",
        "panel": "#f1ecde",
        "panel_border": "#d2cab8",
        "hairline": "#c8c0ac",
        "ink": "#1f1b15",
        "ink_mute": "#5a5142",
        "ink_faint": "#6b6255",
        "accent": "#cc5500",
        "accent_soft": "rgba(204, 85, 0, 0.12)",
        "on_accent": "#fff",
        "ok": "#4a6b2a",
        "live": "#4a6b2a",                # the live row of a sweep plot, a line's newest point
        "err": "#a83a1f",
        "traces": ["#1f1b15", "#cc5500", "#4a6b2a"],
        "colorscale": [
            [0.00, "#f1ecde"],
            [0.25, "#e0c48c"],
            [0.50, "#cc5500"],
            [0.78, "#781e0a"],
            [1.00, "#1f1b15"],
        ],
        "plot_bg": "#fafaf6",
        "sweep_colorscale": [[0.0, "#1f2a33"], [0.33, "#46606f"], [0.67, "#7f9aa6"], [1.0, "#b2c4ca"]],
    },
    "vitsoe": {
        "name": "Vitsœ",
        "sub": "Office calm · oxblood accent",
        "mode": "light",
        "font": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"Helvetica Neue", Helvetica, Arial, sans-serif',  # the same as --mono in liveplot.css: tick labels
        "surface": "#f4f0e8",
        "panel": "#f4f0e8",
        "panel_border": "transparent",
        "hairline": "#d8d2c4",
        "ink": "#1a1714",
        "ink_mute": "#6b6457",
        "ink_faint": "#696459",
        "accent": "#8a2a1f",
        "accent_soft": "rgba(138, 42, 31, 0.10)",
        "on_accent": "#fff",
        "ok": "#3f5a2a",
        "live": "#3f5a2a",                # the live row of a sweep plot, a line's newest point
        "err": "#8a2a1f",
        "traces": ["#1a1714", "#8a2a1f", "#6b6457"],
        "colorscale": [
            [0.00, "#f4f0e8"],
            [0.25, "#e6d2be"],
            [0.50, "#c88c6e"],
            [0.78, "#8a2a1f"],
            [1.00, "#28120c"],
        ],
        "plot_bg": "#fafaf6",
        "sweep_colorscale": [[0.0, "#1f2b26"], [0.33, "#3f5a4c"], [0.67, "#7d9688"], [1.0, "#b3c4b8"]],
    },
    "modern": {
        "name": "Functional",
        "sub": "Modern neutral · green accent",
        "mode": "light",
        "font": 'Inter, system-ui, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"JetBrains Mono", "IBM Plex Mono", ui-monospace, monospace',  # the same as --mono in liveplot.css: tick labels
        "surface": "#f6f6f4",
        "panel": "#ffffff",
        "panel_border": "#e5e4e0",
        "hairline": "#e5e4e0",
        "ink": "#16181a",
        "ink_mute": "#5e6166",
        "ink_faint": "#696e72",
        "accent": "#006a52",
        "accent_soft": "rgba(0, 106, 82, 0.10)",
        "on_accent": "#fff",
        "ok": "#006a52",
        "live": "#006a52",                # the live row of a sweep plot, a line's newest point
        "err": "#b3261e",
        "traces": ["#16181a", "#006a52", "#7a4cc6"],
        "colorscale": [
            [0.00, "#ffffff"],
            [0.25, "#c8e4da"],
            [0.50, "#50aa8c"],
            [0.78, "#006a52"],
            [1.00, "#0a2820"],
        ],
        "plot_bg": "#ffffff",
        "sweep_colorscale": [[0.0, "#1d2b4f"], [0.33, "#3b5b92"], [0.67, "#7a96c8"], [1.0, "#bccbe6"]],
    },
    "console": {
        "name": "Console",
        "sub": "Dark lab · amber accent",
        "mode": "dark",
        "font": 'Inter, system-ui, sans-serif',  # the same as --font in liveplot.css; plots use it too
        "mono": '"IBM Plex Mono", ui-monospace, monospace',  # the same as --mono in liveplot.css: tick labels
        "surface": "#16140f",
        "panel": "#1f1c16",
        "panel_border": "#2e2a22",
        "hairline": "#2e2a22",
        "ink": "#e8e0cf",
        "ink_mute": "#a39a87",
        "ink_faint": "#948e7f",
        "accent": "#e0922f",
        "accent_soft": "rgba(224, 146, 47, 0.14)",
        "on_accent": "#1a1612",
        "ok": "#8ec07c",
        "live": "#8ec07c",                # the live row of a sweep plot, a line's newest point
        "err": "#e07b5a",
        "traces": ["#e8e0cf", "#e0922f", "#8ec07c"],
        "colorscale": [
            [0.00, "#16140f"],
            [0.25, "#3c2814"],
            [0.50, "#a05a1e"],
            [0.78, "#e0922f"],
            [1.00, "#fce8b4"],
        ],
        "plot_bg": "#0e0c08",
        "sweep_colorscale": [[0.0, "#2e5a5a"], [0.33, "#3f8a85"], [0.67, "#6fbfae"], [1.0, "#b8ecd8"]],
    },
}


def build_theme_picker(theme_name: str) -> tuple[list[dict], list]:
    """Build the theme-radio ``options`` and the current-theme summary swatches.

    Shared by the DashPlotter and BrowseApp header bars, which both offer
    the same theme picker. Returns ``(options, summary_swatches)`` — the
    former is a ``dcc.RadioItems``-style options list, the latter a list
    of ``dash.html.Span`` elements for the collapsed-summary preview.
    """
    from dash import html

    options = []
    for key, td in THEMES.items():
        traces = td.get("swatches", td.get("traces", ["#888"]))
        swatches = [
            html.Span(style={
                "backgroundColor": traces[i] if i < len(traces) else "#ccc",
                "display": "inline-block",
                "width": "14px", "height": "28px",
            })
            for i in range(3)
        ]
        label = html.Div([
            html.Span(swatches, style={
                "display": "inline-flex",
                "border": "1px solid rgba(128,128,128,0.2)",
            }),
            html.Div([
                html.Div(td["name"], className="lp-theme-name"),
                html.Div(td.get("sub", ""), className="lp-theme-sub"),
            ]),
        ], className="lp-theme-option")
        options.append({"label": label, "value": key})

    cur_td = THEMES.get(theme_name, THEMES["orchid"])
    cur_traces = cur_td.get("swatches", cur_td.get("traces", ["#888"]))
    summary_swatches = [
        html.Span(style={
            "backgroundColor": cur_traces[i] if i < len(cur_traces) else "#ccc",
            "display": "inline-block", "width": "8px", "height": "12px",
        })
        for i in range(3)
    ]
    return options, summary_swatches


def _mix(a: str, b: str, t: float) -> str:
    """``t`` of hex colour ``a`` over ``b`` (CSS color-mix(in srgb, a t, b)), as hex."""
    ca, cb = (tuple(int(c[k:k + 2], 16) for k in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x * t + y * (1 - t)):02x}" for x, y in zip(ca, cb))


def axis_color(theme: dict) -> str:
    """The axis lines: the theme's own (Orchid's), else the ink at 38 % over the panel (viewer.css --axis), quieter
    than text, firmer than the grid."""
    return theme.get("axis") or _mix(theme["ink"], theme["panel"], 0.38)


def plotly_template(theme: dict) -> dict:
    """Return a Plotly layout dict that themes any figure: transparent backgrounds (the card shows through), the
    theme's hairline for the grid and a quiet axis line, no tick marks or zero line, tick labels in the theme's mono
    font and axis titles in its sans, both 11 px and muted (docs/redesign/orchid-redesign.css)."""
    font = theme.get("font", '"Helvetica Neue", Helvetica, Arial, sans-serif')
    axis = dict(
        showgrid=True,
        gridcolor=theme["hairline"],
        gridwidth=1,
        zeroline=False,
        showline=True,
        linecolor=axis_color(theme),
        linewidth=1,
        mirror=False,
        ticks="",
        tickfont=dict(family=theme.get("mono", font), color=theme["ink_mute"], size=11),
        title=dict(font=dict(family=font, color=theme["ink_mute"], size=11), standoff=8),
    )
    return dict(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(
            family=theme.get("font", '"Helvetica Neue", Helvetica, Arial, sans-serif'),
            color=theme["ink"],
            size=11,
        ),
        colorway=theme["traces"],
        margin=dict(l=64, r=18, t=36, b=46),
        xaxis=axis,
        yaxis=axis,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            x=0,
            xanchor="left",
            bgcolor="rgba(0,0,0,0)",
            font=dict(color=theme["ink_mute"], size=10),
        ),
        hoverlabel=dict(
            bgcolor=theme["panel"],
            bordercolor=theme["panel_border"] if theme["panel_border"].startswith("#") else theme["hairline"],
            font=dict(color=theme["ink"], family=theme.get("font", '"Helvetica Neue", Arial, sans-serif')),
        ),
        modebar=dict(
            bgcolor="rgba(0,0,0,0)",
            color=theme["ink_mute"],
            activecolor=theme["accent"],
        ),
    )
