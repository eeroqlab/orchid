"""The event view without web code: event records and colours, formatting, the selection grammar, the compare
panel (at the event and settled) and chip placement in pixels."""

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.events import (
    DARK_PALETTE, LIGHT_PALETTE, Selection, chip_layout, clear_selection, compare_rows, event_records, fmt_t, fmt_value,
    kind_label, palette_for, select, selected_ids, visible_ids,
)

S = ReadoutInfo("s", "scalar", unit="A")


def monitor(events=(), samples=0, step=1.0, value=lambda t: t):
    run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
    for i in range(samples):
        run.append(1000.0 + i * step, {"s": float(value(i * step))})
    for t, param, v, *unit in events:
        run.add_event(1000.0 + t, param, v, unit=unit[0] if unit else None)
    return run


class TestRecords:
    def test_times_are_seconds_since_the_first_sample_and_ids_are_positions(self):
        run = monitor([(2.5, "Vg", 0.25, "V"), (7.0, "RF", True)], samples=10)
        records = event_records(run, LIGHT_PALETTE)
        assert [(e.id, e.t, e.param) for e in records] == [(0, 2.5, "Vg"), (1, 7.0, "RF")]
        assert records[0].unit == "V" and records[0].toggle is False and records[1].toggle is True and records[1].on is True

    def test_without_samples_the_run_start_is_the_origin(self):
        run = monitor([(2.0, "Vg", 1.0)])
        assert event_records(run, LIGHT_PALETTE)[0].t == 2.0

    def test_colours_follow_first_appearance_and_stay_when_more_events_arrive(self):
        run = monitor([(1, "a", 1.0), (2, "b", 2.0), (3, "a", 3.0)], samples=5)
        first = {e.param: e.color for e in event_records(run, LIGHT_PALETTE)}
        assert first["a"] == LIGHT_PALETTE[0] and first["b"] == LIGHT_PALETTE[1]
        run.add_event(1010.0, "c", 1.0)
        later = {e.param: e.color for e in event_records(run, LIGHT_PALETTE)}
        assert later["a"] == first["a"] and later["b"] == first["b"] and later["c"] == LIGHT_PALETTE[2]

    def test_more_channels_than_colours_wrap_around(self):
        run = monitor([(i, f"c{i}", float(i)) for i in range(len(LIGHT_PALETTE) + 2)], samples=3)
        colours = [e.color for e in event_records(run, LIGHT_PALETTE)]
        assert colours[len(LIGHT_PALETTE)] == LIGHT_PALETTE[0]

    def test_palettes_differ_for_dark_themes_and_have_the_same_length(self):
        assert len(LIGHT_PALETTE) == len(DARK_PALETTE) >= 8 and set(LIGHT_PALETTE).isdisjoint(DARK_PALETTE)
        assert palette_for({"mode": "dark"}) is DARK_PALETTE and palette_for({"mode": "light"}) is LIGHT_PALETTE
        assert palette_for({}) is LIGHT_PALETTE

    def test_no_run_and_sweeps_have_no_events(self):
        assert event_records(None, LIGHT_PALETTE) == []
        sweep = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[AxisInfo("x", 0, "V", np.arange(3.0))])
        assert event_records(sweep, LIGHT_PALETTE) == []

    def test_non_numeric_values_are_kept_as_given(self):
        run = monitor([(1.0, "mode", "fast")], samples=3)
        assert event_records(run, LIGHT_PALETTE)[0].value == "fast"


class TestFormatting:
    @pytest.mark.parametrize("t,text", [(0, "00:00.0"), (18.7, "00:18.7"), (75.25, "01:15.2"), (3725.0, "62:05.0"), (-1.5, "-00:01.5")])
    def test_times(self, t, text):
        assert fmt_t(t) == text

    def test_values_use_four_significant_digits_and_the_unit_without_prefixes(self):
        run = monitor([(1, "Vg", 0.85, "V"), (2, "T", 20.0, "mK"), (3, "n", 3.0), (4, "RF", True), (5, "RF", False), (6, "m", "fast")], samples=7)
        records = event_records(run, LIGHT_PALETTE)
        assert [fmt_value(e) for e in records] == ["0.85 V", "20 mK", "3", "ON", "OFF", "fast"]
        assert [fmt_value(e, short=True) for e in records] == ["0.85V", "20mK", "3", "ON", "OFF", "fast"]

    def test_kind_labels(self):
        run = monitor([(1, "Vg", 0.85), (2, "RF", True), (3, "RF", False)], samples=4)
        assert [kind_label(e) for e in event_records(run, LIGHT_PALETTE)] == ["setpoint", "enabled", "disabled"]


