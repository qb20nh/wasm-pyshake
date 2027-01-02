"""Builds whole programs and compares them with ordinary Python."""

import json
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
             "socket", "ctypes", "ctypes.util", "urllib.request", "http.client", "asyncio", "statistics", "fractions", "difflib", "textwrap", "string", "pprint", "copy", "argparse", "shutil"]  # fmt: skip
    found = run(folder / "out", ("whole.wasm", "full.bin"), [{"name": name} for name in names]).outcomes
    assert {name: item.error for name, item in zip(names, found) if item.result != name} == {}


def test_files_are_only_below_tmp(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("files")
    (folder / "files_app.py").write_text('''
import fcntl, os, pathlib, shutil, sys, tempfile
def attempt(make):
    try: return repr(make())
    except OSError as error: return type(error).__name__
def nothing():
    path = "/data/a"
    return list(map(attempt, [
        lambda: os.path.exists(path), lambda: os.access(path, os.R_OK), lambda: pathlib.Path(path).is_dir(), lambda: open(path),
        lambda: open(path, "w"), lambda: os.stat(path), lambda: os.mkdir(path), lambda: os.listdir("/data"), lambda: os.unlink(path),
        lambda: os.rename(path, path), lambda: os.path.realpath(path), lambda: os.getcwd(), lambda: os.fstat(5), lambda: os.isatty(5),
        lambda: sys.stdout, lambda: open("/a", "w"), lambda: os.mkdir("/a"),
    ]))
def own():
    found = []
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "a.txt")
        with open(path, "w") as file: file.write("one\\ntwo\\n")
        with open(path, "a") as file: file.write("three")
        with open(path, "r+b") as file:
            file.seek(4)
            file.write(b"TWO")
            file.seek(0)
            found.append(file.read())
        os.mkdir(os.path.join(folder, "in"))
        os.replace(path, os.path.join(folder, "in", "b.txt"))
        found += [os.listdir(folder), os.path.getsize(os.path.join(folder, "in", "b.txt")), os.path.exists(path)]
        found.append(attempt(lambda: os.rmdir(os.path.join(folder, "in"))))
        shutil.copy(os.path.join(folder, "in", "b.txt"), path)
        found += [open(path).read(), attempt(lambda: open(path, "x"))]
    found.append(os.path.exists(folder))
    open("/tmp/large", "w").close()
    with tempfile.TemporaryFile() as file:
        file.write(bytes(range(256)) * 1000)
        file.truncate(1000)
        file.seek(998)
        found.append(file.read())
        # None of these may change the file, or what is next to it in memory.
        sizes = [-1, -2**40, 2**62, 2**63 - 1]
        found.append([attempt(lambda: os.ftruncate(file.fileno(), size)) for size in sizes] + [attempt(lambda: os.truncate("/tmp/large", -1))])
        os.ftruncate(file.fileno(), 1002)
        file.seek(998)
        found.append(file.read())
    with open("/tmp/shared", "w+b", buffering=0) as file:
        file.write(b"abcdef")
        file.seek(0)
        with os.fdopen(os.dup(file.fileno()), "r+b", buffering=0) as same, open("/tmp/shared", "rb", buffering=0) as other:
            parts = [file.read(1), same.read(1), file.tell(), other.read(1)]
            same.seek(4)
            file.write(b"X")
        found.append([*parts, file.read(), fcntl.fcntl(file, fcntl.F_DUPFD, 20)])
    with tempfile.TemporaryDirectory() as folder:
        for name in ("empty", "full", "full/in", "other"): os.mkdir(f"{folder}/{name}")
        for name in ("file", "full/a", "full/in/b"):
            with open(f"{folder}/{name}", "w") as file: file.write(name)
        def rename(one, other): return attempt(lambda: os.rename(f"{folder}/{one}", f"{folder}/{other}"))
        def names(): return sorted(str(path.relative_to(folder)) for path in pathlib.Path(folder).rglob("*"))
        found.append([rename("empty", "full"), rename("empty", "file"), rename("file", "empty"), rename("full", "full/in/c"), rename("full", "full"), names()])
        found.append([rename("empty", "other"), rename("full", "other"), names(), open(f"{folder}/other/in/b").read()])
    with tempfile.TemporaryDirectory() as folder:
        longest, long = "a" * 255, "가" * 86
        for make in (os.mkdir, lambda path: open(path, "w").close()):
            found.append([attempt(lambda: make(f"{folder}/{name}")) for name in (longest, long)] + [os.listdir(folder) == [longest]])
            (os.rmdir if make is os.mkdir else os.unlink)(f"{folder}/{longest}")
        open(f"{folder}/a", "w").close()
        found.append([attempt(lambda: os.rename(f"{folder}/a", f"{folder}/{long}")), os.path.exists(f"{folder}/{long}"), attempt(lambda: open(f"{folder}/{long}")), os.listdir(folder)])
    with tempfile.TemporaryDirectory() as folder:
        for name in ("one", "one/in"): os.mkdir(f"{folder}/{name}")
        open(f"{folder}/one/in/child", "w").close()
        file = os.open(f"{folder}/one/in", os.O_RDONLY)
        def child(): return attempt(lambda: os.stat("child", dir_fd=file).st_size)
        parts = [child()]
        os.rename(f"{folder}/one", f"{folder}/two")
        parts += [child(), os.listdir(file), os.path.samestat(os.fstat(file), os.stat(f"{folder}/two/in"))]
        os.unlink(f"{folder}/two/in/child")
        os.rmdir(f"{folder}/two/in")
        os.makedirs(f"{folder}/one/in")
        open(f"{folder}/one/in/child", "w").close()
        found.append([*parts, child(), os.listdir(file)])
        os.close(file)
    with tempfile.TemporaryFile() as one, tempfile.TemporaryFile() as two, open("/tmp/first", "w") as first:
        same = [os.path.samestat(os.fstat(a.fileno()), os.fstat(b.fileno())) for a, b in ((one, two), (one, one), (one, first))]
        number = os.stat("/tmp/first").st_ino
        os.rename("/tmp/first", "/tmp/second")
        found.append(same + [os.stat("/tmp/second").st_ino == number == os.fstat(first.fileno()).st_ino])
    before = os.path.exists("/tmp/stays")
    open("/tmp/stays", "w").close()
    return [*found, before, os.path.exists("/tmp/stays")]
def run(x): return repr([nothing(), own()])
''')
    build_whole(toolchain, Entry("files_app", "run", None, {}), [folder], [], folder / "out")
    outcomes = run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}] * 2, jobs=1).outcomes
    missing = "FileNotFoundError"
    for found in outcomes:
        assert found.error is None
        nothing, own = eval(found.result)
        assert nothing == ["False", "False", "False", missing, missing, missing, missing, missing, missing, missing,
                           "'/data/a'", "'/'", "OSError", "False", "None", "OSError", "OSError"]  # fmt: skip
        assert own == [b"one\nTWO\nthree", ["in"], 13, False, "OSError", "one\nTWO\nthree", "FileExistsError", False,
                       bytes([998 % 256, 999 % 256]), ["OSError"] * 5, bytes([998 % 256, 999 % 256, 0, 0]),
                       [b"a", b"b", 2, b"a", b"f", 20],
                       ["OSError", "NotADirectoryError", "IsADirectoryError", "OSError", "None",
                        ["empty", "file", "full", "full/a", "full/in", "full/in/b", "other"]],
                       ["None", "None", ["file", "other", "other/a", "other/in", "other/in/b"], "full/in/b"],
                       ["None", "OSError", True], ["None", "OSError", True], ["OSError", False, "OSError", ["a"]],
                       ["0", "0", ["child"], True, missing, []], [False, True, False, True], False, True]  # fmt: skip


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
    (folder / "data_app.py").write_text("import pack\nEARLY = pack.read()\ndef run(x): return repr(pack.read() if pack.read() == EARLY else 0)\n")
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


