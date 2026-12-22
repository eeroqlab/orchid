"""``orchid-viewer``: follow the experiment of a notebook that called ``bench.serve()``."""

from __future__ import annotations

import argparse
import threading
import webbrowser

from ..endpoint.client import LiveClient
from ..endpoint.server import default_port
from ..plotting._themes import THEMES
from .app import create_app

DEFAULT_WEB_PORT = 8054
DEFAULT_KEEP_RUNS = 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orchid-viewer",
        description="Live viewer for orchid experiments. Start your experiment's bench with bench.serve(); "
                    "this connects to it by itself, now or later.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_WEB_PORT, help=f"port of this viewer's web page (default {DEFAULT_WEB_PORT})")
    parser.add_argument("--endpoint", metavar="URL", help="the bench's endpoint (default ws://127.0.0.1:$ORCHID_PORT or 8765)")
    parser.add_argument("--token", help="the endpoint's token (default: read from ~/.orchid/token)")
    parser.add_argument("--theme", choices=list(THEMES), default="orchid")
    parser.add_argument("--keep-runs", type=int, default=DEFAULT_KEEP_RUNS, metavar="N",
                        help=f"how many earlier runs you can keep in memory to look back at (default {DEFAULT_KEEP_RUNS}; "
                             "0 turns earlier runs off)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the page in a browser")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    client = LiveClient(args.endpoint or f"ws://127.0.0.1:{default_port()}", token=args.token,
                        keep_runs=max(args.keep_runs, 0)).start()
    app = create_app(client, theme=args.theme)
    url = f"http://127.0.0.1:{args.port}"
    print(f"orchid viewer on {url}  (following {client.url}; Ctrl+C to quit)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    try:
        app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