class TestSelection:
    VISIBLE = [0, 1, 2, 3, 4, 5]

    def sel(self, ids=(), anchor=None, run="m"):
        return Selection(run, list(ids), anchor)

    def test_a_click_toggles_and_sets_the_anchor(self):
        s = select(self.sel(), "m", 2, shift=False, visible=self.VISIBLE)
        assert (s.ids, s.anchor) == ([2], 2)
        s = select(s, "m", 4, shift=False, visible=self.VISIBLE)
        assert (s.ids, s.anchor) == ([2, 4], 4)
        s = select(s, "m", 2, shift=False, visible=self.VISIBLE)
        assert (s.ids, s.anchor) == ([4], 2)

    def test_shift_selects_everything_between_the_anchor_and_the_click_and_adds_it(self):
        s = select(self.sel([5], anchor=1), "m", 3, shift=True, visible=self.VISIBLE)
        assert s.ids == [5, 1, 2, 3] and s.anchor == 3

    def test_shift_works_in_either_direction(self):
        s = select(self.sel([], anchor=4), "m", 1, shift=True, visible=self.VISIBLE)
        assert sorted(s.ids) == [1, 2, 3, 4]

    def test_shift_follows_the_filtered_order(self):
        visible = [0, 2, 4, 6]                                   # only some events are in the filter
        s = select(self.sel([], anchor=0), "m", 6, shift=True, visible=visible)
        assert sorted(s.ids) == [0, 2, 4, 6]

    def test_shift_without_an_anchor_or_on_the_anchor_is_a_plain_click(self):
        assert select(self.sel(), "m", 3, shift=True, visible=self.VISIBLE).ids == [3]
        assert select(self.sel([3], anchor=3), "m", 3, shift=True, visible=self.VISIBLE).ids == []

    def test_shift_with_an_anchor_the_filter_hides_is_a_plain_click(self):
        s = select(self.sel([], anchor=99), "m", 2, shift=True, visible=self.VISIBLE)
        assert s.ids == [2] and s.anchor == 2

    def test_clear(self):
        s = clear_selection("m")
        assert (s.run, s.ids, s.anchor) == ("m", [], None)

    def test_a_selection_from_another_run_counts_as_empty_and_a_click_starts_afresh(self):
        old = self.sel([1, 2], anchor=2, run="old")
        assert selected_ids(old, "m") == []
        s = select(old, "m", 4, shift=False, visible=self.VISIBLE)
        assert (s.run, s.ids, s.anchor) == ("m", [4], 4)

    def test_selection_survives_a_json_round_trip(self):
        s = self.sel([1, 3], anchor=3)
        assert Selection.from_dict(s.to_dict()) == s
        assert Selection.from_dict(None, "m") == Selection("m", [], None)
        assert Selection.from_dict({"run": "m", "ids": "junk"}, "m").ids == []

    def test_visible_ids_by_filter_in_time_order(self):
        run = monitor([(1, "Vg", 0.1), (2, "RF", True), (3, "Vg", 0.2), (4, "RF", False)], samples=5)
        records = event_records(run, LIGHT_PALETTE)
        assert visible_ids(records, "all") == [0, 1, 2, 3]
        assert visible_ids(records, "num") == [0, 2]
        assert visible_ids(records, "toggle") == [1, 3]
        assert visible_ids(records, "nonsense") == [0, 1, 2, 3]


class TestCompare:
    @staticmethod
    def stepped():
        """Samples every 0.5 s for 30 s: the reading steps from 0 to 1 at t=10 and to 3 at t=20, with a 1 s transient."""
        def value(t):
            base = 0.0 if t < 10 else (1.0 if t < 20 else 3.0)
            transient = -0.5 if (10 <= t < 11 or 20 <= t < 21) else 0.0
            return base + transient
        return monitor([(10.0, "Vg", 0.5), (20.0, "Vg", 1.0)], samples=61, step=0.5, value=value)

    def rows(self, run, ids, mode):
        records = event_records(run, LIGHT_PALETTE)
        return compare_rows(run, "s", [records[i] for i in ids], mode)

    def test_at_event_reads_the_nearest_sample(self):
        rows = self.rows(self.stepped(), [0, 1], "event")
        assert [r.value for r in rows] == [0.5, 2.5]
        assert rows[0].delta is None and rows[1].delta == 2.0

    def test_settled_reads_after_the_transient_up_to_the_next_event(self):
        rows = self.rows(self.stepped(), [0, 1], "settled")
        assert [r.value for r in rows] == [1.0, 3.0]
        assert rows[0].delta is None and rows[1].delta == 2.0

    def test_settled_is_capped_so_a_long_gap_does_not_dilute_it(self):
        run = monitor([(5.0, "Vg", 1.0)], samples=200, step=1.0, value=lambda t: 0.0 if t < 40 else 9.0)
        rows = compare_rows(run, "s", [event_records(run, LIGHT_PALETTE)[0]], "settled")
        assert rows[0].value == 0.0                              # looked at 5..10 s, not at the far-off jump

    def test_settled_for_the_last_event_uses_what_has_arrived(self):
        run = monitor([(8.0, "Vg", 1.0)], samples=10, step=1.0, value=lambda t: 2.0 if t >= 8 else 0.0)
        assert compare_rows(run, "s", [event_records(run, LIGHT_PALETTE)[0]], "settled")[0].value == 2.0

    def test_an_event_with_nothing_measured_after_it_has_no_value(self):
        run = monitor([(9.0, "Vg", 1.0)], samples=10, step=1.0)            # last sample is at 9.0: nothing after
        row = compare_rows(run, "s", [event_records(run, LIGHT_PALETTE)[0]], "settled")[0]
        assert row.value is None and row.delta is None
        assert compare_rows(run, "s", [event_records(run, LIGHT_PALETTE)[0]], "event")[0].value == 9.0

    def test_rows_are_in_time_order_whatever_the_click_order(self):
        rows = self.rows(self.stepped(), [1, 0], "settled")
        assert [r.event.id for r in rows] == [0, 1]

    def test_the_delta_skips_rows_without_a_value(self):
        run = monitor([(2.0, "a", 1.0), (9.0, "b", 1.0), (5.0, "c", 1.0)], samples=10, step=1.0, value=lambda t: t * 2)
        rows = compare_rows(run, "s", event_records(run, LIGHT_PALETTE), "event")
        assert [r.event.t for r in rows] == [2.0, 5.0, 9.0]
        assert rows[0].delta is None and rows[1].delta == 6.0 and rows[2].delta == 8.0

    def test_nothing_selected_no_rows_and_no_samples_no_values(self):
        assert compare_rows(self.stepped(), "s", [], "event") == []
        run = monitor([(1.0, "a", 1.0), (2.0, "b", 2.0)])
        rows = compare_rows(run, "s", event_records(run, LIGHT_PALETTE), "event")
        assert [r.value for r in rows] == [None, None] and all(r.delta is None for r in rows)

    def test_nan_samples_are_ignored_when_settling(self):
        run = monitor([(2.0, "a", 1.0)], samples=10, step=1.0, value=lambda t: float("nan") if t == 6 else 5.0)
        assert compare_rows(run, "s", event_records(run, LIGHT_PALETTE), "settled")[0].value == 5.0


