from pathlib import Path

import pytest
from hypothesis import strategies as st

from wasm_pyshake import entry
from wasm_pyshake.entry import load_entry

HELLO = Path(__file__).parent.parent / "examples" / "hello"


def test_entry_leaves_function_callable():
    hello = load_entry("app:greet", [HELLO])
    assert hello.function(name="a", times=2) == "aa"
    assert (hello.module, hello.name, list(hello.strategies)) == ("app", "greet", ["name", "times"])


def test_entry_rejects_strategy_for_unknown_parameter():
    with pytest.raises(TypeError, match="colour"):
        entry(colour=st.text())(lambda name=1: name)


def test_entry_rejects_missing_strategy():
    with pytest.raises(TypeError, match="size"):
        entry(name=st.text())(lambda name, size: name)


def test_load_entry_explains_missing_decorator(tmp_path):
    (tmp_path / "plain_module.py").write_text("def function(): pass\n")
    with pytest.raises(SystemExit, match="@entry"):
        load_entry("plain_module:function", [tmp_path])


@pytest.mark.parametrize("target", ["app", "app:nothing", "no_such_module_here:f"])
def test_load_entry_explains_bad_target(target):
    with pytest.raises(SystemExit, match=target.split(":")[0]):
        load_entry(target, [HELLO])
