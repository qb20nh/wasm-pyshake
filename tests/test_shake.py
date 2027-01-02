import ast

import pytest
from shaking import assert_same, host_c_modules, outcomes, shaken, stdlib

from wasm_pyshake.shake import shake
from wasm_pyshake.simplify import Settled, simplify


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


@pytest.mark.parametrize("before, factory, after", [
    ("factory = list", "factory", "factory = dict"), ("def make(): made.append(1); return list", "make()", ""),
    ("", "list", "list = dict"), ("", "list", ""), ("", "lambda: [1]", ""), ("", "lambda first=make_id(): [first]", ""),
    ("import collections", "collections.OrderedDict", ""), ("class Holder: kind = list", "Holder.kind", "Holder.kind = dict"),
    ("def change():\n            global list\n            list = dict", "list", "change()"),
])
def test_factories_of_a_dataclass_are_those_from_when_it_was_made(before, factory, after):
    assert_same(f"""
        import dataclasses
        made = []
        def make_id(): made.append(1); return len(made)
        {before}
        @dataclasses.dataclass
        class A:
            x: object = dataclasses.field(default_factory={factory})
        {after}
        def run(x): return A(), A(), A(3), made
    """, 1)


@pytest.mark.parametrize("name, body", [
    ("list", "list: object = field(default_factory=list)"), ("b", "kind = list; b: object = field(default_factory=kind)"),
    ("b", "list: int = 1; b: object = field(default_factory=lambda: list)"),
])
def test_factories_can_have_the_name_of_something_in_the_class(name, body):
    assert_same(f"""
        from dataclasses import dataclass, field
        @dataclass
        class A:
            {body}
        def run(x): return str(A().{name}), A()
    """, 1)


def test_dataclasses_with_ordinary_factories_are_still_written_out():
    result = assert_same("""
        from dataclasses import dataclass, field
        @dataclass
        class A:
            x: list = field(default_factory=list)
            y: list = field(default_factory=lambda: [1])
        def run(x): return A()
    """, 1)
    assert "@dataclass" not in text(result)


def test_dataclasses_can_contain_themselves():
    assert_same("""
        from dataclasses import dataclass
        @dataclass
        class A:
            x: object = None
        @dataclass
        class B:
            x: object
        def run(x):
            a, b = A(), A(B([]))
            a.x = a
            b.x.x.append(b)
            return repr(a), repr(b), repr([a, a]), repr(A(A()))
    """, 1, 2)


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


@pytest.mark.parametrize("test", [
    "touch() and TYPE_CHECKING", "touch() or not TYPE_CHECKING", "not (touch() and TYPE_CHECKING)",
    "TYPE_CHECKING and touch()", "not TYPE_CHECKING or touch()", "not TYPE_CHECKING and touch()",
])
def test_conditions_run_as_much_as_before(test):
    assert_same(f"""
        from typing import TYPE_CHECKING
        seen = []
        def touch():
            seen.append(1)
            return True
        def run(x):
            if {test}: seen.append(2)
            return seen, 3 if {test} else 4
    """, 1)


@pytest.mark.parametrize("imports, handlers", [
    ("from math import nonexistent", "except ModuleNotFoundError: a = 1\nexcept ImportError: a = 2"),
    ("import surely_not_a_module", "except ModuleNotFoundError: a = 1\nexcept ImportError: a = 2"),
    ("import surely_not_a_module", "except ImportError: a = 1\nexcept ModuleNotFoundError: a = 2"),
    ("from math import nonexistent", "except (ModuleNotFoundError, AttributeError): a = 1\nexcept (ValueError, ImportError): a = 2"),
    ("import surely_not_a_module", "except ImportError as error: a = str(error)"),
    ("from math import pi as a, nonexistent", "except ImportError: pass"),
    ("import math; a = math.pi; import surely_not_a_module", "except ImportError: pass"),
    ("import math as a; import surely_not_a_module", "except ImportError: a = a.pi"),
    ("from math import pi as a", "except ImportError: a = 2"),
])
def test_imports_that_fail_go_to_the_right_handler(imports, handlers):
    assert_same(f"try: {imports}\n{handlers}\ndef run(x): return a", 1)


@pytest.mark.parametrize("statement", [
    'unused = data.append("x")', 'unused: object = data.append("x")', 'unused = other = [data.append("x")]',
    "unused = fill(data)", "unused = change()", "unused = outer()", "unused = setattr(holder, 'text', 'x')",
    'unused = (data := ["x"])', 'unused = data.insert(0, "x")', "unused = holder.change()",
    "if data == []: unused = data.append('x')", "unused = heapq.heappush(data, 'x')", "unused = [fill(data) for _ in 'ab']",
])
def test_assignments_stay_if_their_value_changes_something(statement):
    assert_same(f"""
        import heapq
        class Holder:
            text = ""
            def change(self): self.text += "y"
        holder = Holder()
        data = []
        def fill(x): x.append("x")
        def change():
            global data
            data = ["x"]
        def outer(): change()
        {statement}
        def run(x): return "".join(data) + holder.text
    """, 1)


def test_assignments_go_if_nothing_sees_what_their_value_changes():
    result = assert_same("""
        data = []
        LIMIT = 5
        def fill(x): x.append("x")
        unused = fill(data)
        other = str(LIMIT)
        def run(x): return LIMIT
    """, 1)
    assert "unused" not in text(result) and "other" not in text(result)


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
    assert "other, = __stand_ins__(1)" in text(result)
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
    assert "_replace, " in first and "__stand_ins__(" in first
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


