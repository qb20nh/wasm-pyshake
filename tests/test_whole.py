"""Builds whole programs and compares them with ordinary Python."""

import types
from itertools import islice, product
from pathlib import Path

import pytest

from wasm_pyshake.entry import Entry, load_entry
from wasm_pyshake.inputs import Sampler
from wasm_pyshake.whole import build_whole
from wasm_pyshake.verify import expected, run

pytestmark = pytest.mark.slow
EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(scope="module")
def hello(toolchain, tmp_path_factory):
    entry = load_entry("app:greet", [EXAMPLES / "hello"])
    out = tmp_path_factory.mktemp("hello")
    build_whole(toolchain, entry, [EXAMPLES / "hello"], [], out)
    return entry, out


@pytest.mark.parametrize("app", ["app.bin", "full.bin"])
def test_hello_matches_python(hello, app):
    entry, out = hello
    inputs = list(islice(Sampler(entry).independent(1), 50))
    inputs += [{"name": "한\ud800😀", "times": 2}, {"name": "", "times": 0}]
    assert run(out, ("whole.wasm", app), inputs).outcomes == [expected(entry, item) for item in inputs]


CODECS = """
def run(text, name, errors):
    return text.encode(name, errors)
"""


def test_full_build_has_rare_encodings(toolchain, tmp_path):
    (tmp_path / "codec_app.py").write_text(CODECS)
    module = types.SimpleNamespace()
    exec(CODECS, module.__dict__)
    entry = Entry("codec_app", "run", module.run, {})
    build_whole(toolchain, entry, [tmp_path], [], tmp_path / "out")
    cases = product(["abc", "한글", "é😀"], ["cp949", "utf-16", "latin-1", "idna", "nope"], ["strict", "replace", "xmlcharrefreplace"])
    inputs = [{"text": text, "name": name, "errors": errors} for text, name, errors in cases]
    assert run(tmp_path / "out", ("whole.wasm", "full.bin"), inputs).outcomes == [expected(entry, i) for i in inputs]


def test_exception_reaches_javascript_and_next_call_works(hello):
    _, out = hello
    bad, good = run(
        out, ("whole.wasm", "app.bin"), [{"name": "bad", "times": 1}, {"name": "a", "times": 2}], jobs=1
    ).outcomes
    assert (bad.error, good.result) == ("ValueError: bad name", "aa")


def test_every_module_that_the_full_build_can_import_starts(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("imports")
    (folder / "imports_app.py").write_text("import importlib\ndef run(name): return importlib.import_module(name).__name__\n")
    build_whole(toolchain, Entry("imports_app", "run", None, {}), [folder], [], folder / "out")
    names = ["zipimport", "pkgutil", "importlib.resources", "importlib.metadata", "sysconfig", "inspect", "logging",
             "unittest", "tempfile", "zoneinfo", "email", "html.parser", "urllib.parse", "xml.etree.ElementTree",
             "statistics", "fractions", "difflib", "textwrap", "string", "pprint", "copy", "argparse", "shutil"]  # fmt: skip
    found = run(folder / "out", ("whole.wasm", "full.bin"), [{"name": name} for name in names]).outcomes
    assert {name: item.error for name, item in zip(names, found) if item.result != name} == {}


def test_there_are_no_files(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("files")
    (folder / "files_app.py").write_text('''
import io, os, pathlib, sys
def attempt(make):
    try: return repr(make())
    except OSError as error: return type(error).__name__
def run(x):
    path = "/tmp/a"
    return "\\n".join(map(attempt, [
        lambda: os.path.exists(path), lambda: os.path.isfile(__file__) if "__file__" in globals() else False,
        lambda: os.access(path, os.R_OK), lambda: pathlib.Path(path).is_dir(), lambda: open(path), lambda: open(path, "w"),
        lambda: os.stat(path), lambda: os.lstat(path), lambda: os.mkdir(path), lambda: os.listdir("/tmp"), lambda: os.unlink(path),
        lambda: os.rename(path, path), lambda: os.readlink(path), lambda: os.path.realpath(path), lambda: os.getcwd(),
        lambda: os.fstat(5), lambda: os.isatty(5), lambda: sys.stdout,
    ]))
''')
    build_whole(toolchain, Entry("files_app", "run", None, {}), [folder], [], folder / "out")
    (found,) = run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}]).outcomes
    missing = "FileNotFoundError"
    assert (found.result or found.error).splitlines() == [
        "False", "False", "False", "False", missing, "OSError", missing, missing, missing, missing, missing,
        missing, missing, "'/tmp/a'", "'/'", "OSError", "False", "None",
    ]  # fmt: skip


