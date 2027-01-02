import pytest
from hypothesis import strategies as st

from wasm_pyshake.entry import Entry
from wasm_pyshake.verify import (
    Corpus,
    Outcome,
    check_deterministic,
    expected,
    jobs_that_fit,
    mismatch,
    smallest,
    upper_bound,
)


def make(function, **strategies):
    return Entry("app", function.__name__, function, strategies)


def test_upper_bound_without_failures():
    assert upper_bound(0, 300) == pytest.approx(0.00994, abs=1e-4)


def test_upper_bound_with_failures():
    assert upper_bound(5, 5) == 1.0
    assert upper_bound(3, 100) == pytest.approx(0.0757, abs=1e-3)
    assert upper_bound(0, 0) == 1.0


def test_upper_bound_of_many_trials():
    assert upper_bound(300, 3000) == pytest.approx(0.1096, abs=2e-4)
    assert upper_bound(999_999, 1_000_000) < 1
    assert upper_bound(1, 100_000) == pytest.approx(4.744e-5, rel=1e-3)


def test_same_exception_on_both_sides_is_no_failure():
    def fails(x):
        raise KeyError(x)

    wanted = expected(make(fails), {"x": 1})
    assert wanted == Outcome(error="KeyError: 1")
    assert mismatch(Outcome(error="KeyError: 1", missing="code"), wanted) is None


def test_mismatch_describes_both_sides():
    assert "'a'" in mismatch(Outcome("a"), Outcome("b")) and "'b'" in mismatch(Outcome("a"), Outcome("b"))
    assert "KeyError" in mismatch(Outcome("a"), Outcome(error="KeyError: 1"))
    assert mismatch(Outcome("a"), Outcome("A"), lambda x, y: x.lower() == y.lower()) is None
    assert mismatch(Outcome("a"), Outcome(b"a"))


def test_expected_wants_bytes_or_text():
    def number():
        return 1

    assert expected(make(number), {}).error == "TypeError: number() must return bytes or str, not int"


def test_nondeterministic_entry_is_explained(tmp_path):
    (tmp_path / "clock_app.py").write_text(
        "import time\nfrom hypothesis import strategies as st\nfrom wasm_pyshake import entry\n"
        "@entry(x=st.integers())\ndef run(x): return str(time.time_ns())\n"
        "@entry(x=st.integers())\ndef calm(x): return str(x)\n"
    )
    with pytest.raises(SystemExit, match="seed"):
        check_deterministic("clock_app:run", [tmp_path], [{"x": 1}])
    check_deterministic("clock_app:calm", [tmp_path], [{"x": 1}, {"x": 2}])


def test_smallest_finds_the_least_failing_input():
    entry = make(lambda x, s: "", x=st.integers(0, 1000), s=st.text())
    assert smallest(entry, lambda kwargs: kwargs["x"] > 100, {"x": 900, "s": "abc"}) == {"x": 101, "s": ""}


def test_smallest_keeps_an_input_that_it_cannot_find_again():
    entry = make(lambda x: "", x=st.integers(0, 10**9))
    odd = {"x": 123456789}
    assert smallest(entry, lambda kwargs: kwargs == odd, odd) == odd


def test_corpus_round_trip(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    items = [{"x": 1.5, "b": b"\0"}, {"x": "😀\ud800", "b": None}]
    for item in [*items, items[0]]:
        corpus.add(item)
    assert sorted(Corpus(tmp_path / "corpus").load(), key=str) == sorted(items, key=str)
    assert len(list((tmp_path / "corpus").iterdir())) == 2


def test_the_simplest_failing_input_is_found_although_the_time_runs_out():
    calls = []

    def fails(kwargs):
        calls.append(kwargs)
        return len(calls) < 10 and kwargs["x"] >= 10

    entry = Entry("app", "run", None, {"x": st.integers(0, 1000)})
    found = smallest(entry, fails, {"x": 900})
    assert 10 <= found["x"] <= 900


@pytest.mark.parametrize("free, jobs", [(1, 1), (5, 2), (64, 8)])
def test_fewer_calls_run_at_once_when_memory_is_short(monkeypatch, tmp_path, free, jobs):
    (tmp_path / "meminfo").write_text(f"MemTotal: 99999999 kB\nMemAvailable: {free << 20} kB\n")
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    assert jobs_that_fit(tmp_path / "meminfo") == jobs
    assert jobs_that_fit(tmp_path / "absent") == 8
