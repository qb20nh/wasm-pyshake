"""Rewrite Python code so that less of it is needed to do the same.

Dataclasses, named tuples and regular expressions normally write or compile code
while a program starts. They are worked out here instead, so the WebAssembly
build does not need the Python compiler or the ``re`` module for them. A form
that is not handled exactly stays as it is.
"""

from __future__ import annotations

import ast
import builtins
import re
import re._compiler
import re._constants
import re._parser
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Set
from dataclasses import dataclass
from functools import cache, cached_property, partial
from itertools import count
from keyword import iskeyword

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.Lambda)

# Conditions with one possible outcome in a WebAssembly build.
KNOWN_CONDITIONS = {
    "__name__ == '__main__'": False,
    "'posix' in _names": True,
    "'nt' in _names": False,
    "hasattr(_os, 'fork')": False,
}
KNOWN_NAMES = {"sys.platform": "emscripten", "os.name": "posix"}


# What means something to type checkers, but little to a running program.
TYPING_MODULES = ("typing", "typing_extensions")
TYPING = ("NamedTuple", "TypedDict", "Generic", "Protocol", "cast")


# What a type is written with, which does nothing when it is evaluated.
PLAIN = (ast.Name, ast.Attribute, ast.Constant, ast.Subscript, ast.Tuple, ast.List, ast.BinOp, ast.BitOr, ast.expr_context)


@dataclass(frozen=True)
class Options:
    """What the program looks at, and must therefore stay."""

    docstrings: bool = False
    annotations: bool = False
    dataclass_fields: bool = False
    types: bool = False  # what typing makes of classes


def parse_statements(source: str) -> list[ast.stmt]:
    return ast.parse(source).body


def place(items: list[ast.stmt], at: ast.stmt) -> list[ast.stmt]:
    """Put generated code on the line of the class it is for.

    A line and a name then still tell functions apart.
    """
    for item in items:
        for node in ast.walk(item):
            if "lineno" in node._attributes:
                node.lineno = node.end_lineno = at.lineno
                node.col_offset = node.end_col_offset = at.col_offset
    return items


# Built-in functions whose results are plain values.
MAKERS = {"bool", "bytes", "complex", "float", "frozenset", "int", "str", "tuple"}
# Annotations in a class that do not make an ordinary field.
SPECIAL = {"ClassVar", "InitVar", "KW_ONLY"}


def has_special(text: str) -> bool:
    return any(name in text for name in SPECIAL)


def last_name(node: ast.expr) -> str:
    """``field`` for ``field``, ``dataclasses.field`` and ``dataclasses.field()``."""
    if isinstance(node, ast.Call):
        node = node.func
    return ast.unparse(node).split(".")[-1]


def typing_names(tree: ast.Module, settled: Settled) -> dict[str, str]:
    """What a module calls the things in ``typing``, such as ``t.Generic`` or ``NT``."""
    names = {f"typing.{name}": name for name in TYPING} | {name: name for name in TYPING}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ("typing", "typing_extensions"):
                    names |= {f"{alias.asname or alias.name}.{name}": name for name in TYPING}
        elif isinstance(node, ast.ImportFrom) and node.module in ("typing", "typing_extensions"):
            names |= {alias.asname or alias.name: alias.name for alias in node.names if alias.name in TYPING}
    if "_GenericAlias" in settled.bound:
        return names  # ``typing`` itself
    return {name: kind for name, kind in names.items() if name.split(".")[0] not in settled.origins or settled.means(name, kind, *TYPING_MODULES)}


def own_nodes(body: list) -> Iterator[ast.AST]:
    """All nodes of a function body, without going into nested functions."""
    stack = list(body)
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (*SCOPES, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))


def docstring(node) -> list[ast.stmt]:
    """The statement with the docstring of a function, if it has one."""
    return node.body[:1] if ast.get_docstring(node, clean=False) is not None else []


def drop_docstring(node) -> None:
    if ast.get_docstring(node, clean=False) is not None:
        node.body = node.body[1:] or [ast.Pass()]