def test_connections_fail_like_without_a_network(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("network")
    (folder / "network_app.py").write_text("""
import socket, urllib.request
def attempt(make):
    try: return make()
    except OSError as error: return type(error).__name__
def run(x):
    return repr([attempt(socket.socket), attempt(lambda: socket.create_connection(("example.com", 80))),
                 attempt(lambda: urllib.request.urlopen("http://example.com")), socket.AF_INET.name])
""")
    build_whole(toolchain, Entry("network_app", "run", None, {}), [folder], [], folder / "out")
    (found,) = run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}]).outcomes
    assert found.error is None
    assert eval(found.result) == ["OSError", "gaierror", "URLError", "AF_INET"]


def test_nothing_about_the_computer_or_the_browser_reaches_the_program(toolchain, tmp_path_factory, monkeypatch):
    # Emscripten tells the language and the address of the page. That moves everything in
    # memory, and an exact build then runs code that no measurement saw.
    folder = tmp_path_factory.mktemp("environment")
    (folder / "environment_app.py").write_text("import os, json\ndef run(x): return json.dumps(dict(os.environ))\n")
    build_whole(toolchain, Entry("environment_app", "run", None, {}), [folder], [], folder / "out")
    monkeypatch.setenv("LC_ALL", "ko_KR.UTF-8")
    (outcome,) = run(folder / "out", ("whole.wasm", "full.bin"), [{"x": 1}]).outcomes
    assert json.loads(outcome.result) == {"HOME": "/", "LANG": "C.UTF-8", "PATH": "/", "PWD": "/"}


def test_memory_does_not_grow_while_a_build_looks_for_functions(toolchain, tmp_path):
    # No call resets memory then, as the notes must stay.
    (tmp_path / "large_app.py").write_text("def run(data, size): return bytes(size)")
    build_whole(toolchain, Entry("large_app", "run", None, {}), [tmp_path], [], tmp_path / "out")
    for kwargs in ({"data": b"", "size": 10 << 20}, {"data": bytes(10 << 20), "size": 1}):
        outcomes = run(tmp_path / "out", ("whole.wasm", "full.bin"), [kwargs] * 6, functions=True, jobs=1).outcomes
        assert outcomes[-1].memory - outcomes[1].memory < 15 << 20
