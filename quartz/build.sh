#!/bin/bash
# ── Quartz Vault Build Script ─────────────────────────────────────────────
# Builds a static Quartz site from a markdown wiki directory.
#
# Usage:
#   ./quartz/build.sh <wiki_source_path> <vault_output_path> [site_title] [base_path]
#
# Arguments:
#   wiki_source_path  — Path to the markdown wiki (e.g. ~/wiki or projects/{slug}/wiki/)
#   vault_output_path — Where to write the built static site
#   site_title        — HTML <title> and site name (default: "LLM Wiki")
#   base_path         — URL base path prefix (default: "/vault")
#
# Prerequisites:
#   - Node.js >= 18 (Quartz v4+ recommends >= 22)
#   - git, npm
#   - Online source mode: network access to bootstrap Quartz
#   - Offline image mode: Quartz source and npm dependencies must be bundled
#
# Exit codes:
#   0 — Build succeeded
#   1 — Usage / argument error
#   2 — Prerequisites not met
#   3 — Quartz build failed
#   4 — Output copy failed
# ──────────────────────────────────────────────────────────────────────────

set -euo pipefail

# ── Arguments ─────────────────────────────────────────────────────────────
WIKI_SOURCE="${1:-}"
VAULT_OUTPUT="${2:-}"
SITE_TITLE="${3:-LLM Wiki}"
BASE_PATH="${4:-/vault}"

if [ -z "$WIKI_SOURCE" ] || [ -z "$VAULT_OUTPUT" ]; then
    echo "Usage: $0 <wiki_source_path> <vault_output_path> [site_title] [base_path]"
    exit 1
fi

# Resolve to absolute paths
WIKI_SOURCE="$(cd "$WIKI_SOURCE" 2>/dev/null && pwd || echo "$WIKI_SOURCE")"
VAULT_OUTPUT="$(mkdir -p "$VAULT_OUTPUT" && cd "$VAULT_OUTPUT" && pwd)"

if [ ! -d "$WIKI_SOURCE" ]; then
    echo "Error: wiki source directory does not exist: $WIKI_SOURCE"
    exit 1
fi

# ── Prerequisites ─────────────────────────────────────────────────────────
if ! command -v node &>/dev/null; then
    echo "Error: Node.js is required but not found in PATH"
    exit 2
fi

NODE_VERSION=$(node -v | sed 's/v//' | cut -d. -f1)
if [ "$NODE_VERSION" -lt 18 ]; then
    echo "Error: Node.js >= 18 required, found $(node -v)"
    exit 2
fi

# Quartz v4.5+ requires Node >= 22; we use --ignore-engines so npm install
# succeeds on Node 18/20. To pin a specific Quartz release, set the env var:
#   QUARTZ_GIT_REF=v4.4.0  (last tag tested with Node 18)
# ──────────────────────────────────────────────────────────────────────────

# ── Quartz project directory ──────────────────────────────────────────────
# Persistent clone of jackyzha0/quartz for node_modules caching.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
QUARTZ_HOME="${QUARTZ_HOME:-$HOME/.quartz}"
QUARTZ_PROJECT="$QUARTZ_HOME/project"
QUARTZ_GIT_URL="${QUARTZ_GIT_URL:-https://github.com/jackyzha0/quartz.git}"
QUARTZ_GIT_REF="${QUARTZ_GIT_REF:-d25a6eabf96751ffca56f8a8139272def7a65041}"
QUARTZ_OFFLINE="${QUARTZ_OFFLINE:-0}"

_is_quartz_ssg_project() {
    [ -f "$1/quartz/bootstrap-cli.mjs" ]
}