def known_value(test: ast.expr, settled: Settled) -> bool | None:
    """The outcome of a condition, or None if it depends on the running program."""
    text = ast.unparse(test)
    if text in KNOWN_CONDITIONS and all(part.id not in settled.bound or settled.is_usual(part.id) for part in ast.walk(test) if isinstance(part, ast.Name)):
        return KNOWN_CONDITIONS[text]
    if isinstance(test, (ast.Name, ast.Attribute)) and settled.is_type_checking(test):
        return False
    match test:
        case ast.Compare(left=left, ops=[op], comparators=[ast.Constant(str(other))]):
            value = KNOWN_NAMES.get(ast.unparse(left))
            if value and settled.is_usual(ast.unparse(left).split(".")[0]) and isinstance(op, (ast.Eq, ast.NotEq)):
                return (value == other) == isinstance(op, ast.Eq)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            value = known_value(operand, settled)
            return None if value is None else not value
        case ast.BoolOp(op=op, values=values):
            decisive = isinstance(op, ast.Or)
            for value in values:
                outcome = known_value(value, settled)
                # Python runs what is not known, even if a later part decides.
                if outcome is None or outcome == decisive:
                    return outcome
            return not decisive
    return None


class Settled:
    """Tells whether a name of a module always means the same."""

    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.bound: Counter[str] = Counter()
        self.shared: set[str] = set()  # names of the module itself, which all of its code sees
        self.nested: set[int] = set()  # classes and assignments inside functions
        self.top = {id(item) for item in tree.body}  # statements that are in nothing else
        self.values: dict[str, ast.AST] = {}  # the last value, or the definition, of each name
        # Where the names come from: what an import gives, or None for anything else.
        self.origins: defaultdict[str, set[str | None]] = defaultdict(set)
        self._count(tree, False, False)

    def _count(self, node: ast.AST, again: bool, inside: bool) -> None:
        """Args:
            again: whether this can run more than once in the same scope
            inside: whether this is in a function
        """
        for part in ast.iter_child_nodes(node):
            names = []
            match part:
                case ast.Name(id=name, ctx=ast.Store()):
                    names = [name]
                case ast.Name(id=name, ctx=ast.Del()):
                    names = [name, name]
                case ast.Global(names=changed) | ast.Nonlocal(names=changed):
                    names = [*changed, *changed]
                case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                    names = [(alias.asname or alias.name).split(".")[0] for alias in aliases]
                    for name, alias in zip(names, aliases, strict=True):
                        before = "." * part.level + (f"{part.module}." if part.module else "") if isinstance(part, ast.ImportFrom) else ""
                        self.origins[name].add(before + alias.name if alias.asname or before else name)
                case ast.arg(arg=name):
                    names = [name]
                case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                    names = [name, name]
                case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                    names = [name]
            self.bound.update(names * (2 if again else 1))
            match part:
                case ast.Assign(targets=[ast.Name(id=name)], value=value):
                    self.values[name] = value
                case ast.FunctionDef(name=name) | ast.ClassDef(name=name):
                    self.values[name] = part
            if not inside or isinstance(part, ast.Global):
                self.shared.update(names)
            elif isinstance(part, (ast.ClassDef, ast.Assign)):
                self.nested.add(id(part))
            if not isinstance(part, (ast.Import, ast.ImportFrom)):
                for name in names:
                    self.origins[name].add(None)
            loops = isinstance(part, (ast.For, ast.AsyncFor, ast.While, ast.comprehension))
            self._count(part, loops or (again and not isinstance(part, SCOPES)), inside or isinstance(part, SCOPES))

    def is_usual(self, name: str) -> bool:
        """Whether a name is what the standard library means by it."""
        usual = {"sys": "sys", "os": "os", "_os": "os"}
        if name == "_names":  # in os.py
            return name in self.values and ast.unparse(self.values[name]) == "sys.builtin_module_names"
        return self.origins.get(name) == {usual.get(name)}

    def is_type_checking(self, node: ast.expr) -> bool:
        """Whether this is the constant that only type checkers set, or one of the module itself."""
        if self.means(node, "TYPE_CHECKING", *TYPING_MODULES):
            return True
        if not isinstance(node, ast.Name) or node.id != "TYPE_CHECKING":
            return False
        imports = {f"{module}.TYPE_CHECKING" for module in TYPING_MODULES}
        value = self.values.get(node.id)
        return (
            self.origins.get(node.id, {""}) <= {None, *imports}
            and self.bound[node.id] == 1 + len(self.origins[node.id] & imports)
            and isinstance(value, ast.Constant)
            and value.value is False
        )

    def means(self, node: ast.expr | str, name: str, *modules: str) -> bool:
        """Whether this certainly is what a module has under that name."""
        if isinstance(node, ast.Call):
            node = node.func
        root, *rest = (node if isinstance(node, str) else ast.unparse(node)).split(".")
        found = {origin and ".".join([origin, *rest]) for origin in self.origins.get(root, ())}
        return bool(found) and found <= {f"{module}.{name}" for module in modules}

    def is_plain(self, node: ast.expr) -> bool:
        """Whether this is certainly not a descriptor, which gives another value when a class is asked for it."""
        match node:
            case ast.Constant():
                return True
            case ast.UnaryOp(operand=operand):
                return self.is_plain(operand)
            case ast.BinOp(left=left, right=right):
                return self.is_plain(left) and self.is_plain(right)
            case ast.Tuple(elts=elements):
                return all(map(self.is_plain, elements))
            case ast.Call(func=ast.Name(id=name), args=values, keywords=[]) if name in MAKERS:
                return name not in self.bound and all(map(self.is_plain, values))
            case ast.Name(id=name):
                if name not in self.bound:
                    return hasattr(builtins, name)
                value = self.values.get(name)
                if self.bound[name] != 1 or value is None:
                    return False
                if isinstance(value, (ast.FunctionDef, ast.ClassDef)):
                    return not value.decorator_list
                return self.is_plain(value)
            case ast.Attribute(value=ast.Name(id=name)):
                value = self.values.get(name)
                if self.bound[name] != 1 or not isinstance(value, ast.ClassDef):
                    return False
                return any(self.means(base, kind, "enum") for base in value.bases for kind in ("Enum", "Flag", "IntEnum", "IntFlag", "StrEnum"))
        return False

    def has_own(self, names: set[str], at: ast.stmt) -> bool:
        """Whether the code around a statement gives any of these built-in names to something else."""
        return bool(names & (self.bound.keys() if id(at) in self.nested else self.shared))

    @cached_property
    def made_special(self) -> set[str]:
        """Names for something made with a special annotation, such as ``Shared = ClassVar[int]``."""
        found = set()
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value and has_special(ast.unparse(node.value)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                found |= {part.id for target in targets for part in ast.walk(target) if isinstance(part, ast.Name)}
        return found

    def is_field(self, annotation: ast.expr) -> bool | None:
        """Whether this annotates a field, and not a variable of the class. None if it is special or not certain."""
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                annotation = ast.parse(annotation.value.strip(), mode="eval").body
            except SyntaxError:
                return None if has_special(annotation.value) else True
        node = annotation.value if isinstance(annotation, ast.Subscript) else annotation
        if not isinstance(node, (ast.Name, ast.Attribute)):
            return None if has_special(ast.unparse(annotation)) else True
        if self.means(node, "ClassVar", *TYPING_MODULES):
            return False
        root, *rest = ast.unparse(node).split(".")
        origins = self.origins.get(root, {root})
        if root in self.made_special or any(origin and ".".join([origin, *rest]).split(".")[-1] in SPECIAL for origin in origins):
            return None
        return True

    def factory(self, node: ast.expr, hidden: set[str]) -> bool:
        """Whether a method can evaluate this each time, as if that was done only once."""
        if isinstance(node, ast.Lambda):
            # It looks up its names when it is called in any case.
            own = {part.arg for part in ast.walk(node) if isinstance(part, ast.arg)}
            names = {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}
            return not (node.args.defaults or node.args.kw_defaults or hidden & (names - own))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return None not in self.origins.get(node.value.id, {None}) and self.factory(node.value, hidden)
        if not isinstance(node, ast.Name) or node.id in hidden:
            return False
        return self.bound[node.id] == (0 if hasattr(builtins, node.id) else 1)


class Simplify(ast.NodeTransformer):
    """Drop type information and docstrings, and expand generated classes."""

    def __init__(self, options: Options, typing: dict[str, str], settled: Settled, typed: Callable[[str], bool]):
        self.options = options
        self.typed = typed
        self.settled = settled
        self.typing = typing

    def bases(self, node: ast.ClassDef) -> list[str]:
        plain = [base.value if isinstance(base, ast.Subscript) else base for base in node.bases]
        return [self.typing.get(ast.unparse(base), "") for base in plain]

    def visit_FunctionDef(self, node):
        # Whether to keep this depends on who reads it: see ``settle_docstrings``.
        described = docstring(node)
        node.body = node.body[len(described) :]
        self.generic_visit(node)
        node.body = described + node.body
        # ``@show.register`` takes the type from the function.
        typed = any(isinstance(item, ast.Attribute) and item.attr == "register" for item in node.decorator_list)
        if not self.options.annotations and not typed:
            node.returns = None
            for argument in ast.walk(node.args):
                if isinstance(argument, ast.arg):
                    argument.annotation = None
        # Signatures written only for type checkers.
        if not self.options.types and any(self.settled.means(item, "overload", *TYPING_MODULES) for item in node.decorator_list):
            return None
        node.decorator_list = [
            item for item in node.decorator_list if not self.settled.means(item, "entry", "wasm_pyshake", "wasm_pyshake.entry")
        ]
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        typed = self.typed(node.name)
        for item in node.body if typed and self.options.types else []:
            if isinstance(item, ast.AnnAssign):
                item.needed = True
        if typed and not self.options.types:
            kind = "{}.__class__" if "dict" in self.settled.bound else "dict"
            return place(parse_statements(f"{node.name} = {kind}"), node)[0]
        # ``isinstance`` looks at what such a protocol and its bases have.
        checked = "Protocol" in self.bases(node) and (self.options.types or is_checked(node))
        for item in node.body if checked else []:
            if isinstance(item, ast.AnnAssign):
                item.needed = True
        if not self.options.annotations:
            expand_dataclass(node, self.options, self.settled)
            expand_named_tuple(node, self.bases(node), self.settled, self.options)
        self.generic_visit(node)
        if not self.options.annotations and not checked and not self.options.types:
            drop_type_bases(node, self.bases(node), self.settled)
        if not self.options.docstrings:
            drop_docstring(node)
        node.body = node.body or [ast.Pass()]
        return node

    def visit_Assign(self, node):
        self.generic_visit(node)
        return expand_namedtuple_call(node, self.settled, self.options) or node

    def visit_AnnAssign(self, node):
        self.generic_visit(node)
        if self.options.annotations or getattr(node, "needed", False):
            return node
        if node.value is not None:
            return ast.copy_location(ast.Assign([node.target], node.value), node)
        # Python still evaluates what the target is a part of.
        parts = [getattr(node.target, "value", None), *places_in(getattr(node.target, "slice", None))]
        return place([ast.Expr(part) for part in parts if part and not isinstance(part, (ast.Name, ast.Constant))], node)

    def visit_If(self, node):
        value = known_value(node.test, self.settled)
        if value is None:
            self.generic_visit(node)
            return node
        node.body = node.body if value else node.orelse
        node.orelse = []
        if not node.body:
            return None
        node.test = ast.Constant(True)  # The compiler drops the test.
        self.generic_visit(node)
        return node

    def visit_IfExp(self, node):
        value = known_value(node.test, self.settled)
        if value is not None:
            return self.visit(node.body if value else node.orelse)
        self.generic_visit(node)
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        if self.typing.get(ast.unparse(node.func)) != "cast" or len(node.args) != 2 or node.keywords:
            return node
        if any(isinstance(value, ast.Starred) for value in node.args):
            return node
        kind, value = node.args
        if all(isinstance(part, PLAIN) for part in ast.walk(kind)):
            return value
        # Something in the type does something, so evaluate both in the same order.
        return place([ast.Subscript(ast.Tuple([kind, value], ast.Load()), ast.Constant(1), ast.Load())], node)[0]

    def visit_Expr(self, node):
        self.generic_visit(node)
        if isinstance(node.value, ast.Constant) and not self.options.docstrings:
            return None
        return node


def places_in(index: ast.expr | None) -> list[ast.expr | None]:
    """What Python evaluates for ``x[index]``."""
    if isinstance(index, ast.Tuple):
        return [part for item in index.elts for part in places_in(item)]
    return [index.lower, index.upper, index.step] if isinstance(index, ast.Slice) else [index]


def is_checked(node: ast.ClassDef) -> bool:
    return any(last_name(item) == "runtime_checkable" for item in node.decorator_list)


def drop_type_bases(node: ast.ClassDef, names: list[str], settled: Settled) -> None:
    """Remove ``Generic`` and ``Protocol``, which only mean something to type checkers."""
    if node.name == "Protocol":
        return  # In ``typing`` itself, which looks for this base.
    kept, subscripted, others = [], False, False
    for base, name in zip(node.bases, names, strict=True):
        if name in ("Generic", "Protocol"):
            subscripted |= isinstance(base, ast.Subscript)
            others |= bool(kept)  # Python asks these first.
        else:
            kept.append(base)
    if others and settled.has_own({"getattr", "super"}, node):
        return
    if len(kept) < len(node.bases):
        node.bases = kept
        own = {part.name for part in own_nodes(node.body) if isinstance(part, FUNCTIONS)}
        own |= {part.id for part in own_nodes(node.body) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)}
        if subscripted and "__class_getitem__" not in own:  # ``Box[int]()`` must still work.
            inherited = "getattr(super(), '__class_getitem__', lambda item: cls)(item)"
            # Python makes this a class method.
            method = f"def __class_getitem__(cls, item): return {inherited if others else 'cls'}"
            node.body += place(parse_statements(method), node)


