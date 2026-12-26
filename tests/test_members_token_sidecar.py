"""WebUI-side API-token handlers: label mapping + plaintext sidecar.

The full HTTP round-trip lives in ``tests/test_members_webui.py`` and needs a
Postgres-backed members store. Here the three token handlers are driven
directly against a stub store so the WebUI logic — fixing the ``name`` →
``label`` mapping, recording the bearer in the state-dir sidecar on create,
and dropping the entry on revoke — is covered without a database.
"""

from __future__ import annotations

import json

import pytest

from api import members as members_api

from tests.agent_gate import requires_team


class _StubAction:
    API_TOKEN_MANAGE = "api_token:manage"


class _StubResource:
    @staticmethod
    def for_scope(scope, owner):
        return (scope, owner)


def _stub_authorize(**kwargs):
    return True


def _install_membership_stub(monkeypatch):
    """Make the handlers' ``from agent.membership import ...`` resolve to no-ops."""
    try:
        import agent.membership as membership_mod
    except ImportError:
        import sys
        import types

        membership_mod = types.ModuleType("agent.membership")
        sys.modules["agent.membership"] = membership_mod
        agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
        sys.modules["agent"] = agent_mod
        agent_mod.membership = membership_mod
    monkeypatch.setattr(membership_mod, "Action", _StubAction, raising=False)
    monkeypatch.setattr(membership_mod, "Resource", _StubResource, raising=False)
    monkeypatch.setattr(membership_mod, "authorize", _stub_authorize, raising=False)


class _FakeStore:
    def __init__(self):
        self.rows = {}  # token_id → row

    def list_api_tokens(self, member_id):
        return [dict(r, id=tid) for tid, r in self.rows.items()]

    def create_api_token(self, member_id, label=None):
        tid = "tok_" + str(len(self.rows) + 1)
        self.rows[tid] = {"name": label or "", "created_at": 1726400000.0}
        return tid, "imt_" + tid * 3

    def get_api_token(self, token_id):
        row = self.rows.get(token_id)
        if not row:
            return None
        return dict(row, id=token_id, member_id="m1")

    def revoke_api_token(self, token_id):
        return self.rows.pop(token_id, None) is not None

    def close(self):
        pass


class _Capture:
    def __init__(self):
        self.payloads = []
        self.statuses = []

    def __call__(self, handler, payload, status=200, extra_headers=None):
        self.payloads.append(payload)
        self.statuses.append(status)


class _Handler:
    pass


@pytest.fixture
def sidecar_path(tmp_path, monkeypatch):
    path = tmp_path / "webui" / "api_tokens.json"
    monkeypatch.setattr(members_api, "_api_token_plain_path", lambda: path)
    return path


@pytest.fixture
def captured_response(monkeypatch):
    cap = _Capture()
    monkeypatch.setattr(members_api, "json_response", cap)
    return cap


@requires_team
def test_list_tokens_maps_store_name_to_label_and_attaches_token(
    monkeypatch, sidecar_path, captured_response
):
    store = _FakeStore()
    monkeypatch.setattr(members_api, "_store", lambda: store)
    store.rows["tok_1"] = {"name": "cli", "created_at": 1726400000.0}
    members_api._remember_api_token_plain("tok_1", "imt_abcdef1234567890abcd")

    members_api._get_tokens(_Handler(), None, "m1")

    tok = captured_response.payloads[0]["tokens"][0]
    assert tok["label"] == "cli"  # store column is `name`; was read as `label` before
    assert tok["token"] == "imt_abcdef1234567890abcd"
    assert tok["token_preview"].startswith("imt_abcdef")
    assert tok["token_preview"].endswith("abcd")
    assert "…" in tok["token_preview"]
    assert tok["status"] == "active"


def test_create_token_records_bearer_in_sidecar(
    monkeypatch, sidecar_path, captured_response
):
    _install_membership_stub(monkeypatch)
    store = _FakeStore()
    monkeypatch.setattr(members_api, "_store", lambda: store)

    members_api._post_token(_Handler(), None, "m1", {"label": "ci"})

    token_id = captured_response.payloads[0]["token_id"]
    bearer = captured_response.payloads[0]["bearer"]
    assert bearer.startswith("imt_")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert sidecar[token_id] == bearer


