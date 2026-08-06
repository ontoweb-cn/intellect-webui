# WEBUI 端 Profile 实现进度状态分析

> 状态快照日期：2026-08-05（基于 `main` 分支工作树分析）

## 一句话结论

**Profile（INTELLECT_HOME 多 profile）功能在 WEBUI 端已完整实现，2026-06 曾被临时屏蔽，现已恢复：agent 侧默认值 2026-06-15 翻为 `true`，WebUI 门控（保留、config 驱动）随之开启；唯一被删的跨 profile 会话切换 UI 已于 2026-08-05 恢复。**

---

## 1. 已实现的完整功能（Sprint 22 + 后续）

ROADMAP 中 Profile 条目全部打勾（`docs/ROADMAP.md:146-152`）：

| 功能 | 状态 | 备注 |
|------|------|------|
| 多 profile 创建 / 切换 / 删除 | ✅ | #28 |
| 顶栏 profile 选择器（含 gateway 状态点） | ✅ | |
| Profile 管理面板（完整 CRUD） | ✅ | |
| 无缝切换，无需重启服务 | ✅ | 刷新 models / skills / memory / cron / workspace |
| Profile 本地 workspace 存储 | ✅ | |
| Profile `.env` 密钥隔离（切换时注入） | ✅ | `docs/ROADMAP.md:191` |
| 每 session profile 追踪 | ✅ | `docs/ROADMAP.md:93` |

其他佐证：
- `docs/SPRINTS.md:90` — Sprint 22「multi-profile support. Major CLI-parity unlock; profile switching is now seamless without server restart.」
- CHANGELOG 中大量 profile 相关 PR（#2228 model picker、#2302 profile 创建模型校验、#2315 技能种子、#2030/2116 隔离探测等）。

---

## 2. 当前被临时屏蔽的状态

### 2.1 门禁主闸（`is_profile_management_enabled`）

`api/profiles.py:248 is_profile_management_enabled()` 委托给 `intellect_cli.profile_gate.is_profile_management_enabled()`。

> **重要前提（ImportError 兜底）**：当 `intellect_cli` 不可导入（如最小化 checkout、agent 树缺失）时，该函数**返回 `True`（不拦截）**，见 `profiles.py:252-257`「Agent tree unavailable (minimal checkout): do not block WebUI」。因此「默认禁用」只在 agent 树存在、且 `profile_gate` 可读配置时成立；`management_enabled` 的**实际默认值定义在 intellect-team 仓库的 `profile_gate`**，本仓库无法独立验证。

### 2.2 三层拦截

| 层 | 位置 | 行为 |
|----|------|------|
| HTTP route（返回 403） | `routes.py:8349`（switch）/ `8383`（create）/ `8429`（delete） | `bad(..., status=403)` |
| profiles.py 函数级（防绕过） | `profiles.py:866`（switch）/ `1265`（create）/ `1356`（delete） | `_require_profile_management_enabled()` 抛 `ValueError` |
| 上下文强制 | `profiles.py:267`（`get_active_profile_name`）/ `281`（`set_request_profile`） | 屏蔽期一律返回/写入 `"default"`，**cookie 无法把 INTELLECT_HOME 切走** |

### 2.3 其它被门禁的 surface

- `/api/profile` 列表：`routes.py:6962-6977` — 屏蔽期 `profiles` 载荷返回空数组；`/api/profile/active` 的 `management_enabled` 字段（`routes.py:6986-6993`）供前端做 UI 门禁。
- `/api/sessions`：`routes.py:6564-6570` — `?all_profiles=1` 在屏蔽期被强制为 `False`，即不展示其它 profile 的 session。
- `/api/projects`：`routes.py:6620-6626` — 同样强制关闭聚合视图。

### 2.4 前端

`static/boot.js:1676` `_applyProfileManagementUiGate(p.management_enabled!==false)` 隐藏 Profiles 面板和 profile chip（注释在 1672 行）。

### 2.5 屏蔽期间仍可用

`intellect -p <existing>`、只读的 `intellect profile list|show` 仍可用（CLI 路径，不受 WebUI 门禁影响）。

详见 `docs/members-oauth-webui.md:24-30`。

---

## 3. 恢复进度

