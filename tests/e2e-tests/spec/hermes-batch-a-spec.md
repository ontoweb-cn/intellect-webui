# Spec：hermes-batch-a（批次 A：ISO-1 / ISO-2 / SEC-1 / SEC-4）缺陷清单与修复方案（批准门）

- 日期：2026-12-17
- 仓库/分支：`/Users/simon/workspace/intellect-webui` · `simon`（基线 `62bc75e`）
- 方案：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md` §三/§四/§七批次 A
- 手册：`docs/hermes-batch-a-manual.md`
- 大纲/用例：`tests/e2e-tests/outline/hermes-batch-a*.md`、`tests/e2e-tests/cases/hermes-batch-a/`
- 基线执行：`tests/e2e-tests/results/hermes-batch-a/execution-20261217-082022.log`
- 基线结果：**PASS=6 / FAIL=30**（共 36；失败项与缺陷一一对应）

## 1. 缺陷清单（基线实测）

| 编号 | 用例 | 现象（基线实证） | 性质 | 优先级 |
|---|---|---|---|---|
| F-BATCHA-1 | TC-BATCHA-101/102/106 | 无 `api.profile_scope`；流式 run 未使用 ContextVar override（`os.environ` 竞态仍存在） | 功能缺失（ISO-1） | P0 |
| F-BATCHA-2 | TC-BATCHA-103/106 | `streaming.py` 只 `patch_skill_home_modules`，finally 不恢复，技能模块全局停在最后 run 的 profile | 缺陷（ISO-1） | P0 |
| F-BATCHA-3 | TC-BATCHA-104/105 | 无记忆 scope 断言与失败关闭；无 `scope_mismatch` 投影 | 功能缺失（ISO-1/2） | P0 |
| F-BATCHA-4 | TC-BATCHA-201/202/203 | Session 无 `memory_status` 字段/持久化/`compact`；无 SSE 事件；前端无提示容器/监听/i18n | 功能缺失（ISO-2） | P0 |
| F-BATCHA-5 | TC-BATCHA-204 | 记忆/技能/MCP/凭据写入端点未拒绝显式跨 profile `profile` 字段（当前 200/404/400，应为 403） | 缺陷（ISO-2） | P0 |
| F-BATCHA-6 | TC-BATCHA-301~308 | 归档无条目上限/重复条目/路径深度长度/特殊成员/单成员配额限制（全部未抛错） | 缺陷（SEC-1） | P0/P1 |
| F-BATCHA-7 | TC-BATCHA-401/403/404 | `/api/skills/content?file=` 可读硬链接外部内容（200 返回 `OUTSIDE_SECRET`）；FIFO 误报 404；NUL 路径 500；无大小上限 | 缺陷（SEC-4） | P0/P1 |
| F-BATCHA-8 | TC-BATCHA-405/406/407 | 无 anchored-fd 安全读取 helper；工作区 `read_file_content` 可读硬链接外部内容、FIFO 未显式拒绝、无读后校验 | 缺陷（SEC-4） | P0/P1 |

基线已验证通过（非缺陷，回归保护）：TC-BATCHA-205（记忆写入仅落当前 profile）、TC-BATCHA-206（`_redact_text`）、TC-BATCHA-207（`/api/profile/active` 已失效模型缓存，#1200）、TC-BATCHA-309（合法归档解压）、TC-BATCHA-402（技能目录外符号链接已 400）、TC-BATCHA-408（工作区内符号链接读取）。

## 2. 修复方案

### 2.1 ISO-1（F-1/2/3）

1. 新增 `api/profile_scope.py`：
   - `begin_profile_run_scope(home) -> state`：同时设置 WebUI（`api.intellect_home`）与 toolkit（`intellect_toolkit.intellect_constants`）的 ContextVar home override；在共享锁内 `snapshot_skill_home_modules()` 后 `patch_skill_home_modules(home)`；**不写 `os.environ`**。
   - `end_profile_run_scope(state)`：在共享锁内 `restore_skill_home_modules(snapshot)`；按逆序 reset 两个 override token。
   - `evaluate_memory_status(agent, *, skip_memory=False, expected_home=None) -> {"enabled": bool, "reason": str}`：
     - 检查 context home 与 `expected_home`、各 memory provider 的 home 属性（`profile_home`/`intellect_home`/`_profile_home` 等）是否一致；不一致即**失败关闭**：置 `agent._memory_manager = None`，返回 `{"enabled": False, "reason": "scope_mismatch"}`；
     - 其余原因码：`ok`、`memory_disabled`、`provider_unavailable`、`skip_memory`；
     - 输出仅代码字段，不含路径/用户名/令牌/密钥。
2. 共享锁：在 `api/config.py` 增加 `PROFILE_ENV_LOCK = threading.RLock()`；`streaming.py` 的 `_ENV_LOCK` 改为同一对象别名（保持既有引用兼容），`profiles.profile_env_for_background_worker` 同样复用之，避免技能模块 patch/restore 与后台 worker 交错。
3. `api/streaming.py` `_run_agent_streaming`：
   - profile 解析后调用 `begin_profile_run_scope(_profile_home_path)` 并保存状态；
   - 内层 finally 调用 `end_profile_run_scope(state)`（异常安全），保留既有 `os.environ`/member 环境还原；
   - Agent 构造/命中缓存后调用 `evaluate_memory_status(...)`：写入 `s.memory_status`、发出 `memory_status` SSE 事件；`scope_mismatch` 时禁用记忆且不写入 `SESSION_AGENT_CACHE`（命中缓存则清除缓存项）。
   - 已知限制：`os.environ` 仍作为旧读取方兜底；MCP `_servers` 进程级键未在本仓修复（见 R6）。

### 2.2 ISO-2（F-4/5）

1. `api/models.py`：`Session` 增加 `memory_status`（默认 `None`，构造参数/Kwargs 兼容）、加入 `METADATA_FIELDS`、`compact()` 输出 `memory_status`。
2. 前端：
   - `static/index.html` 聊天区新增 `id="memoryStatusHint"` 提示位；
   - `static/messages.js` 监听 `memory_status` SSE 事件并在会话切换/加载时按当前会话渲染（只显示当前屏幕会话；提示不含路径/密钥）；
   - `static/i18n.js` 增补 `memory_status_disabled` 等文案键（含 locale parity 校验）；
   - `static/style.css` 增加最小样式（含暗色主题可读性）。
3. 跨 profile 写入拒绝：
   - `api/routes.py` 新增 `_reject_cross_profile_write(handler, body, parsed)`：取 `get_active_profile_name()`；若 body/query 显式 `profile` 且 `not _profiles_match(declared, active)` → `403 {"error":"Cross-profile write denied","code":"cross_profile_write_denied"}`（响应不含路径/密钥）；
   - 应用于：`/api/memory/write`、`/api/skills/toggle`、`/api/mcp/servers/*`（POST/PATCH/DELETE）、`/api/memory/providers*`（写）、`/api/providers`、`/api/providers/delete`、`/api/providers/custom`、`/api/providers/custom/delete`、`/api/providers/import`；
   - 未显式指定 profile 时沿用当前激活 profile 解析逻辑（既有行为）。
4. 回归验证（不改代码）：`_redact_text` 脱敏、`/api/profile/active` 失效模型缓存（TC-206/207）。

### 2.3 SEC-1（F-6）

`api/upload.py`：
- 常量/开关：`_MAX_ARCHIVE_MEMBERS = 10000`、`_MAX_ARCHIVE_PATH_LEN = 1024`、`_MAX_ARCHIVE_DEPTH = 32`；运行期读取 `INTELLECT_WEBUI_MAX_ARCHIVE_MEMBERS`、`INTELLECT_WEBUI_MAX_ARCHIVE_MEMBER_MB`（默认 200，与全局解压上限一致），做范围 clamp。
- 统一路径校验 `_validate_archive_path(name)`：拒绝空、NUL、绝对路径、反斜杠、`..`、超长（>1024）、超深（>32 段）；去尾斜杠后生成规范路径用于重复检测。
- zip：先 `infolist()` 预扫描：条目数（含目录）> 上限直接 `ValueError`；重复规范路径拒绝；符号链接/非普通/非目录成员拒绝（基于 `external_attr` 高位 mode）；声明 `file_size` > 单成员配额拒绝；提取循环内二次校验条目数与字节。
- tar：改为流式 `for member in tf` 预扫描（不再 `getmembers()` 一次性入内存）：统计全部条目（含目录）、超限立即拒绝；仅允许普通文件/目录，显式拒绝 symlink/hardlink/FIFO/字符/块设备；路径校验与重复检测；单成员大小校验；提取阶段重新打开流并二次校验。
- 失败清理：沿用/确保异常路径删除已建 `dest_dir`，不残留。

### 2.4 SEC-4（F-7/8）

1. 新增 `api/safe_file_read.py`：
   - `read_text_file(anchor_dir, rel_path, *, max_bytes, errors="strict", allow_symlinks=False, reject_hardlinks=True)`：
     - 字符串/路径前置校验（空、NUL、绝对、反斜杠、`..`、component 白名单）；
     - 目录 fd 逐级 anchored `os.open(..., dir_fd=..., O_DIRECTORY|O_NOFOLLOW)`，最终 `os.open(..., O_RDONLY|O_NOFOLLOW|O_NONBLOCK, dir_fd=parent)`；
     - `fstat` 校验 `S_ISREG`、`st_nlink == 1`、`st_size <= max_bytes`；
     - 只从已校验 fd 有界读取；读取前后 `fstat` 比对 inode/dev/size/mtime_ns 与读入字节数，不一致抛 `ValueError("File changed while reading")`；
     - `OSError` 映射为明确值错误（symlink/不存在等）；返回 `{content, size, lines}`。
   - `read_text_file_abs(target, *, max_bytes, errors="replace")`：供已由 `safe_resolve_ws` 校验的工作区路径使用（`O_NOFOLLOW` + regular + nlink + 有界 + 读后复核）。
2. `/api/skills/content?file=`（`api/routes.py`）：改用 `read_text_file(skill_dir, file_path, max_bytes=INTELLECT_WEBUI_MAX_SKILL_FILE_BYTES 默认 1000000)`；`ValueError`→400（含 NUL/穿越/链接/超大/非 UTF-8），`FileNotFoundError/ENOENT`→404，绝不 500。
3. `api/workspace.py:read_file_content`：保持 `safe_resolve_ws` 既有策略（允许工作区内符号链接），再走 `read_text_file_abs(..., max_bytes=MAX_FILE_BYTES, errors="replace")`；硬链接/FIFO/设备 → `ValueError`；不存在 → `FileNotFoundError`；响应形状不变。

### 2.5 开关 / 回滚方式

| 条目 | 开关/回滚 |
|---|---|
| ISO-1/ISO-2 | 无运行期开关；回滚=回退对应提交（scope 作用域与 memory_status 字段向后兼容，旧会话缺字段不显示提示） |
| SEC-1 | 条目/单成员配额可通过环境变量调整；关闭保护=回退提交 |
| SEC-4 | 技能文件大小上限 `INTELLECT_WEBUI_MAX_SKILL_FILE_BYTES` 可调 |

### 2.6 取舍与已知限制（R6 预登记）

- **R6-01 跨仓 MCP 连接表**：`tools/mcp_tool.py` `_servers` 进程级按名建键属 `intellect-team`/`intellect-toolkit` 范围，本期不修；保留 `streaming.py` 注释，验收只覆盖 WebUI 侧隔离作用域。
- **R6-02 浏览器实拍**：本机运行库（`127.0.0.1:9119`，PID 11842，源码模式）将在步骤 7 重启部署；前端记忆提示先以静态资源契约 + 真实 HTTP 验证，若浏览器自动化环境不可用则以现状注记归档。
- **R6-03 toolkit 技能模块全局**：`tools.skills_tool.py` 的 `INTELLECT_HOME/SKILLS_DIR` 仍是模块级全局；本期通过 ContextVar 作用域 + 快照/恢复修复顺序泄漏，重叠运行的跨 profile 技能目录竞争需 toolkit 侧改为动态解析（跨仓后续）。
- **R6-04 测试运行器**：仓库 `.venv` 未安装 pytest，测试进程用系统 `python3 -m pytest`，test server 子进程仍用 `.venv/bin/python`。
- **R6-05 模型/provider 切换**：以静态门禁 + 既有测试验证缓存失效，未做真实远程 LLM 多 profile 发包（本地 remote 后端无凭据/成本约束）。

## 3. 验收与产物

- 新增回归测试：`tests/test_hermes_batch_a_{iso1_profile_scope,iso2_boundary,sec1_archive_limits,sec4_file_read}.py`（36 例）；
- 回归口令：`bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh` → 目标 **36 PASS / 0 FAIL**；
- 既有回归：`tests/test_pr2520_extract_attachment_dir.py`、`tests/test_issue1880_profile_scoped_skills.py`、`tests/test_sprint23.py`、`tests/test_issue1539_provider_removal_dropdown_invalidation.py`、相关 workspace 符号链接/阻断目录用例；
- 手册：`docs/hermes-batch-a-manual.md`（若修复中出现口径变化同步修订）；
- 报告：`tests/e2e-tests/reports/REPORT-hermes-batch-a-2026-12-17.md`；
- 结果归档：`tests/e2e-tests/results/hermes-batch-a/`。

## 4. 请批准

批准后按 §2 实施（步骤 6），并连续执行步骤 7-9（审查/构建/部署 → 全量回归 → 报告/归档/记忆），中途不再逐项确认。
