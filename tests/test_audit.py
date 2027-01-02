from wasm_pyshake.audit import merged


def test_notes_stay_when_no_call_of_another_run_got_to_its_end():
    # Such a run has no notes, or not for all bytes.
    assert merged(b"\0\3\1\2", b"") == merged(b"", b"\0\3\1\2") == b"\0\3\1\2"
    assert merged(b"\0\3\1\2", b"\2\0") == b"\2\3\1\2"
