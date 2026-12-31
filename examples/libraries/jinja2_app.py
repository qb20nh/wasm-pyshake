"""A web page from a Jinja2 template."""

from hypothesis import strategies as st
from jinja2 import DictLoader, Environment

from wasm_pyshake import entry

TEMPLATES = {
    "base.html": "<!doctype html><title>{% block title %}Shop{% endblock %}</title>{% block body %}{% endblock %}",
    "page.html": """{% extends "base.html" %}
{% macro price(value) %}<b>{{ "%.2f"|format(value) }}</b>{% endmacro %}
{% block title %}{{ title|title }}{% endblock %}
{% block body %}
<ul>
{%- for item in items|sort(attribute="name") if item.stock %}
  <li class="{{ loop.cycle('odd', 'even') }}">{{ loop.index }}. {{ item.name|trim }} {{ price(item.price) }}
  {%- if item.price > 100 %} (expensive){% elif not item.price %} (free){% endif %}</li>
{%- else %}
  <li>Nothing to buy</li>
{%- endfor %}
</ul>
{% set total = items|sum(attribute="price") %}{{ total|round(2) }} {{ items|map(attribute="name")|join(", ")|truncate(40) }}
{% endblock %}""",
}
ITEM = st.fixed_dictionaries({
    "name": st.text("abc <>&'\"é", min_size=1, max_size=12), "price": st.integers(0, 200), "stock": st.booleans(),
})  # fmt: skip


@entry(title=st.text(st.characters(max_codepoint=0x24F), max_size=20), items=st.lists(ITEM, max_size=8))
def page(title, items):
    environment = Environment(loader=DictLoader(TEMPLATES), autoescape=True)
    return environment.get_template("page.html").render(title=title, items=items)
