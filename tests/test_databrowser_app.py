"""The Data Browser's Flask app and per-person store: routes, stars (per person, survive a restart, two roots
don't collide), data roots, and that the live viewer's assets folder is untouched."""

import shutil
import time
from pathlib import Path

import pytest

from orchid.databrowser import create_app
from orchid.databrowser.store import Store

REPO = Path(__file__).parents[1]
from databrowser_data import DATA  # noqa: E402  (the demo runs, written for this session)


@pytest.fixture
def roots(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    shutil.copytree(DATA / "2026-12-04", a / "2026-12-04", ignore=shutil.ignore_patterns(".orchid"))
    shutil.copytree(DATA / "2026-12-04" / "iceox", b / "2026-12-04" / "iceox", ignore=shutil.ignore_patterns(".orchid"))
    return a, b


@pytest.fixture
def client(roots, tmp_path):
    app = create_app(list(roots), store=Store(tmp_path / "home"), workers=1)
    return app.test_client()


def test_the_page_and_its_modules_are_served(client):
    page = client.get("/")
    assert page.status_code == 200 and b'type="module" src="/assets/js/main.js"' in page.data
    for asset in ("/assets/databrowser.css", "/assets/js/main.js", "/assets/js/center.js", "/assets/fonts/Geist-Regular.woff2",
                  "/assets/fonts/OFL.txt"):
        assert client.get(asset).status_code == 200, asset
    plot = client.get("/plot?root=0&run=2026-12-04/iceox/0001").data
    assert b'src="/assets/js/plot/main.js"' in plot


def test_it_is_called_the_data_browser(client):
    # The tab titles and the top bar's mark: "Orchid Data Browser" (the package is orchid-databrowser).
    for path, title in (("/", "Orchid Data Browser"), ("/plot", "Plot · Orchid Data Browser")):
        html = client.get(path).get_data(as_text=True)
        assert f"<title>{title}</title>" in html, path
        assert 'aria-label="Orchid Data Browser, Browse"' in html and '<span class="mark-sub">Data Browser</span>' in html, path


def test_roots(client, roots):
    out = client.get("/api/roots").get_json()
    assert [r["path"] for r in out] == [str(r.resolve()) for r in roots] and all(r["reachable"] for r in out)


def ready(client, root=0, timeout=15):
    """The index once the first scan (run in the background) has finished."""
    deadline = time.time() + timeout
    while True:
        snap = client.get(f"/api/index?root={root}").get_json()
        if snap.get("state") != "scanning" or time.time() > deadline:
            return snap
        time.sleep(0.05)


def test_index_and_unchanged(client):
    snap = ready(client)
    assert snap["state"] == "ok" and len(snap["runs"]) == 7 and snap["series"][0]["id"] == "2026-12-04/iceox/0001-0002"
    again = client.get(f"/api/index?root=0&v={snap['version']}").get_json()
    assert again == {"unchanged": True, "version": snap["version"]}
    assert client.get("/api/index?root=7").status_code == 404


def test_run_details_fill_in_coordinate_ranges(client):
    ready(client)
    d = client.get("/api/run?root=0&path=2026-12-04/bluefors/0002").get_json()   # a monitor
    spectrum = next(r for r in d["readouts"] if r["name"] == "spectrum")
    freq = next(x for x in spectrum["dims"] if x["name"] == "freq")
    assert freq["n"] == 61 and freq["min"] == 4e9 and freq["max"] == 8e9
    assert d["event_count"] > 0 and "events.yaml" in d["files"] and d["count"] == 5252
    assert client.get("/api/run?root=0&path=../../etc").status_code == 404


def test_thumbs_queue_then_arrive(client):
    ready(client)
    paths = ["2026-12-04/iceox/0004", "2026-12-04/iceox/0003"]
    first = client.post("/api/thumbs", json={"root": 0, "paths": paths}).get_json()
    assert set(first["pending"]) | set(first["ready"]) == set(paths)
    deadline = time.time() + 15
    while time.time() < deadline:
        out = client.post("/api/thumbs", json={"root": 0, "paths": paths}).get_json()
        if not out["pending"]:
            break
        time.sleep(0.1)
    assert set(out["ready"]) == set(paths)
    rec = out["ready"]["2026-12-04/iceox/0003"]
    assert rec["thumb"]["type"] == "map" and rec["size"] > 0 and rec["written"] == 1.0


def test_stars_are_per_root_and_survive_a_restart(roots, tmp_path):
    home = tmp_path / "home"
    c = create_app(list(roots), store=Store(home), workers=0).test_client()
    assert c.post("/api/stars", json={"root": 0, "path": "2026-12-04/iceox/0001", "on": True}).get_json() == ["2026-12-04/iceox/0001"]
    assert c.get("/api/stars?root=1").get_json() == []                     # same relative path, other root
    c.post("/api/stars", json={"root": 1, "path": "2026-12-04/iceox/0001", "on": True})
    again = create_app(list(roots), store=Store(home), workers=0).test_client()
    assert again.get("/api/stars?root=0").get_json() == ["2026-12-04/iceox/0001"]
    assert again.post("/api/stars", json={"root": 0, "path": "2026-12-04/iceox/0001", "on": False}).get_json() == []
    assert again.get("/api/stars?root=1").get_json() == ["2026-12-04/iceox/0001"]
    assert all("root" in e and Path(e["root"]).is_absolute() for e in Store(home).starred())


def test_a_starred_run_can_go_missing(roots, tmp_path):
    store = Store(tmp_path / "home")
    store.set_star(str(roots[0].resolve()), "2026-12-04/iceox/9999", True)
    c = create_app(list(roots), store=store, workers=0).test_client()
    assert c.get("/api/stars?root=0").get_json() == ["2026-12-04/iceox/9999"]   # the page shows it as missing


def test_store_reads_a_damaged_file_as_empty(tmp_path):
    (tmp_path / "starred.json").write_text("{not json")
    (tmp_path / "prefs.json").write_text("[]")
    s = Store(tmp_path)
    assert s.starred() == [] and s.prefs() == {"roots": []}


# ── data roots: ids, adding, removing, states (polish-02) ────────────────

def test_roots_have_ids_names_and_kind(client, roots):
    out = client.get("/api/roots").get_json()
    assert all(r["id"].startswith("r") and len(r["id"]) == 8 and r["kind"] == "local" for r in out)
    a, b = (str(r.resolve()) for r in roots)
    assert [r["name"] for r in out] == [f"{Path(a).parent.name}/a", f"{Path(b).parent.name}/b"]
    rid = out[1]["id"]
    assert ready(client, rid)["root"] == b                                    # the URL names a root by id
    assert ready(client, 1)["root"] == b                                      # an old position link still works


def test_add_check_remove_and_undo(client, roots, tmp_path):
    other = tmp_path / "copy" / "data"
    shutil.copytree(DATA / "2026-12-04" / "iceox", other / "2026-12-04" / "iceox", ignore=shutil.ignore_patterns(".orchid"))
    (tmp_path / "empty").mkdir()
    ok = client.post("/api/roots/check", json={"path": f'"{other}/"'}).get_json()
    assert ok["code"] == "ok" and ok["days"] == 1 and ok["runs"] == 4 and ok["kind"] == "local"
    assert client.post("/api/roots/check", json={"path": str(tmp_path / "empty")}).get_json()["code"] == "empty"
    assert client.post("/api/roots/check", json={"path": str(tmp_path / "nope")}).get_json()["code"] == "missing"
    assert client.post("/api/roots/check", json={"path": str(roots[0])}).get_json()["code"] == "already"
    inside = client.post("/api/roots/check", json={"path": str(roots[0] / "2026-12-04")}).get_json()
    assert inside["code"] == "inside" and inside["root"].endswith("/a")
    assert client.post("/api/roots/check", json={"path": str(tmp_path)}).get_json()["code"] == "contains"

    bad = client.post("/api/roots/add", json={"path": str(roots[0] / "2026-12-04")})
    assert bad.status_code == 409 and bad.get_json()["check"]["code"] == "inside"
    added = client.post("/api/roots/add", json={"path": str(other)}).get_json()
    assert [r["path"] for r in added["roots"]][-1] == str(other.resolve())
    new_id = added["added"]["id"]
    assert len(ready(client, new_id)["runs"]) == 4

    first = added["roots"][0]
    gone = client.post("/api/roots/remove", json={"id": first["id"]}).get_json()
    assert gone["at"] == 0 and [r["id"] for r in gone["roots"]][0] != first["id"]
    assert roots[0].is_dir()                                                  # the folder is not touched
    back = client.post("/api/roots/add", json={"path": gone["removed"]["path"], "at": gone["at"],
                                               "restore": gone["removed"]}).get_json()
    assert back["roots"][0]["id"] == first["id"]                              # same place, same id
    assert client.post("/api/roots/remove", json={"id": "rnothing"}).status_code == 404


def test_root_changes_only_from_this_machine(client):
    assert client.post("/api/roots/check", json={"path": "/"}, environ_base={"REMOTE_ADDR": "10.0.0.5"}).status_code == 403
    assert client.post("/api/roots/check", json={"path": "/"}, headers={"Host": "evil.example:8055"}).status_code == 403
    assert client.post("/api/roots/remove", json={"id": "x"}, headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/roots/check", data="path=/").status_code == 400                     # JSON only
    assert client.get("/api/roots/check").status_code == 405
    assert client.post("/api/roots/check", json={"path": "/"}, headers={"Host": "localhost:8055"}).status_code == 200


def test_no_roots_starts_and_a_missing_root_says_so(tmp_path):
    c = create_app([], store=Store(tmp_path / "home"), workers=0).test_client()
    assert c.get("/api/roots").get_json() == [] and c.get("/").status_code == 200
    gone = tmp_path / "gone"
    gone.mkdir()
    c = create_app([gone], store=Store(tmp_path / "home"), workers=0).test_client()
    rid = c.get("/api/roots").get_json()[0]["id"]
    assert ready(c, rid)["state"] == "empty"
    gone.rmdir()
    app = c.application
    for lv in app.databrowser["live"].values():
        lv.reach = (0.0, True)                                                # forget the cached answer
    snap = c.get(f"/api/index?root={rid}").get_json()
    assert snap["state"] == "missing" and c.get("/api/roots").get_json()[0]["reachable"] is False


def test_command_line_roots_are_added_not_replaced(roots, tmp_path):
    home = Store(tmp_path / "home")
    c = create_app([roots[0]], store=home, workers=0).test_client()
    extra = tmp_path / "x"
    extra.mkdir()
    c.post("/api/roots/add", json={"path": str(extra)})                     # added on the page
    create_app([roots[1], roots[0]], store=home, workers=0)                   # orchid-data b a
    assert [e["path"] for e in home.roots()] == [str(p.resolve()) for p in (roots[0], extra, roots[1])]


def test_older_prefs_with_plain_paths_are_read_as_entries(roots, tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "prefs.json").write_text('{"view": "grid", "roots": ["%s", "%s"]}' % tuple(map(str, roots)))
    store = Store(tmp_path / "home")
    create_app([], store=store, workers=0)
    import json
    saved = json.loads((tmp_path / "home" / "prefs.json").read_text())
    assert [set(e) for e in saved["roots"]] == [{"id", "path", "label", "kind"}] * 2
    assert "view" not in saved                                                # the card view is gone (polish-04 L1)


def test_the_live_viewer_assets_are_untouched():
    shared = REPO / "src" / "orchid" / "assets"
    assert not any("databrowser" in p.name for p in shared.rglob("*"))