_bootstrap_quartz_project() {
    local dest="$1"
    if ! command -v git &>/dev/null; then
        echo "Error: git is required to clone Quartz (jackyzha0/quartz)"
        exit 2
    fi

    echo "── Fetching Quartz SSG from $QUARTZ_GIT_URL (ref: $QUARTZ_GIT_REF) ──"
    rm -rf "$dest"
    mkdir -p "$dest"
    git -C "$dest" init >/dev/null
    git -C "$dest" remote add origin "$QUARTZ_GIT_URL"
    if ! git -C "$dest" fetch --depth 1 origin "$QUARTZ_GIT_REF"; then
        # A pinned bare SHA may not be served by mirrors that only advertise
        # refs (GitLab/Gitee and some proxies reject "unadvertised object"
        # fetches). Fall back to the default branch so the build still works;
        # the pin is the preferred path and wins whenever it is fetchable.
        echo "── Ref $QUARTZ_GIT_REF unavailable; fetching default branch ──"
        if ! git -C "$dest" fetch --depth 1 origin; then
            echo "Error: failed to fetch Quartz from $QUARTZ_GIT_URL"
            echo "Hint: provide a reachable mirror or a valid tag/commit."
            exit 2
        fi
    fi
    git -C "$dest" checkout --detach FETCH_HEAD >/dev/null

    cd "$dest"
    if [ -f package-lock.json ]; then
        npm ci --ignore-engines || npm install --ignore-engines
    else
        npm install --ignore-engines
    fi
    echo "── Quartz SSG ready at $dest ──"
}

if ! _is_quartz_ssg_project "$QUARTZ_PROJECT"; then
    if [ "$QUARTZ_OFFLINE" = "1" ]; then
        echo "Error: Quartz runtime is not bundled in this image: $QUARTZ_PROJECT"
        echo "Build the WebUI image with Quartz preinstalled before deploying offline."
        exit 2
    fi
    if [ -d "$QUARTZ_PROJECT" ]; then
        echo "── Removing invalid Quartz install at $QUARTZ_PROJECT ──"
        echo "   (npm install quartz installs the wrong package — must clone jackyzha0/quartz)"
        rm -rf "$QUARTZ_PROJECT"
    fi
    _bootstrap_quartz_project "$QUARTZ_PROJECT"
fi

# ── Prepare build workspace ───────────────────────────────────────────────
# Copy config templates from script dir, symlink wiki content
cd "$QUARTZ_PROJECT"

# Always apply Intellect vault config (title, baseUrl, wiki ignorePatterns)
if [ -f "$SCRIPT_DIR/quartz.config.ts" ]; then
    cp "$SCRIPT_DIR/quartz.config.ts" quartz.config.ts
fi

# Copy quartz.layout.ts template
if [ -f "$SCRIPT_DIR/quartz.layout.ts" ] && [ ! -f quartz.layout.ts ]; then
    cp "$SCRIPT_DIR/quartz.layout.ts" quartz.layout.ts
fi

# Override site title, host, and base path for this build
export QUARTZ_SITE_TITLE="$SITE_TITLE"
export QUARTZ_BASE_PATH="$BASE_PATH"
export QUARTZ_BASE_HOST="${QUARTZ_BASE_HOST:-127.0.0.1:9119}"

# Replace content symlink with current wiki source
rm -rf content
ln -sfn "$WIKI_SOURCE" content

# ── Build ─────────────────────────────────────────────────────────────────
echo "── Building Quartz vault ──"
echo "  Source:  $WIKI_SOURCE"
echo "  Output:  $VAULT_OUTPUT"
echo "  Title:   $SITE_TITLE"
echo "  Base:    $BASE_PATH"

QUARTZ_CLI="$QUARTZ_PROJECT/quartz/bootstrap-cli.mjs"
if [ ! -f "$QUARTZ_CLI" ]; then
    echo "Error: Quartz CLI is not bundled at $QUARTZ_CLI"
    exit 2
fi

if (cd "$QUARTZ_PROJECT" && node "$QUARTZ_CLI" build) 2>&1; then
    echo "── Build succeeded ──"
else
    echo "Error: Quartz build failed (exit 3). Check Node >= 18, git clone, and wiki markdown."
    exit 3
fi

# ── Copy output ───────────────────────────────────────────────────────────
# Quartz outputs to public/ by default; copy to vault output path
if [ -d "$QUARTZ_PROJECT/public" ]; then
    echo "── Copying output to $VAULT_OUTPUT ──"
    rm -rf "$VAULT_OUTPUT"/*
    cp -r "$QUARTZ_PROJECT/public"/* "$VAULT_OUTPUT/" 2>/dev/null || {
        echo "Error: failed to copy output to $VAULT_OUTPUT"
        exit 4
    }
    echo "── Vault ready at $VAULT_OUTPUT ──"
else
    # Quartz may have been configured to output directly
    if [ -f "$VAULT_OUTPUT/index.html" ]; then
        echo "── Vault ready at $VAULT_OUTPUT ──"
    else
        echo "Warning: no output found. Check Quartz configuration."
        exit 3
    fi
fi
