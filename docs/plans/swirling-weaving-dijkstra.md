# Migration Plan: hermes-agent → intellect-agent

## Context

将 `hermes-agent` 项目整体迁移到 `~/workspace/intellect-agent`，执行四项命名规则变更：
1. **产品名**: `hermes` → `intellect`（含文件/目录名、包名、导入路径、环境变量、CLI命令、配置路径）
2. **公司名**: `Nous Research` / `NousResearch` / `Nous` → `ONTOWEB`（含文件/目录名、类名、函数名）
3. **代码网站**: `github.com/NousResearch/hermes-agent` → `gitee.com/ontoweb/intellect-agent`
4. **公司网站**: `nousresearch.com` → `ontoweb.cn`（子域名不变）

### 关键数字
- ~80+ 含 `hermes` 的文件/目录需重命名
- ~25+ 含 `nous` 的文件/目录需重命名
- ~数千处代码内引用需替换
- ~30+ `HERMES_*` 环境变量名
- ~3 个 CLI 入口点（hermes, hermes-agent, hermes-acp）

---

## 迁移策略

**核心方法**: `git clone` 到新位置 → 创建迁移分支 → 分阶段执行文件重命名和内容替换 → 验证 → 合并。

**注意事项**:
- macOS 文件系统大小写不敏感，`hermes_cli` 和 `intellect_cli` 不能同时存在，所有重命名必须是原子操作
- `venv/`、`__pycache__/`、`hermes_agent.egg-info/`、`uv.lock` 应删除并重建
- `.git/` 内部不修改（保留历史）
- 第三方 "Hermes" 引用（如 Anthropic Hermes 3 模型名）需要人工审核，不能盲目替换

---

## Phase 0: 准备 (10 min)

1. Clone 到新位置:
   ```bash
   git clone /Users/simon/workspace/hermes-agent /Users/simon/workspace/intellect-agent
   cd /Users/simon/workspace/intellect-agent
   ```
2. 创建迁移分支: `git checkout -b migration/hermes-to-intellect`
3. 清理生成文件: 删除 `venv/`、`__pycache__/`、`hermes_agent.egg-info/`、`uv.lock`、`.env`

---

## Phase 1-5: 文件与目录重命名

### Phase 1: 顶层 hermes 文件
```bash
git mv hermes                     intellect
git mv hermes_bootstrap.py        intellect_bootstrap.py
git mv hermes_constants.py        intellect_constants.py
git mv hermes_logging.py          intellect_logging.py
git mv hermes_state.py            intellect_state.py
git mv hermes_time.py             intellect_time.py
git mv setup-hermes.sh            setup-intellect.sh
git mv hermes-already-has-routines.md  intellect-already-has-routines.md
rm -rf hermes_agent.egg-info
```

### Phase 2: 包目录和测试目录
```bash
git mv hermes_cli                 intellect_cli
git mv tests/hermes_cli           tests/intellect_cli
git mv tests/hermes_state         tests/intellect_state
# 所有 tests/test_hermes_*.py → tests/test_intellect_*.py
# tests/intellect_cli/ 内文件: test_setup_hermes_script.py → test_setup_intellect_script.py 等
# agent/transports/hermes_tools_mcp_server.py → intellect_tools_mcp_server.py
```

