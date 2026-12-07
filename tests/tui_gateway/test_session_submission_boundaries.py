"""External submissions and session boundaries through native gateway fixtures."""

import os
import sys
import types

import pytest

from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_read import conversation
from tests.fixtures.storage_seed import seed_messages, seed_session
from tui_gateway import server


@pytest.fixture
def session_record(monkeypatch):
    monkeypatch.setattr(server, "_schedule_agent_build", lambda *_a, **_kw: None)
    monkeypatch.setattr(server, "_schedule_session_cap_enforcement", lambda: None)
    sessions = []

    def create(**extra):
        response = server.handle_request({"id": "create", "method": "session.create",
                                          "params": {"source": "desktop"}})
        assert "result" in response, response
        sid = response["result"]["session_id"]
        sessions.append(sid)
        session = server._sessions[sid]
        session.update(extra)
        return session

    yield create
    for sid in sessions:
        session = server._sessions.pop(sid, None)
        if session and (lease := session.get("active_session_lease")) is not None:
            lease.release()


def test_external_prompt_never_triggers_typed_voice_stop(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "tools.voice_mode",
        types.SimpleNamespace(
            is_voice_stop_phrase=lambda _text: (_ for _ in ()).throw(
                AssertionError("external prompts must bypass the voice stop matcher")
            )
        ),
    )
    monkeypatch.setenv("HERMES_VOICE", "1")

    resp = server.dispatch(
        {
            "id": "external-stop",
            "method": "prompt.submit",
            "params": {
                "session_id": "missing-sid",
                "text": "stop",
                "preserve_session_transport": True,
                "external_submission_id": "gas-city-request-1",
            },
        }
    )

    assert resp.get("result") != {"voice_stopped": True}
    assert os.environ["HERMES_VOICE"] == "1"



def test_prompt_submit_longer_text_not_consumed_in_voice_mode(monkeypatch):
    """"stop the build" while voice is on must reach the agent path."""
    monkeypatch.setitem(
        sys.modules,
        "tools.voice_mode",
        types.SimpleNamespace(
            is_voice_stop_phrase=lambda t: t.strip().lower().strip(".!?") == "stop"
        ),
    )
    monkeypatch.setenv("HERMES_VOICE", "1")

    resp = server.dispatch(
        {
            "id": "typed-long",
            "method": "prompt.submit",
            "params": {"session_id": "missing-sid", "text": "stop the build"},
        }
    )

    assert resp.get("result") != {"voice_stopped": True}



def test_reset_session_agent_clears_session_overrides(monkeypatch, session_record):
    """/new is a full conversation boundary: session-scoped /model, /reasoning,
    and /fast overrides do NOT carry into the fresh agent — it re-derives
    everything from config.yaml (#48055, #23131)."""
    captured = {}
    failures = []
    new_agent = types.SimpleNamespace(model="openai/gpt-5.4", service_tier="")
    session = session_record(
        agent=types.SimpleNamespace(
            model="openai/gpt-5.4",
            reasoning_config={"enabled": True, "effort": "high"},
            service_tier="",
        ),
        model_override={"model": "openai/gpt-5.4"},
        create_reasoning_override={"enabled": True, "effort": "high"},
        create_service_tier_override="",
        queued_prompt={
            "text": "external wake",
            "transport": object(),
            "external_submission_id": "gas-city-request-1",
        },
    )

    def make_agent(*_args, **kwargs):
        captured.update(kwargs)
        return new_agent

    monkeypatch.setattr(server, "_set_session_context", lambda _key: [])
    monkeypatch.setattr(server, "_clear_session_context", lambda _tokens: None)
    monkeypatch.setattr(server, "_make_agent", make_agent)
    monkeypatch.setattr(server, "_config_model_target", lambda: ("", ""))
    monkeypatch.setattr(server, "_load_show_reasoning", lambda: True)
    monkeypatch.setattr(server, "_load_tool_progress_mode", lambda: "all")
    monkeypatch.setattr(server, "_session_info", lambda *_args: {})
    monkeypatch.setattr(server, "_emit", lambda *_args: None)
    monkeypatch.setattr(
        server,
        "_emit_external_queue_failure",
        lambda *args: failures.append(args),
    )
    monkeypatch.setattr(server, "_restart_slash_worker", lambda *_args: None)

    server._reset_session_agent("sid", session)

    # No session overrides forwarded — fresh agent builds from config.
    assert "model_override" not in captured
    assert "reasoning_config_override" not in captured
    assert "service_tier_override" not in captured
    # And the session pins are gone so a later rebuild can't resurrect them.
    assert "model_override" not in session
    assert "create_reasoning_override" not in session
    assert "create_service_tier_override" not in session
    assert session["agent"] is new_agent
    assert failures == [
        (
            "sid",
            "gas-city-request-1",
            "External turn cancelled by session reset before it started",
        )
    ]
    assert session["queued_prompt"] is None



