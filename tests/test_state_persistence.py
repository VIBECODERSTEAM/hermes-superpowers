import importlib


def test_claim_finish_survives_module_reload(tmp_path, monkeypatch):
    state_file = tmp_path / "superpowers-state.json"
    monkeypatch.setenv("SUPERPOWERS_STATE", str(state_file))
    import state

    key = state.advisory_key("coding", "t_0001", 42)
    outcome, rec = state.claim_advisory(key, timeout_s=15.0, now=1000.0)
    assert outcome == "claimed"
    assert rec["status"] == "pending"
    assert rec["deadline_at"] == 1015.0

    state.finish_advisory(key, "completed", note="posted", now=1003.0)

    # Simulate gateway/worker process restart by reloading state module
    reloaded = importlib.reload(state)
    outcome2, rec2 = reloaded.claim_advisory(key, timeout_s=15.0, now=1005.0)
    assert outcome2 == "already_done"
    assert rec2["status"] == "completed"


def test_pending_entry_blocks_duplicate_claim_until_deadline_then_expires_to_timed_out(tmp_path, monkeypatch):
    state_file = tmp_path / "superpowers-state.json"
    monkeypatch.setenv("SUPERPOWERS_STATE", str(state_file))
    import state

    key = state.advisory_key("default", "t_0002", 7)
    outcome1, _ = state.claim_advisory(key, timeout_s=15.0, now=2000.0)
    assert outcome1 == "claimed"

    outcome2, rec2 = state.claim_advisory(key, timeout_s=15.0, now=2005.0)
    assert outcome2 == "in_flight"
    assert rec2["status"] == "pending"

    # Past deadline -> transitions atomically to timed_out and does NOT re-claim
    outcome3, rec3 = state.claim_advisory(key, timeout_s=15.0, now=2016.0)
    assert outcome3 == "timed_out"
    assert rec3["status"] == "timed_out"

    reloaded = importlib.reload(state)
    rec4 = reloaded.get_advisory(key, now=2020.0)
    assert rec4 is not None
    assert rec4["status"] == "timed_out"


def test_corrupt_state_file_recovers_cleanly(tmp_path, monkeypatch):
    state_file = tmp_path / "superpowers-state.json"
    state_file.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setenv("SUPERPOWERS_STATE", str(state_file))
    import state

    key = state.advisory_key("default", "t_0003", 1)
    outcome, rec = state.claim_advisory(key, timeout_s=10.0, now=3000.0)
    assert outcome == "claimed"
    assert rec["status"] == "pending"


def test_lock_file_does_not_grow_across_repeated_polls(tmp_path, monkeypatch):
    state_file = tmp_path / "superpowers-state.json"
    monkeypatch.setenv("SUPERPOWERS_STATE", str(state_file))
    import state

    key = state.advisory_key("default", "t_0004", 9)
    state.claim_advisory(key, timeout_s=10.0, now=4000.0)
    for i in range(25):
        state.get_advisory(key, now=4001.0 + i * 0.01)
    lock_file = state_file.with_suffix(state_file.suffix + ".lock")
    assert lock_file.exists()
    assert lock_file.stat().st_size <= 1
