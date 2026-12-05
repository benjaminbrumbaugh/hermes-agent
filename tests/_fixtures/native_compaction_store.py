"""Native persistence handles and SQLite-only legacy fixture operations."""

from contextlib import ExitStack
import sqlite3

import pytest

from persistence.conversation.messages import ConversationRequest, TranscriptRead
from persistence_assembly import open_persistence, open_persistence_reader, profile_scope


@pytest.fixture
def native_store():
    with ExitStack() as stack:
        def open_store(path, *, read_only=False):
            if read_only:
                return stack.enter_context(open_persistence_reader(path))
            return stack.enter_context(open_persistence(profile_scope(home=path.parent), eager=True))
        yield open_store


def transcript(store, session_id, request=TranscriptRead()):
    return [row.as_wire_row() for row in store.messages.read_transcript(session_id, request)]


def conversation(store, session_id, request=ConversationRequest()):
    return [row.as_openai_message() for row in store.messages.read_conversation(session_id, request)]


def resume_conversations(store, session_id):
    resumed = store.messages.read_resume_conversations(session_id)
    return ([row.as_openai_message() for row in resumed.model],
            [row.as_openai_message() for row in resumed.display])


def read_sql(path, query, parameters=()):
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        return connection.execute(query, parameters).fetchall()


def clear_display_index(path, session_id=None):
    """Seed a legacy index after releasing the writer; readers must not repair it."""
    query = "UPDATE messages SET display_order=NULL, display_identity=NULL"
    with sqlite3.connect(path) as connection:
        connection.execute(query + (" WHERE session_id=?" if session_id is not None else ""),
                           () if session_id is None else (session_id,))
