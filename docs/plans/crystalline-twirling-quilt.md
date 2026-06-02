# intellect-webui 修复计划 — 基于 hermes-webui daily-report-2026-05-31

## Context

hermes-webui v0.51.183 → v0.51.190 在 8 个版本中修复了 14 个安全/Bug/功能问题。
intellect-webui 是从 hermes-webui v0.51.182 附近分叉后的独立产品，添加了多用户/多团队功能但未同步上游修复。

经全面代码审查，**14 项修复中 4 项已存在、2 项部分存在、8 项需要移植**。
所有修复计划必须保持 intellect-webui 的多用户/多团队功能完整性。

---

## 修复清单（按优先级排序）

### P0 — 安全/数据安全

#### 1. [#3249] GBK 编码崩溃修复
- **文件**: `api/updates.py` (line 89-99)
- **现状**: `_run_git()` 使用 `subprocess.run(..., text=True)` 无显式编码参数
- **问题**: 在中文 Windows GBK 环境下，git 二进制输出解码失败导致 `r.stdout = None`，引发 AttributeError 崩溃
- **修复**: 将 `text=True` 替换为 `encoding='utf-8', errors='replace'`，并添加 `(r.stdout or '').strip()` 防御性空值保护
- **多用户影响**: 无。这是底层 git 工具调用，与用户上下文无关

#### 2. [#3194] Gateway 横幅误报修复
- **文件**: `api/routes.py` (lines 5354-5356)
- **现状**: `alive is None` 分支仅检查 `identity_map` 是否为空来决定 `configured` 标志
- **问题**: 首次两容器 Docker 部署、Gateway 刚启动尚未建立连接时，`identity_map` 为空导致前端显示"Gateway 未配置"横幅
- **修复**: 检查 `health.get("details")` 中的 `gateway_state` 字段和 `reason` 字段（`gateway_stale_running_state` / `gateway_stale_stopped_state`），有元数据即视为已配置
- **多用户影响**: Gateway 状态查询是全站级别的，不影响多用户功能

### P1 — 用户体验

#### 3. [#3262] 工作区预览持久化 + 路径规范化
- **涉及文件**:
  - `static/workspace.js` (line 115-122): `_normalizeArtifactPath()` 需要处理 `./` 和 `~/` 前缀
  - `static/workspace.js`: 文件预览在流完成时错误关闭的问题
  - `static/workspace.js`: Agent 修改文件时自动刷新预览
- **现状**: `_normalizeArtifactPath` 未规范 `./` 和 `~/` 前缀，导致 agent 通过 `./foo.md` 路径编辑文件后预览状态不匹配
- **修复**:
  - 在 `_normalizeArtifactPath` 中添加 `path.replace(/^~\//,'').replace(/^(?:\.\/)+/,'')`
  - 检查并修复 `renderMessages` 或 `done` 事件处理中关闭文件预览的逻辑
  - 添加 agent mutate 文件时的预览自动刷新
- **多用户影响**: 工作区路径针对每个用户的 session workspace，不影响多用户隔离

#### 4. [#3250] 滚动意图窗口扩展
- **文件**: `static/ui.js` (line 2025)
- **现状**: `const MESSAGE_UPWARD_INTENT_MS = 450;`
- **问题**: 用户在流式响应中向上滚动暂停阅读 >450ms 后，DOM 布局变化可能触发自动滚回底部
- **修复**: 将 450ms 改为 2000ms
- **多用户影响**: 无。纯客户端 UI 行为

#### 5. [#3270] SSE 重连去重
- **文件**: `static/sessions.js` (lines 2535-2586)
- **现状**: `startGatewaySSE()` 收到 `sessions_changed` 事件后无条件调用 `renderSessionList()`
- **问题**: Gateway SSE 重连时即使数据未变化也会触发侧边栏刷新（闪烁）
- **修复**: 添加 `_gatewaySessionSnapshotKey()`、`_isGatewaySessionForSnapshot()`、`_isDuplicateGatewaySessionSnapshot()` 三个辅助函数，在 `renderSessionList` 调用前检查是否真的变化
- **多用户影响**: 在多用户模式下 SSE 重连更频繁（更多 session 变更），此修复更加重要。Snapshot 对比基于 session_id/updated_at/message_count，与用户无关