def class_fields(node: ast.ClassDef, settled: Settled) -> list[tuple[str, ast.expr | None]] | None:
    """Names and defaults of annotated fields, or None if there is a special one."""
    fields = []
    for item in node.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            ordinary = settled.is_field(item.annotation)
            if ordinary is None:
                return None
            if ordinary:
                fields.append((item.target.id, item.value))
    return fields


def without_fields(node: ast.ClassDef, fields, defaults: dict[str, ast.stmt] = {}) -> list[ast.stmt]:
    """The body of a class, with ``defaults`` in the places of the fields."""
    names = {name for name, _ in fields}
    body = []
    for item in node.body:
        name = ast.unparse(item.target) if isinstance(item, ast.AnnAssign) else None
        if name not in names:
            body.append(item)
        elif name in defaults:
            body += place([defaults[name]], item)
    return body


def expand_dataclass(node: ast.ClassDef, options: Options, settled: Settled) -> None:
    """Write out the methods that ``@dataclass`` would make."""
    call = next((d for d in node.decorator_list if settled.means(d, "dataclass", "dataclasses")), None)
    if call is None:
        return
    fields = class_fields(node, settled)
    methods = None
    arguments = call.args + call.keywords if isinstance(call, ast.Call) else []
    frozen = [ast.unparse(item) for item in arguments] == ["frozen=True"]
    # Decorators below this one run first, and can change what it sees. And it makes a docstring.
    alone = node.decorator_list[-1] is call and (not options.docstrings or ast.get_docstring(node, clean=False) is not None)
    if fields is not None and alone and not options.dataclass_fields and not node.bases and not node.keywords:
        if not arguments or frozen:
            methods = dataclass_methods(node, fields, frozen, settled)
    if methods is None:
        for item in node.body:
            if isinstance(item, ast.AnnAssign):
                item.needed = True
        return
    # Defaults stay readable on the class, except those made by a factory.
    defaults = {
        name: ast.Assign([ast.Name(name, ast.Store())], value)
        for name, value in fields
        if value is not None and not (isinstance(value, ast.Call) and last_name(value) == "field")
    }
    for item in methods:
        # A measurement may have seen the one that ``dataclasses`` makes instead.
        item.stays = getattr(item, "name", "") == "__init__"
    node.body = [*without_fields(node, fields, defaults), *place(methods, node)]
    node.decorator_list.remove(call)