### Phase 3: 基础设施和打包文件
```bash
# Docker
git mv docker/hermes-exec-shim.sh                     docker/intellect-exec-shim.sh
git mv docker/s6-rc.d/main-hermes                     docker/s6-rc.d/main-intellect
git mv docker/s6-rc.d/user/contents.d/main-hermes      docker/s6-rc.d/user/contents.d/main-intellect
# Nix
git mv nix/hermes-agent.nix                           nix/intellect-agent.nix
# Homebrew
git mv packaging/homebrew/hermes-agent.rb              packaging/homebrew/intellect-agent.rb
# Scripts
git mv scripts/hermes-gateway                          scripts/intellect-gateway
# Plugins
git mv plugins/hermes-achievements                     plugins/intellect-achievements
git mv plugins/kanban/systemd/hermes-kanban-dispatcher.service  plugins/kanban/systemd/intellect-kanban-dispatcher.service
# Skills
git mv skills/software-development/debugging-hermes-tui-commands    skills/software-development/debugging-intellect-tui-commands
git mv skills/software-development/hermes-agent-skill-authoring     skills/software-development/intellect-agent-skill-authoring
git mv skills/software-development/hermes-s6-container-supervision  skills/software-development/intellect-s6-container-supervision
git mv skills/autonomous-ai-agents/hermes-agent                     skills/autonomous-ai-agents/intellect-agent
git mv skills/productivity/google-workspace/scripts/_hermes_home.py skills/productivity/google-workspace/scripts/_intellect_home.py
# Optional skills
git mv optional-skills/migration/openclaw-migration/scripts/openclaw_to_hermes.py  optional-skills/migration/openclaw-migration/scripts/openclaw_to_intellect.py
# UI-TUI
git mv ui-tui/packages/hermes-ink                       ui-tui/packages/intellect-ink
git mv ui-tui/src/types/hermes-ink.d.ts                ui-tui/src/types/intellect-ink.d.ts
# GitHub Actions
git mv .github/actions/hermes-smoke-test                .github/actions/intellect-smoke-test
# Docs
git mv docs/hermes-kanban-v1-spec.pdf                   docs/intellect-kanban-v1-spec.pdf
# Assets
git mv website/static/img/hermes-agent-banner.png        website/static/img/intellect-agent-banner.png
```

### Phase 4: 网站文档重命名
```bash
# website/docs/guides/ 中所有含 hermes 的 .md 文件 → intellect
# website/docs/integrations/nous-portal.md → ontoweb-portal.md
# website/docs/user-guide/skills/bundled/ 下所有含 hermes 的目录/文件
# website/i18n/zh-Hans/ 中文翻译对应文件同步重命名
```

### Phase 5: nous → ontoweb 文件/目录重命名
```bash
# Python 源文件
git mv agent/nous_rate_guard.py                        agent/ontoweb_rate_guard.py
git mv intellect_cli/nous_account.py                   intellect_cli/ontoweb_account.py
git mv intellect_cli/nous_subscription.py              intellect_cli/ontoweb_subscription.py
git mv intellect_cli/proxy/adapters/nous_portal.py     intellect_cli/proxy/adapters/ontoweb_portal.py
# 插件目录
git mv plugins/dashboard_auth/nous                     plugins/dashboard_auth/ontoweb
git mv plugins/model-providers/nous                    plugins/model-providers/ontoweb
# 测试文件 (9个)
# tests/agent/test_nous_*.py → test_ontoweb_*.py
# tests/intellect_cli/test_nous_*.py, test_auth_nous_*.py → ontoweb
# tests/plugins/dashboard_auth/test_nous_provider.py → test_ontoweb_provider.py
# 网站资产
git mv website/static/img/nous-logo.png                website/static/img/ontoweb-logo.png
```

---

## Phase 6: 代码内容批量替换

此阶段不创建/重命名文件，只进行 in-place 内容替换。排除 `.git/`、`venv/`、`__pycache__/`。

### 替换顺序（重要，避免交叉污染）

**Step 6.1 — 精确产品名替换**:
| 搜索 | 替换 |
|------|------|
| `hermes-agent` | `intellect-agent` |
| `hermes_agent` | `intellect_agent` |
| `hermes_cli` | `intellect_cli` |
| `hermes_bootstrap` | `intellect_bootstrap` |
| `hermes_constants` | `intellect_constants` |
| `hermes_state` | `intellect_state` |
| `hermes_logging` | `intellect_logging` |
| `hermes_time` | `intellect_time` |
| `hermes-acp` | `intellect-acp` |

**Step 6.2 — 环境变量替换** (~30个):
`HERMES_HOME` → `INTELLECT_HOME`, `HERMES_*` → `INTELLECT_*`, `_HERMES_*` → `_INTELLECT_*`

