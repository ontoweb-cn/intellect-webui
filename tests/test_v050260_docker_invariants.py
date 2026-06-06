"""Regression tests for v0.50.260 — Docker compose file invariants.

PR #1428 fixed a UID/GID mismatch between the agent container and the webui
container in the two-container compose file. This test module
pins the invariants that prevented the original bug from coming back AND
extends coverage to the related fixes shipped alongside #1428:

- All compose files reference the same UID/GID source (`${UID}` / `${GID}`)
- All compose files document the bind-mount permission escape hatches
  (`INTELLECT_SKIP_CHMOD`, `INTELLECT_HOME_MODE`) inline so users hit by #1389
  or #1399 see the fix in the file they're reading
- The `.env.docker.example` template ships and documents the same vars
- `docs/docker.md` exists and covers the multi-container architecture
- Stale README references to `/root/.intellect` are gone (the agent images
  use `/home/intellect/.intellect`)
"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


# ── 1: UID/GID alignment across compose files (PR #1428) ────────────────────


def test_two_container_compose_aligns_agent_uid_with_webui():
    """REGRESSION (#1399, fixed in #1428): the two-container compose file
    must align the agent's UID/GID with the webui's. Before #1428 the
    agent had no INTELLECT_UID/INTELLECT_GID at all and used the image default
    of 10000, while the webui used 1000 — bind-mounted files written by
    the agent were unreadable by the webui."""
    src = (REPO / "docker-compose.two-container.yml").read_text(encoding="utf-8")

    # Agent must declare INTELLECT_UID/INTELLECT_GID
    assert "INTELLECT_UID=${UID:-1000}" in src, (
        "two-container: intellect-agent must set INTELLECT_UID=${UID:-1000} so it "
        "matches the webui's WANTED_UID=${UID:-1000}. Before #1428 the agent "
        "ran as the image default (10000), causing PermissionError on the "
        "shared intellect-home volume."
    )
    assert "INTELLECT_GID=${GID:-1000}" in src, (
        "two-container: intellect-agent must set INTELLECT_GID=${GID:-1000}"
    )

    # WebUI must use ${UID}/${GID} (same source)
    assert "WANTED_UID=${UID:-1000}" in src
    assert "WANTED_GID=${GID:-1000}" in src


def test_single_container_compose_uses_same_uid_source():
    """The single-container compose file should use the same ${UID} default
    as the multi-container files for consistency."""
    src = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert "WANTED_UID=${UID:-1000}" in src
    assert "WANTED_GID=${GID:-1000}" in src


# ── 2: bind-mount permission escape hatches documented (#1389, #1399) ──────


def test_compose_files_document_skip_chmod_escape_hatch():
    """Every compose file must mention INTELLECT_SKIP_CHMOD inline so users
    hit by #1389 (the auth.json/.env chmod-override bug) can find the fix
    in the file they're reading. The fix shipped in v0.50.254 but Docker
    users may not be reading CHANGELOGs."""
    for fname in ("docker-compose.yml", "docker-compose.two-container.yml"):
        src = (REPO / fname).read_text(encoding="utf-8")
        assert "INTELLECT_SKIP_CHMOD" in src, (
            f"{fname}: must document INTELLECT_SKIP_CHMOD as a bind-mount "
            f"escape hatch so users hit by #1389 find the fix inline."
        )
        assert "INTELLECT_HOME_MODE" in src, (
            f"{fname}: must document INTELLECT_HOME_MODE alongside INTELLECT_SKIP_CHMOD"
        )


# ── 3: .env.docker.example exists and documents the same vars ──────────────


def test_env_docker_example_exists():
    """The .env.docker.example template must ship in the repo so users
    can `cp .env.docker.example .env` as the first step of the quickstart."""
    p = REPO / ".env.docker.example"
    assert p.exists(), ".env.docker.example must exist in repo root"
    src = p.read_text(encoding="utf-8")

    # Must document the critical vars
    for var in ("UID", "GID", "INTELLECT_HOME", "INTELLECT_WORKSPACE",
                "INTELLECT_WEBUI_PASSWORD", "INTELLECT_SKIP_CHMOD", "INTELLECT_HOME_MODE",
                "WEBUI_IMAGE"):
        assert var in src, (
            f".env.docker.example must document {var} — without it, users "
            f"hit by the related failure mode have no in-template hint."
        )


# ── 4: docs/docker.md comprehensive guide ──────────────────────────────────


def test_docs_docker_md_exists_and_covers_failure_modes():
    """The docs/docker.md guide must exist and cover the recurring failure
    modes seen in #1399, #1389, #858, #681, #668."""
    p = REPO / "docs" / "docker.md"
    assert p.exists(), "docs/docker.md must exist as the comprehensive guide"
    src = p.read_text(encoding="utf-8")

    # Must mention each documented failure mode by issue ref
    for issue in ("#1389", "#1399", "#858", "#681"):
        assert issue in src, (
            f"docs/docker.md must reference issue {issue} so users searching "
            f"for the symptom find the right diagnostic path."
        )

    # Must explicitly link the alternate single-container community image
    assert "sunnysktsang/intellect-suite" in src, (
        "docs/docker.md should point Podman 3.4 / multi-arch users to the "
        "community all-in-one image as a documented escape hatch."
    )


# ── 5: stale /root/.intellect references removed from README ──────────────────


def test_readme_no_stale_root_intellect_path():
    """REGRESSION: the README's two-container Docker section used to claim
    'the agent writes to /root/.intellect' which is wrong — current agent
    images use /home/intellect/.intellect. Stale paths confuse users reading
    the README to debug their own setup."""
    src = (REPO / "README.md").read_text(encoding="utf-8")
    assert "/root/.intellect" not in src, (
        "README.md must not reference /root/.intellect — the current agent "
        "image uses /home/intellect/.intellect. Stale paths in docs are worse "
        "than no docs at all."
    )


def test_readme_links_to_docker_md():
    """The README Docker section should point at docs/docker.md for the
    deep dive so we don't have to keep two copies of the same content
    in sync."""
    src = (REPO / "README.md").read_text(encoding="utf-8")
    assert "docs/docker.md" in src, (
        "README.md should reference docs/docker.md so users with deeper "
        "needs (multi-container, bind mounts, Podman) find the full guide."
    )


# ── 6: compose files all parse as valid YAML ───────────────────────────────


def test_compose_files_parse_as_valid_yaml():
    """Every compose file must parse as valid YAML — without this guard,
    a stray indentation or unquoted ${VAR} could ship a broken compose
    file that breaks `docker compose up` for everyone."""
    import yaml

    for fname in ("docker-compose.yml", "docker-compose.two-container.yml"):
        path = REPO / fname
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            raise AssertionError(f"{fname} is not valid YAML: {e}")
        assert isinstance(data, dict), f"{fname} must parse to a dict"
        assert "services" in data, f"{fname} must define a `services:` block"


# ── 7: agent vs webui INTELLECT_HOME_MODE semantic asymmetry ──────────────────


def test_agent_service_does_not_recommend_invalid_home_mode():
    """REGRESSION (Opus pre-release advisor): the WebUI's INTELLECT_HOME_MODE
    is a credential-file threshold (0640 = allow group bits). The agent's
    INTELLECT_HOME_MODE is a DIRECTORY mode (default 0700). 0640 on a directory
    has no owner-execute bit, so the agent can't traverse its own home and
    bricks. The agent service blocks must NOT recommend INTELLECT_HOME_MODE=0640
    as their example value."""
    import re

    BAD_VALUES = (
        "INTELLECT_HOME_MODE=0640",
        "INTELLECT_HOME_MODE=0644",
        "INTELLECT_HOME_MODE=0600",
        "INTELLECT_HOME_MODE=0660",
    )

    fname = "docker-compose.two-container.yml"
    src = (REPO / fname).read_text(encoding="utf-8")
    service_marker = "  intellect-agent:"
    idx = src.find(service_marker)
    assert idx != -1, f"{fname} must define intellect-agent"
    after = idx + len(service_marker)
    next_match = re.search(r"\n  [a-z][a-z0-9-]*:\n|\n[a-z]", src[after:])
    block_end = after + next_match.start() if next_match else len(src)
    block = src[idx:block_end]

    for bad in BAD_VALUES:
        assert bad not in block, (
            f"{fname} service intellect-agent recommends `{bad}` — "
            f"the agent's INTELLECT_HOME_MODE applies to the INTELLECT_HOME "
            f"directory, and a mode without owner-execute prevents "
            f"traversal. Use 0750 (group-traversable) or 0701 (x-only). "
            f"See Opus pre-release advisor finding for v0.50.260."
        )


def test_compose_files_warn_about_home_mode_asymmetry():
    """The compose files must explicitly warn about the WebUI vs agent
    INTELLECT_HOME_MODE semantic asymmetry so users don't copy the WebUI's
    valid 0640 value into the agent service."""
    src = (REPO / "docker-compose.two-container.yml").read_text(encoding="utf-8").lower()
    assert "directory" in src and "credential" in src, (
        "docker-compose.two-container.yml must contain comments explaining that "
        "INTELLECT_HOME_MODE means different things for the agent (directory mode) "
        "vs the WebUI (credential file threshold)."
    )


def test_env_docker_example_warns_about_home_mode_asymmetry():
    """The .env.docker.example template must warn that INTELLECT_HOME_MODE has
    different semantics across services."""
    src = (REPO / ".env.docker.example").read_text(encoding="utf-8")
    assert "MULTI-CONTAINER WARNING" in src, (
        ".env.docker.example must include a MULTI-CONTAINER WARNING about "
        "the INTELLECT_HOME_MODE semantic asymmetry between WebUI and agent."
    )


# ── 8: Graphiti (FalkorDB) on single/two-container; three-container removed ──


def test_single_and_two_container_ship_falkordb_sidecar():
    """Graphiti memory needs FalkorDB on the primary chat stacks."""
    for fname in ("docker-compose.yml", "docker-compose.two-container.yml"):
        src = (REPO / fname).read_text(encoding="utf-8")
        assert "falkordb:" in src, f"{fname} must define a falkordb service"
        assert "falkordb/falkordb:latest" in src
        assert "GRAPHITI_FALKORDB_HOST=falkordb" in src
        assert "GRAPHITI_FALKORDB_PORT=6379" in src
        assert "falkordb-data:" in src


def test_three_container_compose_removed():
    """The agent+dashboard+webui three-container stack was retired."""
    assert not (REPO / "docker-compose.three-container.yml").exists()


def test_both_compose_stacks_use_port_9119():
    """Single- and two-container stacks must agree on the default WebUI port."""
    for fname in ("docker-compose.yml", "docker-compose.two-container.yml"):
        src = (REPO / fname).read_text(encoding="utf-8")
        assert "INTELLECT_WEBUI_PORT=9119" in src, (
            f"{fname} must set INTELLECT_WEBUI_PORT=9119"
        )
        assert "127.0.0.1:9119:9119" in src, (
            f"{fname} must publish WebUI on host port 9119"
        )
        assert "8787" not in src, (
            f"{fname} must not retain the legacy 8787 port mapping"
        )


def test_two_container_webui_image_defaults_to_ghcr():
    """Two-container WebUI should pull from the same registry as release CI."""
    src = (REPO / "docker-compose.two-container.yml").read_text(encoding="utf-8")
    assert "${WEBUI_IMAGE:-ghcr.io/ontoweb/intellect-webui:latest}" in src
    assert "registry.gitee.com" not in src


def test_compose_files_avoid_fixed_container_names():
    """Fixed container_name values prevent running single- and two-container stacks together."""
    for fname in ("docker-compose.yml", "docker-compose.two-container.yml"):
        src = (REPO / fname).read_text(encoding="utf-8")
        assert "container_name:" not in src, (
            f"{fname} must not set container_name — let Compose prefix names "
            f"by project so stacks can coexist."
        )