#### 6. [#3267] 折叠工具预览密钥过滤
- **文件**: `static/ui.js` (lines 6799-6847)
- **现状**: `buildToolCard()` 的 `previewText` 直接使用 `tc.preview` 或 `displaySnippet`，无敏感字段过滤
- **问题**: 折叠的工具卡片可能通过 raw args 暴露密钥（api_key, token 等）
- **修复**: 从 hermes-webui 移植三个函数：
  - `_toolArgPreviewKeyIsHidden(key)`: 规范化 key 名称后检查是否为敏感/冗长字段
  - `_formatToolArgPreview(args)`: 从 args 提取优先展示的非敏感字段
  - `_toolCardPreviewText(tc, displaySnippet)`: 组合 preview/args/snippet 生成安全的预览文字
- **多用户影响**: 无。纯客户端渲染逻辑

### P2 — CI/基础设施

#### 7. [#3273] Ruff Python Lint 门禁
- **新增文件**: `pyproject.toml`、`scripts/ruff_lint.py`
- **修改文件**: `.github/workflows/tests.yml`
- **现状**: 没有任何 Python lint 检查
- **修复**:
  - 创建 `pyproject.toml` 包含 ruff 配置（E9 + F + B 规则集）
  - 创建 `scripts/ruff_lint.py` 实现行级 diff lint（仅检查新增/修改代码，不重新格式化）
  - 在 CI `tests.yml` 添加 `lint` job
  - 创建 `TESTING.md` 文档
- **多用户影响**: 无。纯 CI/开发工具

#### 8. [#2905] Windows 升级状态滞留修复
- **涉及文件**:
  - `api/config.py`: 添加 `_intellect_home_has_webui_state()` 函数 + `_platform_default_intellect_home()` 迁移安全逻辑
  - `api/profiles.py`: `_resolve_base_intellect_home()` 委托给 config 的统一解析
- **现状**: `_platform_default_intellect_home()` 在 Windows 上直接返回 `%LOCALAPPDATA%/intellect`，不检查遗留路径
- **问题**: 如果早期版本将数据存在 `%USERPROFILE%/.intellect`（而非常用的 `%LOCALAPPDATA%/intellect`），升级后数据"丢失"
- **修复**: 添加迁移回退逻辑 — 当新路径为空且旧路径有数据时，优先返回旧路径（非破坏性、自修复）
- **多用户影响**: 这是 HOME 目录分辨率逻辑，多用户模式下的 profiles 路径派生自 home，确保 `_resolve_base_intellect_home()` 和 config 的统一一致

---

## 无需修复（已存在）

| 编号 | 描述 | 所在位置 |
|------|------|----------|
| #3234 | /api/media 路径遍历硬拒绝 | `api/routes.py:8126-8238` — 完整实现 |
| #3241 | Clarify 去重 (clarify_id) | `api/clarify.py:29-35,125-142` + `static/messages.js:2953,3048` |
| #3247 | 浏览器自动填充防护 | 多处 `autocomplete="off"` 已广泛应用 |
| #3257 | 更新检查器 fast-forward 回退 | `api/updates.py:1026-1038` — 已处理 |

## 部分存在 / 低优先级

| 编号 | 描述 | 决策 |
|------|------|------|
| #3169 | 原始音频上传模式 | **暂不移植** — 新功能而非修复；intellect-webui 音频流程待后续评估 |
| #3073 | Runner 客户端边界 | **暂不移植** — `runtime_adapter.py` 已有 runner-local 模式；HttpRunnerClient 是架构特性需单独评估 |

---

## 多用户/多团队兼容性验证要点

