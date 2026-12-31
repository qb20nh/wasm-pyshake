"""Helpers: run a program as it is and after shaking, each in its own process."""

import ast
import json
import subprocess
import sys
import sysconfig
from functools import cache
from pathlib import Path
from textwrap import dedent

from wasm_pyshake.bundle import host_c_modules, read_sources
from wasm_pyshake.shake import Shaken, shake


@cache
def stdlib():
    return read_sources([Path(sysconfig.get_path("stdlib"))])


def packages_in(names) -> set[str]:
    return {name.rpartition(".")[0] for name in names if "." in name}


def shaken(source: str, name: str = "run", **others: str) -> Shaken:
    sources, packages = stdlib()
    extra = {"app": dedent(source), **{key: dedent(text) for key, text in others.items()}}
    return shake([("app", name)], sources | extra, packages | packages_in(extra), host_c_modules())


def python(code: str) -> str:
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert not done.returncode, done.stderr
    return done.stdout


CALL = """
import builtins, sys, types
builtins.__stand_ins__ = lambda count: tuple(object() for _ in range(count))
for name, text in sources.items():
    sys.modules.pop(name, None)
class Finder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name in sources:
            from importlib.machinery import ModuleSpec
            return ModuleSpec(name, Finder, is_package=name in packages)
    @staticmethod
    def create_module(spec): return None
    @staticmethod
    def exec_module(module): exec(compile(sources[module.__name__], module.__name__, "exec"), module.__dict__)
sys.meta_path.insert(0, Finder)
import app
results = []
for argument in arguments:
    try: results.append(ascii(app.run(argument)))
    except Exception as error: results.append(f"{type(error).__name__}: {error}")
print("\\n".join(results))
"""


def outcomes(sources: dict[str, str], arguments: list) -> list[str]:
    # json keeps lone surrogates, which a command line cannot carry.
    head = f"import json\nsources = json.loads({json.dumps(json.dumps(sources))})\n"
    head += f"packages = {sorted(packages_in(sources))}\narguments = json.loads({json.dumps(json.dumps(arguments))})\n"
    return python(head + CALL).splitlines()


def assert_same(source: str, *arguments, **others: str) -> Shaken:
    """The shaken program gives the same results and errors as the original."""
    result = shaken(source, **others)
    own = {"app", *others}
    small = {name: ast.unparse(tree) for name, tree in result.modules.items() if name in own}
    original = {"app": dedent(source), **{key: dedent(text) for key, text in others.items()}}
    expected = outcomes(original, list(arguments))
    assert len(expected) >= len(arguments)
    assert outcomes(small, list(arguments)) == expected
    return result
