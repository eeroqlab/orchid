"""The Data Browser's web app: a plain Flask app that serves one static page and the JSON it draws from.

The browser draws the three panes itself (``assets/databrowser.js``), so long lists can be virtualised
and thumbnails requested only for what is on screen. Routes:

- ``GET /`` the Browse page; ``GET /plot?root=&run=`` the Plot page (1D workspace)
- ``GET /api/roots`` the data roots, in order, with their names, kind and whether they answer
- ``POST /api/roots/check`` ``{"path"}``: what adding a pasted path would do (from this machine only)
- ``POST /api/roots/add`` ``{"path", "at"?, "restore"?}`` and ``POST /api/roots/remove`` ``{"id"}``
- ``GET /api/index?root=&v=`` every run's card fields, the series and the day tree (``{"unchanged": true}``
  when nothing changed since version ``v``), and ``state``: ``ok``, ``scanning``, ``empty`` or ``missing``
- ``GET /api/run?root=&path=`` the inspector's details for one run
- ``POST /api/thumbs`` ``{"root", "paths"}``: ready thumbnails now, the rest queued in view order
- ``GET|POST /api/stars``, ``POST /api/reveal``
- Plot page: ``GET /api/plot/run?root=&path=`` (the run's axis and quantities, and its saved ``workspace`` or
  null), ``POST /api/plot/data`` ``{"root", "path", "v", "plots", "sel", "measure"}`` (one binary body,
  see :func:`plotdata.pack`, or ``{"unchanged": true}``; ``measure`` false skips the measuring),
  ``POST /api/plot/python`` (the Copy Python text), ``POST /api/plot/preview`` (writes the page's Plot 1 as
  ``preview.json``'s ``spec``), ``POST /api/plot/workspace`` ``{"root", "path", "workspace"}`` (saves
  ``<run>/.orchid/workspace.json``; answers ``{"saved", "why"}``, never an error for a read-only folder);
  ``GET /vendor/plotly.min.js`` the offline Plotly.js bundle

``root`` is a root's id (``r`` + 7 hex digits); a plain number is read as a position, for links made before ids.
Adding, checking and removing roots answer only to this machine, addressed as ``127.0.0.1`` or ``localhost``,
and there is no route that lists folders.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory

from .runs import open_run
from .index import RootIndex
from .roots import NoAnswer, check, display_names, make_entry, within
from . import events, plot2d, plotdata, workspace
from .store import Store
from .thumbs import ThumbQueue, made_from

ASSETS = Path(__file__).with_name("assets")
REACH_TTL_S = 2.0              # how long "does this root answer" is remembered
log = logging.getLogger("orchid.databrowser")


def _local_request() -> bool:
    return request.remote_addr in ("127.0.0.1", "::1", "localhost")


def _local_page() -> bool:
    """A request from this machine, addressed to it by name: refuses other machines and DNS rebinding."""
    host = (request.host or "").rsplit(":", 1)[0] if not (request.host or "").startswith("[") else "[::1]"
    return _local_request() and host in ("127.0.0.1", "localhost", "[::1]")


class Live:
    """One root while the server runs: its remembered entry, index and thumbnail queue."""

    def __init__(self, entry: dict, workers: int):
        self.entry = entry
        self.index = RootIndex(entry["path"], background=True)
        self.queue = ThumbQueue(workers=workers)
        self.reach = (0.0, True)               # (when checked, answered)

    def reachable(self) -> bool:
        at, ok = self.reach
        if time.time() - at > REACH_TTL_S:
            try:
                ok = bool(within(lambda: os.path.isdir(self.index.root), 1.5))
            except NoAnswer:
                ok = False
            self.reach = (time.time(), ok)
        return ok


def _version(run_dir: str, run=None) -> str:
    """Changes whenever the run's data may have changed: the files thumbnails watch, plus the points written so far
    while the run has no status (writing a point changes a chunk, not ``zarr.json``)."""
    stamp = made_from(run_dir)
    live = f"-{plotdata._written(run)[0]}" if run is not None and run.status is None else ""
    return f"{stamp['zarr_json_mtime']}-{stamp['metadata_mtime']}{live}"


def _trim(record: dict) -> dict:
    return {k: record.get(k) for k in ("source", "thumb", "written", "size", "status", "error")}


def create_app(roots: list[str | Path] = (), *, store: Store | None = None, workers: int = 2) -> Flask:
    """The app for the remembered roots plus *roots* (added at the end if new; the remembered list is never
    replaced). With no roots at all the page shows "Add a data root"."""
    app = Flask(__name__, static_folder=str(ASSETS), static_url_path="/assets")
    app.json.sort_keys = False
    store = store or Store()
    store.set_prefs()                          # saves older plain-path roots as entries, their kind decided once
    for r in roots:
        store.add_root(make_entry(str(r)))
    lock = threading.Lock()
    live: dict[str, Live] = {}                 # id → Live, in the remembered order
    for e in store.roots():
        live[e["id"]] = Live(e, workers)
    app.databrowser = {"live": live, "store": store}

    def ordered() -> list[Live]:
        return list(live.values())

    def live_for(arg) -> Live:
        arg = "" if arg is None else str(arg)
        with lock:
            if arg in live:
                return live[arg]
            if arg.isdigit() and int(arg) < len(live):        # a position, from a link made before ids
                return ordered()[int(arg)]
        abort(404, "no such data root")

    def index_for(arg) -> RootIndex:
        return live_for(arg).index

    def roots_json() -> list[dict]:
        with lock:
            items = ordered()
        names = display_names([x.entry for x in items])
        return [{"id": x.entry["id"], "i": i, "path": x.entry["path"], "name": names[x.entry["id"]],
                 "label": x.entry.get("label"), "kind": x.entry["kind"], "reachable": x.reachable()}
                for i, x in enumerate(items)]

    def local_only():
        if not _local_page():
            abort(403, "data roots can be changed only from this machine")

    def run_dir(idx: RootIndex, rel) -> str:
        path = idx.run_dir(rel or "")
        if path is None:
            abort(404, "no such run")
        return path

    @app.get("/")
    def page():
        return send_from_directory(ASSETS, "index.html")

    @app.get("/plot")
    def plot():
        return send_from_directory(ASSETS, "plot.html")

    @app.get("/vendor/plotly.min.js")
    def plotly_js():
        import plotly
        bundle = Path(plotly.__file__).with_name("package_data") / "plotly.min.js"
        if not bundle.is_file():
            abort(404, "the plotly package has no offline bundle")
        return send_file(bundle, mimetype="text/javascript", max_age=86400)

    def plot_run(body_or_args):
        lv = live_for(body_or_args.get("root", 0))
        rel = body_or_args.get("path")
        path = run_dir(lv.index, rel)
        try:
            return lv, rel, path, open_run(path)
        except Exception as exc:                  # noqa: BLE001 - a broken run: say why
            abort(422, f"can't open this run: {exc}")

    @app.get("/api/plot/run")
    def api_plot_run():
        lv, rel, path, run = plot_run(request.args)
        evs = events.describe(path, run, lv.index.entries() if run.kind == "monitor" else None, rel)
        return jsonify({**plotdata.describe_run(run, rel), "version": _version(path, run), "workspace": workspace.read(path),
                        "events": evs})

    @app.post("/api/plot/data")
    def api_plot_data():
        body = request.get_json(silent=True) or {}
        _, rel, path, run = plot_run(body)
        version = _version(path, run)
        if body.get("v") == version:
            return jsonify({"unchanged": True, "version": version})
        args = (run, body.get("plots") or [], body.get("sel"))
        if plot2d.is_two_d(run):
            header, arrays = plot2d.plot_series(*args, measure=body.get("measure") is not False, key=(path, version))
        else:
            header, arrays = plotdata.plot_series(*args, measure=body.get("measure") is not False)
        written, total = plotdata._written(run)
        header.update(version=version, status=run.status, written=written, total=total)
        return Response(plotdata.pack(header, arrays), mimetype="application/octet-stream")

    @app.post("/api/plot/python")
    def api_plot_python():
        body = request.get_json(silent=True) or {}
        _, _, path, run = plot_run(body)
        if plot2d.is_two_d(run):
            cursor = body.get("cursor") if isinstance(body.get("cursor"), dict) else {}
            return jsonify({"text": plot2d.python_text(path, run, body.get("plots") or [], cursor)})
        return jsonify({"text": plotdata.python_text(path, run, body.get("plots") or [])})

    @app.post("/api/plot/preview")
    def api_plot_preview():
        body = request.get_json(silent=True) or {}
        lv, _, path, run = plot_run(body)
        try:
            if plot2d.is_two_d(run):
                spec = plot2d.spec_for(run, body.get("plot") or {}, body.get("plots") or [])
            else:
                spec = plotdata.spec_for(run, body.get("plot") or {})
        except KeyError as exc:
            abort(400, str(exc))
        lv.queue.set_spec(path, spec)
        return jsonify({"spec": spec, "kept": "memory" if path in lv.queue.specs else "run folder"})

    @app.post("/api/plot/workspace")
    def api_plot_workspace():
        body = request.get_json(silent=True) or {}
        lv = live_for(body.get("root", 0))
        path = run_dir(lv.index, body.get("path"))
        why = workspace.write(path, body.get("workspace"))
        return jsonify({"saved": why is None, "why": why})

    @app.get("/api/roots")
    def api_roots():
        return jsonify(roots_json())

    @app.post("/api/roots/check")
    def api_roots_check():
        local_only()
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("path"), str):
            abort(400, "path needed")
        with lock:
            entries = [x.entry for x in ordered()]
        return jsonify(check(body["path"], entries))

    @app.post("/api/roots/add")
    def api_roots_add():
        local_only()
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("path"), str):
            abort(400, "path needed")
        restore = body.get("restore") if isinstance(body.get("restore"), dict) else None
        with lock:
            entries = [x.entry for x in ordered()]
        if restore:                            # Undo: back as it was, even if the share is unmounted now
            entry = make_entry(body["path"], kind=restore.get("kind") if restore.get("kind") in ("local", "nas") else None,
                               label=restore.get("label") if isinstance(restore.get("label"), str) else None)
            if any(e["id"] == entry["id"] for e in entries):
                abort(409, "already a root")
        else:
            result = check(body["path"], entries)
            if result["code"] not in ("ok", "empty"):
                return jsonify({"added": None, "check": result, "roots": roots_json()}), 409
            entry = make_entry(result["path"], kind=result.get("kind"))
        saved = store.add_root(entry, body.get("at") if isinstance(body.get("at"), int) else None)
        with lock:
            fresh = {e["id"]: (live.get(e["id"]) or Live(e, workers)) for e in saved}
            live.clear()
            live.update(fresh)
        log.info("root added: %s (%s)", entry["path"], entry["kind"])
        return jsonify({"added": entry, "roots": roots_json()})

    @app.post("/api/roots/remove")
    def api_roots_remove():
        local_only()
        body = request.get_json(silent=True)
        rid = body.get("id") if isinstance(body, dict) else None
        entry, at, saved = store.remove_root(rid) if isinstance(rid, str) else (None, -1, [])
        if entry is None:
            abort(404, "no such data root")
        with lock:
            gone = live.pop(rid, None)
            keep = {e["id"]: live[e["id"]] for e in saved if e["id"] in live}
            live.clear()
            live.update(keep)
        if gone:
            gone.queue.close()
        log.info("root removed: %s (the folder is not touched)", entry["path"])
        return jsonify({"removed": entry, "at": at, "roots": roots_json()})

    @app.get("/api/index")
    def api_index():
        lv = live_for(request.args.get("root", 0))
        idx, queue = lv.index, lv.queue
        if not lv.reachable():
            return jsonify({"root": idx.root, "version": "missing", "runs": [], "series": [], "days": [],
                            "scanning": False, "state": "missing", "note": None})
        snap = idx.snapshot()
        snap["state"] = "scanning" if snap.get("scanning") else ("ok" if snap["runs"] else "empty")
        read_only = sum(1 for d in queue.read_only if d.startswith(idx.root + os.sep))
        snap["note"] = (f"{read_only} run folder(s) can't be written: their thumbnails are kept in memory only."
                        if read_only else None)
        if request.args.get("v") == snap["version"] and not read_only:
            return jsonify({"unchanged": True, "version": snap["version"]})
        return jsonify(snap)

    @app.get("/api/run")
    def api_run():
        idx = index_for(request.args.get("root", 0))
        rel = request.args.get("path", "")
        path = run_dir(idx, rel)
        entry = next((r for r in idx.scan() if r["path"] == rel), None)
        if entry is None:
            abort(404, "no such run")
        detail = dict(entry)
        detail["abs_path"] = path
        detail["files"] = sorted(n for n in os.listdir(path) if not n.startswith("."))
        detail["can_reveal"] = _local_request()
        detail["finished"] = None
        try:                                     # ranges of trailing dims missing from procedure.yaml (monitors)
            run = open_run(path)
            detail["plain"] = run.plain                  # Copy Python opens it with zarro alone
            detail["finished"] = run.finished.isoformat() if run.finished else None
            readouts = []
            for r in detail["readouts"]:
                r = dict(r, dims=[dict(d) for d in r["dims"]])
                coords = run.trailing_coords.get(r["name"], {})
                for d in r["dims"]:
                    values = coords.get(d.get("name"))
                    if values is None:
                        continue
                    values = np.asarray(values)
                    d.setdefault("n", int(len(values)))
                    if values.dtype.kind in "iuf" and len(values) and d.get("min") is None:
                        d["min"], d["max"] = float(values[0]), float(values[-1])
                readouts.append(r)
            detail["readouts"] = readouts
            if entry["kind"] == "monitor":
                detail["count"] = int(run.shape[0])
        except Exception as exc:                 # noqa: BLE001 - show what the small files say
            detail["read_error"] = str(exc)
        if entry["events"]:
            try:
                import yaml
                evs = yaml.safe_load(Path(path, "events.yaml").read_text()) or []
                detail["event_count"] = len(evs) if isinstance(evs, list) else None
                detail["event_params"] = list(dict.fromkeys(e["param"] for e in evs if isinstance(e, dict) and isinstance(e.get("param"), str))) if isinstance(evs, list) else []
            except (OSError, ValueError):
                detail["event_count"] = None
        cached = live_for(request.args.get("root", 0)).queue.cached(path)
        detail["preview"] = _trim(cached) if cached else None
        return jsonify(detail)

    @app.post("/api/thumbs")
    def api_thumbs():
        body = request.get_json(silent=True) or {}
        lv = live_for(body.get("root", 0))
        idx, queue = lv.index, lv.queue
        wanted, dirs = [], []
        for rel in (body.get("paths") or [])[:400]:
            path = idx.run_dir(rel) if isinstance(rel, str) else None
            if path:
                wanted.append(rel)
                dirs.append(path)
        ready, pending = queue.request(dirs)
        by_dir = dict(zip(dirs, wanted))
        return jsonify({"ready": {by_dir[d]: _trim(r) for d, r in ready.items()},
                        "pending": [by_dir[d] for d in pending]})

    @app.route("/api/stars", methods=["GET", "POST"])
    def api_stars():
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            idx = index_for(body.get("root", 0))
            rel = body.get("path")
            if not isinstance(rel, str) or not rel:
                abort(400, "path needed")
            entries = store.set_star(idx.root, rel, bool(body.get("on")))
        else:
            idx = index_for(request.args.get("root", 0))
            entries = store.starred(idx.root)
        return jsonify([e["path"] for e in entries])

    @app.post("/api/reveal")
    def api_reveal():
        if not _local_request():
            abort(403, "reveal works only from this machine")
        body = request.get_json(silent=True) or {}
        path = run_dir(index_for(body.get("root", 0)), body.get("path"))
        if sys.platform == "darwin":
            cmd = ["open", "-R", path]
        elif sys.platform.startswith("win"):
            cmd = ["explorer", f"/select,{path}"]
        else:
            cmd = ["xdg-open", os.path.dirname(path)]
        try:
            subprocess.Popen(cmd)
        except OSError as exc:
            abort(500, str(exc))
        return jsonify({"ok": True})

    return app