def dataclass_methods(node, fields, frozen: bool, settled: Settled) -> list[ast.stmt] | None:
    names = {name for name, _ in fields}
    # The constructor has these names, and the body of the class evaluates ``set``. And Python
    # changes names with two underscores.
    if names & {"self", "super", "object", "set"} or any(name.startswith("__") for name in names):
        return None
    given = [value is not None for _, value in fields]
    if given != sorted(given):
        return None  # Python refuses a field without a default after one that has it.
    if settled.has_own({"NotImplemented", "hash", "id", "object", "set", "super", "type"}, node):
        return None
    parameters, assignments = ["self"], []
    # A method cannot see what the body of its class sets, and its parameters hide other names.
    hidden = {"self", "super"} | {
        part.id for part in own_nodes(node.body) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)
    }
    hidden |= {name for name, _ in fields} | {item.name for item in node.body if isinstance(item, (*FUNCTIONS, ast.ClassDef))}
    for name, value in fields:
        if isinstance(value, ast.Call) and last_name(value) == "field":
            if [keyword.arg for keyword in value.keywords] != ["default_factory"]:
                return None
            if not settled.means(value, "field", "dataclasses") or not settled.factory(value.keywords[0].value, hidden):
                return None
            # Nobody passes the built-in ``super`` itself, so it means "not given".
            parameters.append(f"{name}=super")
            factory = ast.unparse(value.keywords[0].value)
            assignments.append((name, f"({factory})() if {name} is super else {name}"))
        elif value is not None:
            if not settled.is_plain(value):
                return None
            parameters.append(f"{name}={name}")
            assignments.append((name, name))
        else:
            parameters.append(name)
            assignments.append((name, name))
    present = {item.name for item in node.body if isinstance(item, FUNCTIONS)}
    present |= {
        ast.unparse(target)
        for item in node.body
        if isinstance(item, ast.Assign)
        for target in item.targets
    }
    if present & {"__init__", "__setattr__", "__delattr__", "__hash__", "__match_args__"}:
        return None
    store = "object.__setattr__(self, {0!r}, {1})" if frozen else "self.{0} = {1}"
    lines = [store.format(name, text) for name, text in assignments]
    if "__post_init__" in present:
        lines.append("self.__post_init__()")
    names = [name for name, _ in fields]
    shown = ", ".join(f"{name}={{self.{name}!r}}" for name in names)
    same = " and ".join(f"self.{name} == other.{name}" for name in names) or "True"
    values = "".join(f"self.{name}, " for name in names)
    source = (
        f"def __init__({', '.join(parameters)}):\n    " + "\n    ".join(lines or ["pass"]) + "\n"
        # An object can contain itself.
        "def __repr__(self, _running=set()):\n"
        "    if id(self) in _running:\n        return \"...\"\n"
        "    _running.add(id(self))\n"
        "    try:\n"
        f"        return f\"{{self.__class__.__qualname__}}({shown})\"\n"
        "    finally:\n        _running.discard(id(self))\n"
        "def __eq__(self, other):\n"
        "    if self is other:\n        return True\n"
        "    if other.__class__ is self.__class__:\n"
        f"        return {same}\n"
        "    return NotImplemented\n"
        f"__match_args__ = {tuple(names)!r}\n"
    )
    if frozen:
        source += f"def __hash__(self):\n    return hash(({values}))\n"
        for method, extra, verb in [
            ("__setattr__", ", value", "assign to"),
            ("__delattr__", "", "delete"),
        ]:
            source += (
                f"def {method}(self, name{extra}):\n"
                f"    if type(self) is __class__ or name in {tuple(names)!r}:\n"
                "        from dataclasses import FrozenInstanceError\n"
                f"        raise FrozenInstanceError(f\"cannot {verb} field {{name!r}}\")\n"
                f"    super().{method}(name{extra})\n"
            )
    elif "__eq__" not in present:
        source += "__hash__ = None\n"
    return [item for item in parse_statements(source) if getattr(item, "name", "") not in present]


