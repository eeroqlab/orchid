"""The live run state model: one class on both ends of the endpoint.

The experiment side fills it (``set_point``, ``set_block``, ``append``) and produces messages
(``updates_since``, ``snapshot_for``); the viewer side rebuilds it from those messages (``apply``).
"""

import threading

import numpy as np
import pytest

from orchid.endpoint.protocol import Message, decode, encode, encode_message
from orchid.endpoint.state import AxisInfo, Cursor, LiveRun, ReadoutInfo, StateError, TrailingDim

FREQ = np.linspace(4e9, 8e9, 5)


def readouts():
    return [
        ReadoutInfo("s", "scalar", (), unit="A"),
        ReadoutInfo("tr", "trace", (5,), unit="dB",
                    trailing_dims=(TrailingDim("freq", "Hz", values=FREQ),)),
        ReadoutInfo("img", "image", (3, 5), unit="a.u.",
                    trailing_dims=(TrailingDim("component", values=["f", "mag", "phase"], data_units=["Hz", "dB", "deg"]),
                                   TrailingDim("freq", "Hz", values=FREQ))),
    ]


def sweep(shape=(3, 4), names=("x", "y"), **kwargs):
    axes = [AxisInfo(n, i, "V", np.arange(size) * 10.0 ** i) for i, (n, size) in enumerate(zip(names, shape))]
    options = dict(
        run_id="r1", kind="sweep", name="gate", tags=["t"], data_dir="/d/0001", started=100.0,
        estimated_duration=12.0, write_mode="pointwise", snake=False, axes=axes,
        readouts=readouts(), controllers_in_use=list(names),
    )
    return LiveRun(**{**options, **kwargs})


def monitor(**kwargs):
    options = dict(
        run_id="m1", kind="monitor", name="temp", started=50.0, readouts=readouts()[:2],
        controllers_in_use=[],
    )
    return LiveRun(**{**options, **kwargs})


def values(i, n=1):
    return {"s": float(i), "tr": np.full(5, float(i), np.float32), "img": np.full((3, 5), float(i), np.float32)}


def fill(run, indices):
    for k, index in enumerate(indices):
        run.set_point(index, values(k + 1))


def viewer_from(run):
    """A second LiveRun built the way a viewer does it: from the run_started frame."""
    return LiveRun.from_started(decode(encode_message(run.to_started_message())))


def sync(source, viewer, cursor):
    messages, cursor = source.updates_since(cursor)
    for message in messages:
        viewer.apply(decode(encode_message(message)))
    return cursor


def same_data(a, b):
    for name in a.readouts:
        np.testing.assert_array_equal(a.data(name), b.data(name))
    if a.kind == "sweep":
        np.testing.assert_array_equal(a.written, b.written)
    assert a.done == b.done


class TestConstruction:
    def test_shape_and_arrays_come_from_the_axes_and_readouts(self):
        run = sweep((3, 4))

        assert run.shape == (3, 4) and run.total == 12 and run.done == 0
        assert run.data("s").shape == (3, 4)
        assert run.data("tr").shape == (3, 4, 5)
        assert run.data("img").shape == (3, 4, 3, 5)
        assert np.isnan(run.data("img")).all() and run.data("s").dtype == np.float32
        assert not run.written.any()
        assert run.state == "running" and run.status is None and run.last_index is None

    def test_variables_swept_together_share_a_dimension(self):
        axes = [AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 1, "V", np.arange(4.0)),
                AxisInfo("z", 1, "V", np.arange(4.0) * 2)]

        run = LiveRun(run_id="r", kind="sweep", name="n", axes=axes, readouts=readouts()[:1], controllers_in_use=[])

        assert run.shape == (3, 4)
        assert set(run.axes) == {"x", "y", "z"} and run.axes["z"].dim == 1

    @pytest.mark.parametrize("axes, message", [
        ([AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 0, "V", np.arange(4.0))], "length"),
        ([AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 2, "V", np.arange(4.0))], "dimension"),
        ([AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("x", 1, "V", np.arange(4.0))], "duplicate"),
    ])
    def test_inconsistent_axes_are_rejected(self, axes, message):
        with pytest.raises(StateError, match=message):
            LiveRun(run_id="r", kind="sweep", name="n", axes=axes, readouts=readouts()[:1], controllers_in_use=[])

    def test_a_sweep_without_axes_is_a_single_point(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[], readouts=readouts()[:1], controllers_in_use=[])
        assert (run.shape, run.total, run.done) == ((), 1, 0)
        run.set_point((), {readouts()[0].name: 2.5})
        assert run.done == 1 and run.data(readouts()[0].name) == 2.5

    def test_other_inconsistencies_are_rejected(self):
        with pytest.raises(StateError, match="kind"):
            LiveRun(run_id="r", kind="cube", name="n", axes=[], readouts=[], controllers_in_use=[])
        with pytest.raises(StateError, match="axes"):
            LiveRun(run_id="r", kind="monitor", name="n", readouts=[], controllers_in_use=[],
                    axes=[AxisInfo("x", 0, "V", np.arange(3.0))])
        with pytest.raises(StateError, match="duplicate"):
            sweep(readouts=[ReadoutInfo("s", "scalar", ()), ReadoutInfo("s", "scalar", ())])
        with pytest.raises(StateError, match="/"):
            sweep(readouts=[ReadoutInfo("a/b", "scalar", ())])


