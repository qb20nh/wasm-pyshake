"""Remove the Python code that a program can never run.

Starts from the entry function and follows every reference. A module-level name
is kept when reachable code refers to it. A method is kept when its class is kept
and reachable code uses an attribute (or a string) with its name, whatever the
object, because the type of an object is not known here. Names that are put
together at run time cannot be seen this way. They are in ``Shaken.removed``, so
that the running program can notice when it asks for one.
"""

from __future__ import annotations

import ast
import builtins
import gc
import importlib
import pickle
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Set
from dataclasses import dataclass, field
from functools import cache, cached_property, partial, wraps

from wasm_pyshake.simplify import (
    FUNCTIONS,
    SCOPES,
    Options,
    TypedDictionaries,
    last_name,
    own_nodes,
    parse_statements,
    place,
    simplify,
    docstring,
)

# The start of importlib, which the interpreter holds itself.
IMPORTLIB = "_frozen_importlib"
# Functions that C code calls by name.
START_UP = [
    (IMPORTLIB, name)
    for name in ("_install", "_find_and_load", "_handle_fromlist", "_lock_unlock_module")
]
# Modules that others register under a second name.
MODULE_ALIASES = {"collections.abc": "_collections_abc", "os.path": "posixpath"}
# Ways to find names that a program does not write down.
REFLECTION = {"vars", "dir", "globals", "locals"}
# Functions of ``dataclasses`` that read more than an expanded class has.
FIELD_READERS = {"fields", "asdict", "astuple", "replace", "is_dataclass"}
# What a call to a function that was left out does. main.c defines it.
LEFT_OUT = "__left_out__"
# What is in the place of a docstring that was left out.
LEFT_OUT_DOCSTRING = "\0"
# Makes objects that stand for such functions, which take less room.
STAND_INS = "__stand_ins__"
# A function: its module, its name without the class, and its first line. The
# compiler merges equal functions of a module, so it can give a wrong class.
Function = tuple[str, str, int]
# A line that ran: its module and number.
Line = tuple[str, int]
# What looks at the things that typing makes of classes and functions.
TYPE_READERS = {
    "TypedDict", "__args__", "__orig_bases__", "__origin__", "__parameters__", "clear_overloads", "get_args", "get_origin",
    "get_original_bases", "get_overloads", "get_protocol_members", "is_protocol", "is_typeddict", "runtime_checkable",
}  # fmt: skip
ANNOTATION_READERS = {"get_type_hints", "get_annotations", "signature", "Signature"}


@dataclass
class Shaken:
    modules: dict[str, ast.Module]
    packages: set[str]
    c_modules: set[str]
    removed: set[str]
    reflection: list[str]
    reasons: dict[str, str]  # what first needed each module


@dataclass
class Module:
    name: str
    is_package: bool
    tree: ast.Module
    # The statements that define each module-level name.
    scope: dict[str, list[ast.stmt]] = field(default_factory=partial(defaultdict, list))
    always: list[ast.stmt] = field(default_factory=list)
    stars: list[str] = field(default_factory=list)
    # Functions and classes with decorators or bases, which can register them somewhere.
    decorated: list[ast.stmt] = field(default_factory=list)


def is_standard(module: str) -> bool:
    return module.split(".")[0] in sys.stdlib_module_names or module == IMPORTLIB


# A long sum in Python code is as deep as it is long.
DEPTH = 50_000