def describes(node: ast.ClassDef, options: Options) -> str | None:
    """The name for the docstring of a named tuple, if the program looks at those and it has no other."""
    return node.name if options.docstrings and ast.get_docstring(node, clean=False) is None else None


def named_tuple_methods(fields, described: str | None) -> list[ast.stmt]:
    """Args:
        described: the name for the docstrings that Python makes, if they are needed
    """
    names = [field for field, _ in fields]
    parameters = "".join(
        f", {field}={field}" if value is not None else f", {field}" for field, value in fields
    )
    shown = ", ".join(f"{field}=%r" for field in names)
    values = "".join(f"{field}, " for field in names)
    count = len(names)
    defaults = ", ".join(f"{field!r}: {field}" for field, value in fields if value is not None)
    source = f"""
__slots__ = ()
_fields = __match_args__ = {tuple(names)!r}
_field_defaults = {{{defaults}}}
def __new__(_cls{parameters}):
    return tuple.__new__(_cls, ({values}))
@classmethod
def _make(cls, iterable):
    result = tuple.__new__(cls, iterable)
    if len(result) != {count}:
        raise TypeError(f"Expected {count} arguments, got {{len(result)}}")
    return result
def _replace(self, /, **kwds):
    result = self._make(map(kwds.pop, {tuple(names)!r}, self))
    if kwds:
        raise TypeError(f"Got unexpected field names: {{list(kwds)!r}}")
    return result
__replace__ = _replace
def __repr__(self):
    return self.__class__.__name__ + {f"({shown})"!r} % self
def _asdict(self):
    return dict(zip(self._fields, self))
def __getnewargs__(self):
    return tuple(self)
from _collections import _tuplegetter
"""
    # Defaults become accessors only after everything has read them.
    text = "'Alias for field number {}'" if described else "None"
    source += "".join(f"{field} = _tuplegetter({i}, {text.format(i)})\n" for i, field in enumerate(names))
    if described:
        source += f"__doc__ = {f'{described}({", ".join(names)})'!r}\n"
    return parse_statements(source)


