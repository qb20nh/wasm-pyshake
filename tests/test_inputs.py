from itertools import islice, product
from pathlib import Path

import pytest
from hypothesis import strategies as st

from wasm_pyshake.entry import Entry
from wasm_pyshake.inputs import Sampler, decode, encode
from wasm_pyshake.verify import smallest


def sampler(**strategies):
    return Sampler(Entry("m", "f", lambda **_: None, strategies))


def test_independent_samples_repeat_for_a_seed_and_differ_between_seeds():
    def take(seed):
        return list(islice(sampler(x=st.integers(), s=st.text()).independent(seed), 20))

    assert take(1) == take(1) != take(2)


def test_from_bytes_gives_none_when_the_bytes_make_no_input():
    s = sampler(x=st.integers().filter(lambda x: False))
    assert s.from_bytes(bytes(100)) is None


@pytest.mark.parametrize(
    "strategies, count",
    [
        ({"f": st.sampled_from("abc"), "n": st.integers(0, 4)}, 15),
        ({"x": st.none() | st.integers(0, 99), "b": st.booleans()}, 202),
        ({"x": st.lists(st.integers(0, 3), max_size=3)}, 85),
        ({"x": st.integers(0, 99).filter(lambda x: x % 2 == 0)}, 50),
        ({"x": st.integers(0, 9) | st.integers(5, 14)}, 15),
        ({"x": st.sampled_from([1, 1.0, True])}, 2),
        ({}, 1),
    ],
)
def test_exhaustive_lists_every_input_once(strategies, count):
    found = sampler(**strategies).exhaustive(1000)
    assert len(found) == len({encode(item) for item in found}) == count


def test_exhaustive_gives_up_on_unbounded_or_large_input():
    assert sampler(x=st.integers()).exhaustive(1000) is None
    assert sampler(x=st.integers(0, 1000)).exhaustive(1000) is None
    assert len(sampler(x=st.integers(0, 999)).exhaustive(1000)) == 1000


def test_covering_has_every_combination_of_finite_arguments():
    found = sampler(f=st.sampled_from("abc"), s=st.sampled_from("xyz"), t=st.text()).covering(100, 1)
    assert {(i["f"], i["s"]) for i in found} == set(product("abc", "xyz"))
    assert all(isinstance(i["t"], str) for i in found)


def test_encode_round_trip():
    value = {"a": [None, True, 2**70, -1, 1.5, "한😀\ud800", b"\0"], "b": {"c": (1, 2)}}
    assert decode(encode(value)) == value


@pytest.mark.parametrize("value", [Path("a"), {1}, [object()], {"k": 1j}])
def test_encode_rejects_what_javascript_cannot_send(value):
    name = {Path: "Path", set: "set", list: "object", dict: "complex"}
    expected = "Path" if isinstance(value, Path) else name[type(value)]
    with pytest.raises(TypeError, match=expected):
        encode({"x": value})


def test_sweeping_puts_each_character_first_somewhere():
    found = sampler(names=st.lists(st.text(max_size=8).map(lambda text: f"<{text}>"), max_size=3), n=st.integers()).sweeping()
    first = {name[1] for item in found for name in item["names"]}
    inside = {letter for item in found for name in item["names"] for letter in name[2:-1]}
    every = {chr(code) for code in range(128)}
    assert every <= first and every <= inside
    assert {chr(code) for code in range(128, 0x250)} <= first | inside
    assert all(len(name) <= 10 for item in found for name in item["names"])
    assert len(found) < 1000


def test_sweeping_stays_inside_the_alphabet():
    found = sampler(a=st.text("xyz", min_size=2, max_size=4), b=st.text("äß", max_size=1)).sweeping()
    assert {letter for item in found for letter in item["a"]} == set("xyz")
    assert {item["b"] for item in found} >= {"ä", "ß"}
    assert all(2 <= len(item["a"]) <= 4 for item in found)


def test_sweeping_needs_text():
    assert sampler(x=st.integers()).sweeping() == []


def test_inputs_have_the_form_in_which_javascript_sends_them():
    entry = Entry("app", "run", None, {"x": st.just((1.0, [(2.5, -0.0)], {"k": (3.0, "t")}, 1e300, True))})
    (found,) = Sampler(entry).varied(1)
    assert repr(found) == repr({"x": [1, [[2.5, -0.0]], {"k": [3, "t"]}, 1e300, True]})
    assert repr(next(Sampler(entry).independent(0))) == repr(found)


def test_the_simplest_wrong_input_has_that_form_too():
    entry = Entry("app", "run", None, {"x": st.tuples(st.integers(0, 9))})
    assert smallest(entry, lambda kwargs: kwargs["x"][0] > 3, {"x": [9]}) == {"x": [4]}


def test_each_character_can_also_start_a_text():
    sampler = Sampler(Entry("app", "run", None, {"texts": st.lists(st.text(st.characters(max_codepoint=0x1FF), max_size=9), max_size=3)}))
    first = {text[0] for value in sampler.sweeping(each=True) for text in value["texts"] if text}
    assert first >= {chr(n) for n in range(0x200)}


def test_every_seed_gives_other_inputs():
    # Python ignores the sign of a seed. Inputs to learn from were once those to check with.
    found = {seed: str(list(islice(sampler(x=st.integers()).independent(seed), 20))) for seed in (-2, -1, 0, 1, 2)}
    assert len(set(found.values())) == len(found)
