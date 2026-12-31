import pytest

from wasm_pyshake.link import module_table
from wasm_pyshake.recipes import replace_body, replace_once

def test_module_table_names_everything_once():
    text = module_table({"math": "PyInit_math", "builtins": "NULL", "PIL._a": "PyInit__a"})
    assert text.count("PyInit_math") == 2 and "extern PyObject *NULL" not in text
    assert '{"PIL._a", PyInit__a}' in text


def test_replace_body_wants_exactly_one_function():
    text = "static int\nf(int a)\n{\n    return a;\n}\nint g(void)\n{\n    return f(1);\n}\n"
    assert replace_body(text, "f", "return 0;").count("return a;") == 0
    with pytest.raises(SystemExit, match="found 0"):
        replace_body(text, "h", "")
    with pytest.raises(SystemExit, match="2 times"):
        replace_once("aa", "a", "b")