def can_write_tuple(names: list[str], at: ast.stmt, settled: Settled) -> bool:
    """Whether the methods work with these fields, and here. Python does not allow some names."""
    used = {"TypeError", "classmethod", "dict", "len", "list", "map", "tuple", "zip"}
    allowed = all(name.isidentifier() and not iskeyword(name) and not name.startswith("_") for name in names)
    return allowed and len(set(names)) == len(names) and not used & set(names) and not settled.has_own(used, at)


def expand_named_tuple(node: ast.ClassDef, names: list[str], settled: Settled, options: Options) -> None:
    if "NamedTuple" not in names:
        return
    fields = class_fields(node, settled) if set(names) <= {"NamedTuple", "Generic"} else None
    if fields and not can_write_tuple([name for name, _ in fields], node, settled):
        fields = None
    if fields is None:  # ``typing`` does it when the program runs, and looks at these.
        for item in node.body:
            if isinstance(item, ast.AnnAssign):
                item.needed = True
        return
    defaults = {name: ast.Assign([ast.Name(name, ast.Store())], value) for name, value in fields if value}
    own = [item for item in without_fields(node, fields, defaults) if not isinstance(item, ast.Pass)]
    present = {item.name for item in own if isinstance(item, FUNCTIONS)}
    present |= {part.id for part in own_nodes(own) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)}
    made = [
        item
        for item in named_tuple_methods(fields, describes(node, options))
        if getattr(item, "name", "") not in present
    ]
    node.bases[names.index("NamedTuple")] = ast.Name("tuple", ast.Load())
    node.body = [*own, *place(made, node)]  # The methods have the defaults, so they come last.