- **恢复手册已就绪**：`docs/plans/profile-management-disabled-restore.md` 为 WebUI 侧索引；完整文件/函数清单在
  `intellect-team/docs/plans/2026-06-profile-management-disabled-restore.md`（§3.2 与 §4.5–§4.10 涉及本仓库文件）。
- **agent 侧已恢复（2026-06-15）**：`intellect_cli/profile_gate.py` 默认值 `False`→`True`（P2-4），保留门控模块仅翻默认值。
- **WebUI 侧已恢复（2026-08-05）**：见 §7 恢复执行记录；`docs/plans/README.md:202` 已勾选。

---

## 4. 与当前工作树的关系

当前未提交改动**全是 onboarding 相关**，与 profile 无关：

- `api/config.py` — 模型 → provider 推断 `_infer_provider_from_model()` + Settings/模型接口回填
- `api/onboarding.py` — `_config_yaml_has_model_config()` 覆盖保护（仅对真实用户配置拦截）
- `static/onboarding.js` — `config_exists` 二次确认交互
- `static/i18n.js` — 覆盖确认文案（en / zh）
- `tests/test_onboarding_existing_config.py`、`tests/test_provider_inference.py`（未跟踪）

**无任何 profile 相关改动在途。**

---

## 5. 如何重新启用

```yaml
# {INTELLECT_HOME}/config.yaml
profiles:
  management_enabled: true
```

重启 WebUI 后即恢复完整 Profile 管理。

---

## 6. 待办与后续建议

1. ~~**Profile 管理恢复**~~ ✅ 已完成（2026-08-05，见 §7）。
2. **`#749` Web UI profile model alignment with Intellect runtime — design parity**（`docs/ROADMAP.md:289`）— 长期设计对齐项。
3. **Insights scoped analytics**（`docs/CHANGELOG.md:24`）— Insights 需按 member / team / project / profile 过滤，依赖 profile 上下文。

---

## 7. 恢复执行记录（2026-08-05）

按 `intellect-team/docs/plans/2026-06-profile-management-disabled-restore.md` §2「快速恢复」+ §4「函数清单」执行。**决策：保留门控代码**（与 agent 侧保留 `profile_gate` 对称），仅恢复被删的 UI 并更新文档。

| 项目 | 结果 |
|------|------|
| 门控默认值 | **无需改动** — agent 侧 `profile_gate` 默认已 `True`（2026-06-15 翻转），WebUI 门控委托 agent 即开启；本仓库无 config 覆盖为 false |
| 跨 profile 会话切换 UI | **已恢复** — `static/sessions.js` 3818-3821 占位注释替换为 toggle 渲染块（`isProfileManagementEnabled()` 守卫 + 手册 §5 代码，紧凑 onclick 形式） |
| 门控代码（profiles.py / routes.py / panels.js / boot.js / index.html） | **保留**，未改动 — config 设 `management_enabled: false` 可随时重新禁用（对称于 CLI） |
| `docs/plans/README.md:202` | 已勾选 `[x]` |
| `docs/members-oauth-webui.md:24-30` | 已修正「默认 false」为「默认 true（2026-06-15 agent 翻转后）」，见该文件 |

**验证结果（python3.12 venv）：**
- `tests/test_firefox_sidebar_scroll_stability.py` — **6/6 通过**（含此前失败的 `test_only_background_refreshes_defer_while_sidebar_is_interacting`，其断言 toggle onclick 字符串存在）
- `tests/test_issue1611_session_profile_filtering.py` — 8/8 通过（`_profiles_match` / `_all_profiles_query_flag`）
- ⚠️ 4 个 **HEAD 既有失败**已另行修复（2026-08-05）：`test_issue673` sidebar_density locale 测试改为动态探测全部 12 个 locale 块；`test_profile_switch_ux.TestParallelizedFetches` 3 个静态契约断言。修复后目标文件 41/41 通过，全量回归 45 failed < 基线 50 failed，新增 0 个。

### Code-review 修复（2026-08-05，9/10 项）

针对 `docs/webui-profile-implementation-status.md` 的评审报告修复（详见评审时 JSON findings）：

