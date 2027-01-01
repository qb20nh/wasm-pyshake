import os

from wasm_pyshake import cli


def test_libraries_use_one_thread(monkeypatch):
    # Threads of OpenMP do not survive a fork, and then the comparison waits for ever.
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    monkeypatch.setattr(cli, "run_build", lambda options: seen.update(os.environ))
    seen = {}
    monkeypatch.setattr("sys.argv", ["wasm-pyshake", "build", "app:run"])
    cli.main()
    assert seen["OMP_NUM_THREADS"] == "1"
