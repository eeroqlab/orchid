"""The live endpoint: how a running experiment streams its data to a viewer.

The experiment process hosts the endpoint (``bench.serve()``); viewers and the control
panel connect to it over a WebSocket. :mod:`orchid.endpoint.protocol` defines the messages.
"""
