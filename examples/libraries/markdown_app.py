"""Markdown to HTML, with markdown-it-py."""

from hypothesis import strategies as st
from markdown_it import MarkdownIt

from wasm_pyshake import entry

WORDS = st.sampled_from(["word", "*soft*", "**strong**", "`code`", "[link](https://example.com 'title')", "![](a.png)",
                         "a < b & c", "~~gone~~", "\\*", "&copy;", "<https://example.com>", "é"])  # fmt: skip
LINE = st.lists(WORDS, min_size=1, max_size=6).map(" ".join)
BLOCK = st.one_of(
    LINE,
    st.builds(lambda level, line: "#" * level + " " + line, st.integers(1, 6), LINE),
    st.lists(LINE, min_size=1, max_size=4).map(lambda lines: "\n".join(f"- {line}" for line in lines)),
    st.lists(LINE, min_size=1, max_size=4).map(lambda lines: "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1))),
    LINE.map(lambda line: f"> {line}\n> - {line}"),
    LINE.map(lambda line: f"```python\n{line}\n```"),
    LINE.map(lambda line: f"| a | b |\n|---|:-:|\n| {line} | 2 |"),
    st.just("---"),
)


@entry(text=st.lists(BLOCK, max_size=8).map("\n\n".join))
def html(text):
    return MarkdownIt("commonmark").enable(["table", "strikethrough"]).render(text)
