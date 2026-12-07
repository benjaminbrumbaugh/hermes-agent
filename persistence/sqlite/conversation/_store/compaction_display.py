"""Display reads paint a compacted tool result once, as its archived original."""


from __future__ import annotations
from typing import Any, Iterable
from session_rules.turns import MODEL_ONLY_DISPLAY_METADATA_KEY
from persistence.sqlite._schema_ddl import _sql_json_extract, _sql_literal


# Frozen persisted legacy wire spelling, not a dependency on the current model prompt.
_LEGACY_REPLAY_HEADER = (
    "[STILL IN PROGRESS — this is the active request, restated after the "
    "compaction boundary because it was not finished yet. Continue it; do not "
    "start over.]"
)


_ORIGINAL_VISIBLE_SQL = (
    f"COALESCE({_sql_json_extract('original.display_metadata', '$.' + MODEL_ONLY_DISPLAY_METADATA_KEY)}, 0) = 0")


def not_a_later_tool_copy_sql(alias: str) -> str:
    """Filter that drops *alias* rows that are a later copy of an archived tool result."""
    return (f" AND NOT ({alias}.role = 'tool' AND {alias}.message_uid IS NOT NULL AND EXISTS ("
            f"SELECT 1 FROM messages AS original WHERE original.session_id = {alias}.session_id "
            f"AND original.timestamp = {alias}.timestamp AND original.message_uid = {alias}.message_uid "
            "AND original.role = 'tool' AND original.active = 0 AND original.compacted = 1 "
            f"AND +original.display_order < {alias}.display_order AND {_ORIGINAL_VISIBLE_SQL}))")


def later_tool_copy_ids(db: Any, rows: Iterable[Any]) -> set[int]:
    """Python twin of :func:`not_a_later_tool_copy_sql` over display-set *rows*: the ids it skips.
    Empty when the rows carry no slot (``display_order``) or archive flag (``compacted``)."""
    from persistence.sqlite.conversation._store.messages import _is_model_only_row
    tools = [row for row in rows if row["role"] == "tool"]
    if not tools or "compacted" not in tools[0].keys():
        return set()
    candidates = [row for row in tools if row["active"] or row["compacted"]]
    if not candidates or "display_order" not in candidates[0].keys():
        return set()

    def owner(row):
        return row["session_id"], row["message_uid"], row["timestamp"]

    first_slot: dict[Any, int] = {}
    for row in candidates:
        slot = row["display_order"]
        if row["message_uid"] and slot is not None and not row["active"] and not _is_model_only_row(db, row):
            first_slot[owner(row)] = min(first_slot.get(owner(row), slot), slot)
    return {row["id"] for row in candidates if row["message_uid"] and row["display_order"] is not None
            and first_slot.get(owner(row), row["display_order"]) < row["display_order"]}


def legacy_replay_content(content):
    """Recognize the exact generated prefix, never a substring quoted by a user."""
    if isinstance(content, list) and content and isinstance(content[0], dict):
        content = content[0].get("text") if content[0].get("type") == "text" else None
    return isinstance(content, str) and content.startswith(_LEGACY_REPLAY_HEADER + "\n")


def _legacy_replay_sql(alias):
    content = f"{alias}.content"
    # Multimodal content has a NUL-prefixed JSON sentinel. Slice bytes: SQLite
    # text substr stops at NUL and would lose the entire stored payload.
    parts = (f"CASE WHEN SUBSTR(CAST({content} AS BLOB), 1, 6) = X'006a736f6e3a' "
             f"THEN CAST(SUBSTR(CAST({content} AS BLOB), 7) AS TEXT) ELSE '{{}}' END")
    first_text = _sql_json_extract(parts, "$[0].text")
    first_type = _sql_json_extract(parts, "$[0].type")
    prefix = _sql_literal(_LEGACY_REPLAY_HEADER + "\n")
    return (f"COALESCE(({alias}.role = 'user' AND (INSTR({content}, {prefix}) = 1 OR "
            f"({first_type} = 'text' AND INSTR({first_text}, {prefix}) = 1))), 0)")


def display_visible_sql(alias="messages", *, has_uid=True):
    """Filter before grouping/paging; legacy replay requires an earlier source witness.

    Content alone never authorizes hiding a row. UID, accepted timestamp and
    session scope must all match an earlier visible non-replay user occurrence.
    This also works with already-materialized display indexes, without writes.
    """
    metadata = _sql_json_extract(f"{alias}.display_metadata", "$." + MODEL_ONLY_DISPLAY_METADATA_KEY)
    visible = f" AND COALESCE({metadata}, 0) = 0"
    if not has_uid:
        return visible
    return visible + f""" AND NOT (
        {_legacy_replay_sql(alias)} AND {alias}.message_uid IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM messages AS replay_source
            WHERE replay_source.session_id = {alias}.session_id
              AND replay_source.message_uid = {alias}.message_uid
              AND replay_source.timestamp = {alias}.timestamp
              AND replay_source.id < {alias}.id
              AND (replay_source.active = 1 OR replay_source.compacted = 1)
              AND replay_source.role = 'user'
              AND COALESCE({_sql_json_extract('replay_source.display_metadata', '$.' + MODEL_ONLY_DISPLAY_METADATA_KEY)}, 0) = 0
              AND NOT {_legacy_replay_sql('replay_source')}
        ))"""


def witnessed_legacy_replay(db, row, sources):
    """Streaming twin of display_visible_sql for resume and read-only legacy paging."""
    from .messages import _decode_content

    uid = row["message_uid"] if "message_uid" in row.keys() else None
    if row["role"] != "user" or not uid:
        return False
    session = row["session_id"] if "session_id" in row.keys() else None
    identity = (session, uid, row["timestamp"])
    if legacy_replay_content(_decode_content(row["content"])):
        return identity in sources
    sources.add(identity)
    return False
