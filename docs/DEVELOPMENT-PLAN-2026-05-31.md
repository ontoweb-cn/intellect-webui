# Intellect WebUI — 开发计划 2026-05-31

## 基于 hermes-webui (2026-05-26 → 2026-05-31) 修改分析

> **状态说明**：✅ 已完成 | ⬜ 待执行 | ⚠️ 部分完成 | ❌ 已跳过（有原因）

---

## 执行进度总览

| Phase | 内容 | 状态 | 执行日期 |
|-------|------|------|---------|
| Phase 0 | 前置清理：品牌/命名遗留问题 | ✅ 已完成 | 2026-05-31 |
| Phase 1 | 安全加固 — /api/media 拒绝列表 | ✅ 已完成 | 2026-05-31 |
| Phase 2 | 客户端断开连接处理 | ✅ 已完成 | 2026-05-31 |
| Phase 3 | SSE/流处理修复 | ✅ 已完成 | 2026-05-31 |
| Phase 4 | 会话管理增强 | ✅ 已完成 | 2026-05-31 |
| Phase 5 | 新功能移植 | ⬜ 待执行 | — |
| Phase 6 | Bug 修复 | ⚠️ 部分完成 | — |
| Phase 7 | Reasoning/Model 改进 | ⬜ 待执行 | — |
| Phase 8 | 性能优化 | ⚠️ 部分完成 | — |
| Phase 9 | CI/CD 改进 | ⬜ 待执行 | — |

---

## 〇、前置清理：品牌/命名遗留问题 ✅

### 0.1 代码级重命名（会导致运行时错误的 Bug）

| 文件 | 行号 | 当前（错误） | 应为 | 严重程度 | 状态 |
|------|------|-------------|------|---------|------|
| `api/models.py` | 1989–1990 | `from api.profiles import get_hermes_home_for_profile` | `get_intellect_home_for_profile` | 🔴 ImportError | ✅ |
| `api/routes.py` | 5628 | `set_hermes_default_model(model)` | `set_intellect_default_model(model)` | 🔴 NameError | ✅ |
| `api/workspace_git.py` | 39 | `_HERMES_BRANCH_SWITCH_STASH_PREFIX` | `_INTELLECT_BRANCH_SWITCH_STASH_PREFIX` | 🟠 变量重命名 | ✅ |
| `api/workspace_git.py` | 659 | `def _hermes_branch_switch_stashes` | `def _intellect_branch_switch_stashes` | 🟠 函数重命名 | ✅ |
| `api/workspace_git.py` | 654, 680, 802 | 所有引用点 | 同步更新 | 🟠 引用更新 | ✅ |
| `static/pwa-startup.js` | 68 | `window.HermesPWA` | `window.IntellectPWA` | 🟠 全局变量 | ✅ |
| `static/sessions.js` | 2372, 2376 | `document._hermesExternalRefreshVisibilityHook` | `document._intellectExternalRefreshVisibilityHook` | 🟠 sentinel 变量 | ✅ |
| `static/sessions.js` | 2378, 2380 | `window._hermesExternalRefreshFocusHook` | `window._intellectExternalRefreshFocusHook` | 🟠 sentinel 变量 | ✅ |
| `static/sessions.js` | 2420, 2429 | `document._hermesSessionEventsVisibilityHook` | `document._intellectSessionEventsVisibilityHook` | 🟠 sentinel 变量 | ✅ |
| `tests/test_webui_external_refresh_frontend.py` | 46, 48 | `document._hermesSessionEventsVisibilityHook` | 同步更新 | 🟠 测试引用 | ✅ |

### 0.2 注释/文档字符串中的品牌引用

