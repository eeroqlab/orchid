"""The Data Viewer's index: card fields from the three small files of each run (checked against the design's
fixture, docs/design/briefs/browse/sample-runs.json), the day tree, back-to-back series, and that listing never
looks inside vault.zarr beyond zarr.json."""

import builtins
import json
import os
import shutil
from pathlib import Path

import pytest

from orchid.databrowser.index import NONE, RootIndex, find_runs, fold_series, grid_text, run_number

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
FIXTURE = REPO / "docs" / "design" / "briefs" / "browse" / "sample-runs.json"
EXAMPLE = REPO / "examples" / "data"

needs_sample = pytest.mark.skipif(not (DATA.is_dir() and FIXTURE.is_file()),
                                  reason="docs/design (sample runs and fixture) is not in this checkout")


@pytest.fixture(scope="module")
def snapshot():
    return RootIndex(DATA).snapshot()


@pytest.fixture(scope="module")
def fixture():
    return {r["path"]: r for r in json.loads(FIXTURE.read_text())}


@needs_sample
class TestSampleData:
    def test_three_days_and_two_fridges_on_12_04(self, snapshot):
        days = [d["day"] for d in snapshot["days"]]
        assert days == ["2026-12-05", "2026-12-04", "2026-12-03"]          # newest first
        d4 = snapshot["days"][1]
        assert d4["count"] == 7 and d4["fridges"] == [{"fridge": "bluefors", "count": 3}, {"fridge": "iceox", "count": 4}]

    def test_every_run_matches_the_fixture(self, snapshot, fixture):
        runs = {r["path"]: r for r in snapshot["runs"]}
        # the brief's fixture has the 19 Design runs; 2026-12-05/bluefors/0003 (a 1D lock-in run, components on a 1D
        # run) was added to the sample data later and isn't in it
        assert set(runs) - set(fixture) == {"2026-12-05/bluefors/0003"} and set(fixture) <= set(runs) and len(runs) == 20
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

    def test_the_old_example_run_lists(self):
        snap = RootIndex(EXAMPLE).snapshot()
        run = next(r for r in snap["runs"] if r["path"] == "0001")
        assert run["day"] == NONE and run["started"] is None and run["status"] in ("completed", "running")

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