**Step 6.3 — 路径替换**:
`~/.hermes` → `~/.intellect`, `/opt/hermes` → `/opt/intellect`

**Step 6.4 — 公司名替换**:
`Nous Research` → `ONTOWEB`, `NousResearch` → `ONTOWEB`, `nousresearch` → `ontoweb`

**Step 6.5 — URL 替换**:
`github.com/NousResearch/hermes-agent` → `gitee.com/ontoweb/intellect-agent`
`nousresearch.com` → `ontoweb.cn`
`nousresearch/hermes-agent` → `ontoweb/intellect-agent`

**Step 6.6 — Python 标识符替换** (类名/函数名/变量名):
- `set_hermes_home_override` → `set_intellect_home_override`（及所有相似函数名）
- `get_hermes_home` → `get_intellect_home`
- `NousDashboardAuthProvider` → `OntowebDashboardAuthProvider`
- `NousProfile` → `OntowebProfile`
- `DEFAULT_NOUS_*` → `DEFAULT_ONTOWEB_*`
- `nous_portal` → `ontoweb_portal`
- `nous_account` → `ontoweb_account`
- `build_nous_subscription_prompt` → `build_ontoweb_subscription_prompt`

**Step 6.7 — 工具集/服务名替换**:
所有 `hermes-*` 工具集名 → `intellect-*`（如 `hermes-telegram` → `intellect-telegram`）
`ai.hermes.gateway` → `ai.intellect.gateway`

---

## Phase 7: 构建系统配置文件更新

### pyproject.toml
- `name = "intellect-agent"`
- `authors = [{ name = "ONTOWEB" }]`
- `[project.scripts]`: `intellect`, `intellect-agent`, `intellect-acp`
- `py-modules`: 所有 `hermes_*` → `intellect_*`
- `package-data`: `intellect_cli`
- `packages.find.include`: `intellect_cli`
- 所有 `hermes-agent[extras]` → `intellect-agent[extras]`

### flake.nix
- `description = "Intellect Agent - AI agent framework by ONTOWEB"`

### nix/intellect-agent.nix
- `pname = "intellect-agent"`, `homepage`, `mainProgram = "intellect"`
- 所有 `HERMES_*` → `INTELLECT_*`

### packaging/homebrew/intellect-agent.rb
- `class IntellectAgent < Formula`
- `homepage "https://intellect-agent.ontoweb.cn"`

### Dockerfile
- 所有 `/opt/hermes` → `/opt/intellect`
- `useradd ... intellect`, `--chown=intellect:intellect`
- `HERMES_*` → `INTELLECT_*`

### docker-compose.yml / docker-compose.windows.yml
- image、container_name、volumes、环境变量全部更新

---

## Phase 8: CI/CD 工作流更新

- `.github/workflows/docker-publish.yml`: `IMAGE_NAME: ontoweb/intellect-agent`
- `.github/workflows/upload_to_pypi.yml`: `url: https://pypi.org/p/intellect-agent`
- 所有 workflow 中 `hermes-smoke-test` → `intellect-smoke-test`
- 所有 `NOUS_API_KEY` → `ONTOWEB_API_KEY`
- **注**: `.github/` 目录保留，Gitee CI 适配作为后续独立任务

---

## Phase 9: 网站/Docusaurus 更新

- `website/docusaurus.config.ts`: title, url, organizationName, projectName
- `website/sidebars.ts`: 侧边栏标签和链接
- 所有 `.md`/`.mdx` 文件中的文本、URL、命令示例、图片引用

---

## Phase 10: 文档文件更新

- `README.md` / `README.zh-CN.md`: 全面更新
- `CONTRIBUTING.md`, `SECURITY.md`, `AGENTS.md`
- `LICENSE`: `Copyright (c) 2025 ONTOWEB`
- 所有 `RELEASE_v*.md`: GitHub URL 批量替换
- `cli-config.yaml.example`: 注释和配置键名

---

## Phase 11: 插件和 TUI 更新