def test_init_of_a_dataclass_stays_although_it_was_not_seen():
    from shaking import dedent, host_c_modules, shake, stdlib

    source = """
        from dataclasses import dataclass
        @dataclass
        class A:
            a: int
        def run(x): return A(x).a
    """
    sources, packages = stdlib()
    result = shake([("app", "run")], sources | {"app": dedent(source)}, packages, host_c_modules(),
                   ran={("app", "run", 6)})  # fmt: skip
    assert outcomes({"app": text(result)}, [3]) == ["3"]
    assert "__eq__" in text(result) and "other.a" not in text(result)


def without_lines(source, lines, ran=("run",)):
    from shaking import dedent, host_c_modules, shake, stdlib

    sources, packages = stdlib()
    functions = {
        ("app", node.name, node.lineno)
        for node in ast.walk(ast.parse(dedent(source)))
        if isinstance(node, ast.FunctionDef) and node.name in ran
    }
    return shake([("app", "run")], sources | {"app": dedent(source)}, packages, host_c_modules(),
                 ran=functions, lines={("app", line) for line in lines})  # fmt: skip


BRANCHES = """
    import csv
    def run(x):
        if x == 1:
            return "one"
        elif x == 2:
            y = csv.reader([])
            return "two"
        for item in ():
            print(item)
        else:
            z = 5
        try:
            w = int(x)
        except TypeError as error:
            return csv.writer(error)
        match x:
            case 7:
                return "seven"
            case _:
                pass
        if x == 8: return "eight"
        return "other"
"""


def test_branches_without_lines_lose_their_bodies():
    result = without_lines(BRANCHES, {4, 6, 9, 12, 13, 14, 17, 18, 22, 23, 24})
    code = text(result)
    assert "csv" not in result.modules
    assert '"one"' not in code and "'one'" not in code and "'two'" not in code and "'seven'" not in code
    # This one shares its line with the condition.
    assert "'eight'" in code and "'other'" in code
    assert outcomes({"app": code}, [9]) == ["'other'"]
    assert "NameError: name '__left_out__'" in outcomes({"app": code}, [1])[0]


def test_names_of_a_branch_that_is_gone_stay_local():
    source = """
        y = "global"
        def run(x):
            if x:
                y = 1
            return y
    """
    code = text(without_lines(source, {4, 6}))
    assert outcomes({"app": code}, [0])[0].startswith("UnboundLocalError")


def test_a_branch_that_makes_a_generator_stays():
    source = """
        def run(x):
            return list(make(x))
        def make(x):
            if x:
                yield 1
            print
    """
    code = text(without_lines(source, {3, 5, 7}, ran=("run", "make")))
    assert outcomes({"app": code}, [0, 1]) == ["[]", "[1]"]


def test_functions_that_are_gone_share_one_statement():
    result = without_lines("""
        def helper(): return 1
        class A:
            def one(self): return 1
            limit = 3
            def two(self): return 2
            @property
            def three(self): return 3
            def run(self): return 4
        def run(x):
            a = A()
            if x: return a.one(), a.two(), a.three, helper()
            return a.run()
    """, {10, 11, 12})
    code = text(result)
    assert "one, two = __stand_ins__(2)" in code and "helper, = __stand_ins__(1)" in code
    assert "def three(self):" in code
    assert outcomes({"app": code}, [0]) == ["4"]


def test_a_function_that_is_defined_twice_keeps_its_place():
    result = without_lines("""
        def value(): return 1
        try:
            value = value.__name__
        except TypeError:
            pass
        def run(x): return value
    """, {7})
    assert "def value():" in text(result)


def test_stand_ins_can_have_names():
    from shaking import dedent, host_c_modules, shake, stdlib

    source = """
        def helper(): return 1
        def run(x): return helper
    """
    sources, packages = stdlib()
    result = shake([("app", "run")], sources | {"app": dedent(source)}, packages, host_c_modules(),
                   ran={("app", "run", 3)}, named=True)  # fmt: skip
    assert "helper, = __stand_ins__((b'app\\thelper\\t2',))" in text(result)


def test_names_of_a_class_do_not_keep_the_strategies():
    source = """
        import dataclasses
        from hypothesis import strategies as st

        ROW = st.lists(st.text())

        @dataclasses.dataclass
        class Sale:
            item: str
            count: int = 1
            double = count * 2

        def run(x):
            return Sale(x).double
    """
    result = shaken(source)
    assert "hypothesis" not in ast.unparse(result.modules["app"])
    assert outcomes({"app": text(result)}, [0]) == ["2"]


def test_a_decorated_function_is_named_with_the_line_that_python_gives_it():
    from shaking import dedent, host_c_modules, shake, stdlib

    source = dedent("""
        def same(function): return function

        @same
        def helper(): return 1

        def run(x): return helper()
    """)
    line = source.splitlines().index("@same") + 1
    sources, packages = stdlib()
    result = shake([("app", "run")], sources | {"app": source}, packages, host_c_modules(),
                   ran={("app", "run", 7)}, named=True)  # fmt: skip
    assert f"app\\thelper\\t{line}" in ast.unparse(result.modules["app"])


@pytest.mark.parametrize("use", [
    "from pack import fence, other", "from pack import *\n        fence, other", "import pack; fence, other = pack.fence, pack.other",
])  # fmt: skip
def test_a_name_of_a_package_can_hide_its_module(use):
    assert_same(f"""
        {use}
        def run(x): return fence(x), other.VALUE
    """, 1, **{  # fmt: skip
        "pack": "from .fence import fence\nfrom . import other\ndef unused(): return 1",
        "pack.fence": "def fence(x): return x + 1", "pack.other": "VALUE = 3",
    })


