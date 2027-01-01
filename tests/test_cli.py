import os

import pytest

from wasm_pyshake import cli
from wasm_pyshake.bundle import read_sources


def test_libraries_use_one_thread(monkeypatch):
    # Threads of OpenMP do not survive a fork, and then the comparison waits for ever.
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    monkeypatch.setattr(cli, "run_build", lambda options: seen.update(os.environ))
    seen = {}
    monkeypatch.setattr("sys.argv", ["wasm-pyshake", "build", "app:run"])
    cli.main()
    assert seen["OMP_NUM_THREADS"] == "1"


def test_the_first_path_counts_for_the_build_too(monkeypatch, tmp_path):
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "ordered_app.py").write_text(f"from wasm_pyshake import entry\n@entry()\ndef run(): return {name!r}\n")

    class Stop(Exception):
        pass

    def build(toolchain, entry, paths, recipes, out):
        sources, _ = read_sources(paths)
        assert "first" in sources["ordered_app"] and entry.function() == "first"
        raise Stop

    monkeypatch.setattr(cli, "build_whole", build)
    monkeypatch.syspath_prepend(tmp_path)  # so that sys.path is as before in the end
    paths = [item for name in ("first", "second") for item in ("--path", str(tmp_path / name))]
    monkeypatch.setattr("sys.argv", ["wasm-pyshake", "build", "ordered_app:run", *paths, "--work", str(tmp_path / "work"), "--out", str(tmp_path / "out")])
    with pytest.raises(Stop):
        cli.main()
