"""The order of the steps, with stand-ins for the slow ones."""

import pytest
from hypothesis import strategies as st

from wasm_pyshake.build import Settings, improve
from wasm_pyshake.entry import Entry
from wasm_pyshake.verify import Corpus, Outcome


class FakeSmall:
    """A small build that has code for the inputs it was measured with, by ``need``."""

    def __init__(self, need, wrong=lambda kwargs: False, new_blocks=lambda kwargs: 0):
        self.need, self.wrong, self.new_blocks = need, wrong, new_blocks
        self.has, self.added, self.rounds, self.checked = set(), [], 0, []

    def add(self, inputs):
        self.added += inputs
        self.pending = list(inputs)

    def measure(self):
        self.has |= {self.need(kwargs) for kwargs in self.pending}
        found = [Outcome(blocks=self.new_blocks(kwargs)) for kwargs in self.pending]
        self.pending = []
        return found

    def write(self, insurance, mode):
        self.rounds += 1

    def run(self, inputs, full):
        self.checked.append(list(inputs))
        return [
            Outcome("wrong" if self.wrong(k) else str(k["x"]), missing=None if self.need(k) in self.has else "code")
            for k in inputs
        ]


    whole = "right"

    def run_whole(self, inputs):
        return [Outcome("wrong" if self.whole == "wrong" else str(k["x"])) for k in inputs]


def entry(**strategies):
    return Entry("app", "run", lambda x, **_: str(x), strategies)


def settings(tmp_path, **changes):
    return Settings(**{"seconds": 0.2, "samples": 40, "rounds": 5, "corpus": Corpus(tmp_path / "corpus"), **changes})


def test_input_that_needed_the_full_build_joins_next_measurement(tmp_path):
    small = FakeSmall(need=lambda k: k["x"] % 300)
    options = settings(tmp_path, samples=4, seconds=0.01, rounds=3)
    improve(entry(x=st.integers(0, 10**9)), small, options)
    assert small.rounds > 1
    saved = options.corpus.load()
    assert saved and all(kwargs in small.checked[0] + small.checked[1] + small.checked[-1] for kwargs in saved)
    assert any(kwargs in small.added for kwargs in saved)


def test_each_round_draws_new_samples(tmp_path):
    small = FakeSmall(need=lambda k: k["x"])  # Nothing is ever enough.
    improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path, rounds=3))
    # The last ones are the samples. Those before them are variations of older inputs.
    values = [{k["x"] for k in inputs[-40:] if k["x"] > 10**5} for inputs in small.checked]
    assert len(values) == 3 and not values[0] & values[1] and not values[1] & values[2]


def test_the_bound_counts_only_independent_samples_of_the_last_round(tmp_path):
    small = FakeSmall(need=lambda k: k["x"] % 2)
    result = improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path))
    assert (result.trials, result.failures) == (40, 0)
    assert result.bound == pytest.approx(0.0722, abs=1e-3)
    assert len(small.checked[-1]) >= result.trials


def test_wrong_result_fails_the_build_and_saves_the_smallest_input(tmp_path):
    small = FakeSmall(need=lambda k: 0, wrong=lambda k: k["x"] > 1000)
    with pytest.raises(SystemExit, match="'wrong'"):
        improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path))
    assert Corpus(tmp_path / "corpus").load() == [{"x": 1001}]


def test_saved_inputs_are_always_measured_and_checked(tmp_path):
    options = settings(tmp_path)
    options.corpus.add({"x": 123456789})
    small = FakeSmall(need=lambda k: 0)
    improve(entry(x=st.integers(0, 10**9)), small, options)
    assert {"x": 123456789} in small.added and {"x": 123456789} in small.checked[-1]


def test_finite_input_is_checked_completely(tmp_path):
    small = FakeSmall(need=lambda k: (k["x"], k["way"]))
    result = improve(entry(x=st.integers(0, 4), way=st.sampled_from("abc")), small, settings(tmp_path))
    assert result.complete == 15 and result.rounds == 1 and result.bound is None
    assert len(small.checked[-1]) == 15


def test_strip_mode_fails_when_samples_need_removed_code(tmp_path):
    small = FakeSmall(need=lambda k: k["x"])
    with pytest.raises(SystemExit, match="left out"):
        improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path, mode="strip", rounds=2))


def test_every_combination_of_finite_arguments_is_measured(tmp_path):
    small = FakeSmall(need=lambda k: 0)
    improve(entry(x=st.integers(), way=st.sampled_from("abc"), flag=st.booleans()), small, settings(tmp_path))
    assert {(k["way"], k["flag"]) for k in small.added} == {(w, f) for w in "abc" for f in (True, False)}


def test_inputs_with_new_blocks_are_varied_further(tmp_path):
    # Python takes no branch here: only the blocks tell that 5 is worth following.
    small = FakeSmall(need=lambda k: 0, new_blocks=lambda k: int(k["x"] % 1000 == 5))
    result = improve(entry(x=st.integers(0, 10**6)), small, settings(tmp_path, seconds=0.5))
    assert result.guided > 0


def test_a_difference_between_platforms_is_explained(tmp_path):
    small = FakeSmall(need=lambda k: 0, wrong=lambda k: k["x"] > 1000)
    small.whole = "wrong"
    with pytest.raises(SystemExit, match="order of a set"):
        improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path))
    small = FakeSmall(need=lambda k: 0, wrong=lambda k: k["x"] > 1000)
    with pytest.raises(SystemExit) as caught:
        improve(entry(x=st.integers(0, 10**9)), small, settings(tmp_path))
    assert "order of a set" not in str(caught.value)
