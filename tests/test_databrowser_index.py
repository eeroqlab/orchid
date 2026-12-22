"""The Data Browser's index: card fields from the three small files of each run (checked against each demo run's
card in tests/databrowser_demo.json, from the design's fixture), the day tree with each day's runs per hour (the left pane's
activity strip, Browse polish-07 L3), back-to-back series, and that listing never looks inside vault.zarr beyond
zarr.json."""

import builtins
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml
import zarr

from orchid.databrowser.index import NONE, RootIndex, find_runs, fold_series, grid_text, run_number, start_hour

REPO = Path(__file__).parents[1]
from databrowser_data import DATA, specs, write_sweep  # noqa: E402  (the demo runs, written for this session)



@pytest.fixture(scope="module")
def snapshot():
    return RootIndex(DATA).snapshot()


@pytest.fixture(scope="module")
def fixture():
    return {r["path"]: r["card"] for r in specs()}


class TestSampleData:
    def test_three_days_and_two_fridges_on_12_04(self, snapshot):
        days = [d["day"] for d in snapshot["days"]]
        assert days == ["2026-12-05", "2026-12-04", "2026-12-03"]          # newest first
        d4 = snapshot["days"][1]
        assert d4["count"] == 7 and d4["fridges"] == [{"fridge": "bluefors", "count": 3}, {"fridge": "iceox", "count": 4}]

    def test_every_run_matches_the_fixture(self, snapshot, fixture):
        runs = {r["path"]: r for r in snapshot["runs"]}
        # the 19 Design runs and 2026-12-05/bluefors/0003, the 1D lock-in run (polish-01 Data)
        assert set(runs) == set(fixture) and len(runs) == 20
        for path, f in fixture.items():
            r = runs[path]
            for key in ("name", "kind", "status", "started", "dur", "sample", "operator", "tags", "settings", "axes", "events"):
                assert r[key] == f.get(key), (path, key)
            if "count" in f:
                assert r["count"] == f["count"]
            if r["status"] == "completed":
                assert r["written"] == f["written"] == 1.0
            for mine, theirs in zip(r["readouts"], f["readouts"], strict=True):
                assert {k: mine[k] for k in ("name", "kind", "unit", "shape")} == {k: theirs[k] for k in ("name", "kind", "unit", "shape")}
                if r["kind"] == "sweep":                                     # monitors: see the next test
                    assert mine["dims"] == theirs["dims"], (path, mine["name"])

    def test_monitor_readouts_get_their_trailing_dims_from_zarr_json(self, snapshot):
        # procedure.yaml of a monitor lists no trailing dims (the fixture shows none); the zarro manifest does.
        monitor = next(r for r in snapshot["runs"] if r["path"] == "2026-12-03/bluefors/0001")
        vna = next(r for r in monitor["readouts"] if r["name"] == "vna")
        assert [d["name"] for d in vna["dims"]] == ["component", "freq"]
        assert vna["dims"][0]["labels"] == ["mag", "phase"]

    def test_grid_text(self, snapshot):
        grid = {r["path"]: r["grid"] for r in snapshot["runs"]}
        assert grid["2026-12-03/iceox/0003"] == "Vsd 41 × Vgt 101 · snake"
        assert grid["2026-12-03/iceox/0004"] == "B 15 × (Vgt, Vbg) 31"
        assert grid["2026-12-03/bluefors/0001"] == "4539 samples · every 10 ms"
        assert grid["2026-12-04/iceox/0001"] == "B 5 × Vsd 21 × Vgt 41"

    def test_only_the_cube_pair_is_a_series(self, snapshot):
        assert snapshot["series"] == [{"id": "2026-12-04/iceox/0001-0002",
                                       "runs": ["2026-12-04/iceox/0001", "2026-12-04/iceox/0002"]}]

    def test_listing_never_looks_inside_vault_zarr(self, monkeypatch):
        touched = []
        real_scandir, real_open = os.scandir, builtins.open

        def scandir(path="."):
            touched.append(("scandir", str(path)))
            return real_scandir(path)

        def opener(file, *a, **k):
            touched.append(("open", str(file)))
            return real_open(file, *a, **k)

        monkeypatch.setattr(os, "scandir", scandir)
        monkeypatch.setattr(builtins, "open", opener)
        RootIndex(DATA).snapshot()
        inside = [(op, p) for op, p in touched if "vault.zarr" in p]
        assert inside and all(op == "open" and p.endswith(os.path.join("vault.zarr", "zarr.json")) for op, p in inside)

    def test_an_unchanged_root_is_not_reread(self, tmp_path, monkeypatch):
        root = tmp_path / "data"
        shutil.copytree(DATA / "2026-12-04" / "iceox", root / "2026-12-04" / "iceox",
                        ignore=shutil.ignore_patterns(".orchid"))
        idx = RootIndex(root)
        first = idx.snapshot()
        import orchid.databrowser.index as index_mod
        calls = []
        monkeypatch.setattr(index_mod, "describe", lambda *a: calls.append(a) or {})
        again = idx.snapshot()
        assert calls == [] and again["version"] == first["version"]
        meta = root / "2026-12-04" / "iceox" / "0003" / "metadata.yaml"
        meta.write_text(meta.read_text() + "\n")
        os.utime(meta, ns=(meta.stat().st_atime_ns, meta.stat().st_mtime_ns + 10**9))
        monkeypatch.undo()
        third = idx.snapshot()
        assert third["version"] != first["version"]


