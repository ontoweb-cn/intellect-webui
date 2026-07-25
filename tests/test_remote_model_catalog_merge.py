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
