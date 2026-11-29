"""RPC-level tests for ``session.brief`` (tui_gateway).

The desktop Brief pane keys by the SELECTED stored session id, and most conversations a user
clicks in the list are not live in this process. ``session.brief`` therefore resolves like
``session.archive``: a live runtime id first, else a stored id/key through the profile db.
Regression: the handler was session-scoped only, so every non-live selection errored and the
pane kept showing the previous conversation's brief.
"""

import pytest

import tui_gateway.server as srv
import tui_gateway.methods_session  # Registers the RPC methods.
from persistence.conversation.sessions import NewSession
from persistence.conversation.messages import NewMessage

pytest_plugins = ("tests._fixtures.native_compaction_store",)


@pytest.fixture
def db(tmp_path, monkeypatch, native_store):
    database = native_store(tmp_path / "state.db")
    monkeypatch.setattr(srv, "_get_db", lambda: database)
    try:
        yield database
    finally:
        database.close()


def _call(method: str, params: dict) -> dict:
    return srv._methods[method](1, params)


def _brief(goal: str) -> dict:
    return {
        "version": 1, "goal": goal, "status": "s", "completed": [], "blockers": [], "decisions": [],
        "updated_at": 1.0, "message_count": 2,
    }


def test_brief_resolves_stored_id_without_live_session(db):
    db.sessions.create(NewSession("stored-chat", "desktop"))
    assert db.sessions.set_brief("stored-chat", _brief("ship it"))
    assert srv._find_live_session_by_key("stored-chat") is None

    envelope = _call("session.brief", {"session_id": "stored-chat"})
    assert "error" not in envelope, envelope
    assert envelope["result"]["brief"]["goal"] == "ship it"


def test_brief_is_null_for_a_stored_session_without_one(db):
    db.sessions.create(NewSession("fresh", "desktop"))
    envelope = _call("session.brief", {"session_id": "fresh"})
    assert "error" not in envelope, envelope
    assert envelope["result"]["brief"] is None


def test_brief_requires_a_session_id(db):
    assert _call("session.brief", {})["error"]["code"] == 4006


def test_task_hierarchy_crosses_result_and_event_contracts():
    """Neither reconnect snapshots nor refresh events may strip resumable parent context."""
    from tui_gateway.contracts.events import SessionBriefPayload
    from tui_gateway.contracts.sessions import SessionBriefResult

    parent = {"id": "bridge", "parent_id": None, "goal": "Investigating the Mayor ↔ Hermes bridge",
              "status": "paused", "detail": "Return after fixing the brief"}
    child = {"id": "brief", "parent_id": "bridge", "goal": "Fixing conversation summaries",
             "status": "in_progress", "detail": "Task model implementation underway"}
    brief = {**_brief("Fixing conversation summaries"), "version": 3, "tasks": [parent, child]}
    brief.pop("decisions")
    snapshot = SessionBriefResult.model_validate({"brief": brief}).model_dump()
    update = SessionBriefPayload.model_validate({"session_id": "chat", "brief": brief}).model_dump()
    assert snapshot["brief"]["tasks"] == update["brief"]["tasks"] == [parent, child]


def test_agent_refresh_persists_native_brief_and_notifies_committed_merge(db, monkeypatch):
    import json
    from types import SimpleNamespace

    from agent import session_brief

    db.sessions.create(NewSession("native-agent", "desktop"))
    db.sessions.create(NewSession("sibling", "desktop"))
    parent = {"id": "repair", "parent_id": None, "goal": "Repair sync",
              "status": "in_progress", "detail": "Inspecting"}
    prior = dict(version=3, goal="Repair sync", status="Inspecting", tasks=[parent],
                 completed=[], blockers=[], updated_at=1.0, message_count=2)
    assert db.sessions.set_brief("native-agent", prior)
    assert db.sessions.set_brief("sibling", prior)
    paused = dict(parent, status="paused", detail="Resume after permissions")
    seen = []
    failures = []

    def reply(**kwargs):
        # The generator has already read the old brief. A concurrent refresh
        # must survive its omitted task and the callback must receive the merge.
        assert db.sessions.set_brief("native-agent", dict(prior, tasks=[paused], updated_at=2.0))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(
            dict(goal="Explain permissions", status="Permissions explained", tasks=[], blockers=[]))))])

    monkeypatch.setattr(session_brief, "call_llm", reply)
    monkeypatch.setattr(session_brief, "_brief_config", dict)
    monkeypatch.setattr(session_brief, "brief_enabled", lambda: True)
    agent = SimpleNamespace(persistence=db, _session_db=db, session_id="native-agent",
                            _session_db_created=True, platform="desktop",
                            _on_session_brief=seen.append,
                            _emit_auxiliary_failure=lambda *args: failures.append(args))
    thread = session_brief.maybe_update_brief(agent, [
        dict(role="user", content="Repair sync"), dict(role="assistant", content="Inspecting"),
        dict(role="user", content="First explain permissions"),
        dict(role="assistant", content="Permissions explained; sync repair paused.")])
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()
    assert failures == []
    stored = db.sessions.get_brief("native-agent")
    assert stored["goal"] == "Explain permissions"
    assert stored["tasks"] == [paused]
    assert seen == [stored]
    assert db.sessions.get_brief("sibling") == prior


