"""The Runs card: one row per run in memory, and what the header says about an earlier run."""

from __future__ import annotations

import time

from ..model import _FINISHED, data_dir_parts
from ..state import ViewerState
from ..viewing import _Viewing

_IND_IDLE = {"live-running": "ov-ind-dot", "live-done": "ov-ind-ring", "kept-running": "ov-ind-bm", "kept-done": "ov-ind-bm"}


def _size(nbytes: int) -> str:
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if nbytes >= scale:
            return f"{nbytes / scale:.1f} {unit}"
    return f"{nbytes} B"


def _run_status(run, live: bool) -> str:
    if run.status is None:
        return "running" if live else "ended"
    return _FINISHED[run.status][0].lower()


def run_id_text(run) -> str | None:
    """The experiment's id, the name of its data folder ("0023"); None for a run that saves nothing (or not yet)."""
    parts = data_dir_parts(run.data_dir)
    return parts[1] if isinstance(parts, tuple) and parts[1] else None


def _run_label(run) -> str:
    """A run in words: "0023 (parametric)", or the procedure's name for a run that saves nothing."""
    exp_id = run_id_text(run)
    return f"{exp_id} ({run.name})" if exp_id else run.name


def _keep_state(run, kept: bool, going: bool) -> str:
    """The keep indicator's ``data-state``: live-running, live-done, kept-running or kept-done."""
    return f"{'kept' if kept else 'live'}-{'running' if going else 'done'}"


def _overlay_button(run, ref: str, slot: int | None):
    """A kept row's overlay toggle, top right: draw the run behind every line plot it fits (a short line in its
    reference colour when on, a quiet dashed one when off)."""
    from dash import html

    on = slot is not None
    return html.Button(
        id={"type": "lp-run-overlay", "run": run.run_id}, n_clicks=0, className="ov-run-overlay",
        title=(f"Run {ref} is drawn behind the line plots it fits · click to stop" if on else
               f"Draw run {ref} behind the line plots it fits, to compare with the live run"),
        **{"aria-label": f"Stop overlaying run {ref}" if on else f"Overlay run {ref} on the line plots",
           "aria-pressed": "true" if on else "false", "data-slot": "" if slot is None else str(slot)},
        children=html.Span(className="ov-ref-swatch"))


def _run_row(client, run, *, kept: bool, going: bool, current: bool, shown: bool, full: bool,
             overlay: int | None = None):
    """One run in the Runs card, the same box in Live and Kept (only the Live row's tint differs), so keeping a run
    moves its row without moving what is in it. Two sibling buttons: the keep indicator (a dot, a ring or a bookmark;
    hover or focus shows what a click does) and the run itself (id, name and size, then time · status), which shows
    it; the current run's row follows the live run (``lp-run-pick`` id "live"). Siblings, so a click on the
    indicator never also picks the run. ``shown``: the tab shows this run (an earlier one is outlined). ``full``: no
    room to keep one. A kept run that is not the current one ends with the overlay toggle; ``overlay`` is its colour
    slot while it is drawn as a reference."""
    from dash import html

    exp_id = run_id_text(run)
    ref = exp_id or run.name
    when = time.strftime("%H:%M", time.localtime(run.started)) if run.started else "—"
    size = "" if going and run.kind == "monitor" else _size(run.nbytes)      # a monitor grows while it runs
    state = _keep_state(run, kept, going)
    blocked = full and not kept
    label = f"Unkeep run {ref}" if kept else f"Keep run {ref}"
    title = (f"{client.keep_runs} runs kept · unkeep one to keep this run" if blocked else
             f"Unkeep run {ref}: it is let go when it is no longer the current run" if kept else
             f"Keep run {ref} in memory")
    indicator = html.Button(
        id={"type": "lp-run-keep", "run": run.run_id}, n_clicks=0, className="ov-run-ind", title=title, disabled=blocked,
        **{"data-state": state, "aria-label": label, "aria-pressed": "true" if kept else "false"},
        children=[html.Span(html.Span(className=_IND_IDLE[state]), className="ov-ind-idle"),
                  html.Span(html.Span(className="ov-ind-bm-off" if kept else "ov-ind-bm-outline"), className="ov-ind-hover")])
    status = _run_status(run, going)
    main = html.Button(
        id={"type": "lp-run-pick", "run": "live" if current else run.run_id}, n_clicks=0, className="ov-run-main lp-run-pick",
        title="Follow the live run" if current else "Show this run",
        **{"aria-label": f"Open run {ref}, {run.name}" if exp_id else f"Open run {run.name}",
           "aria-pressed": "true" if shown else "false"},
        children=[html.Span(exp_id or "—", className="ov-run-id" + ("" if exp_id else " is-none")),
                  html.Span(className="ov-run-text", children=[
                      html.Span(className="ov-run-line", children=[html.Span(run.name, className="ov-run-name"),
                                                                    html.Span(size, className="ov-run-size")]),
                      html.Span(f"{when} · {status}", className="ov-run-meta")])])
    children = [indicator, main] + ([_overlay_button(run, ref, overlay)] if kept and not current else [])
    return html.Li(className="ov-run-row" + ("" if kept else " is-live") + (" is-selected" if shown and not current else "")
                   + (" has-overlay" if len(children) > 2 else "") + (" is-overlaid" if overlay is not None else ""),
                   children=children)


