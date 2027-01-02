import json
import random

from wasm_pyshake.audit import Audit
from wasm_pyshake.build import Result
from wasm_pyshake.report import write_report

AUDIT = Audit(blocks=2000, unused_blocks=3, data=1000, unused_data=20, missing=0)


def files(folder, **sizes):
    for name, size in {"runtime.wasm": 3000, "app.bin": 2000, "runtime.mjs": 100, "python.js": 90,
                       "full.wasm": 9000, "full.bin": 8000, **sizes}.items():  # fmt: skip
        (folder / name).write_bytes(bytes(i * i % 251 for i in range(size)))


def test_report_has_sizes_bound_and_warning(tmp_path):
    files(tmp_path)
    result = Result(rounds=2, trials=300, failures=0, unreached=["app:7"], guided=12, inputs=500)
    text = write_report(tmp_path, result, reflection=["app:4 vars()"], absent={"zlib"}, modules=30, audit=AUDIT)
    assert "0.99%" in text or "1.00%" in text or "0.994%" in text
    assert "not a proof" in text
    assert "app:7" in text and "app:4 vars()" in text and "zlib" in text
    assert "3 of 2,000 blocks of code never ran" in text and "20 of 1,000 bytes" in text
    data = json.loads((tmp_path / "report.json").read_text())
    assert data["first_download"] == sum(data["sizes"][name] for name in ("runtime.wasm", "app.bin", "runtime.mjs", "python.js"))
    assert data["fallback_download"] == data["sizes"]["full.wasm"] + data["sizes"]["full.bin"]
    assert (tmp_path / "report.txt").read_text() == text


def test_report_of_a_complete_check_has_no_bound(tmp_path):
    files(tmp_path)
    text = write_report(tmp_path, Result(rounds=1, complete=15, inputs=15), reflection=[], absent=set(), modules=3, audit=AUDIT)
    assert "All 15 possible inputs" in text and "not a proof" not in text and "%" not in text


def test_report_tells_what_to_do_about_many_failures(tmp_path):
    files(tmp_path)
    for failures, advice in ((30, True), (1, False)):
        result = Result(rounds=2, trials=100, failures=failures)
        text = write_report(tmp_path, result, reflection=[], absent=set(), modules=3, audit=AUDIT)
        assert ("without --exact" in text) == advice


def test_report_counts_files_that_are_loaded_at_once(tmp_path):
    files(tmp_path)
    before = json.loads(write(tmp_path))["first_download"]
    (tmp_path / "files" / "lib" / "a").mkdir(parents=True)
    for name in ("first.ttf", "later.ttf"):
        (tmp_path / "files" / "lib" / "a" / name).write_bytes(random.Random(1).randbytes(50_000))
    sizes = {"/lib/a/first.ttf": 50_000, "/lib/a/later.ttf": 50_000}
    (tmp_path / "files.json").write_text(json.dumps({"sizes": sizes, "first": ["/lib/a/first.ttf"]}))
    data = json.loads(write(tmp_path))
    assert data["sizes"]["files/lib/a/first.ttf"] > 50_000 and "files/lib/a/later.ttf" not in data["sizes"]
    assert data["first_download"] == before + data["sizes"]["files.json"] + data["sizes"]["files/lib/a/first.ttf"]
    assert "1 data file" in (tmp_path / "report.txt").read_text()


def write(folder):
    write_report(folder, Result(rounds=1, complete=1, inputs=1), reflection=[], absent=set(), modules=3, audit=AUDIT)
    return (folder / "report.json").read_text()
