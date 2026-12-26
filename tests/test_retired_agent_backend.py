from __future__ import annotations

import pytest

from api import profiles as profiles_api
from api import routes


class _NullProfileCtx:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def test_llm_git_commit_message_non_remote_raises_retired(monkeypatch):
    """Retired python fallback raises a typed error so handlers can return 501."""
    monkeypatch.setattr(profiles_api, "get_active_profile_name", lambda: "default")
    monkeypatch.setattr(
        profiles_api,
        "profile_env_for_background_worker",
        lambda *a, **k: _NullProfileCtx(),
    )
    monkeypatch.setattr(routes, "is_remote_mode", lambda: False)
    with pytest.raises(routes._RetiredAgentBackendError, match="retired"):
        routes._llm_git_commit_message("system", "user")