def _run_sections(client) -> list[tuple[str, list]]:
    """The runs in memory by section, each once: Live, the current run unless it is kept (a run nobody kept is let
    go when the next one starts), and Kept, newest first (a kept current run is at the top while it goes)."""
    current = client.run
    kept_ids = {r.run_id for r in client.kept}
    live = [current] if current is not None and current.run_id not in kept_ids else []
    kept = sorted(client.kept, key=lambda r: r.started or 0.0, reverse=True)
    return [("live", live), ("kept", kept)]


def _runs_list(client, viewing: _Viewing, state: ViewerState | None = None):
    """The Runs card: its title with the memory the runs take, Live (the current run, or a dashed row when it is
    kept, the same height so nothing moves), Kept · N, then how runs are cleared. Empty when the client keeps no
    runs (the card is then hidden). ``state`` says which kept runs are drawn as references."""
    from dash import html

    limit = getattr(client, "keep_runs", 0)
    if not limit or client.run is None:
        return []
    full = len(client.kept) >= limit
    current = client.run
    def row(run, kept):
        is_current = run is current
        return _run_row(client, run, kept=kept, going=is_current and run.status is None, current=is_current,
                        shown=run is viewing.run, full=full,
                        overlay=state.overlay_slot(run.run_id) if state is not None else None)

    (_, live), (_, kept) = _run_sections(client)
    live_rows = [row(r, False) for r in live] or [html.Li("No live run · the next run appears here", className="ov-run-empty")]
    note = ("Unkept runs are cleared when the next run starts." if not full else
            f"{limit} runs kept, the most there is room for. Unkeep one to keep another.")
    return [
        html.Div(className="ov-card-head", children=[
            html.H2("Runs", className="ov-card-title"),
            html.Span(_size(sum(r.nbytes for r in client.held_runs())), className="ov-num ov-label ov-runs-total",
                      title="Memory the runs take"),
        ]),
        html.Div("Live", id="lp-runs-live-label", className="ov-label ov-runs-label"),
        html.Ul(live_rows, className="ov-runs-list", **{"aria-labelledby": "lp-runs-live-label"}),
        html.Div(f"Kept · {len(kept)}", id="lp-runs-kept-label", className="ov-label ov-runs-label"),
        html.Ul([row(r, True) for r in kept], className="ov-runs-list", **{"aria-labelledby": "lp-runs-kept-label"}),
        html.P(note, className="ov-note ov-runs-note"),
    ]


def _runs_stamp(client, viewing: _Viewing, state: ViewerState | None = None) -> list:
    """What the Runs list shows, without the live run's growing numbers (so rows are not rebuilt under the pointer
    or the keyboard focus while a run goes)."""
    slot = state.overlay_slot if state is not None else (lambda _: None)
    return [[r.run_id, r.status, client.is_kept(r.run_id), r is viewing.run, r is client.run, slot(r.run_id)]
            for r in client.held_runs()] if getattr(client, "keep_runs", 0) else []


def _view_state(client, viewing: _Viewing, view) -> dict:
    """What the header says about the run this tab shows: ``tag`` next to the run's name ("earlier run · 10:41"),
    ``button`` in Stop's place ("Back to live", or "New run: <name>" once one started), and ``gone``, the name of a
    chosen run that is no longer in memory (the tab then goes back to the live run and says so at the bottom)."""
    quiet = {"tag": None, "button": None, "title": None, "gone": None}
    if not isinstance(view, dict) or view.get("run_id") is None:
        return quiet
    if viewing.run is None or viewing.run.run_id != view["run_id"]:
        return {**quiet, "gone": view.get("name", "That run")}
    if viewing.live:                     # the latest run, chosen from its row: no newer run to go back to yet
        return quiet
    run = viewing.run
    tag = "earlier run" + (time.strftime(" · %H:%M", time.localtime(run.started)) if run.started else "")
    live = client.run
    if live is not None and live.run_id != view.get("live"):
        return {**quiet, "tag": tag, "button": f"New run: {live.name}", "title": f"A new run started: ‘{live.name}’. Show it"}
    return {**quiet, "tag": tag, "button": "Back to live", "title": "Show the live run"}
