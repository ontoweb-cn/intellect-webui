# Quartz Vault Builder

Builds static [Quartz](https://quartz.jzhao.xyz/) sites from Intellect LLM Wiki markdown directories.

## Prerequisites

- **Node.js >= 18**
- **npm** (for first-time Quartz installation)

Quartz v5 is installed automatically into `~/.quartz/project/` on first build.

## Usage

```bash
./quartz/build.sh <wiki_source_path> <vault_output_path> [site_title] [base_path]
```

### Examples

```bash
# Build global wiki vault
./quartz/build.sh ~/wiki static/vault "LLM Wiki" "/vault"

# Build project-scoped vault
./quartz/build.sh \
  ~/.intellect/projects/my-project/wiki \
  ~/.intellect/vaults/projects/my-project \
  "My Project Wiki" \
  "/vault/p/my-project"

# Build member vault
./quartz/build.sh \
  ~/.intellect/members/abc123/wiki \
  ~/.intellect/vaults/members/abc123 \
  "Personal Wiki" \
  "/vault/m/abc123"
```

## Configuration

- `quartz.config.ts` — Quartz site configuration template (title, theme, plugins)
- `quartz.layout.ts` — (Optional) Custom layout overrides

The build script injects `QUARTZ_SITE_TITLE` and `QUARTZ_BASE_PATH` environment variables, which override the defaults in `quartz.config.ts`.

## Caching

The Quartz project directory (`~/.quartz/project/`) is persistent. `node_modules` is reused across builds. The `content/` symlink is updated to point to the current wiki source before each build.
