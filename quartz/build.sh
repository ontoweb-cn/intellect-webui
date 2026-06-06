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
#   - Node.js >= 18
#   - npm (for installing Quartz dependencies on first run)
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

# ── Quartz project directory ──────────────────────────────────────────────
# Persistent directory for node_modules caching and incremental builds.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
QUARTZ_HOME="${QUARTZ_HOME:-$HOME/.quartz}"
QUARTZ_PROJECT="$QUARTZ_HOME/project"

# First-time setup: create Quartz project skeleton if it doesn't exist
if [ ! -f "$QUARTZ_PROJECT/package.json" ]; then
    echo "── Setting up Quartz project at $QUARTZ_PROJECT ──"
    mkdir -p "$QUARTZ_PROJECT"
    cd "$QUARTZ_PROJECT"

    # Create minimal package.json
    cat > package.json << 'PJSON'
{
  "name": "intellect-quartz-vault",
  "version": "1.0.0",
  "private": true,
  "description": "Quartz static site builder for Intellect LLM Wiki vaults",
  "scripts": {
    "build": "quartz build"
  }
}
PJSON

    # Install Quartz
    if ! npm install quartz@latest --save 2>/dev/null; then
        echo "Error: failed to install Quartz. Check network and npm configuration."
        exit 2
    fi
    echo "── Quartz installed ──"
fi

# ── Prepare build workspace ───────────────────────────────────────────────
# Copy config templates from script dir, symlink wiki content
cd "$QUARTZ_PROJECT"

# Copy quartz.config.ts template if not present or if template is newer
if [ ! -f quartz.config.ts ] || [ "$SCRIPT_DIR/quartz.config.ts" -nt quartz.config.ts ]; then
    if [ -f "$SCRIPT_DIR/quartz.config.ts" ]; then
        cp "$SCRIPT_DIR/quartz.config.ts" quartz.config.ts
    fi
fi

# Copy quartz.layout.ts template
if [ -f "$SCRIPT_DIR/quartz.layout.ts" ] && [ ! -f quartz.layout.ts ]; then
    cp "$SCRIPT_DIR/quartz.layout.ts" quartz.layout.ts
fi

# Override site title and base path for this build
export QUARTZ_SITE_TITLE="$SITE_TITLE"
export QUARTZ_BASE_PATH="$BASE_PATH"

# Replace content symlink with current wiki source
rm -rf content
ln -sfn "$WIKI_SOURCE" content

# ── Build ─────────────────────────────────────────────────────────────────
echo "── Building Quartz vault ──"
echo "  Source:  $WIKI_SOURCE"
echo "  Output:  $VAULT_OUTPUT"
echo "  Title:   $SITE_TITLE"
echo "  Base:    $BASE_PATH"

if npx quartz build --directory "$QUARTZ_PROJECT" --output "$VAULT_OUTPUT" 2>&1; then
    echo "── Build succeeded ──"
else
    echo "Error: Quartz build failed"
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
