"""Thumbnails (brief §7): which data each rule picks, the strided reduction, unwritten points, the cache in the
run folder (written once, reused, recomputed when the run changes, kept in memory when the folder is read-only),
the saved preview spec (§8), and the queue that computes them in view order."""

import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from orchid.databrowser import thumbs
from orchid.databrowser.thumbs import ThumbQueue, cache_path, compute, fresh, read_cache, write_cache

DATA = Path(__file__).parents[1] / "docs" / "design" / "data"
pytestmark = pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")

RUNS = ["2026-12-04/bluefors/0001", "2026-12-04/bluefors/0002", "2026-12-04/bluefors/0003", "2026-12-04/iceox/0001",
        "2026-12-04/iceox/0003", "2026-12-04/iceox/0004", "2026-12-03/bluefors/0003", "2026-12-03/iceox/0004",
        "2026-12-05/iceox/0003", "2026-12-05/iceox/0001"]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    """A copy of the sample runs used here, without any cached previews."""
    root = tmp_path_factory.mktemp("data")
    for rel in RUNS:
        shutil.copytree(DATA / rel, root / rel, ignore=shutil.ignore_patterns(".orchid"))
    return root


@pytest.fixture(scope="module")
def records(data):
    return {rel: compute(str(data / rel)) for rel in RUNS}


def arr(record):
    return np.array(record["thumb"]["v"])


class TestRules:
    def test_no_scalar_component_minimum_map(self, records):
        r = records["2026-12-04/bluefors/0001"]                         # vna_scan: s21 image only
        assert r["source"] == {"readout": "s21 · mag, min over freq", "rule": "component"}
        assert r["thumb"]["type"] == "map" and arr(r).shape == (21, 41) and r["thumb"]["unit"] == "dB"

    def test_camera_frame_at_the_middle_grid_point(self, records):
        r = records["2026-12-04/iceox/0003"]
        assert r["source"] == {"readout": "camera · frame at B 3/4, Vgt 21/41", "rule": "frame"}
        assert arr(r).shape == (32, 48) and r["thumb"]["x"]["label"] == "x" and r["thumb"]["y"]["label"] == "y"

    def test_cube_shows_the_middle_slice_of_the_outer_axis(self, records):
        r = records["2026-12-04/iceox/0001"]
        assert r["thumb"]["slice"] == "B mid" and r["thumb"]["slices"] == [{"label": "B", "index": 2, "n": 5}]
        assert r["thumb"]["x"]["label"] == "Vgt" and r["thumb"]["y"]["label"] == "Vsd"

    def test_parametric_axis_label(self, records):
        assert records["2026-12-03/iceox/0004"]["thumb"]["x"]["label"] == "(Vgt, Vbg)"

    def test_first_scalar_even_when_virtual(self, records):
        assert records["2026-12-04/iceox/0004"]["source"]["readout"] == "vna_min"

    def test_monitor_line_against_its_samples(self, records):
        r = records["2026-12-04/bluefors/0002"]
        assert r["thumb"]["type"] == "line" and len(r["thumb"]["v"]) <= 120 and r["written"] == 1.0
        assert r["thumb"]["x"]["label"] == "time"

    def test_sizes_stay_within_the_limits(self, records):
        for rel, r in records.items():
            v = arr(r)
            if r["thumb"]["type"] == "line":
                assert v.ndim == 1 and len(v) <= 120, rel
            else:
                assert v.shape[0] <= 48 and v.shape[1] <= 64, rel
            assert v.min() >= -1 and v.max() <= 99

    def test_large_map_is_strided(self, records):
        assert arr(records["2026-12-05/iceox/0001"]).shape == (38, 50)  # 150 x 150 read every 4th row, 3rd column