每个修复完成后需验证：
1. **成员认证流**: OAuth/passkey 登录不受影响
2. **团队隔离**: 不同团队的 session 和工作区数据隔离正常
3. **成员 Cookie**: `intellect_member` / `X-Intellect-Team` header 正常传递
4. **Profiles 路径**: 非默认 profile 的路径解析正确
5. **Gateway 元数据**: 多团队 Gateway session 映射正常

---

## 实施顺序

```
Phase 1 (安全):  #3249 GBK编码 → #3194 Gateway横幅
Phase 2 (UX):    #3262 工作区预览 → #3250 滚动窗口 → #3270 SSE去重 → #3267 工具预览
Phase 3 (CI):    #3273 Ruff门禁 → #2905 Windows迁移
```

## 验证方法

1. **单元测试**: 为每项修复编写/移植对应的 pytest 测试（参考 hermes-webui 已有的 test 文件）
2. **前端验证**: 启动 intellect-webui，逐项验证 UX 修复
3. **多用户回归**: 以多用户模式启动，验证成员登录、团队切换、session 隔离均正常
4. **CI 验证**: 推送分支后确认 lint job 正常运行

---

## 实施后 Code Review 发现 — 后期改进计划

> 审查时间: 2026-06-01，7 角度 × 4 验证器，本轮全部修复已提交。

### 🔴 应修复: STATE_DIR 未使用迁移安全默认值

- **文件**: `api/config.py:107`, `bootstrap.py:414`
- **问题**: `STATE_DIR` 在无 `INTELLECT_WEBUI_STATE_DIR` 环境变量时硬编码 `HOME / ".intellect" / "webui"`，而 `profiles.py`（本 PR 已修复）通过 `_platform_default_intellect_home()` 正确走向 Windows 迁移安全默认值 `%LOCALAPPDATA%/intellect`。
- **后果**: 新鲜 Windows 安装下 `profiles.py` 解析到 `%LOCALAPPDATA%/intellect`，但 `STATE_DIR` 解析到 `%USERPROFILE%/.intellect/webui` — 两个不同的基础目录，session/settings/workspaces 数据散落两处，正好是 #2905 本应防止的场景。`bootstrap.py:414` 的 `os.environ.setdefault("INTELLECT_WEBUI_STATE_DIR", ...)` 同样是硬编码的错误路径。
- **修复方向**: `STATE_DIR` 默认值应改为 `_platform_default_intellect_home() / "webui"`，`bootstrap.py` 同理。

### 🟡 应关注: 标签资格条件在 check/apply 两侧重复

- **文件**: `api/updates.py:371-378` (`_select_apply_compare_ref`), `api/updates.py:406-420` (`_check_repo_release`)
- **问题**: `_head_is_past_latest_tag`、`_head_contains_ref`、`_can_fast_forward_to` 三个条件在两侧逐字重复。现有测试 (`test_check_and_apply_paths_agree_when_head_is_past_tag`) 仅覆盖条件 1 (`behind==0`)，条件 2/3 (`behind>0`) 缺乏交叉漂移测试。
- **修复方向**: 抽取共享谓词函数 `_should_skip_release_tag(path, latest_tag, current_tag, behind)` 供两侧共同调用，或补充条件 2/3 的交叉漂移测试。

### 🟢 可改进: collectSessionArtifacts 按轮调用开销

- **文件**: `static/workspace.js:284-293`
- **问题**: `loadDir` 的 `preservePreview` 路径在每个聊天轮次结束时调用 `collectSessionArtifacts().some(...)`，该函数遍历全部 `S.toolCalls` + `S.messages` 来回答一个 yes/no 问题。50 条上限只限制输出，不限制遍历。
- **修复方向**: 新增一个针对单路径的短路径查找函数 `_isPathTouchedByToolCalls(path)`，首次匹配即返回。

### 🟢 可改进: 冗余三元表达式

- **文件**: `api/routes.py:5375`
- **问题**: `configured = True if gateway_running_metadata else bool(identity_map)` — `gateway_running_metadata` 始终是 strict `bool`（`==` 和 `or` 的产物），`or` 短路求值等价。
- **修复方向**: 改为 `configured = gateway_running_metadata or bool(identity_map)`。
