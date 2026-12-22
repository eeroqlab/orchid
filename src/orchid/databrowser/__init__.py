"""The Data Browser is a package of its own now: orchid-databrowser (``import orchid_databrowser``).

These few files keep old code working: Python copied from the Data Browser while it was part of orchid
(``from orchid.databrowser.runs import open_run``, ``from orchid.databrowser import process as P``),
``create_app`` and ``python -m orchid.databrowser``. New code should import ``orchid_databrowser``.
"""

try:
    from orchid_databrowser import create_app
except ModuleNotFoundError as e:
    if e.name != "orchid_databrowser":
        raise
    raise ModuleNotFoundError(
        "The Data Browser is now a separate package. Install it with: "
        "pip install git+https://github.com/eeroqlab/orchid-databrowser.git", name=e.name) from None

__all__ = ["create_app"]
