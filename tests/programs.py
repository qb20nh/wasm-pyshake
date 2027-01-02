# Small programs that must do the same after shaking. Many were once different.
PROGRAMS = {
    'copy.replace': '''\
import copy
from dataclasses import dataclass
@dataclass
class A:
    a: int = 1
def run(x): return copy.replace(A(), a=5)
''',
    'platform param': '''\
import sys
def run(x):
    class sys: platform = 'linux'
    return 1 if sys.platform == 'linux' else 2
''',
    'TYPE_CHECKING param': '''\
from typing import TYPE_CHECKING
def pick(TYPE_CHECKING): return 1 if TYPE_CHECKING else 2
def run(x): return pick(True)
''',
    'TYPE_CHECKING set': '''\
TYPE_CHECKING = 5
def run(x): return 1 if TYPE_CHECKING else 2
''',
    'dataclass copy/pickle': '''\
import copy
from dataclasses import dataclass
@dataclass
class A:
    a: int = 1
def run(x): return copy.copy(A(3)), copy.deepcopy(A([1]))
''',
    'dataclass sub': '''\
from dataclasses import dataclass
@dataclass
class A:
    a: int = 1
class B(A):
    def __init__(self): super().__init__(7)
def run(x): return B(), B() == A(7)
''',
    'dataclass match': '''\
from dataclasses import dataclass
@dataclass
class A:
    a: int = 1
    b: int = 2
def run(x):
    match A(1, 5):
        case A(1, y): return y
''',
    'dataclass init err': '''\
from dataclasses import dataclass
@dataclass
class A:
    a: int
    b: int = 2
def run(x): return A()
''',
    'dataclass order err': '''\
from dataclasses import dataclass
def run(x):
    @dataclass
    class A:
        a: int = 1
        b: int
    return A(1, 2)
''',
    'dataclass nested name': '''\
from dataclasses import dataclass
class O:
    @dataclass
    class A:
        a: int = 1
def run(x): return O.A()
''',
    'dataclass is': '''\
import dataclasses
@dataclasses.dataclass
class A:
    a: int = 1
def run(x): return dataclasses.is_dataclass(A)
''',
    'dataclass vars': '''\
from dataclasses import dataclass
@dataclass
class A:
    b: int = 1
    a: int = 2
def run(x): return vars(A()), A.b
''',
    'dataclass frozen set': '''\
from dataclasses import dataclass
@dataclass(frozen=True)
class A:
    a: int = 1
def run(x):
    A().a = 2
''',
    'dataclass frozen hash': '''\
from dataclasses import dataclass
@dataclass(frozen=True)
class A:
    a: int = 1
    b: str = 'x'
def run(x): return hash(A()) == hash((1, 'x')), {A(): 1}[A()]
''',
    'dataclass unhash': '''\
from dataclasses import dataclass
@dataclass
class A:
    a: int = 1
def run(x): return hash(A())
''',
    'dataclass mutable': '''\
from dataclasses import dataclass
def run(x):
    @dataclass
    class A:
        a: list = []
    return A()
''',
    'ntuple doc': '''\
from typing import NamedTuple
class A(NamedTuple):
    a: int
def run(x): return A(1) + (2,), A(1)[0], A(1).count(1), A.__name__, isinstance(A(1), tuple)
''',
    'ntuple kw': '''\
from collections import namedtuple
A = namedtuple('A', 'a b')
def run(x): return A(b=1, a=2), A(1)
''',
    'ntuple pickle': '''\
import copy, pickle
from collections import namedtuple
A = namedtuple('A', 'a b')
def run(x): return copy.copy(A(1, 2)), copy.replace(A(1, 2), a=5)
''',
    'ntuple module': '''\
from collections import namedtuple
A = namedtuple('A', 'a b')
def run(x): return A.__module__, A.__qualname__, A.__slots__, A._fields
''',
    'typeddict total attr': '''\
from typing import TypedDict
class A(TypedDict, total=False):
    a: int
def run(x): return A.__total__, A.__required_keys__
''',
    'typeddict isinst': '''\
from typing import TypedDict
class A(TypedDict):
    a: int
def run(x): return isinstance({}, A)
''',
    'typeddict func': '''\
from typing import TypedDict
A = TypedDict('A', {'a': int})
def run(x): return A(a=1)
''',
    'typeddict name': '''\
from typing import TypedDict
class A(TypedDict):
    a: int
def run(x): return A.__name__
''',
    'generic orig': '''\
from typing import Generic, TypeVar, get_args
T = TypeVar('T')
class A(Generic[T]): pass
class B(A[int]): pass
def run(x): return get_args(B.__orig_bases__[0])
''',
    'overload': '''\
from typing import overload
@overload
def f(x: int): ...
@overload
def f(x: str): ...
def f(x): return x
def run(x): return f(x)
''',
    'get_overloads': '''\
from typing import overload, get_overloads
@overload
def f(x: int): ...
@overload
def f(x: str): ...
def f(x): return x
def run(x): return len(get_overloads(f))
''',
    'assert_type': '''\
from typing import assert_type, reveal_type, NewType
U = NewType('U', int)
def run(x): return assert_type(U(x), U)
''',
    're flags': '''\
import re
def run(x): return re.compile('a').flags, re.compile('a').pattern, re.compile('a') is re.compile('a'), repr(re.compile('a'))
''',
    're bytes': '''\
import re
def run(x): return re.findall(b'(a)|b', b'ab'), re.split('(,)', 'a,b', 1), re.sub('a', lambda m: m[0]*2, 'aba', count=1)
''',
    're keywords': '''\
import re
def run(x): return re.match('a', string='ab')[0], re.sub('a', 'b', string='aa', count=1), re.split('a', 'bab', maxsplit=1)
''',
    're bad': '''\
import re
def run(x):
    try: re.compile('(')
    except re.error as e: return str(e)
''',
    're escape template': '''\
import re
def run(x): return re.sub(r'(\\d)', r'<\\1>', 'a1'), re.match(r'(?i)A', 'a')[0]
''',
    'cond py': '''\
import sys
def run(x): return [1 if sys.version_info >= (3, 8) else 2, 3 if sys.version_info[0] == 2 else 4]
''',
    'assert msg': '''\
def run(x):
    assert x == 2, f'bad {x}'
''',
    'class private': '''\
class A:
    def __hidden(self): return 1
    def go(self): return self.__hidden()
def run(x): return A().go(), A()._A__hidden()
''',
    'setattr dyn': '''\
class A: pass
def late(self): return 'late'
A.late = late
def run(x): return A().late()
''',
    'del name': '''\
a = 1
b = a
del a
def run(x): return b, 'a' in globals()
''',
    'augassign order': '''\
a = [1]
a += [2]
b = a
a += [3]
def run(x): return b
''',
    'cond def': '''\
try:
    import nothing_here
except ImportError:
    def f(): return 'fallback'
else:
    def f(): return 'real'
def run(x): return f()
''',
    'loop def': '''\
table = {}
for n in 'ab':
    def f(n=n): return n
    table[n] = f
def run(x): return [f() for f in table.values()]
''',
    'with': '''\
import contextlib
log = []
@contextlib.contextmanager
def c():
    log.append(1)
    yield
    log.append(2)
with c(): v = 5
def run(x): return v, log
''',
    'metaclass reg': '''\
class M(type):
    names = []
    def __init__(cls, name, bases, d):
        M.names.append(name)
class A(metaclass=M): pass
class B(A): pass
def run(x): return M.names
''',
    'subclass hook': '''\
class A:
    subs = []
    def __init_subclass__(cls): A.subs.append(cls.__name__)
class B(A): pass
def run(x): return A.subs
''',
    'set_name': '''\
log = []
class D:
    def __set_name__(self, o, n): log.append(n)
class A:
    a = D()
def run(x): return log
''',
    'nonlocal': '''\
def run(x):
    n = 0
    def f():
        nonlocal n
        n += 1
    f(); f()
    return n
''',
    'global set by call': '''\
def setup():
    global state
    state = 'set'
setup()
def run(x): return state
''',
    'exec': '''\
exec('made = 5')
def run(x): return made
''',
    'locals': '''\
def run(x):
    a = 1
    return sorted(locals())
''',
    'dir': '''\
import types
class A:
    def b(self): pass
def run(x): return [n for n in dir(A) if n == 'b']
''',
    'vars class': '''\
class A:
    def b(self): pass
    c = 1
def run(x): return [n for n in vars(A) if not n.startswith('_')]
''',
    'abstract': '''\
import abc
class A(abc.ABC):
    @abc.abstractmethod
    def f(self): ...
class B(A): pass
def run(x): return B()
''',
    'enum members': '''\
import enum
class E(enum.Enum):
    A = enum.auto()
    B = enum.auto()
    @property
    def low(self): return self.name.lower()
def run(x): return [e.value for e in E], E.A.low, E('x')
''',
    'property setter': '''\
class A:
    def g(self): return self._v
    def s(self, v): self._v = v * 2
    p = property(g, s)
def run(x):
    a = A(); a.p = 3
    return a.p
''',
    'warnings': '''\
import warnings
def run(x):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter('always')
        warnings.warn('hey')
    return str(w[0].message)
''',
    'singledispatch': '''\
import functools
@functools.singledispatch
def f(x): return 'other'
@f.register
def _(x: int): return 'int'
@f.register(str)
def _(x): return 'str'
def run(x): return f(1), f('a'), f(1.0)
''',
    'cached prop': '''\
import functools
class A:
    @functools.cached_property
    def v(self): return 5
def run(x): return A().v
''',
    'total ordering': '''\
import functools
@functools.total_ordering
class A:
    def __init__(s, v): s.v = v
    def __eq__(s, o): return s.v == o.v
    def __lt__(s, o): return s.v < o.v
def run(x): return A(1) >= A(0), A(1) <= A(0)
''',
    'lambda default': '''\
fs = [lambda n=n: n for n in range(3)]
def run(x): return [f() for f in fs]
''',
    'method as value': '''\
class A:
    def f(self): return 1
    def g(self): return 2
def run(x): return type(A().g).__name__, type(A.g).__name__, A().f()
''',
    'uncalled in dict': '''\
def f(): return 1
def g(): return 2
table = {'f': f, 'g': g}
def run(x): return table['f'](), len(table), callable(table['g'])
''',
    'decorator order': '''\
log = []
def d(n):
    log.append(n)
    def w(f): log.append(-n); return f
    return w
@d(1)
@d(2)
def f(): return 3
def run(x): return f(), log
''',
    'uncalled decorated': '''\
log = []
def d(f): log.append(f.__name__); return f
@d
def f(): return 3
def run(x): return log
''',
    'class uncalled decorated method': '''\
log = []
def d(f): log.append(f.__name__); return f
class A:
    @d
    def f(self): return 3
def run(x): return log, A().__class__.__name__
''',
    'generator': '''\
def g():
    try:
        yield 1
        yield 2
    finally: log.append('end')
log = []
def run(x):
    for v in g():
        if v == 1: break
    return v, log
''',
    'uncalled generator': '''\
def g():
    yield 1
def run(x): return type(g()).__name__
''',
    'async': '''\
import asyncio
async def f(): return 5
def run(x):
    c = f()
    try: c.send(None)
    except StopIteration as e: return e.value
''',
    'exceptions': '''\
class E(Exception):
    def __init__(self, a): super().__init__(a); self.a = a
    def __str__(self): return f'E{self.a}'
def run(x):
    try: raise E(1) from ValueError(2)
    except E as e: return str(e), str(e.__cause__), repr(e)
''',
    'branches': '''\
def f(x):
    if x > 1: return 'big'
    elif x == 1:
        y = 'one'
    else: y = 'small'
    return y
def run(x): return f(x)
''',
    'while else': '''\
def run(x):
    while x < 3: x += 1
    else: return 'else', x
''',
    'try parts': '''\
def run(x):
    log = []
    try:
        log.append(1)
    except ValueError: log.append(2)
    else: log.append(3)
    finally: log.append(4)
    return log
''',
    'local of dead branch': '''\
y = 'outer'
def run(x):
    def f():
        if x == 5: y = 1
        try: return y
        except UnboundLocalError as e: return type(e).__name__
    return f()
''',
    'star args': '''\
def f(*a, k=1, **kw): return a, k, sorted(kw.items())
def run(x): return f(1, 2, k=3, z=4), f(*[1], **{'q': 2})
''',
    'super chain': '''\
class A:
    def f(self): return ['A']
class B(A):
    def f(self): return ['B'] + super().f()
class C(A):
    def f(self): return ['C'] + super().f()
class D(B, C):
    def f(self): return ['D'] + super().f()
def run(x): return D().f()
''',
    'hidden base method': '''\
class A:
    def f(self): return 'A'
class B(A):
    def f(self): return 'B'
def run(x): return getattr(B(), 'f')()
''',
    'uncalled override': '''\
class A:
    def f(self): return 'A'
    def go(self, n): return getattr(self, n)
class B(A):
    def f(self): return 'B'
def run(x): return B().go('f').__func__ is B.f
''',
    'container protocol': '''\
class A:
    def __len__(self): return 0
    def __iter__(self): return iter([1])
    def __contains__(self, v): return True
    def __bool__(self): return True
def run(x): return bool(A()), 5 in A(), list(A())
''',
    'operators': '''\
class A:
    def __init__(s, v): s.v = v
    def __add__(s, o): return A(s.v + o.v)
    def __radd__(s, o): return A(o + s.v)
    def __eq__(s, o): return s.v == o.v
    def __hash__(s): return 5
def run(x): return (A(1) + A(2)).v, (1 + A(2)).v, len({A(1), A(1)})
''',
    'uncalled dunder': '''\
class A:
    def __eq__(s, o): return True
    def __bool__(s): return False
def run(x): return hasattr(A, '__bool__'), A.__hash__
''',
    'slots': '''\
class A:
    __slots__ = ('a', 'b')
    def __init__(s): s.a = 1
def run(x):
    try: A().c = 1
    except AttributeError: return 'no c', A().a
''',
    'class cell': '''\
class A:
    def f(self): return __class__.__name__
def run(x): return A().f()
''',
    'annotations read': '''\
def f(a: int, b: 'str' = 'x') -> bool: pass
def run(x): return f.__annotations__
''',
    'signature': '''\
import inspect
def f(a, b=1, *, c=2): pass
def run(x): return str(inspect.signature(f))
''',
    'docstring read': '''\
def f():
    'About f'
def run(x): return f.__doc__
''',
    'module doc': '''\
'About this'
def run(x): return __doc__
''',
    'code name': '''\
def f(): pass
def run(x): return f.__code__.co_name, f.__code__.co_argcount, f.__name__, f.__qualname__
''',
    'defaults read': '''\
def f(a=1, b=[2]): return a
def run(x): return f.__defaults__
''',
    'string method': '''\
class A:
    def go_up(self): return 'up'
    def go_down(self): return 'down'
def run(x): return getattr(A(), 'go_' + 'up')()
''',
    'globals lookup': '''\
def handle_a(): return 'a'
def handle_b(): return 'b'
def run(x): return globals()['handle_' + 'a']()
''',
    'import in function': '''\
def run(x):
    import json as j
    from os import path as p
    return j.dumps([1]), p.join('a', 'b')
''',
    'chained': '''\
a = b = [1]
b.append(2)
def run(x): return a
''',
    'unpack': '''\
(a, b), *c = (1, 2), 3, 4
def run(x): return b, c
''',
    'walrus': '''\
if (n := 5) > 3: m = n
def run(x): return m, n
''',
    'match': '''\
def run(x):
    match {'k': [1, 2, 3], 'z': 1}:
        case {'k': [first, *rest], **other}: return first, rest, other
''',
    'nested comp': '''\
m = [[1, 2], [3, 4]]
def run(x): return [[r[i] for r in m] for i in range(2)], {k: v for k, v in zip('ab', m)}
''',
    'fstring': '''\
w = 8
def run(x): return f'{x!r:>{w}}|{x=}|{3.14159:.2f}'
''',
    'operator at start': '''\
state = []
class T:
    def __add__(self, o): state.append('add'); return self
    def __getitem__(self, i): state.append('item'); return i
    def note(self): state.append('note')
t = T()
unused = t + 1
unused = t[2]
unused = t.note()
other = -1
def run(x): return state
''',
    'operator of a base': '''\
state = []
class B:
    def __matmul__(self, o): state.append('mat')
    @property
    def p(self): state.append('p')
class T(B): pass
t = T()
unused = t @ 1
unused = t.p
unused = f'{t}'
def run(x): return state
''',
    'decorated before a c version': '''\
seen = []
def remember(f): seen.append(f(9)); return f
@remember
def sqrt(x): return 'python'
from math import sqrt
def run(x): return seen, sqrt(x)
''',
    'default before a c version': '''\
seen = []
def sqrt(x, y=seen.append(1)): return 'python'
class floor: seen.append(2)
from math import floor, sqrt
def run(x): return seen, sqrt(x), floor(1.5)
''',
    'abstract override': '''\
import abc
class A(abc.ABC):
    @abc.abstractmethod
    def f(self): ...
    @property
    @abc.abstractmethod
    def p(self): ...
class B(A):
    def f(self): return 1
    p = 5
class C(B): pass
class D(A):
    def f(self): return 1
def run(x): return type(B()).__name__, type(C()).__name__, D()
''',
}
