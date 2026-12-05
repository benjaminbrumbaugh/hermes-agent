"""Checkpoint steering failures stay diagnosable and do not spend the checkpoint."""

import logging
from unittest.mock import Mock

from tools import delegate_tool_registry as registry


def test_checkpoint_steer_failure_logs_traceback_and_allows_retry(caplog):
    agent = Mock()
    agent.steer.side_effect = [RuntimeError("steer unavailable"), True]
    sid = "checkpoint-failure-child"
    registry._register_subagent({"subagent_id": sid, "agent": agent})
    try:
        with caplog.at_level(logging.DEBUG, logger="tools.delegate_tool"):
            assert not registry._queue_checkpoint_if_due(sid, agent, 5, 5)
        assert registry._get_checkpoint_queued_at_calls(sid, agent) is None
        failure = next(record for record in caplog.records if "checkpoint steer" in record.message)
        assert failure.exc_info is not None
        assert failure.exc_info[0] is RuntimeError
        assert registry._queue_checkpoint_if_due(sid, agent, 6, 5)
        assert registry._get_checkpoint_queued_at_calls(sid, agent) == 6
        assert not registry._queue_checkpoint_if_due(sid, agent, 7, 5)
        assert agent.steer.call_count == 2
    finally:
        with registry._active_subagents_lock:
            registry._active_subagents.pop(sid, None)