class TestStartedMessage:
    def test_round_trip_keeps_the_whole_schema(self):
        run = sweep((3, 4), snake=True)

        viewer = viewer_from(run)

        assert (viewer.run_id, viewer.kind, viewer.name, viewer.tags) == ("r1", "sweep", "gate", ["t"])
        assert (viewer.data_dir, viewer.started, viewer.estimated_duration) == ("/d/0001", 100.0, 12.0)
        assert viewer.write_mode == "pointwise" and viewer.snake is True
        assert viewer.shape == (3, 4) and viewer.controllers_in_use == ["x", "y"]
        np.testing.assert_array_equal(viewer.axes["y"].values, run.axes["y"].values)
        assert viewer.axes["x"].unit == "V" and viewer.axes["y"].dim == 1
        dims = viewer.readouts["img"].trailing_dims
        assert [d.name for d in dims] == ["component", "freq"]
        assert list(dims[0].values) == ["f", "mag", "phase"] and dims[1].unit == "Hz"
        assert dims[0].data_units == ["Hz", "dB", "deg"] and dims[1].data_units is None
        np.testing.assert_allclose(dims[1].values, FREQ)
        assert viewer.readouts["s"].unit == "A" and viewer.readouts["s"].shape == ()

    def test_numeric_trailing_values_travel_as_arrays_and_labels_in_json(self):
        message = run = sweep().to_started_message()

        assert "trailing/img/freq" in message.arrays and "trailing/tr/freq" in message.arrays
        assert "axis/x" in message.arrays and "axis/y" in message.arrays
        component = [r for r in message.fields["readouts"] if r["name"] == "img"][0]["trailing_dims"][0]
        assert component["values"] == ["f", "mag", "phase"] and component["data_units"] == ["Hz", "dB", "deg"]
        assert "contains" not in [r for r in message.fields["readouts"] if r["name"] == "img"][0]

    def test_a_monitor_round_trips_too(self):
        viewer = viewer_from(monitor())

        assert viewer.kind == "monitor" and viewer.shape == () and viewer.total is None
        assert list(viewer.readouts) == ["s", "tr"] and viewer.axes == {}

    def test_axes_and_readouts_without_optional_parts(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("g", 0, None, np.arange(2.0))],
                      readouts=[ReadoutInfo("s", "scalar", ())], controllers_in_use=[])

        viewer = viewer_from(run)

        assert viewer.axes["g"].unit is None and viewer.readouts["s"].unit is None
        assert viewer.data_dir is None and viewer.estimated_duration is None and viewer.tags == []