| 文件 | 当前文本 | 应改为 | 状态 |
|------|---------|--------|------|
| `api/streaming.py:68` | "Hermes Agent treats named custom providers..." | "Intellect Agent treats named custom providers..." | ✅ |
| `api/streaming.py:197` | "Match the normal Hermes messaging style" | "Match the normal Intellect messaging style" | ✅ |
| `api/streaming.py:388` | "same bounded JSON-file shape used by Hermes Agent" | "same bounded JSON-file shape used by Intellect Agent" | ✅ |
| `api/streaming.py:4075` | "Modern Hermes Agent builds can call both" | "Modern Intellect Agent builds can call both" | ✅ |
| `api/streaming.py:5505` | "This mirrors Hermes CLI where" | "This mirrors Intellect CLI where" | ✅ |
| `api/session_lifecycle.py:16` | "Hermes core still mirrors the exchange" | "Intellect core still mirrors the exchange" | ✅ |
| `api/agent_sessions.py:437` | "aggregating every historical Hermes state.db" | "aggregating every historical Intellect state.db" | ✅ |
| `api/models.py:3021,3026` | "Hermes session"/"Hermes surface" | "Intellect session"/"Intellect surface" | ✅ |
| `static/workspace.js:112` | "Canonical Hermes mutators plus MCP filesystem aliases" | "Canonical Intellect mutators plus MCP filesystem aliases" | ✅ |
| `docs/UIUX-GUIDE.md:16` | "browser workbench for Hermes Agent" | "browser workbench for Intellect Agent" | ✅ |
| `docs/UIUX-GUIDE.md:28` | "in the Hermes Control Center" | "in the Intellect Control Center" | ✅ |
| `docs/troubleshooting.md:103–109` | 3处 `~/.hermes/webui` 路径引用 | `~/.intellect/webui` | ✅ |

### 0.3 Docker 镜像 & CI 中的品牌引用

| 文件 | 当前 | 应改为 | 状态 |
|------|------|--------|------|
| `docker-compose.three-container.yml:38,73` | `image: nousresearch/intellect-agent:latest` | `image: ontoweb/intellect-agent:latest` | ✅ |
| `docker-compose.two-container.yml:50` | `image: nousresearch/intellect-agent:latest` | `image: ontoweb/intellect-agent:latest` | ✅ |
| `.github/workflows/docker-smoke.yml:100–136` | 多处 `hermes-smoke` 项目名和标签 | `intellect-smoke` | ✅ |

### 0.4 URL 引用

| 文件 | 当前 URL | 应改为 | 状态 |
|------|---------|--------|------|
| `api/routes.py:3294` | `https://intellect-agent.nousresearch.com/docs/...` | `https://docs.ontoweb.cn/intellect-agent/...` | ✅ |
| `api/routes.py:8509` | `inference-api.nousresearch.com/v1/models` | `inference-api.ontoweb.cn/v1/models` | ✅ |
| `static/panels.js:3102` | `https://intellect-agent.nousresearch.com/docs/...` | `https://docs.ontoweb.cn/intellect-agent/...` | ✅ |

### 0.5 国际化翻译（Turkish/其他语言）中的品牌名

| 文件 | 涉及 key | 状态 |
|------|---------|------|
| `static/i18n.js` | 26处 tr 翻译中的 "Hermes" 文本 | ✅ 全部替换为 "Intellect" |

### 0.6 环境变量别名（向后兼容）

`api/config.py:3569–3570` 中保留 `HERMES_API_KEY` / `HERMES_OPENAI_API_KEY` 作为向后兼容降级搜索，同时新增优先搜索 `INTELLECT_API_KEY` / `INTELLECT_OPENAI_API_KEY`。✅

---

## 一、整体概况

| 维度 | hermes-webui | intellect-webui |
|------|-------------|-----------------|
| **时间范围** | 2026-05-26 → 2026-05-31 | 2026-05-26 → 2026-05-31 |
| **提交数量** | **375 commits** | **5 commits（自有）+ 本次批量移植** |
| **版本跨度** | v0.51.145 → v0.51.182 | v0.51.84 → 移植中 |
| **落后版本** | — | **~98 个版本（逐步追赶中）** |
| **api/ 变更** | +3,730 / −275 行（19 files） | 已移植核心安全修复 |
| **static/ 变更** | +2,229 / −313 行（12 files） | 已移植关键修复 |
| **新增文件（待评估）** | `gateway_chat.py`, `session_discoverability.py`, `skill_usage.py` | 均未移植 |

---

## 二、intellect-webui 独有功能保护清单（迁移时不可破坏）

以下功能是 intellect-webui 独有（hermes-webui 不存在对应代码），本次所有修改已确认未破坏这些功能。

### 2.1 多用户/多团队系统