def expand_namedtuple_call(node: ast.Assign, settled: Settled, options: Options) -> ast.ClassDef | None:
    call = node.value
    if not (
        isinstance(call, ast.Call)
        and settled.means(call, "namedtuple", "collections")
        and len(call.args) == 2
        and not call.keywords
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    ):
        return None
    try:
        title, names = map(ast.literal_eval, call.args)
    except ValueError:
        return None  # Not a plain list of names.
    names = names.replace(",", " ").split() if isinstance(names, str) else list(names)
    if title != node.targets[0].id or not can_write_tuple(names, node, settled):
        return None
    made = parse_statements(f"class {title}(tuple):\n    pass")[0]
    made.body = named_tuple_methods([(name, None) for name in names], options.docstrings and title)
    if id(node) not in settled.top:  # A class would have the name of what it is in too.
        made.body += parse_statements(f"__qualname__ = {title!r}")
    return place([made], node)[0]


class CompilePatterns(ast.NodeTransformer):
    """Compile the regular expressions now, so the program needs no ``re`` module.

    ``re.sub("a+", x, y)`` becomes ``_pattern_0.sub(x, y)``.
    """

    METHODS = {
        "compile": 0, "match": 1, "fullmatch": 1, "search": 1, "findall": 1, "finditer": 1,
        "split": 2, "sub": 3, "subn": 3,
    }  # fmt: skip

    def __init__(self):
        self.patterns: list[ast.stmt] = []
        self.names: dict[tuple[type, str | bytes], str] = {}  # of the patterns so far
        self.taken: set[str] = set()  # all names in the module

    def _new_name(self, start: str) -> str:
        name = next(name for i in count() if (name := f"{start}_{i}") not in self.taken)
        self.taken.add(name)
        return name

    def visit_Call(self, node):
        self.generic_visit(node)
        match node:
            case ast.Call(
                func=ast.Attribute(value=ast.Name("re"), attr=method),
                args=[ast.Constant(str() | bytes() as pattern), *rest],
            ) if method in self.METHODS and len(rest) <= self.METHODS[method]:
                pass
            case _:
                return node
        if any(keyword.arg in (None, "flags", "pattern") for keyword in node.keywords):
            return node
        if any(isinstance(value, ast.Starred) for value in rest):
            return node  # There can be flags in it.
        try:
            code = compile_pattern(pattern)
        except re.PatternError:
            return node
        # Compiling the same again gives the same object.
        name = self.names.get((type(pattern), pattern))
        if not name:
            name = self.names[type(pattern), pattern] = self._new_name("_pattern")
            self.patterns += parse_statements(f"{name} = {self.maker}({code})")
        if method == "compile":
            return ast.copy_location(ast.Name(name, ast.Load()), node)
        attribute = ast.Attribute(ast.Name(name, ast.Load()), method, ast.Load())
        return ast.copy_location(ast.Call(attribute, rest, node.keywords), node)

    def apply(self, tree: ast.Module) -> None:
        places = [i for i, item in enumerate(tree.body) if ast.unparse(item) == "import re"]
        settled = Settled(tree)
        if not places or settled.origins["re"] != {"re"}:
            return  # ``re`` could be something else here.
        self.taken = settled.bound.keys() | {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.maker = self._new_name("_sre_compile")
        self.visit(tree)
        if self.patterns:
            imports = parse_statements(f"from _sre import compile as {self.maker}")
            tree.body[places[0] : places[0]] = imports + self.patterns


def compile_pattern(pattern: str | bytes) -> str:
    """The arguments that rebuild a pattern, as source text for a 32-bit runtime."""
    modules = (re._constants, re._parser, re._compiler)
    limit = re._constants.MAXREPEAT
    small = re._constants._NamedIntConstant(2**31 - 1, "MAXREPEAT")
    try:
        for module in modules:
            module.MAXREPEAT = small
        parsed = re._parser.parse(pattern, 0)
        code = [int(item) for item in re._compiler._code(parsed, 0)]
    finally:
        for module in modules:
            module.MAXREPEAT = limit
    names = parsed.state.groupdict
    index = [None] * parsed.state.groups
    for name, number in names.items():
        index[number] = name
    flags = int(parsed.state.flags)
    return f"{pattern!r}, {flags}, {code}, {parsed.state.groups - 1}, {names}, {tuple(index)}"


@cache
def classes_of(source: str) -> tuple[Settled, dict[str, list[str]]]:
    """Where the names of a module come from, and the bases of its classes."""
    tree = ast.parse(source)
    return Settled(tree), {
        # ``Generic[T]`` can be next to a typed dictionary, and ``Base[int]`` is one.
        node.name: [
            ast.unparse(base.value if isinstance(base, ast.Subscript) else base)
            for base in node.bases
            if not (isinstance(base, ast.Subscript) and last_name(base.value) == "Generic")
        ]
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }


class TypedDictionaries:
    """Finds the classes that are typed dictionaries, whose bases can be in other modules.

    All of them become ``dict``, so a class with such a base must be known for what it is.
    """

    def __init__(self, sources: Mapping[str, str], packages: Set[str]):
        self.sources = sources
        self.packages = packages
        self.known: dict[tuple[str, str], bool] = {}

    def has(self, module: str, name: str) -> bool:
        """Whether a module has one under this name, which can have dots."""
        if module in TYPING_MODULES:
            return name == "TypedDict"
        key = (module, name)
        if key not in self.known:
            self.known[key] = False  # A name can depend on itself.
            self.known[key] = module in self.sources and self._find(module, name)
        return self.known[key]

    def _find(self, module: str, name: str) -> bool:
        settled, classes = classes_of(self.sources[module])
        root, _, rest = name.partition(".")
        origins = settled.origins.get(root)
        if not origins:
            # Such as ``module.*``, or ``.*`` for the package.
            stars = [star[:-1] for star in settled.origins.get("*", ()) if star]
            return any(self.has(self._absolute(module, star if star.strip(".") == "" else star[:-1]), name) for star in stars)
        if origins == {None}:
            bases = classes.get(name, [])
            return settled.bound[name] == 1 and bool(bases) and all(self.has(module, base) for base in bases)
        return all(origin and self._from(self._absolute(module, origin), rest) for origin in origins)

    def _from(self, origin: str, rest: str) -> bool:
        """The same for the full name that an import gives, and the names after it."""
        owner, _, name = f"{origin}.{rest}".strip(".").rpartition(".")
        # ``from package import module`` looks the same as an import of a name.
        return self.has(owner, name)

    def _absolute(self, module: str, name: str) -> str:
        level = len(name) - len(name.lstrip("."))
        if not level:
            return name
        parts = module.split(".")
        parts = parts[: len(parts) - level + (module in self.packages)]
        return ".".join([*parts, name[level:]] if name[level:] else parts)


def simplify(source: str, options: Options, typed: Callable[[str], bool] | None = None) -> ast.Module:
    """Args:
        typed: whether a class of this module is a typed dictionary
    """
    tree = ast.parse(source)
    settled = Settled(tree)
    typed = typed or partial(TypedDictionaries({"": source}, set()).has, "")
    tree = Simplify(options, typing_names(tree, settled), settled, typed).visit(tree)
    if not options.docstrings and ast.get_docstring(tree, clean=False) is not None:
        tree.body = tree.body[1:]
    for node in ast.walk(tree):
        if getattr(node, "body", None) == [] and node is not tree:
            node.body = [ast.Pass()]
    CompilePatterns().apply(tree)
    return ast.fix_missing_locations(tree)
