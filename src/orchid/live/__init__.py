"""Following runs live: the endpoint a running experiment streams its data through, and the viewer.

The experiment process hosts the endpoint (``bench.serve()``); viewers and the control panel connect to it over a
WebSocket. :mod:`orchid.live.protocol` defines the messages, :mod:`orchid.live.client` is the viewer's side of the
connection and :mod:`orchid.live.viewer` the app (``orchid-viewer``).

Nothing in this folder uses the rest of orchid, so that it can become a package of its own
(tests/test_live_independent.py checks it); what orchid adds is in :mod:`orchid.bench_publisher`.
"""
