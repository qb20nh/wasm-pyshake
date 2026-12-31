"""Source code to coloured HTML, with Pygments."""

from hypothesis import strategies as st
from pygments import highlight
from pygments.formatters.html import HtmlFormatter
from pygments.lexers.javascript import JavascriptLexer
from pygments.lexers.python import PythonLexer

from wasm_pyshake import entry

LEXERS = {"python": PythonLexer, "javascript": JavascriptLexer}
LINE = st.sampled_from([
    "import os, sys", "def f(x, *y, z=1.5e3):", "    '''text'''", "    return f'{x!r:>10}' + \"b\\n\"", "class A(B):",
    "@decorator", "x = [i ** 2 for i in range(0xff) if i not in y]", "# comment <&>", "", "raise ValueError(None)",
    "const f = async (a) => `t ${a}`;", "/* c */ var r = /ab+c/gi;", "if (a === null) { throw new Error('x'); }", "é = 1",
])  # fmt: skip


@entry(code=st.lists(LINE, max_size=15).map("\n".join), language=st.sampled_from(sorted(LEXERS)), numbers=st.booleans())
def colour(code, language, numbers):
    return highlight(code, LEXERS[language](), HtmlFormatter(linenos=numbers, cssclass="code"))
