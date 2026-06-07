# Quartz Vault Builder

Builds static [Quartz](https://quartz.jzhao.xyz/) sites from Intellect LLM Wiki markdown directories.

## Prerequisites

- **Node.js >= 18**
- **npm** (for first-time Quartz installation)

On first build, the script **clones** [jackyzha0/quartz](https://github.com/jackyzha0/quartz) into `~/.quartz/project/` and runs `npm install`. Do **not** `npm install quartz` — the npm package named `quartz` is an unrelated Transmission daemon client and will cause **exit code 3**.

Override clone source when GitHub is unreachable:

```bash
export QUARTZ_GIT_URL=https://your-mirror/jackyzha0/quartz.git
export QUARTZ_GIT_REF=v4
```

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

The build script injects:

| Variable | Purpose |
|----------|---------|
| `QUARTZ_SITE_TITLE` | Page title / site name |
| `QUARTZ_BASE_PATH` | URL path prefix (e.g. `/vault/m/alice`) |
| `QUARTZ_BASE_HOST` | Host header for Quartz `baseUrl` (e.g. `127.0.0.1:9119`) |

WebUI passes `QUARTZ_BASE_HOST` from the incoming request `Host` header so SPA links resolve under `/vault/m/...` instead of the site root.

Quartz emits **pretty URLs** without `.html` (e.g. `/concepts/agent-skills`). Intellect WebUI's vault static handler maps those to `concepts/agent-skills.html` on disk — no extra build flags required.

## Caching

The Quartz project directory (`~/.quartz/project/`) is persistent. `node_modules` is reused across builds. The `content/` symlink is updated to point to the current wiki source before each build.
