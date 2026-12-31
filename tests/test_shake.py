import ast

import pytest
from shaking import assert_same, outcomes, shaken


def text(result, module="app"):
    return ast.unparse(result.modules[module])


def test_drops_unreachable_function():
    result = assert_same("""
        def run(x): return x + 1
        def unused(): return run(2)
    """, 1)
    assert "unused" in result.removed
    assert "unused" not in text(result)


def test_drops_unused_method_and_module():
    result = assert_same("""
        import csv
        class A:
            def used(self): return 1
            def never(self): return csv.reader([])
        def run(x): return A().used()
    """, 1)
    assert "never" in result.removed
    assert "csv" not in result.modules
    assert "csv" in result.removed


def test_drops_entry_decorator_and_its_import():
    result = shaken("""
        from hypothesis import strategies as st
        from wasm_pyshake import entry
        @entry(x=st.integers())
        def run(x): return x
    """)
    assert list(result.modules) == ["_frozen_importlib", "app"]
    assert "entry" not in text(result)


def test_drops_entry_decorator_used_through_its_module():
    result = shaken("""
        import wasm_pyshake
        import hypothesis.strategies as st
        NAMES = st.text()
        @wasm_pyshake.entry(x=NAMES)
        def run(x): return x
    """)
    assert "hypothesis" not in text(result) and "wasm_pyshake" not in text(result)


def test_keeps_repr_used_by_format():
    assert_same("""
        class A:
            def __repr__(self): return "<A>"
        def run(x): return f"{A()!r} {x!r}"
    """, "a")


def test_keeps_asserts():
    assert_same("""
        def run(x):
            assert x > 1, "too small"
            return x
    """, 1, 2)


def test_docstrings_stay_only_when_the_program_reads_them():
    reading = assert_same('''
        def f(): "What f does"
        def run(x): return f.__doc__
    ''', 1)
    assert "What f does" in text(reading)
    assert "What f does" not in text(shaken('''
        def f(): "What f does"
        def run(x): return f()
    '''))


def test_annotations_stay_only_when_the_program_reads_them():
    assert_same("""
        def f(a: int): pass
        def run(x): return f.__annotations__
    """, 1)
    assert "int" not in text(shaken("""
        def run(x: int): return x
    """))


DATACLASSES = """
    from dataclasses import dataclass, field
    from typing import ClassVar
    @dataclass
    class Plain:
        a: int
        b: list = field(default_factory=list)
        c: str = "c"
        kind: ClassVar[int] = 3
    @dataclass(frozen=True)
    class Frozen:
        a: object
        def double(self): return self.a * 2
    @dataclass
    class After:
        a: int
        def __post_init__(self): self.a += 1
    def run(x):
        match x:
            case 0: return Plain(1), Plain(1, [2], c="d"), Plain(1).kind
            case 1: return Plain(1) == Plain(1), Plain(1) == Plain(2), Plain(1) == 1
            case 2: return Plain(1).b is Plain(1).b
            case 3: return hash(Frozen(1)) == hash(Frozen(1)), Frozen("a").double(), Frozen(1)
            case 4: Frozen(1).a = 2
            case 5: return hash(Plain(1))
            case 6: return After(1).a
            case 7: return Plain()
            case 8:
                nan = float("nan")
                return Frozen(nan) == Frozen(nan), Frozen([nan]) == Frozen([nan])
            case 9:
                match Frozen(5):
                    case Frozen(a): return a
            case 10: del Frozen(1).a
"""


def test_dataclass_results_match():
    result = assert_same(DATACLASSES, *range(11))
    assert "@dataclass" not in text(result)


@pytest.mark.parametrize("use", [
    "dataclasses.asdict(A(1))", "dataclasses.replace(A(1), a=2)",
    "[f.name for f in dataclasses.fields(A)]", "A.__dataclass_fields__.keys()",
])  # fmt: skip
def test_dataclass_stays_when_its_fields_are_examined(use):
    result = assert_same(f"""
        import dataclasses
        @dataclasses.dataclass
        class A:
            a: int
        def run(x): return {use}
    """, 1)
    assert "dataclass" in text(result)


@pytest.mark.parametrize("options, body", [
    ("(order=True)", "a: int"), ("(slots=True)", "a: int"), ("(kw_only=True)", "a: int"),
    ("(repr=False)", "a: int"), ("", "a: int = dataclasses.field(repr=False, default=1)"),
    ("", "a: dataclasses.InitVar[int]\n            def __post_init__(self, a): self.b = a"),
    ("", "_: dataclasses.KW_ONLY\n            a: int = 1"),
])  # fmt: skip
def test_unsupported_dataclass_is_left_unchanged(options, body):
    assert_same(f"""
        import dataclasses
        @dataclasses.dataclass{options}
        class A:
            {body}
        def run(x):
            a = A(a=1)
            return a.__dict__ if hasattr(a, "__dict__") else a.a, A(a=1) == a, "A(a=" in repr(a)
    """, 1)