def test_names_that_are_read_through_globals_stay():
    assert_same("""
        FIRST = "a"
        SECOND = "b"
        def run(x): return "".join(globals()[name] for name in ("FIRST", "SECOND"))
    """, 1)


def test_future_statements_find_their_module():
    result = shaken("""
        from __future__ import annotations
        import typing
        class A:
            x: int
        def run(x): return typing.get_type_hints(A)
    """)
    assert "annotations = " in ast.unparse(result.modules["__future__"])


def test_functions_that_a_module_touches_while_it_loads_stay_functions():
    result = without_lines("""
        def one(): return 1
        def two(): return 2
        def three(): return 3
        def four(): return 4
        def seven(): return 7
        @staticmethod(seven).__func__ and (lambda function: function)
        def eight(): return 8
        class A:
            def five(self): return 5
            six = staticmethod(five)
        one.note = "a"
        USED = staticmethod(two), three.__name__, [four], eight
        def run(x): return one.note, USED, A
    """, {15})
    code = text(result)
    assert "four, = __stand_ins__(1)" in code
    for name in ("one", "two", "three", "five", "seven"):
        assert f"def {name}(" in code


def test_a_method_that_replaces_one_of_a_c_type_stays():
    assert_same("""
        import datetime
        class Zone(datetime.tzinfo):
            def utcoffset(self, time): return datetime.timedelta(hours=x)
        class Names(dict):
            def items(self): return [("a", 1)]
            def unused(self): return 1
        x = 2
        method = "it" + "ems"
        def run(x):
            time = datetime.datetime(2025, 1, 1, tzinfo=Zone())
            return str(time - datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)), getattr(Names(), method)()
    """, 1)


@pytest.mark.parametrize("use", ["name in vars(A)", "name in A.__dict__", "name in dir(A())", "name in dict(inspect.getmembers(A))"])
def test_names_that_are_looked_for_in_a_class_stay(use):
    assert_same(f"""
        import inspect
        class A:
            def get_size(self): return 1
        prefix = "get"
        def run(x):
            name = prefix + "_size"
            return {use}
    """, 1)


def test_looking_at_an_object_does_not_keep_its_methods():
    result = shaken("""
        class A:
            def __init__(self): self.__dict__.update(a=1)
            def unused(self): return vars(self)
        def run(x): return A().a
    """)
    assert "unused" not in text(result)


def test_classes_that_are_only_found_as_subclasses_stay():
    result = assert_same("""
        import base
        import shapes
        from hypothesis import strategies as st
        TEXT = st.text()
        def run(x): return sorted(item.__name__ for item in base.subclasses())
        def other(): return shapes.Square
    """, 1, base="""
        class Base: pass
        def subclasses(): return Base.__subclasses__()
    """, shapes="""
        import base, extra
        class Square(base.Base): pass
        def unused(): return extra
    """, extra="""
        from base import Base
        class Circle(Base): pass
    """)
    assert "hypothesis" not in text(result)


def test_shaking_again_reuses_what_it_worked_out(monkeypatch):
    sources = {"app": "import other\ndef go(): return other.one()\n", "other": "def one(): return 1\ndef two(): return 2\n"}
    ran = {("app", "go", 2), ("other", "one", 1)}
    given = stdlib()[0] | sources
    read = []
    c_modules = {}

    def noted(source, *rest):
        read.append(source)
        return simplify(source, *rest)

    monkeypatch.setattr("wasm_pyshake.shake.simplify", noted)

    def texts(ran):
        found = shake([("app", "go")], given, set(), c_modules, ran=ran).modules
        return {name: ast.unparse(found[name]) for name in ("app", "other")}

    first = texts(ran)
    read.clear()
    assert texts(ran) == first
    assert not {*sources.values()} & {*read}
    # Only the module where something else ran is worked out again.
    assert "return 1" not in texts(ran - {("other", "one", 1)})["other"]
    assert {*sources.values()} & {*read} == {sources["other"]}


@pytest.mark.parametrize("load, base", [
    ("import typing as t", "t.NamedTuple"), ("from typing import NamedTuple as N", "N"), ("import typing", "typing.NamedTuple"),
    ("from typing import NamedTuple, Generic, TypeVar\nT = TypeVar('T')", "NamedTuple, Generic[T]"),
])  # fmt: skip
def test_named_tuples_keep_their_fields_whatever_typing_is_called(load, base):
    source = f"{load}\nclass Q({base}):\n    a: int\n    b: str = 'b'\ndef run(x): return Q(x), Q(x, 2).b, Q._fields\n"
    assert_same(source, 1)


def test_typed_dictionaries_become_dictionaries_whatever_typing_is_called():
    result = assert_same("""
        import typing as t
        class D(t.TypedDict):
            a: int
        def run(x): return t.cast(D, D(a=x))
    """, 1)
    assert "typing" not in result.modules


def test_very_deep_expressions():
    from wasm_pyshake.bundle import pack

    source = "def run(x): return " + " + ".join(["x"] * 1500) + "\n"
    result = shaken(source)
    assert sum(isinstance(node, ast.BinOp) for node in ast.walk(result.modules["app"])) == 1499
    assert pack(("app", "run"), result.modules, result.packages)


