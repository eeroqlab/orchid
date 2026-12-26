"""The SVG icons."""

from __future__ import annotations


def _icon(name: str):
    """One of the SVG icons in viewer.css (x, plus, collapse, expand, stop, check), coloured by the text colour."""
    from dash import html

    return html.Span(className=f"lp-icon lp-icon-{name}")