- `plugins/dashboard_auth/ontoweb/plugin.yaml`
- `plugins/model-providers/ontoweb/plugin.yaml`
- `plugins/intellect-achievements/plugin.yaml`
- `ui-tui/package.json`、`ui-tui/packages/intellect-ink/package.json`

---

## Phase 12: 重新生成和验证

1. 删除并重建虚拟环境和 lock 文件:
   ```bash
   python3.11 -m venv venv && source venv/bin/activate
   pip install -e ".[dev]"
   ```
2. 验证导入:
   ```bash
   python -c "from intellect_constants import get_intellect_home; print(get_intellect_home())"
   ```
3. 验证 CLI: `intellect --help`
4. 运行测试套件: `python -m pytest tests/ -x --timeout=30 -q`
5. 修复因路径/环境变量引用导致的测试失败

---

## Phase 13: 残留检查与清理

```bash
# 检查残留 hermes 引用
grep -r "hermes" --include="*.py" --include="*.md" --include="*.sh" --include="*.yml" --include="*.toml" --include="*.nix" --include="*.rb" --include="*.ts" --include="*.json" . | grep -v ".git/" | grep -v "venv/" | grep -v "__pycache__"

# 检查残留 nousresearch 引用
grep -r "nousresearch" --include="*.py" --include="*.md" ...  | grep -v ".git/"

# 检查残留 github.com/NousResearch
grep -r "github.com/NousResearch" . | grep -v ".git/"
```

人工审核所有残留命中：区分需要修改的项目引用 vs 第三方外部引用（如 Anthropic Hermes 3 模型名、NOUS_API_KEY 等外部服务的 API key 名）。

---

## Phase 14: 提交

```bash
git add -A
git commit -m "Migrate from hermes-agent to intellect-agent

- Rename all hermes_* modules/packages/dirs to intellect_*
- Rename all nous_* files and directories to ontoweb_*
- Replace all HERMES_* env vars with INTELLECT_*
- Replace all NOUS_* env vars with ONTOWEB_*
- Update branding: Nous Research → ONTOWEB
- Update GitHub URLs → Gitee equivalents
- Update domains: nousresearch.com → ontoweb.cn
- Update Docker images: nousresearch/* → ontoweb/*
- Update PyPI project: hermes-agent → intellect-agent
- Rename CLI entry points: hermes → intellect
- Update config paths: ~/.hermes → ~/.intellect
- Update all class/function/variable names

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
git checkout main && git merge migration/hermes-to-intellect
```

---

## 风险与注意事项

| 风险 | 严重性 | 缓解措施 |
|------|--------|----------|
| 第三方 "Hermes" 引用（Anthropic Hermes 3 模型名） | 中 | Phase 13 人工审核，模型名保持不变 |
| macOS 大小写不敏感导致重命名冲突 | 高 | 使用 `git mv` 原子操作，新旧名称不同时存在 |
| 遗漏 `HERMES_*` 环境变量导致静默失败 | 高 | Phase 13 grep 全面扫描 |
| `nous` 作为英文单词 vs 公司名 | 中 | 大多数项目用法是组合形式 (`nousresearch`, `nous_portal`)，适合自动替换 |
| 第三方 API key 名 `NOUS_API_KEY` | 低 | 检查是否为外部服务引用（如 .env.example 中的说明），若是则保留 |
| 测试中硬编码路径/环境变量 | 中 | Phase 12 运行测试后迭代修复 |
| 历史 release notes 中的 URL | 低 | 批量替换即可 |

---

## 验证检查清单

- [ ] `intellect --help` 输出正确
- [ ] `intellect version` 显示正确版本和品牌
- [ ] `python -c "from intellect_constants import get_intellect_home; print(get_intellect_home())"` 输出 `~/.intellect`
- [ ] 所有 Python 导入正常工作
- [ ] 测试套件通过（排除需要外部服务的集成测试）
- [ ] Docker 构建成功
- [ ] 无残留 `hermes-agent` 或 `nousresearch.com` 引用（除第三方模型名外）
- [ ] 网站文档链接有效
