"""``orchid-data``: browse the saved runs under one or more data roots."""

from __future__ import annotations

import argparse
import logging
import threading
import webbrowser
from pathlib import Path

from .app import create_app
from .roots import clean_path
from .store import Store

DEFAULT_PORT = 8055


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orchid-data",
        description="Orchid Data Browser: browse saved runs by day and fridge (<root>/<date>/<fridge>/<run>).",
    )
    parser.add_argument("roots", nargs="*", metavar="ROOT",
                        help="data root folder(s) to add to the remembered ones (none: just the remembered ones)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port of the page (default {DEFAULT_PORT})")
    parser.add_argument("--workers", type=int, default=2, help="threads computing thumbnails (default 2)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the page in a browser")
    parser.add_argument("--quiet", action="store_true", help="do not log the thumbnail queue")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = Store()
    given = [clean_path(r) for r in args.roots]
    for r in given:
        if not Path(r).is_dir():
            print(f"orchid-data: {r} is not a folder (yet); it is added anyway and shown as missing")
    logging.basicConfig(format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("orchid.databrowser").setLevel(logging.WARNING if args.quiet else logging.INFO)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app = create_app(given, store=store, workers=max(1, args.workers))
    roots = [e["path"] for e in store.roots()]
    url = f"http://127.0.0.1:{args.port}"
    where = ", ".join(roots) if roots else "no data roots yet: add one on the page"
    print(f"orchid data browser on {url}  ({where}; Ctrl+C to quit)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