class TestLayouts:
    def test_runs_at_depth_one_and_two(self, tmp_path):
        for rel in ["0001", "2026-12-08/0002", "2026-12-08/iceox/0003"]:
            (tmp_path / rel / "vault.zarr").mkdir(parents=True)
            (tmp_path / rel / "vault.zarr" / "zarr.json").write_text("{}")
        found = sorted(find_runs(tmp_path))
        assert found == [("0001", NONE, NONE), ("2026-12-08/0002", "2026-12-08", NONE),
                         ("2026-12-08/iceox/0003", "2026-12-08", "iceox")]

    def test_an_old_run_at_the_top_of_the_root_lists(self, tmp_path):
        # As orchid wrote runs before it recorded times: data_root/0001 with no start time anywhere.
        run = write_sweep(tmp_path / "0001", [0.0, 1.0], {"current": {"kind": "scalar", "unit": "nA", "values": [1.0, 2.0]}})
        for name in ("procedure.yaml", "metadata.yaml"):
            data = yaml.safe_load((run / name).read_text())
            data = {k: v for k, v in data.items() if k not in ("started", "finished", "duration_s")}
            (run / name).write_text(yaml.safe_dump(data))
        group = zarr.open_group(str(run / "vault.zarr"), mode="r+")
        for key in ("started", "finished", "duration_s"):
            del group.attrs[key]
        snap = RootIndex(tmp_path).snapshot()
        entry = next(r for r in snap["runs"] if r["path"] == "0001")
        assert entry["day"] == NONE and entry["started"] is None and entry["status"] == "completed"

    def test_run_dir_refuses_paths_outside_the_root(self, tmp_path):
        idx = RootIndex(tmp_path)
        assert idx.run_dir("../x") is None and idx.run_dir("/etc") is None and idx.run_dir("") is None

    def test_running_and_written_from_points_written(self, tmp_path):
        run = tmp_path / "d" / "f" / "0001"
        (run / "vault.zarr").mkdir(parents=True)
        (run / "vault.zarr" / "zarr.json").write_text(json.dumps({"attributes": {}}))
        (run / "procedure.yaml").write_text("kind: sweep\nname: p\ntotal_points: 200\nsweeps:\n- {axis: 0, controller: x, n: 200, min: 0, max: 1, unit: V}\n")
        snap = RootIndex(tmp_path).snapshot()
        assert snap["runs"][0]["status"] == "running" and snap["runs"][0]["written"] is None
        (run / "metadata.yaml").write_text("status: stopped\npoints_written: 50\n")
        snap = RootIndex(tmp_path).snapshot()
        assert snap["runs"][0]["status"] == "stopped" and snap["runs"][0]["written"] == 0.25