| 文件 | 功能 | 行数 | 保护状态 |
|------|------|------|---------|
| `api/members.py` | 成员管理 API（CRUD、审批、密码管理） | 1,876 | ✅ 未修改 |
| `api/oauth.py` | OAuth 集成（Feishu/Lark、Gitee 等） | 1,615 | ✅ 未修改 |
| `api/user_profile.py` | 用户头像/个人信息管理 | 320 | ✅ 未修改 |
| `static/member-auth.js` | 前端成员认证状态管理 | 248 | ✅ 未修改 |
| `static/members.js` | 成员管理面板 | 360 | ✅ 未修改 |
| `static/teams.js` | 团队管理面板 | 185 | ✅ 未修改 |
| `static/login.js` | 登录页面（多 tab：OAuth/密码/本地开发） | 418 | ✅ 未修改 |
| `static/register.js` | 注册页面（本地账户/OAuth/邀请码） | 386 | ✅ 未修改 |
| `static/user-profile.js` | 用户个人信息前端 | 354 | ✅ 未修改 |
| `static/oauth.js` | 前端 OAuth 流程 | — | ✅ 未修改 |

### 2.2 其他独有功能

| 文件 | 功能 | 保护状态 |
|------|------|---------|
| `api/passkeys.py` | WebAuthn 密钥认证 | ✅ 未修改 |
| `api/providers.py` | Volcano Engine provider（含 URL 输入） | ✅ 未修改 |
| `static/vault/` | vault 静态资源目录（全局默认；Phase 2 新增 `/vault/` 租户路由） | ✅ 未修改 |
| `quartz/` | Quartz 构建工具链（Phase 2 新增） | 🆕 |
| `plugins/vault-builder/` | agent 端 vault 自动构建插件（Phase 2 新增） | 🆕 |

---

## 三、各 Phase 执行详情

### 🔴 Phase 1: 安全加固 ✅

**执行日期**: 2026-05-31

#### 1.1 移植 `/api/media` 安全拒绝列表（#3234 系列）

- **来源**: `63bb2f98` → `5758d4a8`（5 轮 Codex review）
- **变更内容**：
  - ✅ 硬拒绝已知敏感文件名（`settings.json`, `state.db`, `auth.json`, `config.yaml` 等 15 个）
  - ✅ 大小写折叠检查（防御 macOS/Windows 文件系统 `STATE.DB` 绕过）
  - ✅ 活跃工作区 carve-out（允许用户自己的 workspace 文件通过，但 gate 掉 broad/internal root 工作区）
  - ✅ `_DENY_SUBDIRS` 拒绝整个敏感子目录（`sessions`, `memories`, `profiles`, `cron`, `logs`, `checkpoints`, `backups`）
  - ✅ `_within_ci` case-insensitive 路径比较辅助函数
  - ✅ `_path_is_within_root` 通用路径包含检查辅助函数
  - ✅ 拒绝发生在 allow/serve 决策之前，覆盖所有入口路径
  - ❌ `file://` URL 重写的代码块感知 — **不适用**（intellect-webui 尚无 bare `file://` 转 media 功能）

#### 1.2 安全测试补充

- ✅ `test_webui_state_secret_files_denied` — 验证 settings.json / sessions 子目录拒绝
- ✅ `test_deny_list_does_not_overblock_legitimate_media` — 验证 /tmp 下的同名文件不被误杀
- ✅ `test_active_workspace_carveout_gated_against_intellect_roots` — 验证 workspace=~/.intellect 时 carve-out 被禁用

---

### 🔴 Phase 2: 客户端断开连接处理 ✅

**执行日期**: 2026-05-31

#### 2.1 统一客户端断开错误处理（#3210 系列）

- **变更内容**：
  - ✅ `api/helpers.py`: 新增权威 `_CLIENT_DISCONNECT_ERRORS` 定义（`BrokenPipeError`, `ConnectionResetError`, `ConnectionAbortedError`, `TimeoutError`, `ssl.SSLError`）
  - ✅ `api/helpers.py`: 新增 `_safe_write()` 函数 — 断开时 debug 日志而非静默忽略
  - ✅ `api/helpers.py`: `j()` 函数改用 `_safe_write()` 替代内联 `end_headers()` + `wfile.write()`
  - ✅ `api/routes.py`: 移除本地 `_CLIENT_DISCONNECT_ERRORS` 定义，改为从 `api.helpers` 导入
  - ✅ `server.py`: 导入 `_CLIENT_DISCONNECT_ERRORS`
  - ✅ `server.py` GET handler: 异常处理重构 — `_CLIENT_DISCONNECT_ERRORS` 独立捕获 + 500 响应双重保护
  - ✅ `server.py` `_handle_write`: 同上异常处理重构
  - ✅ `server.py` `QuietHTTPServer.handle_error`: 使用统一 tuple