def test_modules_keep_what_makes_their_names_on_demand():
    # From another module, and not as a value: nothing mentions the function.
    assert_same("from lazy import inner\ndef run(x): return inner.VALUE, inner.here", 1, **{
        "lazy": "",
        "lazy.inner": "import string\nhere = 1\ndef __getattr__(name):\n    if name == 'VALUE': return string.digits\n    raise AttributeError(name)\n",
    })  # fmt: skip


REGISTRIES = {
    "dictionary": ("table = {}\ndef keep(f):\n    table[f.__name__] = f\n    return f\n", "@keep", "table"),
    "class attribute": ("class Box: table = {}\ndef keep(f):\n    Box.table[f.__name__] = f, True\n    return f\n", "@keep", "Box.table"),
    "with arguments": ("table = {}\ndef keep(key):\n    def inner(f):\n        table.setdefault(key, f)\n        return f\n    return inner\n", "@keep('one')", "table"),
    "list": ("table = []\ndef keep(f):\n    table.append(f.__name__)\n    return f\n", "@keep", "table"),
    "attribute of a class": ("class Box: pass\ndef keep(f):\n    setattr(Box, f.__name__, f)\n    return f\n", "@keep", "[n for n in dir(Box) if n[0] != '_']"),
    "object": ("class App:\n    def __init__(self): self.table = {}\n    def route(self, path):\n        def inner(f):\n            self.table[path] = f\n            return f\n        return inner\napp = App()\n", "@app.route('/')", "app.table"),
}


@pytest.mark.parametrize("kind", REGISTRIES)
@pytest.mark.parametrize("apart", [False, True])
def test_functions_that_a_decorator_registers_stay(kind, apart):
    tools, decorator, table = REGISTRIES[kind]
    hidden = f"{decorator}\ndef hidden(): return 1\n"
    run = f"def run(x): return len({table}), sorted({table})\n"
    if apart:
        assert_same(f"import plugins\nfrom tools import *\n{run}", 1, tools=tools, plugins=f"from tools import *\n{hidden}")
    else:
        assert_same(tools + hidden + run, 1)


def test_functions_go_if_nobody_looks_where_they_are_registered():
    tools, decorator, _ = REGISTRIES["dictionary"]
    result = assert_same(f"{tools}{decorator}\ndef hidden(): return 1\n{decorator}\ndef used(): return 2\ndef run(x): return used()\n", 1)
    assert "hidden" in result.removed


def test_single_dispatch_keeps_its_versions():
    assert_same("""
        import functools
        @functools.singledispatch
        def show(x): return "other"
        @show.register
        def _(x: int): return "number"
        @show.register(str)
        def _text(x): return "text"
        def run(x): return show(x), show("a"), show(1.5)
    """, 1)


def test_modules_that_register_something_are_loaded_although_nothing_uses_them():
    tools, decorator, _ = REGISTRIES["dictionary"]
    assert_same("import kit\nfrom kit.tools import table\ndef run(x): return sorted(table)", 1, **{
        "kit": "from . import more, other\n", "kit.tools": tools, "kit.other": "def nothing(): pass\n",
        "kit.more": "from . import deep\n", "kit.deep": f"from .tools import keep\n{decorator}\ndef hidden(): return 1\n",
    })  # fmt: skip


def test_a_package_loads_its_c_modules_in_the_same_order():
    from shaking import dedent, host_c_modules, shake, stdlib

    sources, packages = stdlib()
    extra = {"app": "import kit\ndef run(x): return kit.second", "kit": "from kit._one import first\nfrom ._two import second\nfrom _heapq import heappop\n"}
    result = shake([("app", "run")], sources | extra, packages | {"kit"}, host_c_modules() | {"kit._one": None, "kit._two": None})
    assert ast.unparse(result.modules["kit"]) == "from kit._one import first\nfrom ._two import second"


@pytest.mark.parametrize("source", [
    "class Meta(type):\n    def __init__(cls, *rest):\n        super().__init__(*rest)\n        S.register(cls)\n"
    "class Registry:\n    def __init__(self): self.known = {}\n    def register(self, c): self.known[c.__name__] = c\n"
    "S = Registry()\nclass Base(metaclass=Meta): pass\nclass Hidden(Base): pass\ndef run(x): return sorted(S.known)\n",
    "class Base:\n    known = []\n    def __init_subclass__(cls, **rest): cls.known.append(cls.__name__)\n"
    "class Middle(Base): pass\nclass Hidden(Middle): pass\ndef run(x): return Base.known\n",
    "known = {}\nclass Base:\n    def __init_subclass__(cls, key, **rest): known[key] = cls\n"
    "class Hidden(Base, key='h'): pass\ndef run(x): return sorted(known)\n",
])  # fmt: skip
def test_classes_that_register_themselves_stay(source):
    assert_same(source, 1)


def test_typed_dictionaries_made_from_others_become_dictionaries():
    result = assert_same("""
        from typing import TypedDict
        from kinds import Far
        class A(TypedDict): a: int
        class B(TypedDict): b: int
        class C(A, B): pass
        class D(A, total=False): d: int
        class E(Far, total=False): e: int
        def run(x): return A(a=x), C(a=x, b=2), D(d=x), E(e=1), type(E())
    """, 1, kinds="from typing import TypedDict\nclass Far(TypedDict): f: int\n")
    assert "typing" not in result.modules


