import ast
import decimal
import marshal
import subprocess
import sys
from pathlib import Path

import pytest
from shaking import shaken

from wasm_pyshake.bundle import bloom, bloom_has, host_c_modules, pack, read_files, read_sources, unpack
from wasm_pyshake.shake import resolve_c_modules
from wasm_pyshake.whole import pack_all, package_folder


def test_bloom_has_every_removed_name():
    names = shaken("import json\ndef run(x): return json.loads(x)").removed
    assert len(names) > 1000
    made = bloom(names)
    assert all(bloom_has(made, name) for name in names)
    assert len(made) <= 8 + len(names) * 10 // 8 + 1


def test_bloom_false_positives_below_two_percent():
    made = bloom({f"name_{i}" for i in range(3000)})
    assert sum(bloom_has(made, f"other_{i}") for i in range(10_000)) < 200


def test_bloom_avoids_names_that_are_absent_anyway():
    names, absent = {f"name_{i}" for i in range(1000)}, {f"other_{i}" for i in range(150)}
    assert any(bloom_has(bloom(names), name) for name in absent)
    made = bloom(names, absent)
    assert all(bloom_has(made, name) for name in names)
    assert not any(bloom_has(made, name) for name in absent)


def test_empty_bloom_has_nothing():
    assert not bloom_has(bloom(set()), "a")


def test_pack_round_trip():
    trees = {"a": ast.parse("x = 1\nassert x"), "p": ast.parse(""), "p.b": ast.parse("y = 'é'")}
    modules = unpack(pack(("a", "run"), trees, {"p"}))
    assert [(name, package) for name, package, _ in modules] == [("a", 0), ("p", 1), ("p.b", 0)]
    scope = {}
    exec(marshal.loads(modules[2][2]), scope)
    assert scope["y"] == "é"


def test_pack_keeps_asserts():
    ((_, _, data),) = unpack(pack(("a", "run"), {"a": ast.parse("assert x > 1")}, set()))
    with pytest.raises(AssertionError):
        exec(marshal.loads(data), {"x": 1})


def test_pack_drops_line_tables_but_keeps_first_lines():
    ((_, _, data),) = unpack(pack(("a", "run"), {"a": ast.parse("\n\ndef f():\n    return 1")}, set()))
    code = marshal.loads(data)
    (function,) = [item for item in code.co_consts if hasattr(item, "co_code")]
    assert (code.co_linetable, function.co_linetable, function.co_firstlineno) == (b"", b"", 3)


def test_read_sources_names_modules_and_prefers_later_folders(tmp_path):
    for path, text in {"one/a.py": "1", "one/p/__init__.py": "", "one/p/c.py": "2", "two/a.py": "3", "one/not.a.module.py": ""}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    sources, packages = read_sources([tmp_path / "one", tmp_path / "two"])
    assert sources == {"a": "3", "p": "", "p.c": "2"}
    assert packages == {"p"}


def test_read_sources_can_take_one_package_only(tmp_path):
    for name in ["wanted/__init__.py", "wanted/a.py", "other/__init__.py", "single.py"]:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("")
    assert set(read_sources([(tmp_path, "wanted")])[0]) == {"wanted", "wanted.a"}
    assert set(read_sources([(tmp_path, "single")])[0]) == {"single"}


def test_modules_can_have_names_that_only_import_module_accepts(tmp_path):
    (tmp_path / "data").mkdir()
    for name in ("__init__", "unicode17-0-0"):
        (tmp_path / "data" / f"{name}.py").write_text("")
    sources, packages = read_sources([tmp_path])
    assert sources.keys() == {"data", "data.unicode17-0-0"} and packages == {"data"}


def test_a_module_that_looks_at_line_numbers_has_them():
    def table(text):
        ((_, _, code),) = unpack(pack(("a", "b"), {"a": ast.parse(text)}, set()))
        return marshal.loads(code).co_linetable

    assert table("import x\nx.y()") == b""
    for text in ("import sys\nprint(sys._getframe().f_lineno)", "from traceback import extract_stack\nextract_stack()"):
        assert table(text)


def test_a_folder_without_init_is_a_package_too(tmp_path):
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    (tmp_path / "a" / "__init__.py").write_text("")
    (tmp_path / "a" / "b" / "c" / "d.py").write_text("x = 1")
    sources, packages = read_sources([(tmp_path, "a")])
    assert sources == {"a": "", "a.b": "", "a.b.c": "", "a.b.c.d": "x = 1"} and packages == {"a", "a.b", "a.b.c"}


