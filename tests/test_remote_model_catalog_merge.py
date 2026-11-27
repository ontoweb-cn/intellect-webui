from api.routes import _merge_remote_model_catalog


def test_remote_catalog_keeps_configured_local_provider_models():
    local = {
        "active_provider": "deepseek",
        "default_model": "deepseek-v4-flash",
        "configured_model_badges": {},
        "groups": [
            {
                "provider": "DeepSeek",
                "provider_id": "deepseek",
                "models": [
                    {"id": "deepseek-v4-flash", "label": "Deepseek V4 Flash"},
                    {"id": "deepseek-reasoner", "label": "Deepseek Reasoner"},
                ],
            }
        ],
    }
    remote = {
        "providers": [
            {
                "id": "default",
                "label": "Default",
                "models": [{"id": "gpt-4o", "base_url": "https://api.openai.com/v1"}],
            },
            {
                "id": "anthropic",
                "label": "Anthropic",
                "auth_flow": "oauth2",
                "has_token": False,
            },
        ]
    }

    result = _merge_remote_model_catalog(local, remote)

    assert result["active_provider"] == "deepseek"
    assert result["default_model"] == "deepseek-v4-flash"
    assert [group["provider_id"] for group in result["groups"]] == [
        "deepseek",
        "default",
        "anthropic",
    ]
    assert [model["id"] for model in result["groups"][0]["models"]] == [
        "deepseek-v4-flash",
        "deepseek-reasoner",
    ]
    assert result["groups"][2]["auth_flow"] == "oauth2"
    assert result["groups"][2]["has_token"] is False


def test_remote_catalog_merges_duplicate_provider_models():
    local = {
        "groups": [
            {
                "provider": "DeepSeek",
                "provider_id": "deepseek",
                "models": [{"id": "deepseek-chat", "label": "Deepseek Chat"}],
            }
        ]
    }
    remote = {
        "providers": [
            {
                "id": "deepseek",
                "label": "DeepSeek",
                "models": [
                    {"id": "deepseek-chat"},
                    {"id": "deepseek-reasoner"},
                ],
            }
        ]
    }

    result = _merge_remote_model_catalog(local, remote)

    assert len(result["groups"]) == 1
    assert [model["id"] for model in result["groups"][0]["models"]] == [
        "deepseek-chat",
        "deepseek-reasoner",
    ]


def test_gateway_models_win_for_a_provider_it_serves():
    """The gateway owns the agent's provider registry, so its list replaces the
    local/static one for that provider (Phase B)."""
    local = {
        "groups": [
            {
                "provider": "DeepSeek",
                "provider_id": "deepseek",
                "models": [{"id": "deepseek-retired", "label": "Retired"}],
            }
        ]
    }
    remote = {
        "providers": [
            {"id": "deepseek", "label": "DeepSeek", "models": [{"id": "deepseek-flash"}]}
        ]
    }

    groups = _merge_remote_model_catalog(local, remote)["groups"]

    assert [m["id"] for m in groups[0]["models"]] == ["deepseek-flash"]


def test_legacy_entries_are_not_backfilled():
    local = {"default_model": "deepseek-flash", "groups": []}
    remote = {
        "providers": [
            {
                "id": "deepseek",
                "models": [
                    {"id": "deepseek-flash"},
                    {"id": "deepseek-v4-flash", "legacy": True},
                ],
            }
        ]
    }

    groups = _merge_remote_model_catalog(local, remote)["groups"]
    ids = [m["id"] for m in groups[0]["models"]]
    assert ids == ["deepseek-flash"], ids


def test_configured_default_survives_a_retired_catalog():
    """A user pinned to a model the gateway no longer offers keeps seeing it."""
    local = {
        "default_model": "deepseek-v4-flash",
        "groups": [
            {
                "provider": "DeepSeek",
                "provider_id": "deepseek",
                "models": [{"id": "deepseek-v4-flash", "label": "V4 Flash"}],
            }
        ],
    }
    remote = {"providers": [{"id": "deepseek", "models": [{"id": "deepseek-flash"}]}]}

    groups = _merge_remote_model_catalog(local, remote)["groups"]
    assert [m["id"] for m in groups[0]["models"]] == [
        "deepseek-flash",
        "deepseek-v4-flash",
    ]


def test_oauth_entry_without_models_keeps_local_models_and_credentials():
    local = {
        "groups": [
            {"provider": "Anthropic", "provider_id": "anthropic",
             "models": [{"id": "claude-sonnet-4-6"}]}
        ]
    }
    remote = {
        "providers": [
            {"id": "anthropic", "label": "Anthropic", "auth_flow": "oauth2", "has_token": True},
            {"id": "anthropic", "label": "Anthropic", "models": [{"id": "claude-opus-4-8"}]},
        ]
    }

    groups = _merge_remote_model_catalog(local, remote)["groups"]

    assert len(groups) == 1
    assert [m["id"] for m in groups[0]["models"]] == ["claude-opus-4-8"]
    assert groups[0]["has_token"] is True
    assert groups[0]["auth_flow"] == "oauth2"


def test_user_allowlist_group_is_never_replaced_by_remote():
    """An explicit providers.<pid>.models allowlist outranks the gateway."""
    local = {
        "groups": [
            {
                "provider": "DeepSeek",
                "provider_id": "deepseek",
                "user_configured": True,
                "models": [{"id": "deepseek-flash"}],
            }
        ]
    }
    remote = {
        "providers": [
            {"id": "deepseek", "models": [{"id": "deepseek-v4-pro"}], "has_token": True}
        ]
    }

    groups = _merge_remote_model_catalog(local, remote)["groups"]

    assert [m["id"] for m in groups[0]["models"]] == ["deepseek-flash"]
    # Remote credential metadata is still adopted.
    assert groups[0]["has_token"] is True


def test_aggregator_live_catalog_is_not_shrunk_to_remote_subset():
    """openrouter's live local catalog must not collapse to the gateway's
    small curated subset; remote entries only fill gaps."""
    local = {
        "groups": [
            {
                "provider": "OpenRouter",
                "provider_id": "openrouter",
                "models": [{"id": f"vendor/model-{i}"} for i in range(50)],
            }
        ]
    }
    remote = {
        "providers": [
            {
                "id": "openrouter",
                "models": [{"id": "vendor/model-0"}, {"id": "anthropic/claude-sonnet-4.6"}],
            }
        ]
    }

    groups = _merge_remote_model_catalog(local, remote)["groups"]
    ids = [m["id"] for m in groups[0]["models"]]

    assert len(ids) == 51, ids
    assert "anthropic/claude-sonnet-4.6" in ids
    assert ids[:50] == [f"vendor/model-{i}" for i in range(50)]


def test_gateway_catalog_id_is_propagated_to_the_payload():
    """The gateway's compiled-in ``catalog_id`` must reach ``/api/models``.

    Nothing in the merged payload identified the gateway generation that
    supplied the remote model lists, so a client persisting the list had no
    cheap way to tell "same gateway build" from "rebuilt catalog".  The id is
    additive: a gateway that does not send one (older build) leaves the key out
    instead of emitting a misleading empty string.
    """
    local = {"groups": [{"provider": "DeepSeek", "provider_id": "deepseek",
                         "models": [{"id": "deepseek-v4-pro"}]}]}
    remote = {
        "catalog_id": "sha256:abc123",
        "providers": [{"id": "deepseek", "models": [{"id": "deepseek-flash"}]}],
    }

    assert _merge_remote_model_catalog(local, remote)["catalog_id"] == "sha256:abc123"

    remote.pop("catalog_id")
    assert "catalog_id" not in _merge_remote_model_catalog(local, remote)