def test_inherited_dataclass_is_left_unchanged():
    assert_same("""
        from dataclasses import dataclass
        @dataclass
        class A:
            a: int
        @dataclass
        class B(A):
            b: int = 2
        def run(x): return B(1), B(1, 3) == B(1, 3)
    """, 1)


def test_namedtuple_results_match():
    result = assert_same("""
        import collections
        from typing import NamedTuple
        P = collections.namedtuple("P", "x y")
        class Q(NamedTuple):
            a: int
            b: str = "b"
            def both(self): return self.a, self.b
        def run(x):
            match x:
                case 0: return P(1, 2), P(1, y=2).y, P(1, 2)._replace(x=3), P(1, 2)._asdict()
                case 1: return Q(1), Q(1).both(), Q(1) == (1, "b"), Q._fields, Q._field_defaults
                case 2: return P._make([1, 2]), len(P(1, 2)), hash(Q(1)) == hash((1, "b"))
                case 3: return P(1)
                case 4: return P(1, 2)._replace(z=1)
                case 5: return P._make([1])
                case 6:
                    match Q(4):
                        case Q(a, b): return a, b
    """, *range(7))
    assert "namedtuple" not in text(result)


@pytest.mark.parametrize("call", [
    'namedtuple("P", "x y", defaults=[1])', 'namedtuple("P", ["x", "class"], rename=True)',
    'namedtuple("P", names)',
])  # fmt: skip
def test_unsupported_namedtuple_is_left_unchanged(call):
    assert_same(f"""
        from collections import namedtuple
        names = "x,y".split(",")
        P = {call}
        def run(x): return P(1, 2)
    """, 1)


def test_typed_dict_is_a_plain_dict():
    assert_same("""
        from typing import TypedDict
        class T(TypedDict):
            a: int
        def run(x): return type(T(a=1)).__name__, T(a=1)
    """, 1)


def test_generic_and_protocol_classes_work():
    assert_same("""
        from typing import Generic, Protocol, TypeVar, runtime_checkable
        T = TypeVar("T")
        class Box(Generic[T]):
            def __init__(self, item: T): self.item = item
        class Loose(Protocol):
            def go(self): ...
        class Goer(Loose):
            def go(self): return 1
        @runtime_checkable
        class Checked(Protocol):
            def go(self): ...
        def run(x): return Box[int](x).item, Goer().go(), isinstance(Goer(), Checked), isinstance(1, Checked)
    """, 1)


def test_patterns_match_the_same():
    result = assert_same("""
        import re
        WORD = re.compile(r"(?P<first>\\w+)-(\\d{2,})")
        def run(x):
            return (WORD.match(x) and WORD.match(x).groupdict(), re.sub("a+", "b", x),
                    re.findall("[a-c]", x, flags=re.I), re.split(r"\\s", x, 1), WORD.pattern, WORD.flags)
    """, "ab-123 aaC d", "x")
    assert "_sre_compile" in text(result)


def test_names_through_star_import():
    assert_same("""
        from helper import *
        def run(x): return used(x)
    """, 1, helper="""
        __all__ = ["used", "other"]
        def used(x): return x + 1
        def other(x): return x
    """)


def test_c_module_fallback_is_settled():
    result = assert_same("""
        def add(a, b): return a + b
        try:
            from _operator import add
        except ImportError:
            pass
        def run(x): return add(x, 1)
    """, 1)
    assert text(result).count("add") == 2


def test_import_of_absent_module_takes_the_other_branch():
    assert_same("""
        try:
            import surely_not_a_module as m
        except ImportError:
            m = None
        def run(x): return m
    """, 1)


def test_reports_reflection():
    result = shaken("""
        class A: pass
        def run(x):
            return vars(A()), dir(x), A().__dict__
        def unused(): return globals()
    """)
    assert result.reflection == ["app:4 __dict__", "app:4 dir()", "app:4 vars()"]


@pytest.mark.parametrize("value", ["한글", "ÿĀ", "😀", "\ud800", "ß"])
def test_text_functions_match(value):
    assert_same("def run(x): return x.upper(), x.isalpha(), x, x.casefold(), len(x)", value)


def test_errors_and_global_state_match():
    assert_same("""
        count = 0
        class Problem(Exception): pass
        def run(x):
            global count
            count += 1
            if x == "bad": raise Problem(f"no {x}")
            return count
    """, "a", "bad", "a")


HELPER = """
    LIMIT = 3
    def size(x): return x * LIMIT
    def lost(): return 1
"""


