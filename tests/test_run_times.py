"""Every saved run records when it started and ended and which fridge took it: ``started`` (and the fridge) in
procedure.yaml as the run starts, so a run whose process dies still has them; ``started``, ``finished``,
``duration_s``, ``fridge`` and ``status`` in metadata.yaml however it ends. ``vault.Run`` reads them back."""

import warnings
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep
from orchid.vault import open_run



def make_bench(root, fridge="iceox", fail_after=None, **kw):
    reads = {"n": 0}
    bench = Bench(data_root=root, fridge=fridge, **kw)
    bench.add_controller("x", get_func=lambda: 0.0, set_func=lambda v: None, unit="V")

    def scalar():
        reads["n"] += 1
        if fail_after is not None and reads["n"] > fail_after:
            raise RuntimeError("instrument gone")
        return 1.0

    bench.add_readout("s", kind="scalar", get_func=scalar)
    return bench


def sweep(bench, n=5, **kw):
    return Procedure(name="p", bench=bench, sweeps=[Sweep("x", [float(i) for i in range(n)])], readouts=["s"], **kw)


def files(path):
    return yaml.safe_load((path / "procedure.yaml").read_text()), yaml.safe_load((path / "metadata.yaml").read_text())


def moment(value):
    """A recorded time: ISO text with its UTC offset (YAML may hand it over parsed)."""
    when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    assert when.tzinfo is not None
    return when


def check_times(meta, status):
    started, finished = moment(meta["started"]), moment(meta["finished"])
    assert started <= finished and meta["duration_s"] >= 0 and meta["status"] == status
    assert abs((finished - started).total_seconds() - meta["duration_s"]) < 1.5


class TestSweeps:
    def test_a_completed_run_records_its_times_and_fridge(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path)), save_plot=False)
        procedure, meta = files(path)
        assert moment(procedure["started"]) and procedure["fridge"] == "iceox"
        assert meta["fridge"] == "iceox" and moment(meta["started"]) == moment(procedure["started"])
        check_times(meta, "completed")

    def test_the_times_are_to_the_second_with_an_offset(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path)), save_plot=False)
        text = (path / "metadata.yaml").read_text()
        started = next(line for line in text.splitlines() if line.startswith("started:"))
        value = started.split(": ", 1)[1].strip("'\"")
        assert len(value) == len("2026-12-06T14:02:11+01:00") and value[10] == "T" and value[-6] in "+-"

    def test_a_stopped_run(self, tmp_path):
        runner = ExperimentRunner()

        def stop(index):
            if index[0] == 1:
                runner.stop()

        path = runner.run(sweep(make_bench(tmp_path), after_point=stop), save_plot=False)
        check_times(files(path)[1], "stopped")

    def test_a_failed_run(self, tmp_path):
        bench = make_bench(tmp_path, fail_after=2)
        with pytest.raises(RuntimeError):
            ExperimentRunner().run(sweep(bench), save_plot=False)
        (path,) = [p for p in tmp_path.iterdir() if p.is_dir()]
        check_times(files(path)[1], "error")

    def test_an_interrupted_run(self, tmp_path):
        def interrupt(index):
            if index[0] == 2:
                raise KeyboardInterrupt

        path = ExperimentRunner().run(sweep(make_bench(tmp_path), after_point=interrupt), save_plot=False)
        check_times(files(path)[1], "interrupted")

    def test_a_record(self, tmp_path):
        path = ExperimentRunner().record(make_bench(tmp_path), "s")
        procedure, meta = files(path)
        assert procedure["fridge"] == meta["fridge"] == "iceox" and moment(procedure["started"])
        check_times(meta, "completed")

    def test_the_bench_metadata_is_kept_beside_them(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path, metadata={"sample": "QD-17"}), metadata={"run": 3}),
                                      save_plot=False)
        meta = files(path)[1]
        assert meta["sample"] == "QD-17" and meta["run"] == 3 and meta["fridge"] == "iceox"


class TestMonitors:
    def test_a_monitor_records_its_times_and_fridge(self, tmp_path):
        proc = MonitorProcedure(name="m", bench=make_bench(tmp_path, fridge="bluefors"), readouts=["s"],
                                interval=0.01, duration=0.05)
        path = ExperimentRunner().run_monitor(proc, save_plot=False)
        procedure, meta = files(path)
        assert procedure["fridge"] == meta["fridge"] == "bluefors" and moment(procedure["started"])
        check_times(meta, "completed")
        assert meta["count"] >= 1                                   # what the monitor writer records is kept


