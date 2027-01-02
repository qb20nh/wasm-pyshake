"""YAML to JSON and back, with PyYAML."""

import json

import yaml
from hypothesis import strategies as st

from wasm_pyshake import entry

VALUE = st.recursive(
    st.none() | st.booleans() | st.integers(-1000, 10**6) | st.integers(-999, 999).map(lambda n: n / 8)
    | st.text("ab1 :-#'\"\né", max_size=12),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text("abc", min_size=1, max_size=4), inner, max_size=4),
    max_leaves=12,
)  # fmt: skip


def write(value, flow):
    return yaml.safe_dump(value, default_flow_style=flow, allow_unicode=True, sort_keys=False)


@entry(text=st.builds(write, VALUE, st.sampled_from([True, False, None])))
def convert(text):
    value = yaml.safe_load(text)
    return json.dumps(value) + "\n" + yaml.safe_dump(value)