def for_large_trees(function):
    """Millions of small objects are made and all stay, so looking for unused ones only takes
    time. And some of them are deep inside each other."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        collects, depth = gc.isenabled(), sys.getrecursionlimit()
        gc.disable()
        sys.setrecursionlimit(max(DEPTH, depth))
        try:
            return function(*args, **kwargs)
        finally:
            sys.setrecursionlimit(depth)
            if collects:
                gc.enable()

    return wrapped


@for_large_trees
def shake(
    roots: list[tuple[str, str]],
    sources: dict[str, str],
    packages: set[str],
    c_modules: dict[str, set[str] | None],
    c_names: Set[str] = frozenset(),
    names: Set[str] = frozenset(),
    ran: Set[Function] | None = None,
    lines: Set[Line] = frozenset(),
    named: bool = False,
    docs: Set[Function] = frozenset(),
    looked_at: Set[Function] = frozenset(),
) -> Shaken:
    """Keep what ``roots`` need: pairs of a module and a name, or an empty name for
    the module alone.

    Args:
        sources: Python source by module name
        packages: names of the modules that are packages
        c_modules: names defined by each module built into the interpreter,
            or None if they are not known
        c_names: names and modules that C code looks up by itself
        names: names that the program puts together while it runs. Everything with
            such a name stays
        ran: if given, all other functions lose their bodies
        lines: the lines that ran. Branches without any lose their bodies too
        named: whether what is left of them has their name
        docs: functions whose docstring the program reads
        looked_at: functions whose attributes it uses, so that nothing can stand for them
    """
    options = Options()
    while True:
        shaker = Shaker(sources, packages, c_modules, options, ran, lines, named, docs, looked_at)
        shaker.names = names
        for name in names:
            shaker.use_attribute(name)
            shaker.pass_module(name)
        for name in c_names:
            shaker.use_attribute(name)
            shaker.pass_module(name)
        shaker.run([*roots, *START_UP])
        needed = shaker.options_needed()
        if needed == options:
            return shaker.outcome()
        # The program looks at something that was left out: start again with it.
        options = Options(
            needed.docstrings or options.docstrings,
            needed.annotations or options.annotations,
            needed.dataclass_fields or options.dataclass_fields,
            needed.types or options.types,
        )
        if options == shaker.modules.options:
            return shaker.outcome()


# The last form of each module, as bytes because shaking changes it.
_ready: dict[tuple, tuple] = {}


class Modules(dict[str, Module]):
    """Modules by name, parsed when first used."""

    def __init__(self, sources, packages, c_modules, options: Options, ran, lines, named, docs, looked_at):
        super().__init__()
        self.sources = sources
        self.packages = packages
        self.typed = TypedDictionaries(sources, packages)
        self.c_modules = c_modules
        self.options = options
        self.ran = ran
        self.lines = lines
        self.named = named
        self.docs = docs
        self.looked_at = looked_at

    def __contains__(self, name: object) -> bool:
        return name in self.sources

    def get(self, name, default=None):
        return self[name] if name in self else default

    def __missing__(self, name: str) -> Module:
        # A build shakes the same code many times, and little changes in between.
        kind = (name, self.options, self.named, self.ran is None)
        key = self.parts.get(name)
        ready, *made_from = _ready.get(kind, (None, None, None, None))
        if ready and made_from[0] is self.sources and made_from[1] is self.c_modules and made_from[2] == key:
            module = self[name] = pickle.loads(ready)
            return module
        module = self[name] = self._make(name)
        _ready[kind] = (pickle.dumps(module, 5), self.sources, self.c_modules, key)
        return module

    @cached_property
    def parts(self) -> dict[str, tuple[set, ...]]:
        """What is known about the functions of each module."""
        parts = defaultdict(lambda: (set(), set(), set(), set()))
        for number, known in enumerate((self.ran or (), self.lines, self.docs, self.looked_at)):
            for item in known:
                parts[item[0]][number].add(item)
        return dict(parts)

    def _make(self, name: str) -> Module:
        tree = simplify(self.sources[name], self.options, partial(self.typed.has, name))
        resolve_c_modules(tree, self.c_modules, self.sources, is_standard(name))
        if not (self.ran is None and self.options.docstrings):
            settle_docstrings(tree, name, self.docs)
        if self.ran is not None and name != IMPORTLIB:
            ast.fix_missing_locations(tree)
            empty_unused(tree, name, self.ran, self.lines, self.named, self.looked_at)
        module = Module(name, name in self.packages, split_imports(tree))
        index(module, module.tree.body)
        if not is_standard(name):
            module.always += imports_for_effect(module, self.sources[name])
            if module.is_package:
                module.always += own_c_modules(module, self.c_modules)
        return module


def first_line(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """The line that Python gives to a function."""
    return min([node.lineno, *(item.lineno for item in node.decorator_list)])


def settle_docstrings(tree: ast.Module, module: str, docs: Set[Function]) -> None:
    """Replace each docstring that nobody reads by a mark. main.c stops if one is read."""
    for node in ast.walk(tree):
        if isinstance(node, FUNCTIONS) and (module, node.name, first_line(node)) not in docs:
            for item in docstring(node):
                item.value = ast.copy_location(ast.Constant(LEFT_OUT_DOCSTRING), item.value)


def empty_unused(
    tree: ast.Module, module: str, ran: Set[Function], lines: Set[Line], named: bool, looked_at: Set[Function]
) -> None:
    """Take out the body of every function and branch that did not run."""
    functions = [node for node in ast.walk(tree) if isinstance(node, FUNCTIONS)]
    touched = names_touched(tree)
    for node in functions:
        line = first_line(node)
        # Making a generator or a coroutine does not count as running it.
        starts_later = isinstance(node, ast.AsyncFunctionDef) or any(
            isinstance(item, (ast.Yield, ast.YieldFrom)) for item in own_nodes(node.body)
        )
        stays = starts_later or getattr(node, "stays", False)
        if (module, node.name, line) not in ran and not stays:
            node.body = [*docstring(node), left_out(node, module, node.name, line, named)]
            seen = node.name in touched or (module, node.name, line) in looked_at
            if not node.decorator_list and not seen and not any(map(may_have_effects, defaults_of(node))):
                node.gone = f"{module}\t{node.name}\t{line}".encode() if named else True
        elif any((module, item.lineno) in lines for item in node.body):
            empty_branches(node, module, lines, named)


def defaults_of(node: ast.AST) -> list[ast.expr]:
    """What Python evaluates for its parameters when it makes a function."""
    return [value for value in [*node.args.defaults, *node.args.kw_defaults] if value]


def run_by_definition(item: ast.stmt) -> list[ast.AST]:
    """What a module-level definition runs, besides its decorators."""
    if isinstance(item, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        return [item.value] if item.value else []
    if isinstance(item, FUNCTIONS):
        return defaults_of(item)
    if isinstance(item, ast.ClassDef):
        return [part for member in item.body for part in ([member] if not isinstance(member, (*FUNCTIONS, ast.ClassDef)) else run_by_definition(member))]
    return []


def names_touched(tree: ast.Module) -> set[str]:
    """Names of what a module looks into while it loads.

    Such as ``f.__doc__ = ...`` and ``staticmethod(f)``. Nothing can stand for that.
    """
    names = set()
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, SCOPES):
            # Only these run when a function is made.
            stack += getattr(node, "decorator_list", [])
            stack += defaults_of(node)
            continue
        found = [node.value] if isinstance(node, ast.Attribute) else node.args if isinstance(node, ast.Call) else []
        names |= {item.id for item in found if isinstance(item, ast.Name)}
        stack += ast.iter_child_nodes(node)
    return names


def left_out(at: ast.stmt, module: str, name: str, line: int, named: bool) -> ast.stmt:
    text = repr(f"{module}\t{name}\t{line}".encode()) if named else ""
    return place(parse_statements(f"{LEFT_OUT}({text})"), at)[0]


# These make a whole function behave in another way, wherever they are in it.
CHANGE_FUNCTION = (ast.Yield, ast.YieldFrom, ast.Await, ast.Global, ast.Nonlocal)


def empty_branches(function, module: str, lines: Set[Line], named: bool) -> None:
    """Take out the branches of a function whose lines did not run."""
    for node in own_nodes(function.body):
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            continue
        header = node.pattern.lineno if isinstance(node, ast.match_case) else getattr(node, "lineno", 0)
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)
            if not isinstance(block, list) or not block:
                continue
            spans = {n for item in block for n in range(item.lineno, item.end_lineno + 1)}
            # On the line of its header, a branch cannot be told apart.
            if header in spans or any((module, n) in lines for n in spans):
                continue
            inside = list(own_nodes(block))
            if all(isinstance(item, (ast.Pass, ast.Break, ast.Continue)) for item in block) or any(
                isinstance(item, CHANGE_FUNCTION) for item in inside
            ):
                continue
            own = names_bound(inside)
            block[:] = [left_out(block[0], module, function.name, block[0].lineno, named)]
            # A name that a function sets anywhere is its own everywhere in it.
            if lost := own - names_bound(own_nodes(function.body)):
                keep = parse_statements(f"if 0: {' = '.join(sorted(lost))} = 0")
                block += place(keep, block[0])


COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def outside_comprehensions(body: list) -> list[ast.AST]:
    """The nodes of a function, without the targets of comprehensions, which have a scope of their own."""
    nodes = list(own_nodes(body))
    targets = {id(part) for node in nodes if isinstance(node, ast.comprehension) for part in ast.walk(node.target)}
    return [node for node in nodes if id(node) not in targets]


def names_bound(nodes: Iterable[ast.AST]) -> set[str]:
    """The names that these parts of a function set."""
    names = set()
    for node in nodes:
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                names.add(name)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.add(node.name)
            case ast.ExceptHandler(name=str(name)) | ast.MatchStar(name=str(name)):
                names.add(name)
            case ast.MatchAs(name=str(name)) | ast.MatchMapping(rest=str(name)):
                names.add(name)
            case ast.Import() | ast.ImportFrom():
                names |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
    return names - {"*"}


def imports_for_effect(module: Module, source: str) -> list[ast.stmt]:
    """Imports of names that the module never mentions: only running them matters."""
    mentioned = {node.id for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name)}
    mentioned |= {
        node.value
        for item in module.scope.get("__all__", [])
        for node in ast.walk(item)
        if isinstance(node, ast.Constant)
    }
    # A package offers the names that it imports to others.
    return [
        item
        for name, items in module.scope.items()
        for item in items
        if isinstance(item, ast.Import if module.is_package else (ast.Import, ast.ImportFrom))
        and name not in mentioned
    ]


def own_c_modules(module: Module, c_modules: Set[str]) -> list[ast.stmt]:
    """Imports of C modules by the package that they belong to.

    Such modules can import each other in a circle, and then only work in this order.
    """
    own = {name for name in c_modules if name.startswith(f"{module.name}.")}
    return [
        item
        for items in module.scope.values()
        for item in items
        if isinstance(item, ast.ImportFrom)
        and own & {base := absolute_name(module, item), f"{base}.{item.names[0].name}"}
    ]


@cache
def c_members(c_modules: Set[str]) -> set[str]:
    """Names of the members of all types that are written in C.

    Without a method that replaces such a member, a lookup would not fail, but find
    the member of the C type. Nothing would tell that the method was left out.
    """
    names = set()
    for module in ["builtins", *sorted(c_modules)]:
        try:
            values = vars(importlib.import_module(module)).values()
        except ImportError:
            continue
        names.update(*(dir(value) for value in values if isinstance(value, type)))
    return names


def describes_inputs(item: ast.Import | ast.ImportFrom) -> bool:
    """Whether this import is only for the build, which has no such module."""
    name = item.module if isinstance(item, ast.ImportFrom) else item.names[0].name
    return (name or "").split(".")[0] in ("hypothesis", "wasm_pyshake")


def looks_through_class(node: ast.AST) -> bool:
    """Such as ``vars(cls)``, ``cls.__dict__`` or ``dir(x)``.

    What ``self`` has in its own dictionary are not methods.
    """
    match node:
        case ast.Attribute(value=value, attr="__dict__") | ast.Call(func=ast.Name(id="vars"), args=[value]):
            return not (isinstance(value, ast.Name) and value.id == "self")
        case ast.Call(func=ast.Name(id="dir"), args=[_]):
            return True
        case ast.Attribute(attr="getmembers") | ast.Name(id="getmembers") | ast.Attribute(attr="getmembers_static"):
            return True
    return False


def is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def bound_names(target: ast.expr) -> list[str] | None:
    """Names bound by an assignment target, or None if it changes an object."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        groups = [bound_names(item) for item in target.elts]
        return None if None in groups else [name for group in groups for name in group]
    return None


