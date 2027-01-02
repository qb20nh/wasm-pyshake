"""Links objects that have different things with the same name."""

import subprocess

import pytest

pytestmark = pytest.mark.slow


def test_merged_modules_keep_their_own_names(toolchain, tmp_path):
    for number in (1, 2):
        (tmp_path / f"part{number}.cpp").write_text(f"int value = {number}; int twice() {{ return value * 2; }}")
        (tmp_path / f"start{number}.cpp").write_text(f"""
            #include <stdexcept>
            #include <string>
            extern int value; int twice(); int outside(int);
            struct Shared {{ int made; Shared() : made(value * 100) {{}} }};
            inline Shared &shared() {{ static Shared one; return one; }}
            extern "C" int PyInit_m{number}() {{
                try {{ throw std::runtime_error(std::to_string(twice())); }}
                catch (const std::exception &error) {{ return shared().made + std::stoi(error.what()) + outside(value); }}
            }}""")
    (tmp_path / "main.cpp").write_text("""
        #include <cstdio>
        extern "C" int PyInit_m1(); extern "C" int PyInit_m2();
        int value = 7; int outside(int x) { return x * 1000; }
        int main() { printf("%d %d %d\\n", PyInit_m1(), PyInit_m2(), value); }""")
    flags = ["-flto", "-O2", "-fwasm-exceptions", "-sSUPPORT_LONGJMP=wasm"]
    merged = []
    for number in (1, 2):
        parts = []
        for name in (f"part{number}", f"start{number}"):
            toolchain.run("em++", *flags, "-c", tmp_path / f"{name}.cpp", "-o", tmp_path / f"{name}.o", log="merge-test")
            parts.append(tmp_path / f"{name}.o")
        merged.append(toolchain.merge(tmp_path / f"m{number}.o", parts))
    toolchain.run("em++", *flags, tmp_path / "main.cpp", *merged, "-o", tmp_path / "out.mjs", log="merge-test")
    found = subprocess.run(["node", "--input-type=module", "-e", f"await (await import('{tmp_path}/out.mjs')).default()"], capture_output=True, text=True)
    assert found.stdout.split() == ["1102", "2204", "7"], found.stderr