def test_revoke_token_drops_sidecar_entry(monkeypatch, sidecar_path, captured_response):
    _install_membership_stub(monkeypatch)
    store = _FakeStore()
    monkeypatch.setattr(members_api, "_store", lambda: store)
    store.rows["tok_9"] = {"name": "old", "created_at": 1726400000.0}
    members_api._remember_api_token_plain("tok_9", "imt_deadbeef")

    members_api._delete_token(_Handler(), None, "m1", "tok_9")

    assert captured_response.payloads[-1] == {"ok": True}
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert "tok_9" not in sidecar


def test_sidecar_file_roundtrip_is_json(tmp_path, monkeypatch):
    path = tmp_path / "s" / "api_tokens.json"
    monkeypatch.setattr(members_api, "_api_token_plain_path", lambda: path)

    members_api._remember_api_token_plain("t1", "imt_x")
    members_api._remember_api_token_plain("t2", "imt_y")
    members_api._forget_api_token_plain("t1")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"t2": "imt_y"}


# ── W-5 C 方案轮 1: gateway branches (no team package) ─────────────────────


def _use_gateway_chain(monkeypatch, bearer="imt_gwtoken"):
    """Force the gateway chain usable + stub the request bearer."""
    from api import gateway_members_client as gmc

    monkeypatch.setattr(gmc, "gateway_chain_usable", lambda max_age=0: True)
    monkeypatch.setattr(members_api, "_gateway_token_from_request", lambda h: bearer)
    return gmc


def test_create_token_gateway_branch_maps_response_without_sidecar(
    monkeypatch, sidecar_path, captured_response
):
    # 评审 P1③：gateway 分支不再写 sidecar（_get_tokens gateway 分支不合并
    # sidecar，写入的明文 bearer 永不可读）——映射响应 + 落盘面归零。
    gmc = _use_gateway_chain(monkeypatch)
    seen = {}

    def _fake_create(token, member_id, label=None):
        seen.update(token=token, member_id=member_id, label=label)
        return {"token": "imt_gwraw123456", "token_id": "tok_gw"}

    monkeypatch.setattr(gmc, "create_member_token", _fake_create)

    members_api._post_token(_Handler(), None, "m1", {"label": "ci"})

    assert seen == {"token": "imt_gwtoken", "member_id": "m1", "label": "ci"}
    # webui 契约映射：gateway {token, token_id} → {token_id, bearer}
    assert captured_response.payloads[0] == {
        "token_id": "tok_gw",
        "bearer": "imt_gwraw123456",
    }
    assert not sidecar_path.exists(), "gateway 分支不得写明文 sidecar"


def test_delete_token_gateway_branch_drops_sidecar(
    monkeypatch, sidecar_path, captured_response
):
    gmc = _use_gateway_chain(monkeypatch)
    revoked = []
    monkeypatch.setattr(
        gmc, "revoke_member_token",
        lambda token, member_id, token_id: revoked.append(token_id) or {
            "ok": True, "token_id": token_id,
        },
    )
    members_api._remember_api_token_plain("tok_gw", "imt_gwraw123456")

    members_api._delete_token(_Handler(), None, "m1", "tok_gw")

    assert revoked == ["tok_gw"]
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert "tok_gw" not in sidecar
    assert captured_response.payloads[-1] == {"ok": True, "token_id": "tok_gw"}


def test_post_token_gateway_unavailable_falls_back_to_store(
    monkeypatch, sidecar_path, captured_response
):
    from api import gateway_members_client as gmc

    monkeypatch.setattr(gmc, "gateway_chain_usable", lambda max_age=0: True)
    monkeypatch.setattr(members_api, "_gateway_token_from_request", lambda h: "imt_gwtoken")
    monkeypatch.setattr(
        gmc, "create_member_token",
        lambda *a, **k: (_ for _ in ()).throw(gmc.GatewayMembersUnavailable("blip")),
    )
    monkeypatch.setattr(members_api, "agent_membership_available", lambda: True)
    _install_membership_stub(monkeypatch)
    store = _FakeStore()
    monkeypatch.setattr(members_api, "_store", lambda: store)

    members_api._post_token(_Handler(), None, "m1", {"label": "ci"})

    # 网关瞬断 + 包可用 → python store 兜底（sidecar 照常）
    token_id = captured_response.payloads[0]["token_id"]
    assert token_id.startswith("tok_")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert token_id in sidecar