def subject(item: ast.stmt) -> str | None:
    """The name that a statement such as ``del X`` or ``X.register(Y)`` is about.

    It matters only if the name itself is kept.
    """
    match item:
        case ast.Delete(targets=[ast.Name(id=name)]):
            return name
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="register"))):
            return name
    return None


# Methods that put something into an object.
FILLS = {"add", "append", "appendleft", "extend", "insert", "register", "setdefault", "update", "__setitem__", "__setattr__"}


def registries(definition: ast.stmt, shared: bool = False) -> set[str]:
    """Names of the objects from outside that a decorator puts something into.

    Such as ``table`` in ``def keep(f): table[f.__name__] = f; return f``.

    Args:
        shared: whether this works on a class, whose attributes its bases have too
    """
    first = {
        node.args.args[0].arg
        for node in ast.walk(definition)
        if shared and isinstance(node, FUNCTIONS) and node.args.args
    }
    own = {node.arg for node in ast.walk(definition) if isinstance(node, ast.arg)}
    own |= {node.id for node in ast.walk(definition) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    own |= {node.name for node in ast.walk(definition) if isinstance(node, FUNCTIONS) and node is not definition}
    found = set()

    def changes(target: ast.expr) -> None:
        name = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else None
        root = target
        while isinstance(root, (ast.Attribute, ast.Subscript, ast.Call)):
            root = root.func if isinstance(root, ast.Call) else root.value
        if name and isinstance(root, ast.Name):
            if root.id not in own or (root.id in first and target is not root):
                found.add(name)

    for node in ast.walk(definition):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Subscript):
                    changes(target.value)
                elif isinstance(target, ast.Attribute):
                    changes(target.value)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in FILLS:
                changes(node.func.value)
            elif isinstance(node.func, ast.Name) and node.func.id == "setattr" and node.args:
                changes(node.args[0])
    return found


def names_in_expressions(item: ast.stmt) -> set[str]:
    """Names that an assignment sets with ``:=``."""
    if not isinstance(item, (ast.Assign, ast.AugAssign, ast.AnnAssign)) or not item.value:
        return set()
    return {node.target.id for node in ast.walk(item.value) if isinstance(node, ast.NamedExpr)}


def index(module: Module, body: list[ast.stmt]) -> None:
    for item in body:
        for name in names_in_expressions(item):
            module.scope[name].append(item)
        if isinstance(item, (*FUNCTIONS, ast.ClassDef)):
            module.scope[item.name].append(item)
            if item.decorator_list or getattr(item, "bases", None) or getattr(item, "keywords", None):
                module.decorated.append(item)
        elif isinstance(item, (ast.Import, ast.ImportFrom)):
            (alias,) = item.names
            if alias.name == "*":
                module.stars.append(absolute_name(module, item))
                module.always.append(item)
            elif getattr(item, "module", None) != "__future__":
                module.scope[(alias.asname or alias.name).split(".")[0]].append(item)
        elif isinstance(item, ast.Assign):
            groups = [bound_names(target) for target in item.targets]
            if None in groups:
                module.always.append(item)
            for name in (name for group in groups for name in group or []):
                module.scope[name].append(item)
        elif isinstance(item, (ast.AugAssign, ast.AnnAssign)) and isinstance(item.target, ast.Name):
            module.scope[item.target.id].append(item)
        elif name := subject(item):
            module.scope[name].append(item)
        elif isinstance(item, (ast.If, ast.Try)):
            module.always.append(item)
            for block in blocks(item):
                index(module, block)
        else:
            module.always.append(item)


# Errors that an import that fails does not raise.
KNOWN_ERRORS = {"ModuleNotFoundError", "AttributeError", "OSError", "RuntimeError", "SyntaxError", "TypeError", "ValueError"}


def resolve_c_modules(tree: ast.Module, c_modules: dict[str, set[str]], sources, standard: bool = True) -> None:
    """Settle ``try: from _c_module import x`` / ``except ImportError``.

    The outcome is known, so only the C version or only the Python version stays.
    """

    def absent(name: str) -> bool:
        return name not in c_modules and MODULE_ALIASES.get(name, name) not in sources

    def handler(item: ast.Try, error: str) -> ast.ExceptHandler | None:
        """The handler for an error, or None if that is not certain."""
        matches = {"ImportError", "Exception", "BaseException", error}
        for one in item.handlers:
            kinds = one.type.elts if isinstance(one.type, ast.Tuple) else [one.type]
            names = {getattr(kind, "id", None) for kind in kinds}
            if names & matches:
                return None if one.name else one  # Its body may look at the error.
            if not names <= KNOWN_ERRORS:
                return None
        return None

    def outcome(item: ast.Try) -> list[ast.stmt] | None:
        """What runs instead, or None if this is another kind of block."""
        catches = [ast.unparse(handler.type or ast.Constant(None)) for handler in item.handlers]
        expected = ("ImportError", "ModuleNotFoundError")
        if item.finalbody or not catches or not all(
            any(name in text for name in expected) for text in catches
        ):
            return None
        ran: list[ast.stmt] = []
        for node in item.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if absent(alias.name):
                        found = handler(item, "ModuleNotFoundError")
                        return found and ran + found.body
                    if alias.name not in c_modules:
                        return None
                    ran.append(ast.copy_location(ast.Import([alias]), node))
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                if absent(node.module):
                    found = handler(item, "ModuleNotFoundError")
                    return found and ran + found.body
                present = c_modules.get(node.module)
                if present is None:
                    return None  # What is in it is not known.
                for alias in node.names:
                    if alias.name != "*" and alias.name not in present:
                        found = handler(item, "ImportError")
                        return found and ran + found.body
                    ran.append(ast.copy_location(ast.ImportFrom(node.module, [alias], 0), node))
            else:
                return None
        return item.body + item.orelse

    def settle(body: list[ast.stmt]) -> list[ast.stmt]:
        settled = []
        for item in body:
            if isinstance(item, ast.Try) and (runs := outcome(item)) is not None:
                settled += settle(runs)
            else:
                settled.append(item)
        return [item for item in settled if not isinstance(item, ast.Pass)]

    tree.body = settle(tree.body)
    for node in ast.walk(tree):
        if node is not tree and isinstance(getattr(node, "body", None), list):
            node.body = settle(node.body) or [ast.Pass()]

    # A definition is dead if a C version replaces it before anything uses it.
    used_since: set[str] = set()
    replaced: set[str] = set()
    kept = []
    for item in reversed(tree.body):
        if isinstance(item, (*FUNCTIONS, ast.ClassDef)):
            # Outside the standard library, making it can do something that others see.
            quiet = standard or not (
                item.decorator_list or getattr(item, "bases", None) or getattr(item, "keywords", None)
                or any(may_have_effects(part) for part in run_by_definition(item))
            )  # fmt: skip
            if quiet and item.name in replaced and item.name not in used_since:
                continue
        elif isinstance(item, ast.ImportFrom) and item.module in c_modules:
            for alias in item.names:
                names = c_modules[item.module] or set() if alias.name == "*" else {alias.asname or alias.name}
                replaced |= names
                used_since -= names
        used_since |= names_used_at_import(item)
        kept.append(item)
    tree.body = kept[::-1]


