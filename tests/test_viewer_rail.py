"""The rail and the header's run controls without web code: progress and ETA, latest values, sweep position,
the measurement schema, recent events, number formatting and the Stop button's state."""

import re

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.viewer.rail import (
    LEFT_RAIL_MIN_WIDTH, RIGHT_RAIL_MIN_WIDTH, left_rail_open, right_rail_open,
    Progress, format_duration, format_value, position_rows, progress, readout_rows, recent_events, schema_sections,
    stop_button,
)

X = AxisInfo("x", 0, "V", np.arange(4.0))
Y = AxisInfo("y", 1, "mV", np.arange(3.0) * 2)
S = ReadoutInfo("s", "scalar", unit="A")
U = ReadoutInfo("u", "scalar")
T = ReadoutInfo("tr", "trace", shape=(5,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.linspace(4e9, 8e9, 5)),))
IMG = ReadoutInfo("img", "image", shape=(2, 41), unit="a.u.",
                  trailing_dims=(TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]),))


def sweep(readouts=(S, U), axes=(X, Y), **kwargs):
    return LiveRun(run_id="r", kind="sweep", name="scan", axes=list(axes), readouts=list(readouts), started=1000.0, **kwargs)


def monitor(readouts=(S,), **kwargs):
    return LiveRun(run_id="m", kind="monitor", name="mon", readouts=list(readouts), started=1000.0, **kwargs)


