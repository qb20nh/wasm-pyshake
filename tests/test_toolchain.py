import time
from concurrent.futures import ThreadPoolExecutor

from wasm_pyshake.toolchain import Toolchain


def test_builds_that_share_a_folder_do_not_make_the_same_thing_at_once(tmp_path):
    made = []

    def build(folder):
        made.append(folder)
        (folder / "part").write_text("some")
        time.sleep(0.2)
        (folder / "part").rename(folder / "whole")

    def use(_):
        return (Toolchain(tmp_path).cached("thing", ["key"], build) / "whole").read_text()

    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(use, range(3))) == ["some"] * 3
    assert len(made) == 1
