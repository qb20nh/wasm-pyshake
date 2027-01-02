import os
from pathlib import Path

import pytest

from wasm_pyshake.toolchain import Toolchain


@pytest.fixture(scope="session")
def toolchain():
    work = os.environ.get("WASM_PYSHAKE_WORK")
    if not work:
        pytest.skip("WASM_PYSHAKE_WORK is not set")
    return Toolchain(Path(work))