class TestWritingSweeps:
    def test_set_point_stores_the_values_and_marks_the_point(self):
        run = sweep()

        run.set_point((1, 2), values(7))

        assert run.data("s")[1, 2] == 7 and run.data("s")[0, 0] != run.data("s")[0, 0]  # NaN elsewhere
        np.testing.assert_array_equal(run.data("tr")[1, 2], np.full(5, 7))
        np.testing.assert_array_equal(run.data("img")[1, 2], np.full((3, 5), 7))
        assert run.written[1, 2] and run.written.sum() == 1
        assert run.done == 1 and run.last_index == (1, 2)

    def test_rewriting_a_point_does_not_count_twice(self):
        run = sweep()
        run.set_point((0, 0), values(1))
        run.set_point((0, 0), values(2))

        assert run.done == 1 and run.data("s")[0, 0] == 2

    def test_a_subset_of_readouts_is_fine(self):
        run = sweep()
        run.set_point((0, 1), {"s": 3.0})

        assert run.data("s")[0, 1] == 3 and np.isnan(run.data("tr")[0, 1]).all()

    @pytest.mark.parametrize("index, data, message", [
        ((3, 0), {"s": 1.0}, "range"),
        ((0, -1), {"s": 1.0}, "range"),
        ((0,), {"s": 1.0}, "index"),
        ((0, 0, 0), {"s": 1.0}, "index"),
        ((0, 0), {"nope": 1.0}, "nope"),
        ((0, 0), {"tr": np.zeros(4)}, "shape"),
        ((0, 0), {"s": np.zeros(2)}, "shape"),
    ])
    def test_bad_points_are_rejected_without_changing_anything(self, index, data, message):
        run = sweep()

        with pytest.raises(StateError, match=message):
            run.set_point(index, data)

        assert run.done == 0 and not run.written.any()

    def test_set_block_writes_a_row(self):
        run = sweep()
        row = {"s": np.arange(4.0), "tr": np.ones((4, 5)), "img": np.ones((4, 3, 5))}

        run.set_block((1,), row)

        np.testing.assert_array_equal(run.data("s")[1], np.arange(4.0))
        assert run.written[1].all() and not run.written[0].any()
        assert run.done == 4 and run.last_index == (1, 3)

    def test_set_block_writes_a_plane_of_a_3d_scan(self):
        run = sweep((2, 3, 4), names=("a", "b", "c"))

        run.set_block((1,), {"s": np.arange(12.0).reshape(3, 4)})

        np.testing.assert_array_equal(run.data("s")[1], np.arange(12.0).reshape(3, 4))
        assert run.written[1].all() and run.done == 12 and run.last_index == (1, 2, 3)

    def test_set_block_counts_only_new_points(self):
        run = sweep()
        run.set_point((1, 0), values(1))
        run.set_block((1,), {"s": np.arange(4.0)})

        assert run.done == 4

    @pytest.mark.parametrize("prefix, data, message", [
        ((3,), {"s": np.zeros(4)}, "range"),
        ((0, 0), {"s": np.zeros(4)}, "prefix"),
        ((0,), {"s": np.zeros(3)}, "shape"),
        ((0,), {"zz": np.zeros(4)}, "zz"),
    ])
    def test_bad_blocks_are_rejected(self, prefix, data, message):
        run = sweep()

        with pytest.raises(StateError, match=message):
            run.set_block(prefix, data)

        assert run.done == 0

    def test_a_monitor_cannot_take_grid_writes_and_a_sweep_cannot_append(self):
        with pytest.raises(StateError, match="sweep"):
            monitor().set_point((0,), {"s": 1.0})
        with pytest.raises(StateError, match="monitor"):
            sweep().append(1.0, values(1))


class TestMonitor:
    def test_append_grows_past_the_initial_capacity(self):
        run = monitor()

        for i in range(1000):
            run.append(1000.0 + i, {"s": float(i), "tr": np.full(5, float(i))})

        assert run.done == 1000 and run.total is None
        np.testing.assert_array_equal(run.time, 1000.0 + np.arange(1000))
        np.testing.assert_array_equal(run.data("s"), np.arange(1000, dtype=np.float32))
        assert run.data("tr").shape == (1000, 5) and run.last_index == (999,)

    def test_every_readout_is_needed_for_a_sample(self):
        run = monitor()

        with pytest.raises(StateError, match="tr"):
            run.append(1.0, {"s": 1.0})
        with pytest.raises(StateError, match="shape"):
            run.append(1.0, {"s": 1.0, "tr": np.zeros(3)})
        assert run.done == 0

    def test_events_are_kept_in_order(self):
        run = monitor()
        run.add_event(1.0, "Vg", 0.5)
        run.add_event(2.0, "Vg", float("nan"))

        assert [e["param"] for e in run.events] == ["Vg", "Vg"]
        assert run.events[0] == {"time": 1.0, "param": "Vg", "value": 0.5}

    def test_an_event_may_carry_the_unit_of_its_controller(self):
        run = monitor()
        run.add_event(1.0, "Vg", 0.5, unit="V")
        run.add_event(2.0, "RF", True)
        run.add_event(3.0, "Vb", 1.0, unit="")
        assert run.events[0] == {"time": 1.0, "param": "Vg", "value": 0.5, "unit": "V"}
        assert "unit" not in run.events[1] and "unit" not in run.events[2]        # no unit, no key

    def test_the_unit_reaches_the_viewer_by_message_and_by_snapshot(self):
        run = monitor()
        run.append(1.0, {"s": 1.0, "tr": np.zeros(5)})
        run.add_event(1.5, "Vg", 0.25, unit="V")
        message = Message("event", {"run_id": run.run_id, **run.events[0]})
        assert decode(encode_message(message)).fields["unit"] == "V"
        late = LiveRun.from_started(run.to_started_message())
        late.apply(decode(encode_message(run.snapshot_for(run.new_cursor())[0])))
        assert late.events == run.events and late.events[0]["unit"] == "V"

    @pytest.mark.parametrize("bad", [3, ["V"], {"a": 1}, True])
    def test_a_unit_that_is_not_text_is_dropped_on_the_viewer_side(self, bad):
        run = monitor()
        run.apply(Message("event", {"run_id": run.run_id, "time": 1.0, "param": "Vg", "value": 1.0, "unit": bad}))
        assert run.events == [{"time": 1.0, "param": "Vg", "value": 1.0}]