def test_agent_legacy_refresh_reads_native_display_history_not_undone_turns(db, monkeypatch):
    import json
    from types import SimpleNamespace

    from agent import session_brief

    db.sessions.create(NewSession("legacy-agent", "desktop"))
    db.messages.append("legacy-agent", NewMessage("user", "Investigate Mayor to Hermes bridge"))
    db.messages.append("legacy-agent", NewMessage("assistant", "Bridge investigation delivered"))
    db.messages.compact("legacy-agent", [NewMessage("user", "Check bridge progress")])
    undone = db.messages.append("legacy-agent", NewMessage("user", "UNDONE REQUEST: replace the bridge"))
    assert db.messages.deactivate_message("legacy-agent", undone)
    assert db.sessions.set_brief("legacy-agent", dict(_brief("Check in"), version=2))
    captured = []
    seen = []
    failures = []
    reply = dict(goal="Check Mayor to Hermes bridge", status="Mayor reply pending", tasks=[], blockers=[])
    monkeypatch.setattr(session_brief, "_brief_config", dict)
    monkeypatch.setattr(session_brief, "call_llm", lambda **kwargs: captured.append(kwargs) or SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))]))
    session_brief.update_session_brief(db, "legacy-agent", [
        dict(role="user", content="Check bridge progress"), dict(role="assistant", content="Mayor reply pending")],
        message_count=2, brief_callback=seen.append,
        failure_callback=lambda *args: failures.append(args))
    assert failures == []
    assert len(captured) == 1
    evidence = captured[0]["messages"][1]["content"]
    assert "Investigate Mayor to Hermes bridge" in evidence
    assert "Bridge investigation delivered" in evidence
    assert "UNDONE REQUEST" not in evidence
    assert seen == [db.sessions.get_brief("legacy-agent")]
    assert seen[0]["goal"] == reply["goal"]


def test_agent_brief_failure_callback_is_logged_without_failing_turn(db, monkeypatch, caplog):
    from agent import session_brief

    db.sessions.create(NewSession("failed-brief", "desktop"))

    def unavailable(**kwargs):
        raise RuntimeError("auxiliary transport unavailable")

    def failed_notice(task, error):
        assert task == "session_brief"
        assert str(error) == "auxiliary transport unavailable"
        raise RuntimeError("event transport unavailable")

    monkeypatch.setattr(session_brief, "call_llm", unavailable)
    monkeypatch.setattr(session_brief, "_brief_config", dict)
    session_brief.update_session_brief(db, "failed-brief", [dict(role="user", content="Inspect sync")],
                                      message_count=1, failure_callback=failed_notice)
    assert db.sessions.get_brief("failed-brief") is None
    assert "Session brief failure callback failed for failed-brief" in caplog.text
    assert "event transport unavailable" in caplog.text


@pytest.mark.parametrize("override", [
    {"_delegate_depth": 1}, {"_persist_disabled": True}, {"platform": "cron"},
    {"platform": "subagent"}, {"_session_db_created": False}, {"persistence": None},
])
def test_native_brief_guards_skip_auxiliary_work(db, monkeypatch, override):
    from types import SimpleNamespace

    from agent import session_brief

    monkeypatch.setattr(session_brief, "brief_enabled", lambda: True)

    def must_not_spawn(*args, **kwargs):
        pytest.fail("guarded brief must not spawn auxiliary work")

    monkeypatch.setattr("agent.memory_provider.spawn_context_thread", must_not_spawn)
    state = dict(persistence=db, _session_db=db, session_id="guarded", _session_db_created=True,
                 platform="desktop", _persist_disabled=False, _delegate_depth=0)
    state.update(override)
    assert session_brief.maybe_update_brief(SimpleNamespace(**state), [
        dict(role="user", content="Inspect sync"), dict(role="assistant", content="Inspected")]) is None
