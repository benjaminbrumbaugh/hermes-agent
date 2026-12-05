"""The CLI's primary fallback opt-out is enforced by the canonical execution owner."""
import json
import time
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from gateway.run_config_loaders import GatewayConfigLoadersMixin
from gateway.session_policy import LocalSessionPolicy, build_policy, policy_scope, restore_policy
from gateway.session_worker_construct import _fallback_chain, route_runtime
from persistence.core.errors import AuthorityRefusal


CHAIN = [{"provider": "custom", "model": "alternate"}]


def test_canonical_creation_contract_preserves_explicit_primary_fallback_policy():
    from tui_gateway.contracts.canonical_sessions import CanonicalCreateParams

    request = CanonicalCreateParams.model_validate({"source": "cli", "no_fallback": True})
    assert request.model_dump(exclude_unset=True)["no_fallback"] is True


def policy(tmp_path, **request):
    return LocalSessionPolicy(
        source="cli", platform="cli", cwd=str(tmp_path), model="primary", toolsets=(),
        config_json=json.dumps({"fallback_providers": CHAIN,
                                "auxiliary": {"compression": {"fallback_chain": CHAIN}}}),
        request_json=json.dumps(request),
        terminal_json=json.dumps({"TERMINAL_ENV": "local", "TERMINAL_CWD": str(tmp_path)}),
    )


@pytest.mark.parametrize("bypass", [False, True])
def test_owner_opt_out_survives_receipt_restore_without_mutating_auxiliary(tmp_path, bypass):
    original = policy(tmp_path, **({} if bypass else {"no_fallback": True}))
    original = replace(original, ignore_user_config=bypass)
    restored = restore_policy(asdict(original))
    assert restored.no_fallback is True
    assert restored.config()["auxiliary"]["compression"]["fallback_chain"] == CHAIN
    refresh = Mock(side_effect=AssertionError("profile fallback must not be read"))
    authority = SimpleNamespace(runner=SimpleNamespace(_refresh_fallback_model=refresh))
    assert _fallback_chain(authority, restored) == []
    refresh.assert_not_called()


def test_owner_refresh_is_session_local_and_clears_a_stale_cooldown_chain(tmp_path):
    isolated = policy(tmp_path, no_fallback=True)
    runner = GatewayConfigLoadersMixin()
    runner._fallback_model = CHAIN
    runner._fallback_model_by_home = {"other": CHAIN}
    cached = SimpleNamespace(_fallback_chain=CHAIN, _fallback_model=CHAIN[0],
                             _fallback_activated=True, _rate_limited_until=time.monotonic() + 3600)
    with policy_scope(isolated):
        assert GatewayConfigLoadersMixin._refresh_fallback_model(runner) == []
        GatewayConfigLoadersMixin._apply_fallback_chain_to_agent(cached, CHAIN)
    assert cached._fallback_chain == []
    assert cached._fallback_model is None
    assert runner._fallback_model == CHAIN
    assert runner._fallback_model_by_home == {"other": CHAIN}
    ordinary = SimpleNamespace(_fallback_chain=[], _fallback_model=None, _fallback_activated=False)
    GatewayConfigLoadersMixin._apply_fallback_chain_to_agent(ordinary, CHAIN)
    assert ordinary._fallback_chain == CHAIN


def test_primary_auth_failure_cannot_walk_frozen_fallbacks(tmp_path, monkeypatch):
    import hermes_cli.runtime_provider as runtime
    import hermes_cli.runtime_provider_custom as custom
    from hermes_cli.auth import AuthError

    isolated = policy(tmp_path, no_fallback=True)
    monkeypatch.setattr(custom, "_resolve_named_custom_runtime", lambda **kwargs: None)
    primary = Mock(side_effect=AuthError("primary unavailable"))
    fallback = Mock(side_effect=AssertionError("alternate must never be resolved"))
    monkeypatch.setattr(runtime, "resolve_runtime_provider", primary)
    monkeypatch.setattr(runtime, "resolve_runtime_with_fallback", fallback)
    with pytest.raises(AuthError, match="primary unavailable"):
        route_runtime(isolated, {"model": {"provider": "custom"}, "fallback_providers": CHAIN}, "primary", None)
    primary.assert_called_once()
    fallback.assert_not_called()


@pytest.mark.parametrize("value", [1, "true", None])
def test_malformed_primary_fallback_flag_is_refused_on_create_and_restore(tmp_path, value):
    with pytest.raises(AuthorityRefusal) as created:
        build_policy({"no_fallback": value}, {})
    assert created.value.field == "no_fallback"
    with pytest.raises(AuthorityRefusal) as restored:
        restore_policy(asdict(policy(tmp_path, no_fallback=value)))
    assert restored.value.field == "no_fallback"
