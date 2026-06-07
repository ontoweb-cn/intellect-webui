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
#   - Network access to clone https://github.com/jackyzha0/quartz (override via QUARTZ_GIT_URL)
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
QUARTZ_GIT_REF="${QUARTZ_GIT_REF:-v4}"

_is_quartz_ssg_project() {
    [ -f "$1/quartz/bootstrap-cli.mjs" ]
}

_bootstrap_quartz_project() {
    local dest="$1"
    if ! command -v git &>/dev/null; then
        echo "Error: git is required to clone Quartz (jackyzha0/quartz)"
        exit 2
    fi

    echo "── Cloning Quartz SSG from $QUARTZ_GIT_URL (ref: $QUARTZ_GIT_REF) ──"
    rm -rf "$dest"
    if ! git clone --depth 1 --branch "$QUARTZ_GIT_REF" "$QUARTZ_GIT_URL" "$dest" 2>/dev/null; then
        echo "── Ref $QUARTZ_GIT_REF unavailable; cloning default branch ──"
        if ! git clone --depth 1 "$QUARTZ_GIT_URL" "$dest"; then
            echo "Error: failed to clone Quartz from $QUARTZ_GIT_URL"
            echo "Hint: the npm package 'quartz' is NOT the SSG — set QUARTZ_GIT_URL to a reachable mirror."
            exit 2
        fi
    fi

    cd "$dest"
    if [ -f package-lock.json ]; then
        npm ci --ignore-engines || npm install --ignore-engines
    else
        npm install --ignore-engines
    fi
    npx quartz plugin install --from-config 2>/dev/null || true
    echo "── Quartz SSG ready at $dest ──"
}

if ! _is_quartz_ssg_project "$QUARTZ_PROJECT"; then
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

if (cd "$QUARTZ_PROJECT" && npx quartz build) 2>&1; then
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
