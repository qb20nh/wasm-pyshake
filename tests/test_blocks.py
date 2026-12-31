from wasm_pyshake.blocks import insure

OWNERS = [0, 0, 1, 1, 1, 2, 2]


def test_insure_keeps_functions_that_changed_late_whole():
    early, marks = bytes([1, 0, 1, 0, 0, 0, 0]), bytes([1, 0, 1, 1, 0, 0, 0])
    assert insure(OWNERS, early, marks, limit=0) == bytes([1, 0, 1, 1, 1, 0, 0])


def test_insure_keeps_functions_with_few_missing_blocks_whole():
    marks = bytes([1, 0, 1, 0, 0, 0, 0])
    assert insure(OWNERS, marks, marks, limit=1) == bytes([1, 1, 1, 0, 0, 0, 0])


def test_insure_never_adds_functions_that_did_not_run():
    assert insure(OWNERS, bytes(7), bytes(7)) == bytes(7)


def test_insure_keeps_some_functions_always():
    assert insure(OWNERS, bytes(7), bytes(7), always={2}) == bytes([0, 0, 0, 0, 0, 1, 1])
