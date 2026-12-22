"""Orchid Data Browser: browse saved runs by day and fridge, with thumbnails and an inspector.

Start it with ``orchid-data ROOT`` (or ``python -m orchid.databrowser ROOT``), or from Python::

    from orchid.databrowser import create_app
    create_app(["~/data"]).run(port=8055)

It is separate from the live viewer (``orchid-viewer``) and from ``DashPlotter.browse()``.
"""

from .app import create_app

__all__ = ["create_app"]