def fill(run, n):
    """Write the first n points of a 4 x 3 grid in scan order."""
    for k in range(n):
        run.set_point((k // 3, k % 3), {"s": float(k), "u": float(10 * k)})
    return run


class TestFormatting:
    @pytest.mark.parametrize("seconds,text", [(0, "00:00"), (75, "01:15"), (3725, "1:02:05"), (59.9, "00:59"), (-5, "00:00")])
    def test_durations(self, seconds, text):
        assert format_duration(seconds) == text

    @pytest.mark.parametrize("value,unit,text", [
        (4e9, "Hz", "4 GHz"), (5e-4, "V", "500 µV"), (0.8, "nA", "0.8 nA"), (1234.5678, "", "1235"), (1234.5678, None, "1235"),
        (0, "V", "0 V"), (float("nan"), "V", "—"), (-2.5e-3, "A", "-2.5 mA"), (1.5, "V", "1.5 V"), (3e-9, "s", "3 ns"),
        (float("inf"), "V", "inf V"), (7.0, ["a", "b"], "7"),
    ])
    def test_values_get_si_prefixes_only_on_base_units(self, value, unit, text):
        assert format_value(value, unit) == text


class TestProgress:
    def test_a_sweep_in_progress_uses_its_own_pace(self):
        run = fill(sweep(), 6)
        p = progress(run, now=1060.0)
        assert (p.done, p.total, p.fraction, p.elapsed, p.remaining) == (6, 12, 0.5, 60.0, 60.0)
        assert p.text == "6 / 12 points · 50% · ~01:00 left"

    def test_with_fewer_than_two_points_the_estimate_comes_from_the_procedure(self):
        run = fill(sweep(estimated_duration=100.0), 1)
        p = progress(run, now=1030.0)
        assert p.remaining == 70.0 and "~01:10 left" in p.text

    def test_no_estimate_at_all_leaves_the_time_left_out(self):
        p = progress(fill(sweep(), 1), now=1030.0)
        assert p.remaining is None and "left" not in p.text and p.text.startswith("1 / 12 points")

    def test_a_finished_run_says_how_it_ended(self):
        for status, word in [("completed", "done"), ("stopped", "stopped"), ("error", "failed"), ("interrupted", "interrupted")]:
            run = fill(sweep(), 12 if status == "completed" else 5)
            run.finish(status, finished=1100.0)
            p = progress(run, now=5000.0)
            assert p.text.endswith(word) and p.remaining is None and p.elapsed == 100.0, status
        assert progress(run, now=5000.0).text.startswith("5 / 12 points · 42%")

    def test_an_unstarted_run_has_no_time(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[X], readouts=[S])
        p = progress(run, now=5.0)
        assert p.elapsed is None and p.remaining is None and p.text == "0 / 4 points · 0%"

    def test_a_monitor_with_a_duration_counts_up_to_it(self):
        run = monitor(estimated_duration=60.0)
        for i in range(30):
            run.append(1000.0 + i / 2, {"s": 1.0})
        p = progress(run, now=1015.0)
        assert (p.done, p.total, p.fraction, p.remaining) == (30, None, 0.25, 45.0)
        assert p.text == "30 samples · 00:15 of 01:00"

    def test_a_monitor_past_its_duration_is_full(self):
        run = monitor(estimated_duration=10.0)
        run.append(1000.0, {"s": 1.0})
        p = progress(run, now=1500.0)
        assert p.fraction == 1.0 and p.remaining == 0.0

    def test_a_monitor_without_a_duration_has_no_fraction(self):
        run = monitor()
        run.append(1000.0, {"s": 1.0})
        p = progress(run, now=1020.0)
        assert p.fraction is None and p.remaining is None and p.text == "1 sample · 00:20"

    def test_a_finished_monitor_stops_the_clock(self):
        run = monitor(estimated_duration=60.0)
        run.append(1000.0, {"s": 1.0})
        run.finish("stopped", finished=1010.0)
        p = progress(run, now=9999.0)
        assert p.elapsed == 10.0 and p.text.endswith("stopped")

    def test_no_run_no_progress(self):
        assert progress(None) is None

    def test_the_fraction_never_leaves_zero_to_one(self):
        run = monitor(estimated_duration=10.0)
        assert 0.0 <= progress(run, now=900.0).fraction <= 1.0


class TestReadoutRows:
    def test_latest_values_of_scalar_readouts_with_units(self):
        run = fill(sweep(readouts=(S, U, T, IMG)), 4)           # latest point is (1, 0): s = 3
        assert readout_rows(run) == [("s", "3 A"), ("u", "30")]

    def test_before_any_data_there_is_a_dash(self):
        assert readout_rows(sweep()) == [("s", "—"), ("u", "—")]

    def test_hidden_readouts_are_left_out(self):
        assert readout_rows(fill(sweep(), 2), hidden=["s"]) == [("u", "10")]
        assert readout_rows(fill(sweep(), 2), hidden=["s", "u", "ghost"]) == []

    def test_a_monitor_shows_its_last_sample(self):
        run = monitor((S, U))
        assert readout_rows(run) == [("s", "—"), ("u", "—")]
        run.append(1000.0, {"s": 1.0, "u": 2.0})
        run.append(1001.0, {"s": 5.0, "u": 6.0})
        assert readout_rows(run) == [("s", "5 A"), ("u", "6")]

    def test_a_nan_reading_is_a_dash(self):
        run = sweep()
        run.set_point((0, 0), {"s": float("nan"), "u": 1.0})
        assert readout_rows(run)[0] == ("s", "—")


class TestPosition:
    def test_where_the_sweep_is_now(self):
        run = fill(sweep(), 5)                                   # latest point (1, 1)
        assert position_rows(run) == [("x", "1 V · 2/4"), ("y", "2 mV · 2/3")]

    def test_before_any_point(self):
        assert position_rows(sweep()) == [("x", "—"), ("y", "—")]

    def test_axes_that_move_together_show_their_own_values_at_one_position(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[
            AxisInfo("a", 0, "V", np.arange(3.0)), AxisInfo("b", 0, "V", np.arange(3.0) * 10), AxisInfo("c", 1, None, np.arange(2.0)),
        ])
        run.set_point((2, 1), {"s": 1.0})
        assert position_rows(run) == [("a", "2 V · 3/3"), ("b", "20 V · 3/3"), ("c", "1 · 2/2")]

    def test_a_monitor_has_no_sweep_position(self):
        assert position_rows(monitor()) == []


class TestEvents:
    def test_recent_events_newest_first_with_time_since_the_start(self):
        run = monitor()
        for i in range(10):
            run.add_event(1000.0 + 5 * i, "Vgt", 0.1 * i)
        rows = recent_events(run, n=3)
        assert rows == [("00:45", "Vgt → 0.9"), ("00:40", "Vgt → 0.8"), ("00:35", "Vgt → 0.7")]

    def test_none_for_sweeps_or_without_events(self):
        assert recent_events(monitor()) == [] and recent_events(sweep()) == []

    def test_odd_values_are_shown_as_text(self):
        run = monitor()
        run.add_event(1001.0, "RF", True)
        run.add_event(1002.0, "mode", "fast")
        assert recent_events(run) == [("00:02", "mode → fast"), ("00:01", "RF → True")]


class TestSchema:
    def make(self):
        return sweep(
            readouts=(S, T, IMG), tags=["gate", "cooldown3"], write_mode="sweepwise", snake=True,
            controllers_in_use=["x", "y", "B"], estimated_duration=125.0,
        )

    def sections(self, run):
        return {title: dict(rows) for title, rows in schema_sections(run)}

    def test_the_sections_of_a_sweep(self):
        assert [t for t, _ in schema_sections(self.make())] == ["Run", "Axes", "Readouts", "Controllers"]

    def test_run_section(self):
        run = self.sections(self.make())["Run"]
        assert run["Name"] == "scan" and run["Type"] == "sweep" and run["Grid"] == "4 × 3 = 12 points"
        assert run["Write mode"] == "sweepwise" and run["Scan order"] == "snake" and run["Tags"] == "gate, cooldown3"
        assert run["Estimated"] == "02:05" and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", run["Started"])

    def test_no_snake_no_row_and_no_missing_fields(self):
        run = self.sections(sweep())["Run"]
        assert "Scan order" not in run and "Tags" not in run and "Write mode" not in run and "Estimated" not in run

    def test_axes_are_numbered_from_the_outside_with_range_and_unit(self):
        axes = self.sections(self.make())["Axes"]
        assert axes == {"1. x": "4 pts · 0 V → 3 V", "2. y": "3 pts · 0 mV → 4 mV"}

    def test_readouts_with_shapes_units_channels_and_trailing_axes(self):
        readouts = self.sections(self.make())["Readouts"]
        assert readouts["s"] == "scalar · A"
        assert readouts["tr"] == "trace · 5 pts · dB"
        assert readouts["↳ freq"] == "5 pts · 4 GHz → 8 GHz"
        assert readouts["img"] == "image · 2 × 41 · a.u."
        assert readouts["↳ component"] == "2 pts · mag (dB), phase (deg)"

    def test_labelled_trailing_axes(self):
        run = sweep(readouts=(ReadoutInfo("tr", "trace", shape=(2,), trailing_dims=(TrailingDim("ch", None, values=["a", "b"]),)),))
        assert self.sections(run)["Readouts"]["↳ ch"] == "2 pts · a, b"

    def test_controllers(self):
        assert self.sections(self.make())["Controllers"] == {"In use": "x, y, B"}

    def test_a_monitor_has_no_axes_and_shows_its_duration(self):
        run = monitor((S,), estimated_duration=60.0, tags=["drift"])
        sections = self.sections(run)
        assert [t for t, _ in schema_sections(run)] == ["Run", "Readouts"]
        assert sections["Run"]["Type"] == "monitor" and sections["Run"]["Duration"] == "01:00" and "Grid" not in sections["Run"]

    def test_a_run_with_no_schema_to_speak_of_does_not_fail(self):
        assert schema_sections(None) == []


class TestStopButton:
    class Client:
        def __init__(self, run, connection="connected"):
            self.run, self.connection = run, connection

    def test_enabled_only_while_a_run_is_going_and_connected(self):
        running = sweep()
        assert stop_button(self.Client(running), None) == ("Stop", False, False)
        assert stop_button(self.Client(running, "disconnected"), None)[1] is True
        assert stop_button(self.Client(None), None)[1] is True

    def test_after_a_click_it_says_stopping_until_the_run_ends(self):
        run = sweep()
        assert stop_button(self.Client(run), "r") == ("Stopping…", True, False)
        run.finish("stopped")
        assert stop_button(self.Client(run), "r") == ("Stopped", True, True)

    def test_a_click_for_an_older_run_does_not_count(self):
        assert stop_button(self.Client(sweep()), "some-other-run") == ("Stop", False, False)

    @pytest.mark.parametrize("status", ["completed", "error", "interrupted"])
    def test_other_endings_leave_a_disabled_stop(self, status):
        run = sweep()
        run.finish(status)
        assert stop_button(self.Client(run), None) == ("Stop", True, False)


class TestLeftRail:
    def test_the_user_choice_wins_over_the_window_width(self):
        assert left_rail_open("open", 800, False) is True and left_rail_open("collapsed", 2000, False) is False

    def test_without_a_choice_it_follows_the_width(self):
        wide = LEFT_RAIL_MIN_WIDTH
        assert left_rail_open(None, wide, False) is True and left_rail_open(None, wide - 1, False) is False
        assert left_rail_open(None, 800, False) is False

    def test_before_the_width_is_known_it_is_open(self):
        assert left_rail_open(None, None, False) is True

    def test_while_a_plot_is_being_added_or_edited_it_is_open_whatever_the_choice(self):
        assert left_rail_open("collapsed", 800, True) is True and left_rail_open(None, 800, True) is True

    def test_nonsense_preferences_count_as_no_choice(self):
        wide = LEFT_RAIL_MIN_WIDTH
        assert left_rail_open("sideways", wide - 1, False) is False and left_rail_open(3, wide, False) is True

    def test_the_wide_threshold_is_sensible(self):
        assert 1100 <= LEFT_RAIL_MIN_WIDTH <= 1500


class TestRightRail:
    def test_the_user_choice_wins_and_otherwise_it_follows_the_width(self):
        assert right_rail_open("open", 600) is True and right_rail_open("collapsed", 2000) is False
        assert right_rail_open(None, RIGHT_RAIL_MIN_WIDTH) is True and right_rail_open(None, RIGHT_RAIL_MIN_WIDTH - 1) is False
        assert right_rail_open(None, None) is True
