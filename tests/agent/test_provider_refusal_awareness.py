"""A terminal provider refusal must be visible to the next agent turn.

Exercise the public turn-result boundary and the existing one-shot context-note
consumer, without contacting a provider or changing refusal/retry policy.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent import conversation_loop
from agent.turn_context import consume_gateway_turn_context_notes


@pytest.mark.parametrize("after_tools", [False, True])
def test_refusal_result_reaches_next_turn_without_replaying_provider_detail(monkeypatch, after_tools):
    messages = [{"role": "user", "content": "original request"}]
    if after_tools:
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [{"id": "owned-call"}]},
            {"role": "tool", "tool_call_id": "owned-call", "content": "completed action"},
        ]
    result = {
        "completed": False,
        "failed": True,
        "failure_reason": "content_policy_blocked",
        "failure_retryable": False,
        "error": "provider detail must not enter the note",
        "messages": messages,
    }
    agent = SimpleNamespace(session_id="fixture-session", _gateway_turn_context_notes="existing note")
    monkeypatch.setattr(conversation_loop, "_run_conversation_turn", lambda *a, **k: result)

    returned = conversation_loop.run_conversation(agent, "original request")
    note = consume_gateway_turn_context_notes(agent)

    assert "content_policy_blocked" in note
    assert "retryable=false" in note
    assert "existing note" in note
    assert "original request" not in note
    assert result["error"] not in note
    assert "completed action" not in note
    assert "safety" in note.lower()
    assert "verify" in note.lower()
    assert consume_gateway_turn_context_notes(agent) == ""
    assert returned["messages"] == messages
    assert returned["failure_retryable"] is False


@pytest.mark.parametrize("result", [None, {}, {"completed": True}, {
    "completed": False, "failure_reason": "rate_limit", "failure_retryable": True,
}, {"completed": True, "failure_reason": "content_policy_blocked"}])
def test_other_results_do_not_stage_a_refusal_notice(result):
    from agent.turn_failure_copy import stage_provider_refusal_notice

    agent = SimpleNamespace(_gateway_turn_context_notes="existing note")
    stage_provider_refusal_notice(agent, result)
    assert consume_gateway_turn_context_notes(agent) == "existing note"


def test_refusal_notice_is_deduplicated_and_owned_by_one_agent():
    from agent.turn_failure_copy import stage_provider_refusal_notice

    owner = SimpleNamespace()
    other = SimpleNamespace()
    result = {"completed": False, "failure_reason": "content_policy_blocked"}
    stage_provider_refusal_notice(owner, result)
    first = owner._gateway_turn_context_notes
    stage_provider_refusal_notice(owner, result)

    assert consume_gateway_turn_context_notes(owner) == first
    assert consume_gateway_turn_context_notes(owner) == ""
    assert consume_gateway_turn_context_notes(other) == ""


def test_refusal_receipt_is_carried_in_the_next_provider_request(monkeypatch):
    from run_agent import AIAgent

    monkeypatch.setattr("hermes_cli.plugins.discover_plugins", lambda: None)
    with (
        patch("model_tools.get_tool_definitions", return_value=[]),
        patch("model_tools.check_toolset_requirements", return_value={}),
        patch("agent.process_bootstrap.OpenAI"),
    ):
        agent = AIAgent(
            api_key="fixture-only", base_url="http://provider.invalid/v1",
            quiet_mode=True, skip_context_files=True, skip_memory=True,
        )
    agent.client = MagicMock()
    agent._cached_system_prompt = "You are helpful."
    agent._use_prompt_caching = False
    agent.compression_enabled = False
    agent.save_trajectories = False

    def response(content=None, refusal=None):
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(
                    content=content, refusal=refusal, tool_calls=None,
                    reasoning=None, reasoning_content=None,
                ), finish_reason="stop",
            )], model="fixture-model", usage=None, id="fixture-response",
        )

    agent.client.chat.completions.create.return_value = response(refusal="fixture refusal detail")
    with (
        patch.object(agent, "_persist_session"),
        patch.object(agent, "_save_trajectory"),
        patch.object(agent, "_cleanup_task_resources"),
    ):
        refused = agent.run_conversation("first fixture request")
        assert refused["failure_reason"] == "content_policy_blocked"
        assert agent.client.chat.completions.create.call_count == 1

        agent.client.chat.completions.create.return_value = response(content="Paris.")
        followup = agent.run_conversation(
            "What is the capital of France?", conversation_history=refused["messages"],
        )

    assert followup["completed"] is True
    assert agent.client.chat.completions.create.call_count == 2
    sent = agent.client.chat.completions.create.call_args.kwargs["messages"]
    current_user = [message for message in sent if message["role"] == "user"][-1]
    assert "content_policy_blocked" in current_user["content"]
    assert "retryable=false" in current_user["content"]
    assert "fixture refusal detail" not in current_user["content"]
    assert not agent._gateway_turn_context_notes