class TestUpdatesFromTheExperimentToTheViewer:
    def test_a_viewer_rebuilds_exactly_what_was_written(self):
        run = sweep()
        viewer = viewer_from(run)
        fill(run, [(0, 0), (0, 1), (2, 3), (1, 1)])

        cursor = sync(run, viewer, run.new_cursor())

        same_data(run, viewer)
        assert viewer.last_index == run.last_index == (1, 1)
        assert isinstance(cursor, Cursor)

    def test_nothing_new_means_no_messages_and_the_same_cursor(self):
        run = sweep()
        fill(run, [(0, 0)])
        _, cursor = run.updates_since(run.new_cursor())

        messages, again = run.updates_since(cursor)

        assert messages == [] and again == cursor

    def test_only_what_changed_since_the_cursor_is_sent(self):
        run = sweep()
        fill(run, [(0, 0), (0, 1)])
        _, cursor = run.updates_since(run.new_cursor())
        run.set_point((2, 2), values(9))

        messages, _ = run.updates_since(cursor)

        assert len(messages) == 1
        np.testing.assert_array_equal(messages[0].arrays["index"], [[2, 2]])
        assert messages[0].fields["done"] == 3

    def test_a_point_written_again_is_sent_again(self):
        run = sweep()
        run.set_point((0, 0), values(1))
        _, cursor = run.updates_since(run.new_cursor())
        run.set_point((0, 0), values(5))

        messages, _ = run.updates_since(cursor)

        np.testing.assert_array_equal(messages[0].arrays["data/s"], [5.0])

    def test_big_batches_are_split_and_sequence_numbers_count_up(self):
        run = sweep((10, 10))
        fill(run, [(i, j) for i in range(10) for j in range(10)])

        messages, cursor = run.updates_since(run.new_cursor(), max_points=30)

        assert [len(m.arrays["index"]) for m in messages] == [30, 30, 30, 10]
        assert [m.fields["seq"] for m in messages] == [1, 2, 3, 4] and cursor.seq == 4
        viewer = viewer_from(run)
        for m in messages:
            viewer.apply(decode(encode_message(m)))
        same_data(run, viewer)

    def test_every_consumer_has_its_own_cursor(self):
        run = sweep()
        a, b = viewer_from(run), viewer_from(run)
        fill(run, [(0, 0), (0, 1)])
        cursor_a = sync(run, a, run.new_cursor())
        run.set_point((1, 1), values(8))
        sync(run, a, cursor_a)
        sync(run, b, run.new_cursor())

        same_data(run, a)
        same_data(run, b)

    def test_planes_and_rows_arrive_as_points(self):
        run = sweep((2, 3, 4), names=("a", "b", "c"))
        viewer = viewer_from(run)
        run.set_block((1,), {"s": np.arange(12.0).reshape(3, 4)})

        sync(run, viewer, run.new_cursor())

        same_data(run, viewer)

    def test_monitor_samples_and_events_arrive_in_order(self):
        run = monitor()
        viewer = viewer_from(run)
        cursor = run.new_cursor()
        for i in range(5):
            run.append(10.0 + i, {"s": float(i), "tr": np.full(5, i)})
        run.add_event(12.5, "Vg", 0.1)
        cursor = sync(run, viewer, cursor)
        for i in range(5, 8):
            run.append(10.0 + i, {"s": float(i), "tr": np.full(5, i)})
        sync(run, viewer, cursor)

        np.testing.assert_array_equal(viewer.time, run.time)
        same_data(run, viewer)
        assert viewer.events == run.events and viewer.done == 8

    def test_monitor_batches_are_split_too(self):
        run = monitor()
        for i in range(25):
            run.append(float(i), {"s": float(i), "tr": np.zeros(5)})

        messages, _ = run.updates_since(run.new_cursor(), max_points=10)

        assert [len(m.arrays["time"]) for m in messages if m.type == "monitor_samples"] == [10, 10, 5]