class TestNoFridge:
    def test_without_a_fridge_runs_record_null_and_warn_once_per_bench(self, tmp_path):
        bench = make_bench(tmp_path, fridge=None)
        runner = ExperimentRunner()
        with pytest.warns(UserWarning, match="bench.fridge is not set"):
            first = runner.run(sweep(bench), save_plot=False)
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            runner.run(sweep(bench), save_plot=False)                 # the same bench: no second warning
        procedure, meta = files(first)
        assert procedure["fridge"] is None and meta["fridge"] is None

    def test_a_fridge_given_only_in_the_metadata_is_kept(self, tmp_path):
        bench = make_bench(tmp_path, fridge=None, metadata={"fridge": "old-style"})
        with pytest.warns(UserWarning):
            path = ExperimentRunner().run(sweep(bench), save_plot=False)
        assert files(path)[1]["fridge"] == "old-style"

    def test_a_run_that_saves_nothing_does_not_warn(self, tmp_path):
        from orchid import WriteMode
        bench = make_bench(tmp_path, fridge=None)
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            ExperimentRunner().run(sweep(bench, write_mode=WriteMode.NONE), save_plot=False)


class TestBench:
    def test_the_fridge_is_saved_and_loaded_with_the_bench(self, tmp_path):
        bench = Bench(data_root=tmp_path / "data", fridge="iceox")
        bench.save(tmp_path / "bench.yaml")
        assert yaml.safe_load((tmp_path / "bench.yaml").read_text())["bench"]["fridge"] == "iceox"
        assert Bench.load(tmp_path / "bench.yaml").fridge == "iceox"

    def test_an_old_bench_file_loads_without_one(self, tmp_path):
        (tmp_path / "bench.yaml").write_text(yaml.safe_dump({"bench": {"data_root": str(tmp_path), "metadata": {}}}))
        assert Bench.load(tmp_path / "bench.yaml").fridge is None

    @pytest.mark.parametrize("bad", ["", "   ", 3])
    def test_a_fridge_is_a_name(self, bad):
        with pytest.raises(ValueError, match="fridge"):
            Bench(fridge=bad)

    def test_it_is_trimmed(self):
        assert Bench(fridge=" iceox ").fridge == "iceox"


class TestReadingBack:
    def test_run_has_the_times_and_fridge(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path)), save_plot=False)
        run = open_run(path)
        assert run.fridge == "iceox" and run.started.tzinfo is not None
        assert run.started <= run.finished and run.duration >= 0

    def test_a_run_that_never_ended_still_has_its_start(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path)), save_plot=False)
        meta = yaml.safe_load((path / "metadata.yaml").read_text())
        for key in ("started", "finished", "duration_s", "status", "fridge"):
            meta.pop(key)                                          # as the start leaves it, before the run ends
        (path / "metadata.yaml").write_text(yaml.safe_dump(meta))
        import zarr
        group = zarr.open_group(str(path / "vault.zarr"), mode="r+")
        for key in ("started", "finished", "duration_s", "status", "fridge"):
            group.attrs.pop(key, None)
        run = open_run(path)
        assert run.status is None and run.started is not None and run.finished is None and run.duration is None
        assert run.fridge == "iceox"                               # from procedure.yaml

    def test_an_old_run_has_none(self, tmp_path):
        # As orchid saved runs before it recorded times and the fridge: none in procedure.yaml, metadata.yaml or the vault.
        import zarr
        path = ExperimentRunner().run(sweep(make_bench(tmp_path)), save_plot=False)
        for name in ("procedure.yaml", "metadata.yaml"):
            data = yaml.safe_load((path / name).read_text())
            (path / name).write_text(yaml.safe_dump({k: v for k, v in data.items()
                                                     if k not in ("started", "finished", "duration_s", "fridge")}))
        group = zarr.open_group(str(path / "vault.zarr"), mode="r+")
        for key in ("started", "finished", "duration_s", "fridge"):
            group.attrs.pop(key, None)
        run = open_run(path)
        assert run.started is None and run.finished is None and run.duration is None and run.fridge is None