def test_reset_session_agent_refuses_to_corrupt_an_active_turn(monkeypatch, session_record):
    queued = {
        "text": "external wake",
        "transport": object(),
        "external_submission_id": "gas-city-request-1",
    }
    session = session_record(running=True, queued_prompt=queued)
    monkeypatch.setattr(
        server,
        "_make_agent",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("active session must not be rebuilt")
        ),
    )
    monkeypatch.setattr(
        server,
        "_emit_external_queue_failure",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("active owner's stream must not receive queue failure frames")
        ),
    )

    with pytest.raises(RuntimeError, match="while its turn is active"):
        server._reset_session_agent("sid", session)

    assert session["queued_prompt"] is queued
    assert session["running"] is True



def test_session_branch_stored_copies_parent_history_without_returning_transcript(monkeypatch, tmp_path, session_record):
    """Keep full private row metadata without transporting the parent's transcript."""
    db = open_persistence(profile_scope(home=tmp_path))
    seed_session(db, "parent", source="desktop")
    seed_messages(db, "parent", {"role": "user", "content": "first question", "timestamp": 1},
                  {"role": "assistant", "content": "first answer", "reasoning": "private reasoning",
                   "display_kind": "personality_switch", "timestamp": 2})
    monkeypatch.setattr(server, "_get_db", lambda: db)
    # Reuse the session fixture's lifecycle patches without starting an agent/provider.
    session_record()
    before = set(server._sessions)
    try:
        params = {"cols": 96, "parent_session_id": "parent", "source": "desktop",
                  "idempotency_key": "stored-branch-retry"}
        resp = server.handle_request({"id": "branch", "method": "session.branch_stored", "params": params})
        assert "result" in resp, resp
        history = server._sessions[resp["result"]["session_id"]]["history"]
        assert [message["content"] for message in history] == ["first question", "first answer"]
        assert history[1]["reasoning"] == "private reasoning"
        assert history[1]["display_kind"] == "personality_switch"
        assert history[1]["timestamp"] == 2
        assert resp["result"]["message_count"] == 2
        assert resp["result"].get("messages_omitted") is True
        assert "messages" not in resp["result"]
        retry = server.handle_request({"id": "retry", "method": "session.branch_stored", "params": params})
        assert retry["result"]["session_id"] == resp["result"]["session_id"]
        assert retry["result"]["stored_session_id"] == resp["result"]["stored_session_id"]
        assert retry["result"]["message_count"] == 2
        assert retry["result"]["messages_omitted"] is True
        assert "messages" not in retry["result"]
        copied = conversation(db, resp["result"]["stored_session_id"])
        assert [row["content"] for row in copied] == ["first question", "first answer"]
        assert copied[1]["reasoning"] == "private reasoning"
        assert copied[1]["display_kind"] == "personality_switch"
    finally:
        for sid in set(server._sessions) - before:
            server._sessions.pop(sid, None)
        server._idempotency_keys.pop("stored-branch-retry", None)
        db.close()


