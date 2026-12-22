"""The old live plotters were removed after v0.4.0. This file only says what replaced them."""

from . import _REMOVED

raise ImportError(_REMOVED.format(name="orchid.plotting"))
