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