class TestChips:
    def layout(self, times, **kwargs):
        options = dict(lo=0.0, hi=60.0, width=964, chip=96, gap=4, max_rows=3, left=64, right=24)
        options.update(kwargs)
        return chip_layout(times, **options)

    def test_far_apart_chips_share_the_first_row(self):
        placed, hidden = self.layout([(0, 10.0), (1, 30.0), (2, 50.0)])
        assert [p.row for p in placed] == [0, 0, 0] and hidden == []

    def test_chips_that_would_touch_go_to_the_next_row(self):
        placed, _ = self.layout([(0, 10.0), (1, 11.0), (2, 12.0)])
        assert [p.row for p in placed] == [0, 1, 2]

    def test_a_gap_is_kept_between_chips_in_a_row(self):
        # plot is 876 px for 60 s: 14.6 px/s. 96 px chip + 4 px gap = 100 px = 6.85 s
        placed, _ = self.layout([(0, 10.0), (1, 16.8), (2, 17.0)])
        assert [p.row for p in placed] == [0, 1, 0]
        placed, _ = self.layout([(0, 10.0), (1, 17.0)])
        assert [p.row for p in placed] == [0, 0]

    def test_a_row_is_reused_once_there_is_room(self):
        placed, _ = self.layout([(0, 10.0), (1, 11.0), (2, 30.0)])
        assert [p.row for p in placed] == [0, 1, 0]

    def test_rows_are_capped_and_the_rest_is_reported_as_hidden(self):
        placed, hidden = self.layout([(i, 10.0 + 0.1 * i) for i in range(6)])
        assert [p.row for p in placed] == [0, 1, 2] and hidden == [3, 4, 5]

    def test_chips_are_clamped_inside_the_plot_and_the_leader_shifts(self):
        placed, _ = self.layout([(0, 0.5), (1, 59.5)])
        assert placed[0].dx > 0 and placed[1].dx < 0               # centred chips would stick out: nudged inwards
        centre = lambda p, t: (t - 0.0) / 60.0 * 876 + p.dx
        assert centre(placed[0], 0.5) - 48 >= -1e-6 and centre(placed[1], 59.5) + 48 <= 876 + 1e-6

    def test_a_chip_in_the_middle_is_not_shifted(self):
        placed, _ = self.layout([(0, 30.0)])
        assert placed[0].dx == pytest.approx(0.0)

    def test_events_outside_the_window_are_left_out(self):
        placed, hidden = self.layout([(0, -5.0), (1, 30.0), (2, 70.0)])
        assert [p.id for p in placed] == [1] and hidden == []

    def test_order_follows_time_not_the_order_given(self):
        placed, _ = self.layout([(5, 30.0), (3, 10.0)])
        assert [p.id for p in placed] == [3, 5]

    def test_no_width_yet_assumes_a_default_instead_of_failing(self):
        placed, _ = self.layout([(0, 10.0), (1, 30.0)], width=None)
        assert len(placed) == 2

    def test_a_degenerate_window_places_everything_in_row_zero_or_stacks(self):
        placed, hidden = self.layout([(0, 5.0), (1, 5.0)], lo=5.0, hi=5.0)
        assert len(placed) + len(hidden) == 2