1. **config.py base_url 守卫不对称** — `get_available_models`/`load_settings` 推断块加 `base_url` 跳过，与 `set_intellect_default_model` 一致。
2. **`_infer_provider_from_model` 前缀误标** — 显式 provider 前缀（`@provider:model`/`provider/model`）权威解析，不再被首匹配误标（`@openai-codex:gpt-5.4` → `openai-codex`）。
3. **onboarding.js decline 路径** — 拒绝覆盖时置 `_declinedProviderOverwrite`，不再把未持久化模型写入 localStorage/下拉。
4. **onboarding.py 守卫绕过** — `model.base_url` 视为用户配置；损坏/不可解析 YAML 不再静默覆盖；消除双 YAML 解析。
5. **onboarding.js fail-open 兜底** — `_confirmOnboardingOverwrite` 无对话框可用时返回 `false`（不批准覆盖）。
6. **sessions.js toggle 否定守卫** — 改为行为保持的直接守卫。
8. **config.py 死守卫**、**9. test_issue673 死 helper**、**10. 测试补 `@_needs_yaml` + 新增 corrupt/base_url-only 守卫测试**。

### Option B — 恢复懒加载契约（2026-08-05）

评审 finding #7 的契约（switchToProfile 不得阻塞在目录加载上）按选择恢复：

- **panels.js `switchToProfile`**：移除 `await Promise.all([populateModelDropdown(), loadWorkspaceList()])`；改置 `window._modelDropdownReady = null` 使目录懒刷新；模型应用改用 `_ensureModelOptionInDropdown`（空/旧下拉上补 option）+ `existingDefaultOpt.dataset.provider` 打标，不依赖预填充下拉。
- **sessions.js `newSession`**：恢复 `options.awaitWorkspaceLoad` 条件等待——面板可见时 `await dirLoad`，否则 `loadDir('.')` fire-and-forget（注释同步恢复）。
- **test_profile_switch_ux** 3 条断言翻回：断言 `await Promise.all(...)` 不在 switch 内、`window._modelDropdownReady = null`、`existingDefaultOpt.dataset.provider = providerId`、sessions.js 的 `if(options&&options.awaitWorkspaceLoad) await dirLoad` 存在。
- **验证**：`test_profile_switch_ux` 等 52/52 通过；JS 语法检查通过；服务端端到端（创建/切换 profile + `/api/models` + `/api/workspaces` + `/api/settings`）正常。

### 第 2 轮 code-review 修复（2026-08-05）

针对 Option B 与首轮修复的复审，修 8/10 项（#9 base_url 值源差异经验证 REFUTED 的自维持机制、#10 dirLoad 重复因测试断言钉住内联形式而保留）：

1. **panels.js `window._defaultModel` 陈旧** — 懒加载后 newSession 用旧 profile 默认模型创建新会话；现于模型块前 `window._defaultModel = data.default_model`（新 profile 默认）。
2. **panels.js `providerId` 陈旧** — 改用 switch 响应的 `data.default_model_provider` 优先于陈旧的 `window._activeProvider`。
3. **ui.js 重建销毁自定义 option** — `populateModelDropdown` 默认模型重放改用 `_ensureModelOptionInDropdown`，目录外默认模型在重建后仍物化。
4. **onboarding.js `_declinedProviderOverwrite` 不重置** — 在 `_saveOnboardingProviderSetup` 入口置 `false`，仅作用于当次提交。
5. **panels.js `CSS.escape` 无守卫** — 加安全转义 fallback（缺 `CSS` 时 `replace`）。
6. **onboarding.py 注释-only config 误拦截** — 守卫改为单读内联解析，区分「空/注释」vs「损坏/非 dict 根」，仅后者拦截。
7. **config.py 斜杠 id 误解析** — 仅当斜杠头是已知 provider slug（经 `_resolve_provider_alias`）才当作路由前缀；未知头保留裸 id 原样扫描。
8. **onboarding.py 双读 config.yaml** — 随 #6 单读消除。

新增测试：`test_setup_allowed_when_config_comments_only`、`test_infer_known_provider_slash_prefix_resolves`、`test_infer_unknown_provider_slash_prefix_not_relabeled`。验证：78 passed / 1 已知既有失败；JS 语法 4 文件通过；端到端 `/api/models`/`/api/settings` 斜杠前缀推断 `anthropic` 正确、切换正常。

**备注：** 环境限制 — 系统 python3.9.6 无法导入含 PEP 604 `X | Y` 语法的模块（`intellect_constants.py:15`），相关测试需 python3.12；验证时用 `/opt/homebrew/bin/python3.12 -m venv --system-site-packages` + pytest。