class TestPointsWritten:
    """A sweep records how many points it measured and saved (``points_written``), so a browser can show a stopped
    run's progress without reading its data."""

    def test_completed(self, tmp_path):
        path = ExperimentRunner().run(sweep(make_bench(tmp_path), n=5), save_plot=False)
        assert files(path)[1]["points_written"] == 5

    def test_stopped(self, tmp_path):
        runner = ExperimentRunner()

        def stop(index):
            if index[0] == 1:
                runner.stop()

        path = runner.run(sweep(make_bench(tmp_path), n=5, after_point=stop), save_plot=False)
        procedure, meta = files(path)
        assert meta["points_written"] == 2 and procedure["total_points"] == 5

    def test_error(self, tmp_path):
        with pytest.raises(RuntimeError):
            ExperimentRunner().run(sweep(make_bench(tmp_path, fail_after=3), n=5), save_plot=False)
        (path,) = [p for p in tmp_path.iterdir() if p.is_dir()]
        assert files(path)[1]["points_written"] == 3

    def test_interrupted(self, tmp_path):
        def interrupt(index):
            if index[0] == 2:
                raise KeyboardInterrupt

        path = ExperimentRunner().run(sweep(make_bench(tmp_path), n=5, after_point=interrupt), save_plot=False)
        assert files(path)[1]["points_written"] == 2

    @pytest.mark.parametrize("mode", ["sweepwise", "all"])
    def test_buffered_modes_count_the_same(self, tmp_path, mode):
        from orchid import WriteMode
        runner = ExperimentRunner()

        def stop(index):
            if index[0] == 2:
                runner.stop()

        path = runner.run(sweep(make_bench(tmp_path), n=5, after_point=stop, write_mode=WriteMode(mode)), save_plot=False)
        assert files(path)[1]["points_written"] == 3

    def test_monitors_keep_their_count(self, tmp_path):
        proc = MonitorProcedure(name="m", bench=make_bench(tmp_path), readouts=["s"], interval=0.01, duration=0.05)
        meta = files(ExperimentRunner().run_monitor(proc, save_plot=False))[1]
        assert "points_written" not in meta and meta["count"] >= 1


class TestWhileRunning:
    """zarro's writer writes metadata.yaml as the run starts (zarro 0.2.6), with what orchid knows then: a running
    run already has its sample, operator, fridge and start time (the Data Browser lists them before it ends)."""

    @staticmethod
    def watching_bench(root, seen, **kw):
        """A bench whose readout saves metadata.yaml as it is at the first point."""
        bench = Bench(data_root=root, fridge="iceox", metadata={"sample": "QD-17", "operator": "ann"}, **kw)
        bench.add_controller("x", get_func=lambda: 0.0, set_func=lambda v: None, unit="V")

        def scalar():
            if not seen:
                seen.extend(yaml.safe_load(p.read_text()) for p in Path(root).rglob("metadata.yaml"))
            return 1.0

        bench.add_readout("s", kind="scalar", get_func=scalar)
        return bench

    def check(self, meta, procedure):
        assert meta["sample"] == "QD-17" and meta["operator"] == "ann" and meta["run"] == 3
        assert meta["fridge"] == "iceox" and "status" not in meta and "finished" not in meta
        assert moment(meta["started"]) == moment(procedure["started"])        # one start time, orchid's

    def test_a_sweep(self, tmp_path):
        seen = []
        path = ExperimentRunner().run(sweep(self.watching_bench(tmp_path, seen), metadata={"run": 3}), save_plot=False)
        procedure, meta = files(path)
        assert len(seen) == 1
        self.check(seen[0], procedure)
        assert meta["status"] == "completed" and meta["sample"] == "QD-17"     # the end merges on top

    def test_a_monitor(self, tmp_path):
        seen = []
        proc = MonitorProcedure(name="m", bench=self.watching_bench(tmp_path, seen), readouts=["s"], interval=0.01,
                                duration=0.05, metadata={"run": 3})
        path = ExperimentRunner().run_monitor(proc, save_plot=False)
        procedure, meta = files(path)
        assert len(seen) == 1
        self.check(seen[0], procedure)
        check_times(meta, "completed")


class TestScanRecorded:
    """The vault's manifest records how the grid was visited (zarro's ``scan``), so readers without orchid know it."""

    @staticmethod
    def grid(bench, snake):
        bench.add_controller("y", get_func=lambda: 0.0, set_func=lambda v: None, unit="V")
        return Procedure(name="g", bench=bench, sweeps=[Sweep("y", [0.0, 1.0]), Sweep("x", [0.0, 1.0, 2.0])],
                         readouts=["s"], snake=snake)

    @pytest.mark.parametrize("snake, scan", [(True, "snake"), (False, "raster")])
    def test_scan(self, tmp_path, snake, scan):
        path = ExperimentRunner().run(self.grid(make_bench(tmp_path), snake), save_plot=False)
        import json
        manifest = json.loads((path / "vault.zarr" / "zarr.json").read_text())["attributes"]["zarro"]
        assert manifest["scan"] == scan and open_run(path).scan == scan