def names_used_at_import(item: ast.stmt) -> set[str]:
    """Names that a module-level statement reads while the module loads."""
    names = set()
    stack: list[ast.AST] = [item]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Name):
            names.add(node.id)
        if isinstance(node, SCOPES):
            stack += [*node.args.defaults, *(d for d in node.args.kw_defaults if d)]
            stack += getattr(node, "decorator_list", [])
        else:
            stack += ast.iter_child_nodes(node)
    return names


def absolute_name(module: Module, item: ast.ImportFrom) -> str:
    """The full name of the module that an import statement names."""
    if not item.level:
        return item.module or ""
    parts = module.name.split(".")
    parts = parts[: len(parts) - item.level + module.is_package]
    return ".".join([*parts, *([item.module] if item.module else [])])


class Shaker:
    def __init__(self, sources, packages, c_modules, options: Options, ran, lines, named, docs, looked_at):
        self.modules = Modules(sources, packages, c_modules, options, ran, lines, named, docs, looked_at)
        self.c_members = c_members(frozenset(c_modules))
        # Whether the program looks through the members of its classes.
        self.looks_through = False
        # Whether it looks for all classes that are based on another one.
        self.looks_for_classes = False
        self.live: set[int] = set()  # ids of the kept statements
        self.live_modules: set[str] = set()
        self.reasons: dict[str, str] = {}
        self.current = "start"
        self.attributes: set[str] = set()
        # Methods waiting for someone to use their name.
        self.waiting: dict[str, list] = defaultdict(list)
        self.harmless: set[int] = set()  # nodes that only call something, or are a part of a type
        self.needed_members: dict[int, set[str]] = defaultdict(set)  # of classes, by their id
        # Modules that are passed around as values, so any name can be read from them.
        self.passed: set[str] = set()
        self.queue: list = []
        self.missing: set[str] = set()  # imports of modules that are not in sources
        self.names: Set[str] = frozenset()
        self.reflection: set[tuple[str, int, str]] = set()
        self.reads: set[str] = set()  # attributes that the program itself reads
        # Statements that stay if a name of a module does, and those names.
        self.followers: dict[tuple[str, str], list] = defaultdict(list)
        self.used: set[tuple[str, str]] = set()
        # Statements that stay if something other than a decorator mentions a name.
        self.registered: dict[str, list] = defaultdict(list)
        self.mentions: dict[str, set[int]] = defaultdict(set)
        self.loads: dict[str, set] = {}
        self.classes: dict[int, set[str]] = {}
        self.decorators: set[int] = set()  # ids of all nodes in the ones that register

    # Finding what is reachable

    def run(self, roots: list[tuple[str, str]]) -> None:
        for module, name in roots:
            self.use_module(module)
            if name:
                self.use_name(self.modules[module], name)
        while self.queue:
            node, module, local = self.queue.pop()
            line = getattr(node, "lineno", "")
            self.current = f"{module.name}.{getattr(node, 'name', '')}:{line}"
            self._visit(node, module, local)

    def options_needed(self) -> Options:
        readers = self.modules["dataclasses"].scope if "dataclasses" in self.live_modules else {}
        reads_fields = "__dataclass_fields__" in self.reads or any(
            id(item) in self.live for name in FIELD_READERS for item in readers.get(name, [])
        )
        # It asks for ``__replace__``, which dataclasses have.
        copying = self.modules["copy"].scope if "copy" in self.live_modules else {}
        reads_fields = reads_fields or any(id(item) in self.live for item in copying.get("replace", []))
        return Options(
            docstrings="__doc__" in self.reads,
            annotations=bool(self.reads & {"__annotations__", "__annotate__", *ANNOTATION_READERS}),
            dataclass_fields=reads_fields,
            types=bool(self.reads & TYPE_READERS),
        )

    def use_module(self, name: str) -> None:
        name = MODULE_ALIASES.get(name, name)
        parent = name.rpartition(".")[0]
        if parent:
            self.use_module(parent)
        if name in self.live_modules:
            return
        module = self.modules.get(name)
        if module is None:
            self.missing.add(name)
            self.reasons.setdefault(name, self.current)
            return
        self.live_modules.add(name)
        self.reasons[name] = self.current
        # Python calls ``__getattr__`` for any name that the module does not have.
        for item in [*module.always, *module.scope.get("__getattr__", [])]:
            self._keep(item, module)
        if self.modules.options.annotations and any(
            isinstance(item, ast.ImportFrom) and item.module == "__future__" for item in module.tree.body
        ):
            self.use_name(self.modules["__future__"], "annotations")
        for item in module.decorated:
            self._follow(self._registers(item, module), item, module)
        if not is_standard(name):
            for other, item in self._own_imports(module):
                self._follow(self._registers_when_loaded(other), item, module)
            for items in list(module.scope.values()):
                for item in items:
                    runs = run_by_definition(item)
                    keys = self._changes(runs, module)
                    if keys and not any(self._describes_inputs(part, module) for part in runs):
                        self._follow(keys, item, module)
        for wanted in sorted(self.names & module.scope.keys()):
            self.use_name(module, wanted)
        if name in self.passed:
            self._use_passed(module)
        if self.looks_for_classes:
            self._keep_classes(module)

    def use_name(self, module: Module, name: str) -> None:
        self.use_module(module.name)
        if (module.name, name) not in self.used:
            self.used.add((module.name, name))
            for item, place in self.followers.pop((module.name, name), []):
                self._keep(item, place)
        for item in module.scope.get(name, []):
            self._keep(item, module)
        if name not in module.scope and not hasattr(builtins, name) and not is_dunder(name):
            for star in module.stars:
                if star in self.modules:
                    self.use_name(self.modules[star], name)
            if not any(name in self.modules[star].scope for star in module.stars if star in self.modules):
                self._use_makers(module)

    def _use_makers(self, module: Module) -> None:
        """Keep what a module does while it loads, as that may make a name.

        Such as ``globals().update(...)`` in a function that it calls.
        """
        for items in module.scope.values():
            for item in items:
                if isinstance(item, ast.Assign) and may_have_effects(item.value):
                    self._keep(item, module)

    def _definition(self, module: Module, name: str, seen: Set[str] = frozenset()) -> tuple[Module, str] | None:
        """The module that really defines a name which ``module`` can have from another one."""
        if module.name in seen:
            return None
        seen = seen | {module.name}
        for item in module.scope.get(name, []):
            if not isinstance(item, ast.ImportFrom):
                return module, name
            source = self.modules.get(absolute_name(module, item))
            return source and self._definition(source, item.names[0].name, seen)
        for star in module.stars:
            if found := (source := self.modules.get(star)) and self._definition(source, name, seen):
                return found
        return None

    def _registers(self, item: ast.stmt, module: Module) -> set[str | tuple[str, str]]:
        """What the program must use for the decorators of ``item`` to matter: a name that
        something is put into, or a module and the name of an object in it, such as an
        ``app`` with ``@app.route``. Nothing needs to mention ``item`` itself."""
        keys: set[str | tuple[str, str]] = set()
        if isinstance(item, ast.ClassDef):
            keys |= self._registers_classes(item, module)
        methods = [part for part in item.body if isinstance(part, FUNCTIONS)] if isinstance(item, ast.ClassDef) else []
        for decorator in (mark for part in [item, *methods] for mark in part.decorator_list):
            keys |= self._registers_with(decorator.func if isinstance(decorator, ast.Call) else decorator, module)
        return keys

    def _registers_with(self, function: ast.expr, module: Module) -> set[str | tuple[str, str]]:
        """The same for one function that is called while a module loads."""
        owner, name = module, getattr(function, "id", None)
        if isinstance(function, ast.Attribute):
            target = self._module_of(function.value, module, {})
            if target is None:
                found = self._object(function.value, module)
                return {found} if found else set()
            owner, name = self.modules.get(target), function.attr
        keys: set[str | tuple[str, str]] = set()
        found = owner and name and self._definition(owner, name)
        if found and found[0].name == "copyreg":
            return keys  # It is about objects of a class, which are not there without that class.
        for definition in found[0].scope[found[1]] if found else []:
            if isinstance(definition, (*FUNCTIONS, ast.ClassDef)) and (places := registries(definition)):
                self.decorators |= {id(node) for node in ast.walk(definition)}
                keys |= places
        return keys

    def _describes_inputs(self, node: ast.AST, module: Module, seen: Set[tuple[str, str]] = frozenset()) -> bool:
        """Whether some code, or a function that it uses, is about strategies. Only the build needs it."""
        # Other modules can have them, whose functions this one uses.
        here = "hypothesis" in self.modules.sources.get(module.name, "")
        for name in {part.id for part in ast.walk(node) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load)}:
            if (module.name, name) in seen:
                continue
            seen = seen | {(module.name, name)}
            for item in module.scope.get(name, []):
                if isinstance(item, (ast.Import, ast.ImportFrom)):
                    if describes_inputs(item):
                        return True
                    found = self._definition(module, name) if isinstance(item, ast.ImportFrom) else None
                    if found and "hypothesis" in self.modules.sources.get(found[0].name, ""):
                        if any(self._describes_inputs(other, found[0], seen) for other in found[0].scope[found[1]]):
                            return True
                elif here and self._describes_inputs(item, module, seen):
                    return True
        return False

    def _changes(self, code: list, module: Module, seen: set[int] | None = None) -> set[str | tuple[str, str]]:
        """What some code can change, in the same form: objects that it sets a part of, those
        that its calls get or belong to, and what the functions that it calls put something into."""
        keys: set[str | tuple[str, str] | None] = set()
        seen = set() if seen is None else seen
        for node in own_nodes(code):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                keys |= self._changed_by_methods(node.id, module)
            if isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.ctx, ast.Load):
                keys.add(self._object(node, module))
            if isinstance(node, ast.Call) and ast.unparse(node.func) in ("setattr", "delattr") and len(node.args) > 1:
                owner, name = self._module_of(node.args[0], module, {}), node.args[1]
                if owner in self.modules and isinstance(name, ast.Constant):
                    keys.add((owner, name.value))
            if not isinstance(node, ast.Call):
                continue
            keys |= self._registers_with(node.func, module)
            for value in [*node.args, *(word.value for word in node.keywords)]:
                value = value.value if isinstance(value, ast.Starred) else value
                found = isinstance(value, ast.Name) and self._definition(module, value.id)
                if found and any(holds_state(item) for item in found[0].scope[found[1]]):
                    keys.add((found[0].name, found[1]))
            # The functions that it calls can do the same.
            found = isinstance(node.func, ast.Name) and self._definition(module, node.func.id)
            for item in found[0].scope[found[1]] if found and not is_standard(found[0].name) else []:
                if isinstance(item, FUNCTIONS) and id(item) not in seen:
                    seen.add(id(item))
                    keys |= self._changes(item.body, found[0], seen)
                    for part in own_nodes(item.body):
                        if isinstance(part, ast.Global):
                            keys |= {(found[0].name, name) for name in part.names}
        return keys - {None}

    def _changed_by_methods(self, name: str, module: Module) -> set[str | tuple[str, str]]:
        """What the methods of an object put something into, as operators can call any of them."""
        keys: set[str | tuple[str, str]] = set()
        found = self._definition(module, name)
        for item in found[0].scope[found[1]] if found and not is_standard(found[0].name) else []:
            value = getattr(item, "value", None)
            made_by = value.func if isinstance(value, ast.Call) else None
            kind = self._definition(found[0], made_by.id) if isinstance(made_by, ast.Name) else None
            for definition in kind[0].scope[kind[1]] if kind else []:
                if isinstance(definition, ast.ClassDef):
                    for part, _ in self._line(definition, kind[0]):
                        places = registries(part)
                        if places:
                            self.decorators |= {id(inner) for inner in ast.walk(part)}
                            keys |= places
        return keys

    def _object(self, node: ast.expr, module: Module) -> tuple[str, str] | None:
        """The module and the name of the object that an expression is, or is a part of."""
        while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
            if isinstance(node, ast.Attribute):
                target = self._module_of(node.value, module, {})
                if target in self.modules:
                    found = self._definition(self.modules[target], node.attr)
                    return (found[0].name, found[1]) if found else (target, node.attr)
            node = node.func if isinstance(node, ast.Call) else node.value
        found = isinstance(node, ast.Name) and self._definition(module, node.id)
        return (found[0].name, found[1]) if found else None

    def _registers_classes(self, item: ast.ClassDef, module: Module) -> Set[str]:
        """What a class is put into by its metaclass, or by ``__init_subclass__`` of a base."""
        if id(item) in self.classes:
            return self.classes[id(item)]
        keys: set[str] = set()
        self.classes[id(item)] = keys
        metaclasses = [word.value for word in item.keywords if word.arg == "metaclass"]
        for node in [*metaclasses, *item.bases]:
            owner, name = module, getattr(node, "id", None)
            if isinstance(node, ast.Attribute):
                owner, name = self.modules.get(self._module_of(node.value, module, {})), node.attr
            found = owner and name and self._definition(owner, name)
            if not found or is_standard(found[0].name):
                continue
            for definition in found[0].scope[found[1]]:
                if not isinstance(definition, ast.ClassDef):
                    continue
                makers = [definition] if node in metaclasses else [
                    part for part in definition.body if isinstance(part, FUNCTIONS) and part.name == "__init_subclass__"
                ]
                for maker in makers:
                    if places := registries(maker, shared=True):
                        self.decorators |= {id(part) for part in ast.walk(maker)}
                        keys |= places
                keys |= self._registers_classes(definition, found[0])
        return keys

    def _registers_when_loaded(self, name: str) -> set[str | tuple[str, str]]:
        """The same for all of a module, and for those of its package that it loads."""
        if name not in self.loads:
            self.loads[name] = set()  # Modules can import each other.
            module = self.modules[name]
            for item in module.decorated:
                self.loads[name] |= self._registers(item, module)
            # Such as ``options.add("width", 80)``, also in a loop.
            effects = [item for item in module.always if not isinstance(item, (ast.Import, ast.ImportFrom))]
            assigned = (item for items in module.scope.values() for item in items if isinstance(item, (ast.Assign, ast.AugAssign, ast.AnnAssign)))
            effects += [item for item in assigned if item.value and may_have_effects(item.value) and not self._describes_inputs(item.value, module)]
            self.loads[name] |= self._changes(effects, module)
            for other, _ in self._own_imports(module):
                self.loads[name] |= self._registers_when_loaded(other)
        return self.loads[name]

    def _own_imports(self, module: Module) -> list[tuple[str, ast.stmt]]:
        """Modules outside the standard library that a module imports, with the statements."""
        found = []
        for item in (item for items in module.scope.values() for item in items):
            if isinstance(item, ast.Import):
                names = [item.names[0].name]
            elif isinstance(item, ast.ImportFrom):
                base = absolute_name(module, item)
                names = [base, f"{base}.{item.names[0].name}"]
            else:
                continue
            found += [(name, item) for name in names if name in self.modules and not is_standard(name) and name != module.name]
        return found

    def _follow(self, keys: Set[str | tuple[str, str]], item: ast.stmt, module: Module) -> None:
        """Keep ``item`` if the program uses one of these, now or later."""
        for key in keys:
            if isinstance(key, tuple):
                used = key in self.used
                waiting = self.followers
            else:
                used = self.mentions[key] - self.decorators
                waiting = self.registered
            if used:
                self._keep(item, module)
            else:
                waiting[key].append((item, module))

    def _mention(self, node: ast.Name | ast.Attribute) -> None:
        name = node.id if isinstance(node, ast.Name) else node.attr
        self.mentions[name].add(id(node))
        if name in self.registered and id(node) not in self.decorators:
            for item, module in self.registered.pop(name):
                self._keep(item, module)

    def use_attribute(self, name: str) -> None:
        if name in self.attributes:
            return
        self.attributes.add(name)
        for waiting in self.waiting.pop(name, []):
            self._keep_inside(*waiting)
        for module in sorted(self.passed & self.live_modules):
            if name in self.modules[module].scope:
                self.use_name(self.modules[module], name)

    def pass_module(self, name: str) -> None:
        """Note that a module is a value, or that a string has its name."""
        if name in self.modules and name not in self.passed:
            self.passed.add(name)
            if name in self.live_modules:
                self._use_passed(self.modules[name])

    def _use_passed(self, module: Module) -> None:
        for name in sorted(self.attributes & module.scope.keys()):
            self.use_name(module, name)

    def _keep(self, item: ast.stmt, module: Module) -> None:
        if id(item) not in self.live:
            self.live.add(id(item))
            self.queue.append((item, module, {}))

    def _keep_classes(self, module: Module) -> None:
        """Keep every class of a module that has a base, and all imports, as those load more."""
        if is_standard(module.name):
            return
        for items in list(module.scope.values()):
            for item in items:
                loads = isinstance(item, (ast.Import, ast.ImportFrom)) and not describes_inputs(item)
                if loads or (isinstance(item, ast.ClassDef) and item.bases):
                    self._keep(item, module)

    def _keep_members(self) -> None:
        """Keep all methods of the program and its packages, as any name can be looked for."""
        if self.looks_through:
            return
        self.looks_through = True
        for name in list(self.waiting):
            items = self.waiting[name]
            self.waiting[name] = [item for item in items if is_standard(item[1].name)]
            for item in items:
                if not is_standard(item[1].name):
                    self._keep_inside(*item)

    def _note(self, node: ast.AST, module: Module, local) -> None:
        """Remember what the program itself, not the standard library, looks at."""
        if is_standard(module.name):
            return
        if looks_through_class(node):
            self._keep_members()
        if isinstance(node, ast.Attribute) and node.attr == "__subclasses__" and not self.looks_for_classes:
            self.looks_for_classes = True
            for name in sorted(self.live_modules):
                self._keep_classes(self.modules[name])
        if isinstance(node, ast.Call):
            self.harmless.add(id(node.func))
        match node:
            case ast.Attribute(attr=name, ctx=ast.Load()):
                self.reads.add(name)
                if name == "__dict__":
                    self.reflection.add((module.name, node.lineno, name))
            case ast.Name(id=name, ctx=ast.Load()) if (name in ANNOTATION_READERS or name == "__doc__") and name not in local:
                self.reads.add(name)
            case ast.ImportFrom(names=aliases):
                self.reads |= TYPE_READERS & {alias.name for alias in aliases} - {"TypedDict"}
            case ast.Subscript(slice=index):
                self.harmless |= {id(part) for part in ast.walk(index)}
            case ast.Call(func=ast.Name(id=name)) if name in REFLECTION and name not in local:
                self.reflection.add((module.name, node.lineno, f"{name}()"))
        # Calling a typed dictionary makes an ordinary one. Anything else can tell what it is.
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and id(node) not in self.harmless:
            name = ast.unparse(node) if isinstance(node, ast.Name) or isinstance(node.value, ast.Name) else ""
            if name and name.split(".")[0] not in local and self.modules.typed.has(module.name, name):
                self.reads.add("TypedDict")

    def _visit(self, node: ast.AST, module: Module, local: dict[str, str | None]) -> None:
        """Follow the references in ``node``. ``local`` maps the names of the
        enclosing functions to the module they stand for, or to None."""
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            self._mention(node)
        self._note(node, module, local)
        if isinstance(node, (ast.If, ast.Try)) and any(node is item for item in module.always):
            # Statements in the branches are kept or dropped one by one.
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ExceptHandler):
                    if child.type:
                        self._visit(child.type, module, local)
                elif isinstance(child, ast.expr):
                    self._visit(child, module, local)
            return
        if isinstance(node, ast.ClassDef):
            self._visit_class(node, module, local)
            return
        if isinstance(node, SCOPES):
            self._visit_function(node, module, local)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            self._visit_import(node, module)
            return
        if isinstance(node, ast.Name):
            if node.id not in local:
                self.use_name(module, node.id)
            if isinstance(node.ctx, ast.Load):
                # Attributes of modules do not come here, so this is the module itself.
                target = module.name if node.id == "__name__" else self._module_of(node, module, local)
                if target:
                    self.pass_module(target)
        elif isinstance(node, ast.Global):
            for name in node.names:
                self.use_name(module, name)
        elif isinstance(node, ast.Attribute):
            self._visit_attribute(node, module, local)
            if inner := self._module_of(node, module, local):
                self.pass_module(inner)
            return
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.isidentifier():
                self.use_attribute(node.value)
            elif "." in node.value:
                # Such as attrgetter("a.b"), or "{0.a}" in a format.
                whole = all(part.isidentifier() for part in node.value.split("."))
                pattern = r"[^\W\d]\w*" if whole else r"(?<=\.)[^\W\d]\w*"
                for name in re.findall(pattern, node.value):
                    self.use_attribute(name)
            self.pass_module(node.value)
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == "globals" and not node.args:
            # Any name can be read from what this gives.
            for name in list(module.scope):
                self.use_name(module, name)
        elif isinstance(node, COMPREHENSIONS):
            # Only the first of what it goes through is evaluated outside.
            first = node.generators[0].iter
            self._visit(first, module, local)
            targets = (part for item in node.generators for part in ast.walk(item.target) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store))
            inner = local | dict.fromkeys(part.id for part in targets)
            for child in ast.iter_child_nodes(node):
                for part in ast.iter_child_nodes(child) if isinstance(child, ast.comprehension) else [child]:
                    if part is not first:
                        self._visit(part, module, inner)
            return
        elif isinstance(node, ast.keyword) and node.arg:
            self.use_attribute(node.arg)
        elif isinstance(node, ast.MatchClass):
            for name in node.kwd_attrs:
                self.use_attribute(name)
        for child in ast.iter_child_nodes(node):
            self._visit(child, module, local)

    def _visit_attribute(self, node: ast.Attribute, module: Module, local) -> None:
        target = self._module_of(node.value, module, local)
        if target is None:
            self.use_attribute(node.attr)
            self._visit(node.value, module, local)
            return
        if target in self.modules:
            self.use_module(target)
            self.use_name(self.modules[target], node.attr)
            if f"{target}.{node.attr}" in self.modules:
                self.use_module(f"{target}.{node.attr}")
        else:
            self.use_attribute(node.attr)
        # The module before the dot is not passed on, only this one name from it.
        if isinstance(node.value, ast.Attribute):
            self._visit_attribute(node.value, module, local)
        elif node.value.id not in local:
            self.use_name(module, node.value.id)

    def _module_of(self, node: ast.expr, module: Module, local) -> str | None:
        """The module that an expression certainly stands for, if any."""
        if isinstance(node, ast.Name):
            if node.id in local:
                return local[node.id]
            return self._imported_module(module, node.id)
        if isinstance(node, ast.Attribute):
            parent = self._module_of(node.value, module, local)
            if parent in self.modules:
                # Such as ``path`` in ``os``, which is really ``posixpath``.
                if target := self._imported_module(self.modules[parent], node.attr):
                    return target
                if self._hides(parent, node.attr, module):
                    return None
            if parent and f"{parent}.{node.attr}" in self.modules:
                return f"{parent}.{node.attr}"
        return None

    def _imported_module(self, module: Module, name: str, seen: Set[str] = frozenset()) -> str | None:
        """The module that a name at the top of ``module`` always stands for."""
        if module.name in seen:
            return None
        seen = seen | {module.name}
        if name not in module.scope:
            stars = [star for star in module.stars if star in self.modules]
            targets = {self._imported_module(self.modules[star], name, seen) for star in stars}
            return targets.pop() if len(targets) == 1 else None
        items = [item for item in module.scope.get(name, []) if not subject(item)]
        targets = {
            self._import_target(item, module, seen)
            for item in items
            if isinstance(item, (ast.Import, ast.ImportFrom))
        }
        return targets.pop() if len(items) == len(targets) == 1 else None

    def _import_target(self, item, module: Module, seen: Set[str] = frozenset()) -> str | None:
        (alias,) = item.names
        if isinstance(item, ast.Import):
            name = alias.name if alias.asname else alias.name.split(".")[0]
        else:
            source = absolute_name(module, item)
            if self._hides(source, alias.name, module):
                return self._imported_module(self.modules[source], alias.name, seen)
            name = f"{source}.{alias.name}"
            if name not in self.modules and MODULE_ALIASES.get(name) is None:
                return None
        return MODULE_ALIASES.get(name, name)

    def _hides(self, package: str, name: str, user: Module) -> bool:
        """Whether a package has something else with the name of one of its modules.

        Such as ``from .parse import parse``. Then ``from package import parse`` gives that.
        """
        if package == user.name or package not in self.modules or f"{package}.{name}" not in self.modules:
            return False
        return any(
            not isinstance(item, ast.ImportFrom)
            or absolute_name(self.modules[package], item) != package
            for item in self.modules[package].scope.get(name, [])
        )

    def _visit_import(self, item, module: Module) -> None:
        (alias,) = item.names
        if isinstance(item, ast.Import):
            self.use_module(alias.name)
            return
        source = absolute_name(module, item)
        source = MODULE_ALIASES.get(source, source)
        self.use_module(source)
        if alias.name == "*":
            return
        if not is_standard(module.name) and alias.name in ANNOTATION_READERS:
            self.reads.add(alias.name)
        inner = f"{source}.{alias.name}"
        if inner in self.modules and not self._hides(source, alias.name, module):
            self.use_module(inner)
        elif source in self.modules:
            self.use_name(self.modules[source], alias.name)
        else:
            self.use_attribute(alias.name)

    def _visit_class(self, node: ast.ClassDef, module: Module, local) -> None:
        for item in [*node.decorator_list, *node.bases, *node.keywords]:
            self._visit(item, module, local)
        # These are not missing in the module.
        own = names_bound(outside_comprehensions(node.body)) - module.scope.keys()
        self._keep_what_fallbacks_hide(node, module)
        inner = dict.fromkeys(own) | local
        for item in node.body:
            if isinstance(item, (*FUNCTIONS, ast.ClassDef)):
                replaces = node.bases and item.name in self.c_members
                replaces = replaces or item.name in self.needed_members[id(node)]
                if isinstance(item, FUNCTIONS) and not is_standard(module.name):
                    replaces = replaces or any(map(may_have_effects, defaults_of(item)))
                    replaces = replaces or bool(self._registers(item, module))
                replaces = replaces or (self.looks_through and not is_standard(module.name))
                if is_dunder(item.name) or item.name in self.attributes or replaces or local:
                    self._keep_inside(item, module, inner)
                else:
                    self.waiting[item.name].append((item, module, inner))
            else:
                self._visit(item, module, inner)
                self.live.add(id(item))
                # Such as ``size = property(_get_size)``.
                for part in ast.walk(item):
                    if isinstance(part, ast.Name):
                        self.use_attribute(part.id)

    def _keep_what_fallbacks_hide(self, node: ast.ClassDef, module: Module) -> None:
        """Keep methods of a class and its bases without which it would do something else.

        That is all of them if ``__getattr__`` would answer for missing ones. And Python makes
        no object of a class that lacks a method for an abstract one.
        """
        line = self._line(node, module)
        methods = [part for item, _ in line for part in item.body if isinstance(part, FUNCTIONS)]
        needed = {part.name for part in methods}
        if not needed & {"__getattr__", "__getattribute__"}:
            # Inside the standard library, those with the same name stay or go together.
            own = not is_standard(module.name)
            needed = {part.name for part in methods if own and any(last_name(mark).startswith("abstract") for mark in part.decorator_list)}
        for item, _ in line:
            if new := needed - self.needed_members[id(item)]:
                self.needed_members[id(item)] |= new
                # Those of a class that was there before this one are not kept yet.
                for part in item.body:
                    if getattr(part, "name", None) in new:
                        for other in list(self.waiting.get(part.name, ())):
                            if other[0] is part:
                                self._keep_inside(*other)

    def _line(self, node: ast.ClassDef, module: Module) -> list[tuple[ast.ClassDef, Module]]:
        """A class and all its bases that are known, with their modules."""
        line: dict[int, tuple[ast.ClassDef, Module]] = {}
        waiting = [(node, module)]
        while waiting:
            item, place = waiting.pop()
            if id(item) in line:
                continue
            line[id(item)] = item, place
            for base in item.bases:
                owner, name = place, getattr(base, "id", None)
                if isinstance(base, ast.Attribute):
                    owner, name = self.modules.get(self._module_of(base.value, place, {})), base.attr
                found = owner and name and self._definition(owner, name)
                if found:
                    waiting += [(part, found[0]) for part in found[0].scope[found[1]] if isinstance(part, ast.ClassDef)]
        return list(line.values())

    def _keep_inside(self, item: ast.stmt, module: Module, local) -> None:
        """Keep a member of a class, which can use the names around the class."""
        if id(item) not in self.live:
            self.live.add(id(item))
            self.queue.append((item, module, local))

    def _visit_function(self, node, module: Module, local) -> None:
        arguments = node.args
        for item in [*arguments.defaults, *arguments.kw_defaults]:
            if item:
                self._visit(item, module, local)
        for item in getattr(node, "decorator_list", []):
            self._visit(item, module, local)
        inner = dict(local)
        for argument in ast.walk(arguments):
            if isinstance(argument, ast.arg):
                inner[argument.arg] = None
                if argument.annotation:
                    self._visit(argument.annotation, module, local)
        if getattr(node, "returns", None):
            self._visit(node.returns, module, local)
        shared: set[str] = set()
        imported: dict[str, str | None] = {}
        body = node.body if isinstance(node.body, list) else [node.body]
        for item in outside_comprehensions(body):
            if isinstance(item, ast.Global):
                shared.update(item.names)
            elif isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                inner[item.id] = None
            elif isinstance(item, (*FUNCTIONS, ast.ClassDef)):
                inner[item.name] = None
            elif isinstance(item, ast.ExceptHandler) and item.name:
                inner[item.name] = None
            elif isinstance(item, (ast.MatchAs, ast.MatchStar)) and item.name:
                inner[item.name] = None
            elif isinstance(item, ast.MatchMapping) and item.rest:
                inner[item.rest] = None
            elif isinstance(item, (ast.Import, ast.ImportFrom)):
                (alias,) = item.names
                bound = (alias.asname or alias.name).split(".")[0]
                imported[bound] = self._import_target(item, module)
        for name in shared:
            inner.pop(name, None)
        inner.update(imported)
        for item in body:
            self._visit(item, module, inner)

    # Writing the result

    def outcome(self) -> Shaken:
        removed: set[str] = set()
        modules = {}
        for name in sorted(self.live_modules):
            module = self.modules[name]
            removed |= self._removed_names(module)
            module.tree.body = with_stand_ins(self._filter(module.tree.body))
        if not any(reads_public_names(self.modules[name].tree) for name in self.live_modules if not is_standard(name)):
            for name in self.live_modules:
                self._trim_all(self.modules[name])
        for name in sorted(self.live_modules):
            modules[name] = ast.fix_missing_locations(self.modules[name].tree)
        removed |= self.modules.sources.keys() - modules.keys()
        packages = self.modules.packages & modules.keys()
        notes = [f"{module}:{line} {what}" for module, line, what in sorted(self.reflection)]
        return Shaken(modules, packages, self.missing, removed, notes, self.reasons)

    def _removed_names(self, module: Module) -> set[str]:
        names = {
            name
            for name, items in module.scope.items()
            if not any(id(item) in self.live for item in items)
        }
        for node in ast.walk(module.tree):
            # Nothing can ask a class that is gone for its members.
            if isinstance(node, ast.ClassDef) and id(node) in self.live:
                names |= {
                    item.name
                    for item in node.body
                    if isinstance(item, (*FUNCTIONS, ast.ClassDef)) and id(item) not in self.live
                }
        return names

    def _trim_all(self, module: Module) -> None:
        """``import *`` reads every name in ``__all__``, so it cannot name lost ones."""
        for item in module.scope.get("__all__", []):
            value = getattr(item, "value", None)
            if isinstance(value, (ast.List, ast.Tuple)):
                value.elts = [
                    element
                    for element in value.elts
                    if not isinstance(element, ast.Constant)
                    or element.value not in module.scope
                    or any(id(part) in self.live for part in module.scope[element.value])
                ]

    def _filter(self, body: list[ast.stmt]) -> list[ast.stmt]:
        kept = []
        for item in body:
            if isinstance(item, ast.ImportFrom) and item.module == "__future__":
                if self.modules.options.annotations:
                    kept.append(item)
                continue
            if isinstance(item, (ast.If, ast.Try)):
                for block in blocks(item):
                    block[:] = self._filter(block)
                if not any(blocks(item)):
                    if isinstance(item, ast.If) and may_have_effects(item.test):
                        kept.append(ast.Expr(item.test))
                    continue
                for block in blocks(item):
                    if not block and block is not item.orelse:
                        if block is not getattr(item, "finalbody", None):
                            block.append(ast.Pass())
                kept.append(item)
            elif id(item) in self.live:
                for part in ast.walk(item):
                    if isinstance(part, ast.ClassDef):
                        members = [
                            member
                            for member in part.body
                            if id(member) in self.live
                            or not isinstance(member, (*FUNCTIONS, ast.ClassDef))
                        ]
                        part.body = with_stand_ins(members) or [ast.Pass()]
                    elif isinstance(part, FUNCTIONS) and not part.body:
                        part.body = [ast.Pass()]
                kept.append(item)
        return kept