class TestSnapshots:
    def test_a_snapshot_brings_a_new_viewer_up_to_date(self):
        run = sweep()
        fill(run, [(0, 0), (1, 2), (2, 3)])
        run.add_event(5.0, "Vg", 0.2)
        viewer = viewer_from(run)

        snapshot, cursor = run.snapshot_for(run.new_cursor())
        viewer.apply(decode(encode_message(snapshot)))

        same_data(run, viewer)
        assert viewer.last_index == run.last_index and viewer.events == run.events
        assert snapshot.fields["final"] is False and cursor.seq == snapshot.fields["seq"]
        assert run.updates_since(cursor)[0] == []

    def test_updates_continue_after_a_snapshot(self):
        run = sweep()
        fill(run, [(0, 0)])
        viewer = viewer_from(run)
        snapshot, cursor = run.snapshot_for(run.new_cursor())
        viewer.apply(decode(encode_message(snapshot)))
        run.set_point((2, 1), values(4))

        sync(run, viewer, cursor)

        same_data(run, viewer)
        assert not viewer.out_of_sync

    def test_a_monitor_snapshot_carries_time_and_samples(self):
        run = monitor()
        for i in range(7):
            run.append(float(i), {"s": float(i), "tr": np.full(5, i)})
        viewer = viewer_from(run)

        snapshot, _ = run.snapshot_for(run.new_cursor())
        viewer.apply(decode(encode_message(snapshot)))

        np.testing.assert_array_equal(viewer.time, run.time)
        same_data(run, viewer)

    def test_replay_for_a_late_viewer_is_the_start_message_plus_a_snapshot(self):
        run = sweep()
        fill(run, [(0, 0), (0, 1)])

        messages, cursor = run.replay_messages()
        viewer = None
        for message in messages:
            frame = decode(encode_message(message))
            if frame.type == "run_started":
                viewer = LiveRun.from_started(frame)
            else:
                viewer.apply(frame)

        assert [m.type for m in messages] == ["run_started", "snapshot"]
        same_data(run, viewer)
        assert run.updates_since(cursor)[0] == []


class TestLostMessages:
    def test_a_gap_is_noticed_and_a_snapshot_repairs_it(self):
        run = sweep()
        viewer = viewer_from(run)
        fill(run, [(0, 0)])
        first, cursor = run.updates_since(run.new_cursor())
        fill(run, [(1, 1)])
        lost, cursor = run.updates_since(cursor)
        run.set_point((2, 2), values(5))
        third, cursor = run.updates_since(cursor)
        viewer.apply(decode(encode_message(first[0])))

        viewer.apply(decode(encode_message(third[0])))  # the middle message never arrived

        assert viewer.out_of_sync and viewer.written[2, 2]  # positions are absolute: later points still count
        snapshot, _ = run.snapshot_for(cursor)
        viewer.apply(decode(encode_message(snapshot)))
        same_data(run, viewer)
        assert not viewer.out_of_sync

    def test_a_gap_in_a_monitor_ignores_the_batch_until_a_snapshot(self):
        run = monitor()
        viewer = viewer_from(run)
        cursor = run.new_cursor()
        batches = []
        for i in range(3):
            run.append(float(i), {"s": float(i), "tr": np.zeros(5)})
            messages, cursor = run.updates_since(cursor)
            batches.append(messages[0])
        viewer.apply(decode(encode_message(batches[0])))

        viewer.apply(decode(encode_message(batches[2])))  # batches[1] was lost

        assert viewer.out_of_sync and viewer.done == 1
        snapshot, _ = run.snapshot_for(cursor)
        viewer.apply(decode(encode_message(snapshot)))
        assert not viewer.out_of_sync and viewer.done == 3
        np.testing.assert_array_equal(viewer.time, run.time)