@pytest.mark.parametrize("settings", [
    "from . import options as o\no.add('one', 1)\n",
    "from .options import add, prefix\nwith prefix('a'):\n    add('two', 2)\n",
    "from .options import table\ntable.update(three=3)\n",
    "from .options import add\nfor name in 'xy': add(name, 4)\n",
])
def test_modules_that_set_something_while_they_load_stay(settings):
    assert_same("import kit\nfrom kit.options import get\ndef run(x): return get()", 1, **{
        "kit": "from .settings import unused\n", "kit.settings": f"{settings}def unused(): pass\n",
        "kit.options": "import contextlib\ntable = {}\n@contextlib.contextmanager\ndef prefix(p): yield\n"
        "def add(name, value): table[name] = value\ndef get(): return sorted(table.items())\n",
    })  # fmt: skip


@pytest.mark.parametrize("source", [
    "def run(x, re=Other()): return re.match('a', 'a')", "def run(x): return [re.sub('a', 'b', 'a') for re in [Other()]]",
    "def run(x):\n    re = Other()\n    return re.compile('a')", "re = Other()\ndef run(x): return re.search('a', 'a')",
    "from other import thing as re\ndef run(x): return re.match('a', 'a')",
    "def run(x):\n    rest = ['ba', re.I]\n    return str(re.match('B', *rest))",
])
def test_only_calls_of_the_real_re_module_are_compiled(source):
    assert_same(f"import re\nclass Other:\n    def __getattr__(self, name): return lambda *values: (name, values)\n{source}", 1,
                other="class Thing:\n    def match(self, *values): return values\nthing = Thing()")  # fmt: skip


def test_expressions_are_compiled_also_if_functions_import_re():
    result = assert_same("""
        import re
        def other():
            import re
            return re.sub("b", "c", "ab")
        def run(x): return re.sub("a", "b", "a"), other()
    """, 1)
    assert text(result).count("_sre_compile_0(") == 2


@pytest.mark.parametrize("source", [
    "from other import cast\ndef run(x): return cast(x, 2)", "def cast(a, b): return a, b\ndef run(x): return cast(x, 2)",
    "from other import Protocol\nclass A(Protocol): pass\ndef run(x): return A().hello()",
    "from other import dataclass\n@dataclass\nclass A:\n    a: int = 1\ndef run(x): return A.mark, A().a",
    "import other\n@other.dataclass\nclass A:\n    a: int = 1\ndef run(x): return A.mark, A().a",
    "from other import overload\n@overload\ndef f(x): return x\ndef run(x): return f(x)",
    "from other import namedtuple\nA = namedtuple('A', 'x')\ndef run(x): return A",
    "def namedtuple(a, b): return a + b\nA = namedtuple('A', 'x')\ndef run(x): return A",
    "from other import entry\n@entry(1)\ndef f(x): return x\ndef run(x): return f(x)",
    "from other import NamedTuple\nclass A(NamedTuple):\n    a: int = 1\ndef run(x): return A().hello(), A.a",
])
def test_names_from_typing_and_dataclasses_can_be_of_others(source):
    assert_same(source, 1, other="""
        def cast(a, b): return a, b
        class Protocol:
            def hello(self): return "hello"
        NamedTuple = Protocol
        def dataclass(cls):
            cls.mark = "mark"
            return cls
        def overload(f): return lambda x: (f(x), "overload")
        def namedtuple(a, b): return b + a
        def entry(a): return overload
    """)


@pytest.mark.parametrize("read, more", [
    ("__all__", ""), ("names.__all__", "import names"), ("getattr(names, '__all__')", "import names"), ("both.__all__", "import both"),
])
def test_programs_can_read_the_list_of_public_names(read, more):
    module = "__all__ = ['first', 'second']\ndef first(): pass\ndef second(): pass"
    assert_same(f"{module}\n{more}\ndef run(x): return ','.join({read})", 1, names=module,
                both="import names\n__all__ = ['third'] + names.__all__\ndef third(): pass")  # fmt: skip


@pytest.mark.parametrize("source", [
    "class Base:\n    def __init_subclass__(cls, total=True): cls.kind = total\nclass A(Base, total=False):\n    def hello(self): return 'hello'",
    "from other import Base\nclass A(Base, total=False):\n    def hello(self): return 'hello'",
    "import other\nclass A(other.Base, total=False):\n    def hello(self): return 'hello'",
])
def test_classes_with_total_need_not_be_typed_dictionaries(source):
    assert_same(f"{source}\ndef run(x): return A().hello(), A.kind", 1, other="""
        class Base:
            def __init_subclass__(cls, total=True): cls.kind = total
    """)


def test_typed_dictionaries_are_found_through_other_modules():
    result = assert_same("""
        import pack.kinds as k
        from pack import Near, Star
        class A(k.Far, total=False): a: int
        class B(Near): b: int
        class C(Star, k.Far): c: int
        def run(x): return A(a=x), B(b=x), C(c=x), [type(item).__name__ for item in (A(), B(), C(), Near())]
    """, 1, **{
        "pack": "from .kinds import Far as Near\nfrom . import more\nfrom .more import *\n",
        "pack.more": "from .kinds import Far\nclass Star(Far, total=False): s: int\n",
        "pack.kinds": "try: from typing_extensions import TypedDict\nexcept ImportError: from typing import TypedDict\nclass Far(TypedDict): f: int\n",
    })  # fmt: skip
    assert "typing" not in result.modules


@pytest.mark.parametrize("source", [
    "_pattern_0 = 'hello'\ndef run(x): return _pattern_0 + str(bool(re.match('a', 'a')))",
    "def run(x, _pattern_0='hello'): return _pattern_0 + str(bool(re.match('a', 'a')))",
    "_sre_compile = 'hello'\ndef run(x): return _sre_compile + str(bool(re.match('a', 'a')))",
    "def run(x):\n    global _pattern_0\n    _pattern_0 = 1\n    return str(re.sub('a', 'b', 'a')), _pattern_0",
])
def test_compiled_expressions_get_names_that_nothing_has(source):
    result = assert_same(f"import re\n{source}", 1)
    assert "re" not in result.modules