def run(path, name="p", grid="x 5", number=None):
    rid = path.rsplit("/", 1)[-1]
    day, fridge, _ = path.split("/")
    return {"path": path, "id": rid, "number": run_number(rid) if number is None else number, "day": day,
            "fridge": fridge, "name": name, "grid": grid}


class TestSeries:
    def test_consecutive_same_name_and_grid(self):
        runs = [run(f"d/f/{i:04d}") for i in (12, 13, 14)]
        assert fold_series(runs) == [{"id": "d/f/0012-0014", "runs": ["d/f/0012", "d/f/0013", "d/f/0014"]}]

    def test_a_gap_or_another_run_between_breaks_it(self):
        runs = [run("d/f/0001"), run("d/f/0002"), run("d/f/0003", name="other"), run("d/f/0004"), run("d/f/0006")]
        assert [s["runs"] for s in fold_series(runs)] == [["d/f/0001", "d/f/0002"]]

    def test_same_name_other_grid_is_not_a_repeat(self):
        assert fold_series([run("d/f/0001"), run("d/f/0002", grid="x 6")]) == []

    def test_other_fridges_or_days_are_separate(self):
        assert fold_series([run("d/a/0001"), run("d/b/0002"), run("e/a/0002")]) == []

    def test_suffixes_keep_their_number(self):
        assert run_number("0007_x") == 7 and run_number("notes") is None


def test_grid_text_monitor_without_a_count():
    assert grid_text({"kind": "monitor", "settings": {"interval": 0.5}, "count": None}) == "monitor · every 500 ms"


# ── runs per hour (Browse polish-07 L3: the activity strip) ─────────────

def _started(root, rel, started):
    run_dir = root / rel
    (run_dir / "vault.zarr").mkdir(parents=True)
    (run_dir / "vault.zarr" / "zarr.json").write_text("{}")
    (run_dir / "procedure.yaml").write_text("kind: sweep\nname: p\n")
    if started is not None:
        (run_dir / "metadata.yaml").write_text(f"started: '{started}'\nstatus: completed\n")


class TestRunsPerHour:
    def test_each_day_counts_its_runs_by_start_hour(self, tmp_path):
        for rel, t in [("2026-12-16/a/0001", "2026-12-16T09:05:00-06:00"), ("2026-12-16/a/0002", "2026-12-16T09:59:59-06:00"),
                       ("2026-12-16/b/0001", "2026-12-16T14:00:00-06:00"), ("2026-12-16/b/0002", "2026-12-16T23:30:00-06:00"),
                       ("2026-12-16/b/0003", None), ("2026-12-15/a/0001", "2026-12-15T00:10:00+01:00")]:
            _started(tmp_path, rel, t)
        days = {d["day"]: d for d in RootIndex(tmp_path).snapshot()["days"]}
        today = days["2026-12-16"]["hours"]
        assert len(today) == 24 and sum(today) == 4                    # the run without a start time has no hour
        assert {h: n for h, n in enumerate(today) if n} == {9: 2, 14: 1, 23: 1}
        assert {h: n for h, n in enumerate(days["2026-12-15"]["hours"]) if n} == {0: 1}

    def test_the_hour_is_the_runs_own_clock_not_utc(self):
        # As the list shows a run's start time: the recorded local time, whatever its offset.
        assert start_hour("2026-12-16T14:05:00-06:00") == 14 and start_hour("2026-12-16T00:10:00+01:00") == 0
        assert start_hour("2026-12-16 07:00:00") == 7
        assert start_hour(None) is None and start_hour("") is None and start_hour("yesterday") is None and start_hour(1765900000) is None

    def test_the_sample_days_sum_to_their_counts(self, snapshot):
        for d in snapshot["days"]:
            assert len(d["hours"]) == 24 and sum(d["hours"]) == d["count"]