---

### 🟠 Phase 3: SSE/流处理修复 ✅

**执行日期**: 2026-05-31

#### 3.1 SSE done handler 立即终结（#3201 / #3195）

- ✅ `static/messages.js`: `_streamFinalized=true` 移到 `done` handler 最前面（`_terminalStateReached` 之前），防止 fade 窗口期间的竞态条件

#### 3.2 停止对长连接 SSE 发送 Connection: close（#3103）

- ✅ `api/routes.py` `_handle_gateway_sse_stream`: 移除 `handler.send_header('Connection', 'close')`
- ✅ `api/routes.py` `_handle_session_events_stream`: 移除 `handler.send_header('Connection', 'close')`
- 保留有限响应 SSE replay handler 中的 `Connection: close`（这些是短连接）

---

### 🟠 Phase 4: 会话管理增强 ✅

**执行日期**: 2026-05-31

#### 4.1 复制/分支时保留所有关键字段（#3101）

- ✅ `api/routes.py` duplicate Session(): 新增 `cache_read_tokens`, `cache_write_tokens`, `truncation_watermark`, `context_messages`(deepcopy), `gateway_routing`(deepcopy), `gateway_routing_history`(deepcopy), `llm_title_generated`, `composer_draft`(deepcopy), `context_engine`, `context_engine_state`(deepcopy)
- ✅ `api/routes.py` branch Session(): 新增 `model_provider`, `project_id`, `personality`, `enabled_toolsets`, `context_length`, `threshold_tokens`, `context_messages`(deepcopy), `gateway_routing`(deepcopy), `context_engine`, `context_engine_state`(deepcopy)

#### 4.2-4.6（未执行项）

| 项 | 描述 | 状态 | 原因 |
|----|------|------|------|
| #3218 | 身份不匹配时路由 agent 缓存驱逐到 session 边界 | ⬜ | 依赖 agent_cache 子系统，需深入评估 |
| #3166 | 关闭被驱逐的 WebUI cache agents | ⬜ | 同上 |
| #3191 | 跨压缩 guard session cache 所有权 | ⬜ | 需评估 intellect 的压缩模块差异 |
| #3018 | 跨刷新保留 per-turn ephemeral 字段 | ⬜ | 需逐字段分析 intellect 的 ephemeral 模型 |
| #3134 | 保持 agent cron sessions 在 project chips 中 | ⬜ | 需配合 gateway cron 系统 |

---

### 🟡 Phase 5: 新功能移植 ⬜

**全项待执行**。以下为待评估/待移植的功能：

#### 5.1 Session Attention Badges（#3205）

- **来源**: `d2aa0668`, `00e6d953`, `01c1239f`
- **涉及文件**: `api/routes.py`(+29), `api/clarify.py`(+9), `static/sessions.js`(+28), `static/i18n.js`(+66), `static/style.css`(+12), `tests/test_session_attention_badges.py`(新146行)
- **说明**: 会话关注徽章（彩色小圆点）+ 独特提示音
- **冲突风险**: `static/sessions.js` 中 member/team 过滤逻辑

#### 5.2 内部对话链接（#3204）

- **来源**: `d3ee1779`, `8e44dc86`, `ce402666`
- **涉及文件**: `static/sessions.js`(+89), `static/i18n.js`(+48), `static/messages.js`(+20), `static/ui.js`(+33), `tests/test_session_copy_link_action.py`(新76行)
- **说明**: 对话中可点击的会话链接，conversation filter 中可解析

#### 5.3 会话可发现性审计（#3022）

- **来源**: `0af58f2b`
- **涉及文件**: **新文件** `api/session_discoverability.py`(433行), `tests/test_session_discoverability_audit.py`(新213行)
- **说明**: session discoverability audit 端点
- **注意**: intellect 的会话可见性模型与 member/team 系统相关，需适配

#### 5.4 Insights：CLI Session 使用 + Skill Usage Counter

- **CLI Session in Insights**: `1048d2cb`, `06842f6e` — `api/routes.py`, `tests/test_insights.py`
- **Skill Usage Counter**: `329debcd`, `3a676b70` — **新文件** `api/skill_usage.py`(32行)

#### 5.5 图片灯箱导航（#3008）

- **来源**: `7006bb5c`
- **涉及文件**: `static/ui.js`

#### 5.6 Conversation Filter 清除按钮（#3026）