@pytest.mark.parametrize("before, annotation", [
    ("from typing import ClassVar as CV", "CV[int]"), ("import typing as t", "t.ClassVar[int]"), ("import typing as t", "t.ClassVar"),
    ("from typing import ClassVar", "'ClassVar[int]'"), ("from typing import ClassVar as CV", "'CV[int]'"),
    ("class ClassVariable: pass", "ClassVariable"), ("class ClassVar: pass", "ClassVar"),
    ("from typing import ClassVar\nCV = ClassVar[int]", "CV"), ("from dataclasses import InitVar as IV", "IV[int]"),
    ("from dataclasses import KW_ONLY as K", "K"), ("from typing import Optional", "Optional['ClassVar']"), ("", "'not a type'"),
])
def test_variables_of_a_dataclass_are_told_from_its_fields(before, annotation):
    assert_same(f"""
from dataclasses import dataclass
{before}
@dataclass
class A:
    other: int = 2
    value: {annotation} = 1
def run(x):
    try: return A(1, 2), A.value
    except TypeError as error: return A(), A.value, "error"
""", 1)


@pytest.mark.parametrize("name", ["self", "super", "object", "set", "id", "type", "other", "value", "hash", "_running", "__private"])
@pytest.mark.parametrize("frozen", ["", "(frozen=True)"])
def test_fields_of_a_dataclass_can_have_any_name(name, frozen):
    assert_same(f"""
        from dataclasses import dataclass, field
        @dataclass{frozen}
        class A:
            {name}: int = 1
            last: list = field(default_factory=list)
        def run(x): return A(), A(2), A() == A(1), A(3) == A(4), str(A(5))
    """, 1)


@pytest.mark.parametrize("name", ["id", "set", "super", "object", "tuple", "map", "len", "classmethod", "zip"])
def test_programs_can_replace_what_written_out_classes_use(name):
    assert_same(f"""
        from collections import namedtuple
        from dataclasses import dataclass
        from typing import NamedTuple
        def {name}(*values): return 5
        @dataclass(frozen=True)
        class A:
            a: int = 1
        class B(NamedTuple):
            a: int = 1
        C = namedtuple("C", "a b")
        def run(x): return A(), B(), C(1, 2), B()._replace(a=3), C(1, 2)._asdict(), C._make([1, 2]), {name}()
    """, 1)


@pytest.mark.parametrize("names", ["'a a'", "'_a'", "'class'", "'None'", "'a tuple'", "'self cls _cls'"])
def test_names_that_a_named_tuple_cannot_have_are_errors(names):
    assert_same(f"""
        from collections import namedtuple
        def run(x):
            A = namedtuple("A", {names})
            return A(*range(len(A._fields)))
    """, 1)


def test_strategies_go_although_they_get_what_the_program_uses():
    result = shaken("""
        from hypothesis import strategies as st
        from kinds import rows
        import wasm_pyshake
        NAMES = ["a", "b"]
        def pick(items): return st.sampled_from(items)
        NAME = st.sampled_from(NAMES)
        OTHER = pick(NAMES)
        ROWS = rows(NAMES)
        KEPT = NAMES.append("c")
        @wasm_pyshake.entry(name=NAME, other=OTHER, rows=ROWS)
        def run(name): return NAMES
    """, kinds="import hypothesis.strategies as s\ndef rows(items): return s.lists(s.sampled_from(items))\n")
    assert result.modules.keys() & {"kinds", "hypothesis"} == set() and not {"hypothesis", "wasm_pyshake"} & result.c_modules
    assert "KEPT" in text(result)


def test_the_body_of_a_named_tuple_runs_in_order():
    result = assert_same("""
        from typing import NamedTuple
        seen = []
        def see(x): seen.append(x); return x
        def show(self): return "shown"
        class A(NamedTuple):
            origin = see(0)
            x: int = origin
            step = see(x + 1)
            y: int = see(step + 1)
            last = see(y)
            __repr__ = show
            def total(self): return self.x + self.y + self.last
        def run(x): return repr(A()), tuple(A(5)), A().total(), A.step, A.origin, seen, A._field_defaults
    """, 1)
    assert "typing" not in result.modules


@pytest.mark.parametrize("plugin", [
    "import registry\nregistry.NAMES.append('x')", "from registry import NAMES\nNAMES.append('x')", "import registry as r\nr.NAMES += ['x']",
    "import registry\nregistry.NAMES[:] = ['x']", "import registry\nregistry.NAMES = ['x']", "import registry\nunused = registry.NAMES.append('x')",
    "import registry\ndef fill(): registry.NAMES.append('x')\nfill()", "import more", "from registry import add\n@add\ndef x(): pass",
    "import registry\nfor name in 'xy': registry.NAMES.append(name)", "import registry\nregistry.TABLE['x'] = 1",
    "from registry import fill\nunused = fill('x')", "import registry\nsetattr(registry, 'NAMES', ['x'])",
])
def test_imports_stay_for_what_they_change_although_only_unused_code_names_them(plugin):
    assert_same("""
        import registry
        import plugin
        def unused(): return plugin.x
        def run(x): return registry.NAMES, registry.TABLE
    """, 1, plugin=plugin, more="import registry\nregistry.NAMES.append('x')", registry="""
        NAMES = []
        TABLE = {}
        def add(f): NAMES.append(f.__name__); return f
        def fill(x): NAMES.append(x)
    """)