def test_every_call_has_the_same_time_and_random_numbers(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("clock")
    (folder / "clock_app.py").write_text("""
import datetime, os, random, time
def run(x):
    return repr([time.time(), time.monotonic(), time.time(), datetime.datetime.now(), time.localtime().tm_hour, time.tzname, os.urandom(9), os.urandom(9), random.random()])
""")
    build_whole(toolchain, Entry("clock_app", "run", None, {}), [folder], [], folder / "out")
    one, two = (run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}]).outcomes[0].result for _ in range(2))
    assert one == two
    values = eval(one, {"datetime": __import__("datetime")})
    first, _, later = values[:3]
    assert values[-3] != values[-2]
    assert first < later < first + 1
    assert "datetime.datetime(2025, 1, 1, 0, 0" in one and "'UTC'" in one


def test_a_package_can_read_its_files(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    (folder / "pack" / "more").mkdir(parents=True)
    (folder / "pack" / "__init__.py").write_text('''"""About it."""
from __future__ import annotations
import os, pathlib
HERE = pathlib.Path(__file__).parent
def read():
    with open(HERE / "more" / "text.txt", encoding="utf-8") as file: text = file.read()
    with open(HERE / "bytes.bin", "rb") as file:
        file.seek(-2, 2)
        end = file.read()
        file.seek(1)
        some = file.read(2)
    return [text, end, some, sorted(os.listdir(HERE)), sorted(p.name for p in HERE.rglob("*.txt")), os.path.getsize(HERE / "bytes.bin"),
            (HERE / "more").is_dir(), (HERE / "gone.txt").exists(), os.access(HERE / "bytes.bin", os.W_OK)]
''')
    (folder / "pack" / "more" / "text.txt").write_text("한글\nlines\n", "utf-8")
    (folder / "pack" / "bytes.bin").write_bytes(bytes(range(256)) * 300)
    (folder / "data_app.py").write_text("import pack\ndef run(x): return repr(pack.read())\n")
    whole = build_whole(toolchain, Entry("data_app", "run", None, {}), [(folder, "pack"), folder], [], folder / "out")
    assert set(whole.files) == {"/lib/pack/more/text.txt", "/lib/pack/bytes.bin"}
    found = run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}] * 2, jobs=1)
    assert found.files == set(whole.files)
    for outcome in found.outcomes:
        assert outcome.error is None
        # There is no source code: it is not data.
        assert eval(outcome.result) == ["한글\nlines\n", b"\xfe\xff", b"\1\2", ["bytes.bin", "more"], ["text.txt"], 76800, True, False, False]


def test_zlib_works(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("zlib")
    (folder / "zlib_app.py").write_text("""
import gzip, zlib
def run(data):
    packed = zlib.compress(data, 9)
    parts = zlib.compressobj()
    return repr([packed, zlib.decompress(packed) == data, zlib.crc32(data), zlib.adler32(data), parts.compress(data) + parts.flush(),
                 gzip.decompress(gzip.compress(data, mtime=0)) == data])
""")
    entry = Entry("zlib_app", "run", None, {})
    build_whole(toolchain, entry, [folder], [], folder / "out")
    data = bytes(i * i % 251 for i in range(5000)) + b"abc" * 500
    (found,) = run(folder / "out", ("whole.wasm", "full.bin"), [{"data": data}]).outcomes
    packed, right, crc, adler, parts, right_gzip = eval(found.result)
    import zlib

    assert (right, right_gzip, crc, adler) == (True, True, zlib.crc32(data), zlib.adler32(data))
    assert zlib.decompress(packed) == zlib.decompress(parts) == data
