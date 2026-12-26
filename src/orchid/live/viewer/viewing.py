"""Which run a tab looks at: the live one, or an earlier one the client still holds."""

from __future__ import annotations

from .state import ViewerState


class _Viewing:
    """The client as one tab sees it: ``run`` is the run the tab looks at; everything else is the client's."""

    def __init__(self, client, run):
        self._client, self.run = client, run

    def __getattr__(self, name):
        return getattr(self._client, name)

    @property
    def live(self) -> bool:
        return self.run is self._client.run


def _viewed(client, state: ViewerState, view) -> _Viewing:
    """The run a tab chose (``view`` is its ``lp-view`` store), or the live run: for no choice, and for a run that is
    no longer in memory (one let go stays reachable while Undo can still bring it back)."""
    run_id = view.get("run_id") if isinstance(view, dict) else None
    run = None
    if run_id is not None:
        find = getattr(client, "find", None)
        run = find(run_id) if find is not None else None
        if run is None:
            run = next((r for r in state.recently_released() if r.run_id == run_id), None)
    return _Viewing(client, run if run is not None else client.run)
