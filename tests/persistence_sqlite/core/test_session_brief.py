"""Session brief storage: one document per row, resolved across the compression lineage."""
import pytest

from persistence.sqlite.conversation._store.sessions import create_session
from persistence.sqlite.conversation._store.messages import append_message
from persistence.sqlite.conversation._store.compression import publish_compression_child


@pytest.fixture
def db(backend, scope_a):
    return backend.open(scope_a)


def _compress(db, parent, child):
    holder = f"holder-{child}"
    assert db.coordination.try_acquire_compression_lock(session_id=parent, holder=holder, ttl_seconds=60)
    publish_compression_child(db.holder(),
        parent_session_id=parent, child_session_id=child, source="tui", system_prompt="p",
        messages=[{"role": "user", "content": f"summary for {child}"}], compression_lock_holder=holder)


def _brief(goal, count):
    return {"version": 1, "goal": goal, "status": "s", "completed": [], "blockers": [], "decisions": [],
            "updated_at": 1.0, "message_count": count}


def test_brief_written_before_compression_is_readable_from_the_child(db):
    create_session(db.holder(), "root", "tui")
    append_message(db.holder(), "root", "user", "hello")
    assert db.sessions.get_brief("root") is None
    assert db.sessions.set_brief("root", _brief("ship it", 2))
    _compress(db, "root", "tip")
    assert db.sessions.get_brief("tip")["goal"] == "ship it"
    assert "decisions" not in db.sessions.get_brief("tip")


def test_newer_brief_on_the_tip_shadows_the_root(db):
    create_session(db.holder(), "root", "tui")
    append_message(db.holder(), "root", "user", "hello")
    db.sessions.set_brief("root", _brief("old", 2))
    _compress(db, "root", "tip")
    db.sessions.set_brief("tip", _brief("new", 3))
    assert db.sessions.get_brief("tip")["goal"] == "new"
    assert db.sessions.get_brief("root")["goal"] == "old"


def test_refresh_order_accepts_compaction_and_rejects_stale_write(db):
    create_session(db.holder(), "s", "tui")
    newer = _brief("new", 4)
    assert db.sessions.set_brief("s", newer)
    compacted = _brief("compacted", 2)
    compacted["updated_at"] = 2.0
    assert db.sessions.set_brief("s", compacted)
    stale = _brief("old", 4)
    stale["updated_at"] = 1.5
    assert db.sessions.set_brief("s", stale) is False
    assert db.sessions.get_brief("s")["goal"] == "compacted"


def test_brief_reopen_and_corrupt_tip_fall_back_without_rewriting(db, backend, scope_a):
    from persistence.sqlite._holder import StoreHolder
    from persistence.sqlite.conversation._store.brief import get_session_brief

    create_session(db.holder(), "root", "tui")
    assert db.sessions.set_brief("root", _brief("durable goal", 3))
    _compress(db, "root", "tip")
    db.holder()._execute_write(lambda conn: conn.execute(
        "UPDATE sessions SET brief_json = ? WHERE id = ?", ("{bad json", "tip")))
    path = db.holder().db_path
    backend.reopen()
    reopened = backend.open(scope_a)
    assert reopened.sessions.get_brief("tip")["goal"] == "durable goal"
    backend.reopen()
    reader = StoreHolder(path, read_only=True)
    try:
        before = [tuple(row) for row in reader._read_all("SELECT id, brief_json FROM sessions ORDER BY id")]
        assert get_session_brief(reader, "tip")["goal"] == "durable goal"
        assert [tuple(row) for row in reader._read_all("SELECT id, brief_json FROM sessions ORDER BY id")] == before
    finally:
        reader.close()


def test_set_brief_on_missing_row_reports_false(db):
    assert db.sessions.set_brief("ghost", _brief("x", 1)) is False


def test_persistence_merges_explicit_task_updates_without_losing_inherited_work(db):
    create_session(db.holder(), "root", "tui")
    parent = dict(id="repair", parent_id=None, goal="Repair sync", status="paused", detail="Resume after review")
    child = dict(id="review", parent_id="repair", goal="Review sync logs", status="completed", detail="Review delivered")
    prior = dict(_brief("Review sync logs", 8), version=3, tasks=[parent, child])
    assert db.sessions.set_brief("root", prior)
    _compress(db, "root", "tip")
    update = dict(_brief("Resume sync repair", 2), version=3, updated_at=2,
        tasks=[dict(parent, status="in_progress")])
    assert db.sessions.set_brief("tip", update)
    assert db.sessions.get_brief("tip")["tasks"] == [dict(parent, status="in_progress"), child]
    assert db.sessions.get_brief("root")["tasks"] == [parent, child]
    assert db.sessions.set_brief("tip", dict(update, updated_at=3, tasks=[]))
    assert db.sessions.get_brief("tip")["tasks"] == [dict(parent, status="in_progress"), child]
    assert db.sessions.set_brief("tip", dict(update, updated_at=4, tasks=[dict(child, parent_id=None)])) is False
    assert db.sessions.get_brief("tip")["tasks"] == [dict(parent, status="in_progress"), child]