def with_stand_ins(body: list[ast.stmt]) -> list[ast.stmt]:
    """Replace the functions of a module or class that are gone by one statement."""
    names = Counter(name for item in body for name in names_bound([item]))
    for item in body:  # Blocks in it can set names too.
        if isinstance(item, (ast.If, ast.Try, ast.With, ast.For, ast.While, ast.Match, ast.Assign)):
            names.update(names_bound(own_nodes([item])))
    gone = [
        item
        for item in body
        if getattr(item, "gone", False) and names[item.name] == 1 and item.name != "__new__"
    ]
    if not gone:
        return body
    targets = ", ".join(item.name for item in gone)
    named = isinstance(gone[0].gone, bytes)
    argument = tuple(item.gone for item in gone) if named else len(gone)
    line = parse_statements(f"{targets}, = {STAND_INS}({argument})")
    ids = {id(item) for item in gone}
    result = [item for item in body if id(item) not in ids]
    # They must be there before anything uses them.
    start = next(i for i, item in enumerate(body) if id(item) in ids)
    start -= sum(id(item) in ids for item in body[:start])
    return [*result[:start], *place(line, gone[0]), *result[start:]]


def holds_state(item: ast.stmt) -> bool:
    """Whether a statement gives a name to something that can change."""
    return isinstance(item, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and not isinstance(item.value, (ast.Constant, type(None)))


def reads_public_names(tree: ast.Module) -> bool:
    """Whether a program looks at ``__all__``, and not only to make another one."""
    renamed = {
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == "__all__" and alias.asname
    }
    stack: list[ast.AST] = [tree]
    while stack:
        match node := stack.pop():
            case ast.Assign(targets=[ast.Name("__all__")]) | ast.AugAssign(target=ast.Name("__all__")) | ast.AnnAssign(target=ast.Name("__all__")):
                continue
            case ast.Expr(ast.Call(func=ast.Attribute(value=ast.Name("__all__")))):
                continue
            case ast.Attribute(attr="__all__") | ast.Constant("__all__") | ast.Name("__all__"):
                return True
            case ast.Name(name) if name in renamed:
                return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def may_have_effects(node: ast.expr) -> bool:
    return any(isinstance(part, (ast.Call, ast.NamedExpr, ast.Await)) for part in ast.walk(node))


def blocks(item: ast.If | ast.Try) -> list[list[ast.stmt]]:
    if isinstance(item, ast.If):
        return [item.body, item.orelse]
    return [item.body, *(handler.body for handler in item.handlers), item.orelse, item.finalbody]


def split_imports(tree: ast.Module) -> ast.Module:
    """Give every imported name a statement of its own."""

    class Split(ast.NodeTransformer):
        def visit_Import(self, node):
            return [ast.copy_location(ast.Import([alias]), node) for alias in node.names]

        def visit_ImportFrom(self, node):
            return [
                ast.copy_location(ast.ImportFrom(node.module, [alias], node.level), node)
                for alias in node.names
            ]

    return Split().visit(tree)
