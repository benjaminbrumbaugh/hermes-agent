"""A restated model request is not a newly accepted human transcript turn."""

import pytest

from persistence.sqlite.conversation._store.compaction_display import _LEGACY_REPLAY_HEADER
from persistence.sqlite._holder import StoreHolder
from persistence.sqlite.conversation._store.messages import (
    append_message, archive_and_compact, get_messages, get_messages_as_conversation,
)
from persistence.sqlite.conversation._store.sessions import create_session
from persistence.sqlite.conversation._store.timeline import get_session_timeline


@pytest.mark.parametrize("multipart", [False, True])
@pytest.mark.parametrize("indexed", [False, True])
def test_replay_visibility_requires_earlier_source_identity(tmp_path, multipart, indexed):
    path = tmp_path / "state.db"
    db = StoreHolder(path)
    create_session(db, "s", "desktop")
    create_session(db, "sibling", "desktop")
    original = "Accepted request"
    uid = "accepted-uid"
    source_id = append_message(db, "s", "user", original, timestamp=1.0, message_uid=uid)
    replay = _LEGACY_REPLAY_HEADER + "\n" + original
    payload = [{"type": "text", "text": replay}] if multipart else replay
    archive_and_compact(db, "s", [
        {"role": "user", "content": "[CONTEXT COMPACTION] summary", "_compressed_summary": True,
         "display_kind": "hidden", "display_metadata": {"model_only": True}},
        {"role": "assistant", "content": "Working"},
        {"role": "user", "content": payload, "timestamp": 1.0, "message_uid": uid},
    ])
    authored_id = append_message(db, "s", "user", replay, timestamp=1.0)
    sibling_id = append_message(db, "sibling", "user", replay, timestamp=1.0, message_uid=uid)
    if not indexed:
        db._execute_write(lambda conn: conn.execute(
            "UPDATE messages SET display_order = NULL, display_identity = NULL"))
    db.close()
    db = StoreHolder(path, read_only=True)
    try:
        before = [tuple(row) for row in db._read_all("SELECT * FROM messages ORDER BY id")]
        rows = get_messages(db, "s", include_compacted=True)
        assert [row["id"] for row in rows if row["role"] == "user"] == [source_id, authored_id]
        assert [row["id"] for row in get_messages(db, "sibling", include_compacted=True)] == [sibling_id]
        resume = get_messages_as_conversation(db, "s", include_compacted=True)
        assert [row["content"] for row in resume if row["role"] == "user"] == [original, replay]
        assert any(row["content"] == payload for row in get_messages(db, "s"))
        for latest in (False, True):
            expected = rows[::-1][1:][:2][::-1] if latest else rows[1:3]
            assert get_messages(db, "s", include_compacted=True, limit=2, offset=1, latest=latest) == expected
        if indexed:
            assert [row["row_id"] for row in get_session_timeline(db, "s")["entries"]] == [source_id, authored_id]
        assert [tuple(row) for row in db._read_all("SELECT * FROM messages ORDER BY id")] == before
    finally:
        db.close()


@pytest.mark.parametrize("indexed", [False, True])
def test_user_uid_folds_image_reencoding_but_not_independent_acceptance(tmp_path, indexed):
    path = tmp_path / "state.db"
    db = StoreHolder(path)
    create_session(db, "s", "desktop")
    uid = "image-uid"
    append_message(db, "s", "user", "Inspect screenshot [image]", timestamp=1.0, message_uid=uid)
    append_message(db, "s", "assistant", "Accepted", timestamp=2.0)
    image = [{"type": "text", "text": "Inspect screenshot"},
             {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]
    archive_and_compact(db, "s", [
        {"role": "user", "content": "[CONTEXT COMPACTION] summary", "_compressed_summary": True,
         "display_kind": "hidden", "display_metadata": {"model_only": True}},
        {"role": "assistant", "content": "Continuing"},
        {"role": "user", "content": image, "timestamp": 1.0, "message_uid": uid},
    ])
    append_message(db, "s", "user", "Inspect screenshot [image]", timestamp=3.0)
    if not indexed:
        db._execute_write(lambda conn: conn.execute(
            "UPDATE messages SET display_order = NULL, display_identity = NULL"))
    db.close()
    db = StoreHolder(path, read_only=True)
    try:
        rows = get_messages(db, "s", include_compacted=True)
        users = [row for row in rows if row["role"] == "user"]
        assert len(users) == 2
        assert users[0]["message_uid"] == uid
        assert users[1]["message_uid"] != uid
        assert [row["timestamp"] for row in users] == [1.0, 3.0]
        resume = get_messages_as_conversation(db, "s", include_compacted=True)
        assert len([row for row in resume if row["role"] == "user"]) == 2
    finally:
        db.close()
