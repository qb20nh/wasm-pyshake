import subprocess

import pytest

from wasm_pyshake.link import RUNTIME
from wasm_pyshake.script import bundle

pytestmark = pytest.mark.slow


def test_one_file_does_the_same_as_all(toolchain, tmp_path):
    (tmp_path / "a.js").write_text('import { two as zwei, Three } from "./b.js";\nexport const sum = (x) => x + zwei() + new Three().n;\nexport { Three };\n')
    (tmp_path / "b.js").write_text('import { one } from "./c.js";\nexport function two() { return one + 1; }\nexport class Three { n = 3; }\n')
    text = bundle(toolchain, tmp_path / "a.js", {"c.js": "export const one = 1;\n"}, {"x + zwei": "x * zwei"})
    (tmp_path / "out.mjs").write_text(text)
    code = f'import {{ sum, Three }} from "{tmp_path}/out.mjs"; console.log(sum(5), new Three().n);'
    assert subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True).stdout == "13 3\n"


def test_the_loader_of_a_build_is_small(toolchain):
    text = bundle(toolchain, RUNTIME / "python.js")
    assert "loadPython" in text and "import {" not in text and len(text) < 12_000