class TestUnwritten:
    @pytest.mark.parametrize("rel, fraction", [("2026-12-04/bluefors/0003", 0.198), ("2026-12-03/bluefors/0003", 0.4),
                                               ("2026-12-05/iceox/0003", 0.1133)])
    def test_written_fraction_and_blank_points(self, records, rel, fraction):
        r = records[rel]
        assert r["written"] == pytest.approx(fraction, abs=0.002)
        assert (arr(r) >= 0).mean() == pytest.approx(fraction, abs=0.06)

    def test_stopped_map_has_whole_unwritten_rows(self, records):
        v = arr(records["2026-12-05/iceox/0003"])
        assert (v[-30:] == -1).all() and (v[0] >= 0).all()             # outer axis rows after the stop are blank


class TestCache:
    def test_written_once_reused_and_recomputed_when_the_run_changes(self, data, monkeypatch):
        run = str(data / "2026-12-04/iceox/0004")
        q = ThumbQueue(workers=0)
        record = compute(run)
        assert write_cache(run, record) and Path(cache_path(run)).is_file()
        assert q.cached(run)["thumb"] == record["thumb"]
        meta = Path(run, "metadata.yaml")
        os.utime(meta, ns=(meta.stat().st_atime_ns, meta.stat().st_mtime_ns + 10**9))
        assert q.cached(run) is None                                    # metadata.yaml changed: stale

    def test_a_run_without_status_refreshes_after_a_few_seconds(self, data):
        run = str(data / "2026-12-04/iceox/0004")
        record = compute(run)
        record["status"] = None
        assert fresh(record, run)
        record["made_at"] = time.time() - thumbs.RUNNING_REFRESH_S - 1
        assert not fresh(record, run)

    @pytest.mark.skipif(sys.platform.startswith("win") or os.geteuid() == 0, reason="needs POSIX permissions, not root")
    def test_a_read_only_folder_keeps_it_in_memory(self, data):
        run = data / "2026-12-03/iceox/0004"
        shutil.rmtree(run / ".orchid", ignore_errors=True)
        mode = run.stat().st_mode
        run.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            q = ThumbQueue(workers=1)
            q.request([str(run)])
            deadline = time.time() + 10
            while q.computed == 0 and time.time() < deadline:
                time.sleep(0.05)
            assert str(run) in q.read_only and q.cached(str(run)) is not None
            assert not (run / ".orchid").exists()
        finally:
            run.chmod(mode)

    def test_the_size_leaves_out_the_cache(self, data):
        run = str(data / "2026-12-04/iceox/0004")
        before = thumbs.size_on_disk(run)
        write_cache(run, compute(run))
        assert thumbs.size_on_disk(run) == before


class TestSavedPreview:
    def test_spec_in_preview_json_comes_first(self, data):
        run = str(data / "2026-12-05/iceox/0001")                       # current over Vsd x Vgt
        os.makedirs(os.path.join(run, ".orchid"), exist_ok=True)
        spec = {"id": "p1", "kind": "line", "readout": "current", "component": None, "x": "Vsd", "y": None,
                "index_axes": [], "slices": {"Vgt": 0}}
        Path(cache_path(run)).write_text(json.dumps({"version": 1, "spec": spec}))
        r = compute(run)
        assert r["source"]["rule"] == "spec" and r["thumb"]["type"] == "line"
        assert r["thumb"]["x"]["label"] == "Vsd" and r["spec"] == spec   # kept for the next time
        write_cache(run, r)
        assert read_cache(run)["spec"] == spec


class TestQueue:
    def test_view_order_and_dropping_what_scrolled_away(self, data):
        q = ThumbQueue(workers=0)
        a, b, c, d = (str(data / rel) for rel in RUNS[:4])
        for p in (a, b, c, d):
            shutil.rmtree(Path(p) / ".orchid", ignore_errors=True)
        ready, missing = q.request([a, b, c])
        assert ready == {} and missing == [a, b, c] and q._waiting == [a, b, c]
        q.request([c, d])
        assert q._waiting == [c, d]                                     # a and b are no longer on screen

    def test_cached_ones_come_back_at_once(self, data):
        run = str(data / RUNS[5])
        write_cache(run, compute(run))
        q = ThumbQueue(workers=0)
        ready, missing = q.request([run])
        assert run in ready and missing == [] and q._waiting == []
