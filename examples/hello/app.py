from hypothesis import strategies as st

from wasm_pyshake import entry


@entry(name=st.text(max_size=20), times=st.integers(0, 5))
def greet(name, times):
    if name == "bad":
        raise ValueError("bad name")
    return name * times