@pytest.mark.parametrize("module", [
    "helper", "sys.modules['helper']", "sys.modules.get('helper')", "[helper][0]",
])  # fmt: skip
def test_module_used_as_a_value_keeps_the_names_read_from_it(module):
    result = assert_same(f"""
        import sys
        import helper
        def ask(module, x): return module.size(x)
        def run(x): return ask({module}, x)
    """, 1, helper=HELPER)
    assert "lost" in result.removed


def test_module_that_looks_itself_up_keeps_the_names_read_from_it():
    assert_same("""
        import sys
        LIMIT = 4
        def ask(module): return module.LIMIT
        def run(x): return ask(sys.modules[__name__])
    """, 1)


def test_import_for_its_side_effect_stays():
    result = assert_same("""
        import registry
        import plugin
        from helper import also_unused
        def run(x): return registry.NAMES
        def lost(): return also_unused
    """, 1, registry="NAMES = []", plugin="import registry\nregistry.NAMES.append('plugin')", helper="also_unused = 1")
    assert "helper" not in result.modules


def test_names_that_c_code_asks_for_stay():
    from shaking import dedent, host_c_modules, shake, stdlib

    sources, packages = stdlib()
    extra = {"app": "import helper\ndef run(x): return x", "helper": dedent(HELPER)}
    result = shake([("app", "run")], sources | extra, packages, host_c_modules(), {"size", "helper"})
    assert "helper" in result.modules and "size" not in result.removed


def test_functions_that_did_not_run_lose_their_bodies():
    source = """
        import csv
        def run(x):
            if x: return helper()
            return other()
        def helper(): return 1
        def other(): return csv.reader([])
    """
    from shaking import dedent, host_c_modules, shake, stdlib

    sources, packages = stdlib()
    ran = {("app", "run", 3), ("app", "helper", 6)}
    result = shake([("app", "run")], sources | {"app": dedent(source)}, packages, host_c_modules(), ran=ran)
    assert "csv" not in result.modules
    assert "def other():\n    __left_out__()" in text(result)
    assert outcomes({"app": text(result)}, [1]) == ["1"]


def test_functions_that_did_not_run_are_told_apart_by_line():
    source = """
        from typing import NamedTuple
        class A(NamedTuple):
            a: int
        class B(NamedTuple):
            a: int
        def run(x): return B(1)._replace(a=x), A(1)._replace
        def later(): yield 1
        async def soon(): return 1
        USED = later, soon
        def show(): return USED
    """
    from shaking import dedent, host_c_modules, shake, stdlib

    sources, packages = stdlib()
    result = shake([("app", "run"), ("app", "show")], sources | {"app": dedent(source)}, packages,
                   host_c_modules(), ran={("app", "run", 7), ("app", "_replace", 5), ("app", "show", 11)})  # fmt: skip
    first, second = text(result).split("class B")
    assert "def _replace(self, /, **kwds):\n        __left_out__()" in first
    assert "kwds.pop" in second
    assert "yield 1" in second and "async def soon():\n    return 1" in second


@pytest.mark.parametrize("use", ["operator.attrgetter('inner.size')(Box())", "'{0.inner.size}'.format(Box())"])
def test_dotted_names_in_strings_stay(use):
    assert_same(f"""
        import operator
        class Inner:
            @property
            def size(self): return 3
        class Box:
            @property
            def inner(self): return Inner()
        def run(x): return {use}
    """, 1)


def test_a_module_alone_can_be_a_root():
    from shaking import host_c_modules, shake, stdlib

    sources, packages = stdlib()
    extra = {"app": "def run(x): return x", "helper": "VALUE = 1"}
    result = shake([("app", "run"), ("helper", "")], sources | extra, packages, host_c_modules())
    assert "helper" in result.modules


def test_names_that_the_program_put_together_stay_everywhere():
    from shaking import host_c_modules, shake, stdlib

    sources, packages = stdlib()
    helper = "def size(): return 1\nclass A:\n    def size(self): return 2\nUSED = A\ndef lost(): pass"
    extra = {"app": "import helper\ndef run(x): return helper.USED", "helper": helper}
    roots = [("app", "run")]
    before = shake(roots, sources | extra, packages, host_c_modules())
    after = shake(roots, sources | extra, packages, host_c_modules(), names={"size"})
    assert "size" in before.removed and "size" not in after.removed
    assert text(after, "helper").count("def size") == 2 and "lost" in after.removed


def test_members_of_a_class_that_is_gone_are_not_missed():
    result = shaken("""
        class Gone:
            def member_of_gone(self): pass
        class Here:
            def member_of_here(self): pass
        def run(x): return Here()
    """)
    assert "Gone" in result.removed and "member_of_here" in result.removed
    assert "member_of_gone" not in result.removed


def test_names_made_through_globals_stay():
    assert_same("""
        from codes import *
        def run(x): return FIRST, SECOND.lower()
    """, 1, codes="""
        def make(*names):
            globals().update({name: name for name in names})
            return names
        CODES = make("FIRST", "SECOND")
        def unused(): return 1
    """)