def test_places_are_set_where_a_program_looks_at_them():
    def run(**modules):
        trees = {name.replace("_dot_", "."): ast.parse(text) for name, text in modules.items()}
        found = {}
        for name, _, code in unpack(pack(("a", "b"), trees, {"pack"})):
            space = {}
            try:
                exec(marshal.loads(code), space)
            except (ImportError, AttributeError):
                pass
            found[name] = {key: value for key, value in space.items() if key in ("__file__", "__path__")}
        return found

    assert run(pack="'text'\nfrom __future__ import annotations\nx = __file__", other="") == {"pack": {"__file__": "/lib/pack/__init__.py"}, "other": {}}
    assert run(pack="", other="import pack\nx = pack.__path__") == {"pack": {"__path__": ["/lib/pack"]}, "other": {}}
    assert run(pack="", other="import pack\nx = pack.__file__")["pack"] == {"__file__": "/lib/pack/__init__.py"}


def test_the_fast_decimal_module_is_chosen_over_the_python_one():
    # decimal.py also asks the C module for its version.
    tree = ast.parse(Path(decimal.__file__).read_text())
    resolve_c_modules(tree, host_c_modules(), {"_pydecimal": ""})
    assert "_pydecimal" not in ast.unparse(tree)


def test_a_package_comes_before_a_module_with_the_same_name(tmp_path):
    (tmp_path / "both").mkdir()
    (tmp_path / "both" / "__init__.py").write_text("package")
    (tmp_path / "both.py").write_text("module")
    sources, packages = read_sources([tmp_path])
    assert sources["both"] == "package" and packages == {"both"}


def test_sources_can_have_any_encoding_that_python_reads(tmp_path):
    (tmp_path / "marked.py").write_bytes(b"\xef\xbb\xbfx = '\xea\xb0\x80'\r\n")
    (tmp_path / "latin.py").write_bytes(b"# coding: latin-1\nx = '\xe9'\n")
    (tmp_path / "broken.py").write_bytes(b"x = '\xe9'\n")
    sources, _ = read_sources([tmp_path])
    assert sources == {"marked": "x = '가'\n", "latin": "# coding: latin-1\nx = 'é'\n"}


@pytest.mark.parametrize("name, modules", [
    ("pack.sub", {"pack", "pack.sub", "pack.sub.more"}), ("pack.single", {"pack", "pack.sub", "pack.sub.more", "pack.single"}),
    ("space.inner", {"space", "space.inner"}), ("alone", {"alone"}),
])
def test_packages_can_be_named_with_dots(tmp_path, monkeypatch, name, modules):
    for path, text in {
        "pack/__init__.py": "x = 1", "pack/sub/__init__.py": "", "pack/sub/more.py": "", "pack/single.py": "", "pack/sub/data.txt": "text",
        "space/inner/__init__.py": "", "space/other/__init__.py": "", "alone.py": "",
    }.items():  # fmt: skip
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    monkeypatch.syspath_prepend(tmp_path)
    folder = package_folder(name)
    sources, _ = read_sources([folder])
    assert sources.keys() >= modules and "space.other" not in sources
    assert sources.get("pack", "x = 1") == "x = 1"
    assert ("/lib/pack/sub/data.txt" in read_files([folder])) == name.startswith("pack")


@pytest.mark.parametrize("imports", [
    "from wasm_pyshake import entry", "from wasm_pyshake.entry import entry", "import wasm_pyshake\nentry = wasm_pyshake.entry",
    "from wasm_pyshake import entry\nfrom hypothesis.extra.numpy import arrays\narrays(int, 3)",
    "from wasm_pyshake import entry\nfrom hypothesis.extra import pytz as p\np.timezones()",
    "from wasm_pyshake import entry\nimport hypothesis.extra.dateutil\nhypothesis.extra.dateutil.timezones()",
])  # fmt: skip
def test_the_full_bundle_can_import_what_describes_the_inputs(imports, tmp_path):
    source = f"{imports}\nfrom hypothesis import strategies as st\n@entry(x=st.integers())\ndef run(x): return x + 1\n"
    for name, package, code in unpack(pack_all(("app", "run"), {"app": source}, set())):
        path = tmp_path / (name.replace(".", "/") + ("/__init__.py" if package else ".py"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"import marshal\nexec(marshal.loads({code!r}))")
    command = [sys.executable, "-S", "-c", "import app; print(app.run(1))"]
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert done.stdout == "2\n", done.stderr