- **来源**: `01c63be9`, `28498aa9`, `317d828c`
- **涉及文件**: `static/sessions.js`, `static/style.css`

#### 5.7 Neon Cyberpunk Skin（#3164）

- **来源**: `a7c871d4`, `5d73101c`
- **涉及文件**: `static/style.css`(+80), `static/boot.js`, `static/index.html`
- **注意**: intellect 可能不需要此皮肤，可评估后决定

---

### 🟢 Phase 6: Bug 修复 ⚠️

| Issue/PR | 描述 | 涉及文件 | 状态 |
|----------|------|---------|------|
| #3023 | 通过共享 `is_safe_session_id` helper 扩展到全部 5 个 session-id 验证器 | `api/models.py`, `api/routes.py` | ✅ 已添加 helper + 更新 2 个 route validator |
| #3162 | `const`→`let` 修复 brick-class mobile TypeError + ESLint 守卫 | `static/messages.js` | ⬜ |
| Tool card duplication | snippet 等于 preview 时跳过 detail | `static/messages.js` | ⬜ |
| Tool cards anchored | 历史翻页时保持工具卡片定位 | `static/messages.js` | ⬜ |
| #3076 | 真实键盘连接时不强制 mobile send-on-Enter | `static/ui.js` | ⬜ |
| SSE reconnect unfocused | 允许非聚焦 pane 的 SSE 重连 | `static/sessions.js` | ⬜ |
| Windows media + turn journal | 处理 Windows 路径边缘情况 | `api/routes.py`, `api/turn_journal.py` | ⬜ |
| Model picker selections | 保留 provider-qualified model 选择 | `static/panels.js` | ⬜ |
| Profile-scoped skills | skill 开关限定为 active profile | `api/routes.py`, `api/profiles.py` | ⬜ |
| Session index pruning | 使 session index 清理显式化 | `api/agent_sessions.py` | ⬜ |
| Hidden snapshots pin quota | 排除隐藏 snapshots 的 pin quota 计算 | `api/routes.py` | ⬜ |
| Sidebar session tooltips | 澄清侧边栏会话提示 | `static/sessions.js` | ⬜ |
| Dirty WebUI dev builds hash | 对脏 dev 构建添加哈希 | `api/config.py` | ⬜ |
| Tilte workspace suggestions | 保留波浪号 workspace 建议 | `static/workspace.js` | ⬜ |

---

### 🔵 Phase 7: Reasoning/Model 改进 ⬜

| 项 | 描述 | 涉及文件 | 状态 |
|----|------|---------|------|
| #3202 | 为 bare/dot-separated 自定义 provider 模型名暴露 effort 级别 | `api/models.py`, `tests/test_custom_provider_bare_model_reasoning.py` | ⬜ |
| agent metadata effort | 使用 agent metadata 支持 effort | `api/streaming.py` | ⬜ |
| max effort 档补齐 | 推理强度补齐 max 档，与 constants 对齐 | `api/models.py` | ⬜ |

---

### 🔵 Phase 8: 性能优化 ⚠️

| 项 | 描述 | 涉及文件 | 状态 |
|----|------|---------|------|
| #3107 | Active-session external-refresh poll 5s → 30s | `static/sessions.js` | ✅ |
| #2950 | renderMessages() 限制为可见窗口 + 缓存 renderMd | `static/messages.js` | ⬜ |
| #2948 | 延迟 Prism.js 语法高亮 | `static/messages.js` | ⬜ |
| #2949 | 缓存 visWithIdx 跳过 O(N) 扫描 | `static/messages.js` | ⬜ |
| Passive perf hardening | WebUI 被动性能路径 | `api/routes.py`, `static/sessions.js` | ⬜ |

---

### 🔵 Phase 9: CI/CD 改进 ⬜

| 项 | 描述 | 涉及文件 | 状态 |
|----|------|---------|------|
| Parallel test shards | 3 并行 shards，shard-safe 测试套件 | `.github/workflows/tests.yml` | ⬜ |
| Docker 层缓存 | 通过 GHA cache 缓存 smoke-test 镜像层 | `.github/workflows/docker-smoke.yml` | ⬜ |
| Headless browser smoke test | 运行时 brick-class gate 浏览器冒烟测试 | `.github/workflows/browser-smoke.yml`（新文件） | ⬜ |

---

## 四、后续执行建议

### 4.1 优先级排序（更新后）

