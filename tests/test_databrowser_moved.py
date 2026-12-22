"""orchid.databrowser after the Data Browser became a package of its own (orchid-databrowser): old imports still work
when it is installed, and say what to install when it isn't."""

import subprocess
import sys

import pytest


def test_old_imports_give_the_new_package():
    new = pytest.importorskip("orchid_databrowser", reason="orchid-databrowser is not installed")
    from orchid.databrowser import create_app, process as P
    from orchid.databrowser.runs import open_run
    from orchid_databrowser import process, runs

    assert create_app is new.create_app and open_run is runs.open_run
    assert all(getattr(P, name) is getattr(process, name) for name in process.__all__)
    out = subprocess.run([sys.executable, "-m", "orchid.databrowser", "--help"], capture_output=True, text=True, check=True)
    assert "orchid-databrowser" in out.stdout


@pytest.mark.parametrize("line", ["import orchid.databrowser", "from orchid.databrowser.runs import open_run",
                                  "from orchid.databrowser import process as P"])
def test_without_it_the_error_says_what_to_install(line):
    # a finder that hides the package, installed or not
    hide = ("import sys\n"
            "class Hide:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'orchid_databrowser': raise ModuleNotFoundError('hidden', name=name)\n"
            "sys.meta_path.insert(0, Hide())\n")
    out = subprocess.run([sys.executable, "-c", hide + line], capture_output=True, text=True)
    assert out.returncode != 0 and "pip install git+https://github.com/eeroqlab/orchid-databrowser.git" in out.stderr


def test_orchid_itself_does_not_import_it():
    code = "import sys, orchid; print([m for m in sys.modules if 'databrowser' in m])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "[]"