def test_imports_that_only_unused_code_names_go_if_they_change_nothing():
    result = assert_same("""
        import copy
        import registry
        import plugin
        def unused(): return plugin.x
        def run(x): return copy.copy(registry.NAMES)
    """, 1, plugin="import copyreg, registry\nregistry.OTHER.append(1)\nlocal = []\nlocal.append(2)\nclass A: pass\ncopyreg.pickle(A, repr)", registry="NAMES = []\nOTHER = []")
    assert "plugin" not in result.modules


@pytest.mark.parametrize("call", [
    "cast(infer(), x)", "cast((kind := int), x), kind", "cast(infer(), seen.copy())", "cast(*[int, x])", "cast(list[infer()], x)",
    "cast(dict[str, 'int'] | None, x)", "cast('int', infer())",
])
def test_casts_evaluate_as_much_as_before(call):
    result = assert_same(f"""
        from typing import cast
        seen = []
        def infer(): seen.append(1); return int
        def run(x): return {call}, seen
    """, 1)
    assert ("typing" in result.modules) == ("*" in call)


@pytest.mark.parametrize("before, default, expands", [
    ("", "Descriptor()", False), ("default = Descriptor()", "default", False), ("", "property(lambda self: 5)", False), ("import other", "other.thing", False),
    ("", "1", True), ("", "-1.5", True), ("", "('a', None, 2 * 3)", True), ("LIMIT = 5", "LIMIT", True), ("", "frozenset()", True), ("", "int", True),
    ("def made(): return 7", "made", True), ("", "[]", False),
])
def test_defaults_of_a_dataclass_that_can_be_descriptors(before, default, expands):
    result = assert_same(f"""
from dataclasses import dataclass
class Descriptor:
    def __get__(self, item, kind): return 42 if item is None else 43
{before}
def run(x):
    return show(A().x), show(A(5).x)
def show(value): return value.__name__ if callable(value) else str(value)
try:
    @dataclass
    class A:
        x: object = {default}
except ValueError as error:
    class A:
        def __init__(self, x=None): self.x = "error"
""", 1, other="class D:\n    def __get__(self, item, kind): return 42\nthing = D()")
    assert ("@dataclass" not in text(result)) == expands


def test_decorators_inside_a_dataclass_run_before_it():
    assert_same("""
        from dataclasses import dataclass
        def adjust(cls):
            cls.x = 2
            return cls
        @dataclass
        @adjust
        class A:
            x: int = 1
        @adjust
        @dataclass
        class B:
            x: int = 1
        def run(x): return A().x, B().x, A.x, B.x
    """, 1)


def test_written_out_classes_have_their_docstrings():
    assert_same("""
        from collections import namedtuple
        from dataclasses import dataclass
        from typing import NamedTuple
        @dataclass
        class A:
            x: int
        @dataclass
        class B:
            "About B"
            x: int
        class C(NamedTuple):
            x: int
            y: int = 2
        class D(NamedTuple):
            "About D"
            x: int
        E = namedtuple("E", "x y")
        def run(x): return [item.__doc__ for item in (A, B, C, D, E, C.y, E.x)]
    """, 1)


@pytest.mark.parametrize("expression", [
    "value + sum(value for value in range(3))", "value, [value for value in range(3)], {value for value in [1]}, {value: 1 for value in [2]}",
    "sum(x for x in range(value) for value in [1])", "[[value for value in range(n)] for n in range(3)], value",
    "[value for _ in range(2)]", "[(last := value) for value in range(3)], last", "(lambda: [value for value in [1]] + [value])()",
])
def test_comprehensions_have_their_own_names(expression):
    assert_same(f"value = 10\nlast = 1\ndef run(x): return {expression}", 1)


@pytest.mark.parametrize("classes", [
    "class A:\n    def foo(self): return 'real'\n    def __getattr__(self, name): return lambda: 'fallback'",
    "class B:\n    def __getattr__(self, name): return lambda: 'fallback'\nclass A(B):\n    def foo(self): return 'real'",
    "class B:\n    def foo(self): return 'real'\nclass A(B):\n    def __getattr__(self, name): return lambda: 'fallback'",
    "class C:\n    def foo(self): return 'real'\nclass B:\n    def __getattr__(self, name): return lambda: 'fallback'\nclass A(B, C): pass",
    "from other import B\nclass A(B):\n    def foo(self): return 'real'",
    "class A:\n    def foo(self): return 'real'\n    def __getattribute__(self, name):\n        try: return object.__getattribute__(self, name)\n        except AttributeError: return lambda: 'fallback'",
])
def test_methods_stay_if_something_else_would_answer_for_them(classes):
    assert_same(f"{classes}\ndef run(x): return getattr(A(), x)()", "foo", "bar", other="class B:\n    def __getattr__(self, name): return lambda: 'fallback'")


def test_members_of_an_enum_are_plain_defaults():
    # Programs with enums keep their dataclasses anyway, as that module looks at the fields.
    tree = ast.parse("import enum\nclass E(enum.Enum): A = 1\nclass D: A = make()\n")
    plain = Settled(tree).is_plain
    assert plain(ast.parse("E.A", mode="eval").body) and not plain(ast.parse("D.A", mode="eval").body)