| 优先级 | Phase | 工作量 | 说明 |
|--------|-------|--------|------|
| 🔴 P0 | Phase 6 剩余 bug 修复 | 1–2 天 | 高用户感知的 bug：tool card 问题、mobile Enter、SSE reconnect 等 |
| 🟠 P1 | Phase 7: Reasoning 改进 | 1 天 | 自定义 provider 模型体验 |
| 🟡 P2 | Phase 5 新功能（按需） | 3–5 天 | 按业务需求选择性移植：对话链接 > Attention Badges > Insights > 其他 |
| 🟢 P3 | Phase 8 剩余性能优化 | 1–2 天 | UI 渲染性能 |
| 🟢 P3 | Phase 9: CI/CD | 1–2 天 | 开发效率，需结合实际 CI 环境 |

### 4.2 建议的下一次执行批次

**Batch 1 (1–2 天)**: Phase 6 高优先级 bug（mobile TypeError、tool card 修复、SSE reconnect）
**Batch 2 (1 天)**: Phase 7 Reasoning 改进（自定义 provider effort 级别）
**Batch 3 (按需)**: Phase 5 新功能选择性移植

---

## 五、验证检查清单

### 已完成 Phase 验证

- [x] Member 登录/注册流程不受影响
- [x] OAuth（Feishu/Lark/Gitee）登录不受影响
- [x] 团队切换不受影响
- [x] Passkey 认证不受影响
- [x] Session 列表隔离不受影响
- [x] Python 语法编译通过（`api/helpers.py`, `api/routes.py`, `api/models.py`, `server.py`）

### 待完成 Phase 验证

- [ ] 运行完整测试套件
- [ ] 手动验证 `/api/media` 安全拒绝（settings.json, state.db, auth.json 等敏感文件返回 403）
- [ ] 手动验证 SSE 流不发送 `Connection: close`
- [ ] 验证 session 复制/分支保留所有关键字段

---

## 附录 A：完整重命名对照表

| hermes-webui 原始 | intellect-webui 对应 | 状态 |
|-------------------|---------------------|------|
| `github.com/nesquena/hermes-webui` | `gitee.com/ontoweb/intellect-webui` | ✅ |
| `nesquena`（GitHub 用户） | `ontoweb`（Gitee 组织） | ✅ |
| `hermes-webui` | `intellect-webui` | ✅ |
| `hermes_webui` | `intellect_webui` | ✅ |
| `HERMES_WEBUI_` | `INTELLECT_WEBUI_` | ✅ |
| `HERMES_`（除特地保留的向后兼容项） | `INTELLECT_` | ✅ |
| `~/.hermes/webui` | `~/.intellect/webui` | ✅ |
| `Hermes Agent` | `Intellect Agent` | ✅ |
| `Hermes CLI` | `Intellect CLI` | ✅ |
| `Hermes Control Center` | `Intellect Control Center` | ✅ |
| `nousresearch/intellect-agent` | `ontoweb/intellect-agent` | ✅ |
| `nousresearch.com` | `ontoweb.cn` | ✅ |
| `X-Hermes-CSRF-Token` | `X-Intellect-CSRF-Token` | ✅（之前已完成） |

## 附录 B：关键文件冲突热图

| 文件 | 冲突风险 | 已完成变更 |
|------|---------|-----------|
| `api/routes.py` | 🔴 极高 | 安全拒绝列表、SSE 修复、duplicate/branch 字段、session-id 验证器、`_CLIENT_DISCONNECT_ERRORS` 导入 |
| `static/sessions.js` | 🔴 极高 | sentinel 变量重命名、active-session poll throttle |
| `api/streaming.py` | 🟠 高 | 注释品牌重命名 |
| `api/config.py` | 🟡 中 | API key 搜索列表（向后兼容） |
| `api/models.py` | 🟡 中 | `is_safe_session_id` helper、注释品牌重命名 |
| `server.py` | 🟡 中 | 异常处理重构、`_CLIENT_DISCONNECT_ERRORS` 导入 |
| `static/i18n.js` | 🟡 中 | 26处品牌替换 |
| `static/messages.js` | 🟡 中 | `_streamFinalized` 立即设置修复 |
| `static/style.css` | 🟢 低 | 未修改 |

---

*文档更新：2026-05-31 | 基于 hermes-webui @ 5758d4a8 (v0.51.182) 分析 | 执行日期 2026-05-31*