class TestFinishing:
    def test_finish_sets_the_status_and_stops_writes(self):
        run = sweep()
        run.finish("stopped", finished=200.0)

        assert run.state == "finished" and run.status == "stopped" and run.finished == 200.0
        with pytest.raises(StateError, match="finished"):
            run.set_point((0, 0), values(1))
        with pytest.raises(StateError, match="finished"):
            run.finish("completed")

    def test_finish_messages_are_a_final_snapshot_then_run_finished(self):
        run = sweep()
        viewer = viewer_from(run)
        fill(run, [(0, 0), (1, 1)])
        _, cursor = run.updates_since(run.new_cursor())
        run.set_point((2, 3), values(6))
        run.finish("completed", finished=300.0)

        messages, cursor = run.finish_messages(cursor)
        for message in messages:
            viewer.apply(decode(encode_message(message)))

        assert [m.type for m in messages] == ["snapshot", "run_finished"]
        assert messages[0].fields["final"] is True
        same_data(run, viewer)
        assert viewer.state == "finished" and viewer.status == "completed" and viewer.finished == 300.0

    def test_finish_messages_need_a_finished_run(self):
        with pytest.raises(StateError, match="finish"):
            sweep().finish_messages(Cursor())

    def test_replay_of_a_finished_run_includes_run_finished(self):
        run = sweep()
        fill(run, [(0, 0)])
        run.finish("error", finished=9.0)

        messages, _ = run.replay_messages()

        assert [m.type for m in messages] == ["run_started", "snapshot", "run_finished"]


class TestApplyingHostileMessages:
    def message(self, kind, arrays=None, **fields):
        return decode(encode(kind, arrays, **fields))

    def test_messages_for_another_run_are_refused(self):
        run = sweep()

        with pytest.raises(StateError, match="run"):
            run.apply(self.message("event", run_id="other", time=1.0, param="g", value=1.0))

    @pytest.mark.parametrize("index, message", [
        ([[5, 0]], "range"),
        ([[0, -1]], "range"),
        ([[0, 0, 0]], "index"),
    ])
    def test_points_outside_the_grid_are_refused_and_change_nothing(self, index, message):
        run = sweep()
        arrays = {"index": np.array(index, np.int32), "data/s": np.ones(len(index), np.float32)}

        with pytest.raises(StateError, match=message):
            run.apply(self.message("points", arrays, run_id="r1", seq=1, done=1))

        assert run.done == 0 and not run.written.any()

    def test_unknown_readouts_and_wrong_shapes_are_refused(self):
        run = sweep()
        with pytest.raises(StateError, match="zzz"):
            run.apply(self.message("points", {"index": np.zeros((1, 2), np.int32), "data/zzz": np.ones(1)},
                                   run_id="r1", seq=1, done=1))
        with pytest.raises(StateError, match="shape"):
            run.apply(self.message("points", {"index": np.zeros((1, 2), np.int32), "data/tr": np.ones((1, 3))},
                                   run_id="r1", seq=1, done=1))

    def test_messages_that_do_not_belong_in_a_run_are_refused(self):
        run = sweep()

        with pytest.raises(StateError, match="hello"):
            run.apply(self.message("hello", token="t", role="viewer"))
        with pytest.raises(StateError, match="run_started"):
            run.apply(run.to_started_message())

    def test_a_snapshot_of_the_wrong_size_is_refused(self):
        run = sweep()
        other = sweep((2, 2))
        snapshot, _ = other.snapshot_for(other.new_cursor())

        with pytest.raises(StateError, match="shape"):
            run.apply(decode(encode_message(Message(snapshot.type, {**snapshot.fields, "run_id": "r1"}, snapshot.arrays))))


class TestSeveralThreads:
    def test_a_consumer_never_loses_or_repeats_points_while_the_runner_writes(self):
        run = sweep((40, 50))
        viewer = viewer_from(run)
        rows_seen = []
        done = threading.Event()

        def writer():
            for i in range(40):
                for j in range(50):
                    run.set_point((i, j), {"s": float(i * 50 + j)})
            done.set()

        thread = threading.Thread(target=writer)
        thread.start()
        cursor = run.new_cursor()
        while not done.is_set():
            messages, cursor = run.updates_since(cursor, max_points=64)
            for m in messages:
                rows_seen.append(len(m.arrays["index"]))
                viewer.apply(decode(encode_message(m)))
        thread.join()
        messages, cursor = run.updates_since(cursor, max_points=64)
        for m in messages:
            rows_seen.append(len(m.arrays["index"]))
            viewer.apply(decode(encode_message(m)))

        assert sum(rows_seen) == 2000
        np.testing.assert_array_equal(viewer.data("s"), run.data("s"))
        assert viewer.done == 2000