@pytest.mark.parametrize("source", [
    "from typing import Protocol, runtime_checkable\n@runtime_checkable\nclass P(Protocol):\n    x: int\n    def go(self): ...",
    "import typing as t\n@t.runtime_checkable\nclass P(t.Protocol):\n    x: int\n    y: 'str'\n    def go(self): ...",
    "from typing import Protocol, runtime_checkable as check\nclass Q(Protocol):\n    x: int\n@check\nclass P(Q, Protocol):\n    def go(self): ...",
    "from typing import Protocol, runtime_checkable\nfrom other import Q\n@runtime_checkable\nclass P(Q, Protocol):\n    def go(self): ...",
    "from typing import Generic, Protocol, TypeVar, runtime_checkable\nT = TypeVar('T')\n@runtime_checkable\nclass P(Protocol[T]):\n    x: T\n    def go(self): ...",
])
def test_protocols_that_are_checked_keep_their_annotations(source):
    assert_same(f"""
{source}
class Empty: pass
class Only:
    def go(self): pass
class Full(Only): x = 1
def run(x): return [isinstance(item(), P) for item in (Empty, Only, Full)]
""", 1, other="from typing import Protocol\nclass Q(Protocol):\n    x: int")  # fmt: skip


@pytest.mark.parametrize("define", [
    "def unused(value=state.append('x')): pass\ncallbacks = [unused]", "def unused(*, value=state.append('x')): pass\ncallbacks = [unused]",
    "class A:\n    def unused(self, value=state.append('x')): pass\ncallbacks = [A]", "def unused(value=state.append('x')): pass\ncallbacks = [1]",
    "class A:\n    state.append('x')\n    def unused(self): pass\ncallbacks = [1]", "class A:\n    y = state.append('x')\ncallbacks = [1]",
])
def test_defaults_run_although_nobody_calls_the_function(define):
    source = f"state = []\n{define}\ndef run(x): return len(callbacks), state\n"
    assert_same(source, 1)
    # The same after a measurement in which only ``run`` ran.
    sources, packages = stdlib()
    line = source.splitlines().index("def run(x): return len(callbacks), state") + 1
    result = shake([("app", "run")], sources | {"app": source}, packages, host_c_modules(), ran={("app", "run", line)})
    assert outcomes({"app": ast.unparse(result.modules["app"])}, [1]) == outcomes({"app": source}, [1])


@pytest.mark.parametrize("source", [
    "def run(dict):\n    class Row(TypedDict): value: int\n    return str(Row(value=1))",
    "def dict(**values): return 'mine'\nclass Row(TypedDict): value: int\ndef run(x): return Row(value=x), dict()",
    "class Row(TypedDict): value: int\ndef run(x): return Row(value=x)",
    "def classmethod(f): return 'mine'\nclass Box(Generic[T]): item = 1\ndef run(x): return Box[int]().item, classmethod(1)",
    "class Box(Generic[T]):\n    classmethod = 5\n    item = 1\ndef run(x): return Box[int]().item, Box.classmethod",
])
def test_written_out_types_use_the_real_builtins(source):
    assert_same(f"from typing import Generic, TypedDict, TypeVar\nT = TypeVar('T')\n{source}", 1)


@pytest.mark.parametrize("source", [
    "class Box(Generic[T]):\n    def __class_getitem__(cls, key): return f'custom:{key.__name__}'\ndef run(x): return str(Box[int])",
    "class Box(Generic[T]):\n    __class_getitem__ = classmethod(lambda cls, key: ('made', key))\ndef run(x): return Box[1]",
    "class Base:\n    def __class_getitem__(cls, key): return cls.__name__, key\nclass Box(Base, Generic[T]): item = 1\ndef run(x): return Box[1]",
    "class Base: kept = 1\nclass Box(Base, Generic[T]): item = 1\ndef run(x): return Box[int]().item, Box[int]().kept",
    "class Box(dict, Generic[T]): item = 1\ndef run(x): return Box[int]().item, Box[int](a=x)",
    "class Base(Generic[T]): kept = 1\nclass Box(Base[T], Generic[T]): item = 1\ndef run(x): return Box[int]().item, type(Box[int]()).__name__",
])  # fmt: skip
def test_generic_classes_keep_their_own_subscription(source):
    assert_same(f"from typing import Generic, TypeVar\nT = TypeVar('T')\n{source}", 1)


@pytest.mark.parametrize("source", [
    "def make():\n    Row = namedtuple('Row', 'value')\n    return Row\nRow = make()\ndef run(x): return pickle.loads(pickle.dumps(Row(x)))",
    "class A:\n    Row = namedtuple('Row', 'value')\ndef run(x): return A.Row.__qualname__, A.Row.__name__, A.Row(x)",
    "def make():\n    class Row(NamedTuple): value: int\n    return Row\nRow = make()\ndef run(x): return Row.__qualname__, Row(x)",
])  # fmt: skip
def test_named_tuples_keep_their_full_name(source):
    assert_same(f"import pickle\nfrom collections import namedtuple\nfrom typing import NamedTuple\n{source}", 1)


@pytest.mark.parametrize("line", [
    "touch(1).value: int", "touch(1)[touch(2)]: int", "touch(1)[touch(2):touch(3), touch(4)]: touch(5)",
    "touch(1).value: touch(2) = touch(3)", "state.value: int", "touch(1).__class__[touch(2)]: int", "(other): touch(1)",
])  # fmt: skip
def test_annotations_without_a_value_keep_what_the_target_does(line):
    source = f"""
class Any:
    def __setattr__(self, name, value): state.append(name)
state = []
def touch(x):
    state.append(x)
    return Any()
{line}
class Own:
    {line}
def inside():
    {line}
def run(x):
    inside()
    return [str(item) for item in state]
"""
    assert_same(source, 1)