@pytest.mark.parametrize("failure_phase", ["prepare", "configuration"])
@pytest.mark.parametrize("successor", [False, True])
def test_queued_preparation_failure_releases_only_its_claim(monkeypatch, session_record, failure_phase, successor):
    owner = object()
    monkeypatch.setattr(server, "_live_transports", {owner})
    external_id = "literal:request-1" if failure_phase == "prepare" else None
    queued = {"text": "wake", **({"external_submission_id": external_id} if external_id else {})}
    session = session_record(transport=owner, queued_prompt=queued)
    failures = []
    newer_claim = object()
    turns = []

    def fail(*_args, **_kwargs):
        if successor:
            session["_notif_turn_claim"] = newer_claim
            session["running"] = True
        raise RuntimeError("dispatch preparation failed")

    target = "_replace_queued_user_row_for_turn" if failure_phase == "prepare" else "_session_uses_compute_host"
    monkeypatch.setattr(server, target, fail)
    monkeypatch.setattr(server, "_run_prompt_submit", lambda *_args, **_kwargs: turns.append(True))
    monkeypatch.setattr(server, "_emit_external_queue_failure", lambda *args: failures.append(args))
    assert server._drain_queued_prompt("drain", "sid", session) is True
    assert turns == []
    assert session["running"] is successor
    if successor:
        assert session["_notif_turn_claim"] is newer_claim
    else:
        assert "_notif_turn_claim" not in session
    assert failures == ([("sid", external_id, "External turn failed before dispatch completed")] if external_id else [])


@pytest.mark.parametrize("ledger", ["queued", "unknown"])
@pytest.mark.parametrize("successor", [False, True])
def test_external_queue_ownership_refusal_closes_receipt_and_claim(monkeypatch, tmp_path, session_record, ledger, successor):
    db = open_persistence(profile_scope(home=tmp_path))
    monkeypatch.setattr(server, "_get_db", lambda: db)
    owner = object()
    monkeypatch.setattr(server, "_live_transports", {owner})
    session = session_record(transport=owner, running=True)
    key = session["session_key"]
    seed_session(db, key, source="desktop")
    events = []
    newer_claim = object()

    def emit(event, sid, payload=None, **_kw):
        events.append((event, payload or {}))
        if successor and event == "message.complete":
            # The refusal's terminal event can let a different turn claim the
            # now-idle session before this dispatcher returns.
            session["_notif_turn_claim"] = newer_claim
            session["running"] = True

    monkeypatch.setattr(server, "_emit", emit)
    external_id = "literal:request-1"
    try:
        accepted = server._handle_busy_submit("accept", "sid", session, "wake", owner, queued=True,
                                               external_submission_id=external_id)
        assert accepted["result"]["status"] == "queued"
        before = conversation(db, key)
        epoch = db.runtime.begin_epoch(instance_id="canonical-owner")
        db.admissions.admit(epoch=epoch, principal_id="owner", session_id=key, request_id="canonical-1",
                            payload={"text": "canonical work"})
        if ledger == "unknown":
            db.admissions.claim(epoch=epoch, session_id=key)
            epoch = db.runtime.begin_epoch(instance_id="replacement-owner")
            db.admissions.recover(epoch=epoch)
        session["running"] = False
        assert server._drain_queued_prompt("drain", "sid", session) is True
        assert session["running"] is successor
        if successor:
            assert session["_notif_turn_claim"] is newer_claim
        else:
            assert "_notif_turn_claim" not in session
        assert conversation(db, key) == before
        assert db.runtime.pending_ledger_status(key) is not None
        starts = [payload for event, payload in events if event == "message.start"]
        terminals = [payload for event, payload in events if event == "message.complete"]
        assert starts == [{"external_submission_id": external_id}]
        assert len(terminals) == 1
        assert terminals[0]["external_submission_id"] == external_id
        assert terminals[0]["status"] == "error"
    finally:
        db.close()
