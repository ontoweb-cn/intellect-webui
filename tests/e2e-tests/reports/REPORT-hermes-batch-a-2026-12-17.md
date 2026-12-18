# 交付报告：hermes-batch-a（批次 A：ISO-1 / ISO-2 / SEC-1 / SEC-4）

- 日期：2026-12-17
- 仓库/分支：`/Users/simon/workspace/intellect-webui` · `simon`（基线 `62bc75e`）
- 方案：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`（§三/§四/§七批次 A）
- 手册：`docs/hermes-batch-a-manual.md`
- Spec：`tests/e2e-tests/spec/hermes-batch-a-spec.md`（批准门已批准并连续执行）
- 大纲/用例/夹具：`tests/e2e-tests/{outline,cases/hermes-batch-a,fixtures/hermes-batch-a}/`
- 执行日志（基线→修复→回归）：`tests/e2e-tests/results/hermes-batch-a/`

## 1. 结论摘要（缺陷 × 修复 × 验收证据）

| 缺陷 | 优先级 | 修复摘要 | 验收证据（用例） |
|---|---|---|---|
| F-BATCHA-1 ISO-1 流式 run 无 context-local profile 作用域 | P0 | 新增 `api/profile_scope.py`（begin/end：WebUI+toolkit ContextVar override + 技能模块快照/恢复）；`streaming._run_agent_streaming` 接入并在外层 finally 清理；共享 `PROFILE_ENV_LOCK`（RLock） | TC-BATCHA-101/102/106（G1） |
| F-BATCHA-2 技能模块全局变量在 finally 未恢复 | P0 | 作用域内 snapshot → patch，结束时 `restore_skill_home_modules`（顺序泄漏修复） | TC-BATCHA-103/106（G1） |
| F-BATCHA-3 记忆 scope 无失败关闭 | P0 | `evaluate_memory_status`：ContextVar/provider home 不一致 → 禁用 `_memory_manager`、返回 `scope_mismatch`，不缓存命中/新建 Agent；输出仅 `enabled/reason` | TC-BATCHA-104/105（G1） |
| F-BATCHA-4 无 memory_status 字段/事件/前端提示 | P0 | Session 增加 `memory_status` 字段+`METADATA_FIELDS`+`compact()`；streaming 发 `memory_status` SSE 事件；前端 `memoryStatusHint` + 监听 + i18n 文案（en/zh）；切换会话/新建/登出正确刷新 | TC-BATCHA-201/202/203（G2） |
| F-BATCHA-5 写入端点未显式拒绝跨 profile | P0 | `_reject_cross_profile_write`（body/query `profile` 与激活 profile 不匹配 → 403 `cross_profile_write_denied`，无路径/密钥），覆盖记忆/技能/MCP/凭据/记忆提供方 | TC-BATCHA-204（G2）；隔离回归 TC-BATCHA-205 |
| F-BATCHA-6 归档无条目/路径/类型/配额限制 | P0/P1 | `api/upload.py`：默认 10000 条目、1024 路径长度、32 层深度、单成员默认 200MB；env 可调；zip 中央目录预扫描 + tar 流式预扫描；拒绝重复/穿越/绝对/反斜杠/NUL/符号链接/硬链接/FIFO/设备；失败清理且不残留目录 | TC-BATCHA-301~309（G3） |
| F-BATCHA-7 技能文件读取 TOCTOU/硬链接/NUL 500/无上限 | P0/P1 | 新增 `api/safe_file_read.py`（anchored fd、O_NOFOLLOW+O_NONBLOCK、fstat 普通文件/nlink==1/大小、读后 fstat 复核）；`/api/skills/content?file=` 改用安全读取（1,000,000B 默认上限），4xx 不全 500 | TC-BATCHA-401~406（G4） |
| F-BATCHA-8 工作区读取未拒硬链接/特殊文件/读后变化 | P0/P1 | `read_file_content` 走 `read_text_file_abs`（O_NOFOLLOW、nlink、有界、读后复核、fd 真实路径落工作区校验）；保持工作区内符号链接与既有错误形状 | TC-BATCHA-407/408（G4） |

代码自审补强（P0/P1 清零）：① workspace 打开 fd 后追加 `_fd_real_path`（macOS F_GETPATH/Linux procfs）校验仍在工作区内，防父目录符号链接替换；② 新建会话/登出重置记忆提示避免跨会话残留；③ 修复测试自身误判（TC-106/305 口径修订，见用例文件修订注记）。

评审 C1–C5 修复已随 `4d58ac4` 合入并回归通过（`tests/test_hermes_batch_a_review_fixes.py` + 原四组套件：44 passed / 2 skipped）。跨仓收尾（R6-01/R6-03）：`intellect-toolkit` `74cb479`、`intellect-team` `9363651b`。遗留 R6-05 已随 2026-12-17 收尾修复两测试并复跑通过。

基线已验证项（回归保护）：TC-205（当前 profile 写入隔离）、TC-206（错误脱敏）、TC-207（切换 profile 失效模型缓存）、TC-309（合法归档）、TC-402（技能外链已 400）、TC-408（工作区符号链接）。

## 2. 用例执行结果

执行口令：`bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh`

| 阶段 | 日志 | 结果 |
|---|---|---|
| 基线（`62bc75e`） | `execution-20261217-082022.log` | **30 FAIL / 6 PASS**（缺陷复现；失败项与 F-1~8 对应） |
| 实施首轮 | `execution-20261217-084145.log` | 2 FAIL / 34 PASS（1 静态断言口径 + 1 测试数据未超阈值） |
| 实施修订 | `execution-20261217-084203.log` | **36 PASS / 0 FAIL** |
| 评审补强后 | `execution-20261217-084349.log` | **36 PASS / 0 FAIL** |
| 全量回归（本模块 + 17 个既有相关回归文件） | `regression-20261217-084514.log` | **149 PASS / 4 SKIP / 0 FAIL** |

分组结果：

| 组 | 主题 | 例数 | 结果 | 说明 |
|---|---|---|---|---|
| G1 | ISO-1 作用域/并发/失败关闭/静态接入 | 6 | 6/6 PASS | 并发 barrier 隔离、env 不写、技能模块恢复、失败关闭、原因码 |
| G2 | ISO-2 memory_status/跨 profile 403/已验证项 | 10 | 10/10 PASS | 含 4 类写入端点参数化 403 + 真实 HTTP 隔离 |
| G3 | SEC-1 归档限额/类型/配额/清理/正常回归 | 12 | 12/12 PASS | zip/tar 扫描、重复/深长路径、4 种 tar 特殊成员、单成员配额 |
| G4 | SEC-4 技能/工作区文件读取加固 | 8 | 8/8 PASS | 硬链接/符号链接/FIFO/超大/NUL 穿越、helper 读后变化、工作区链接回归 |

## 3. 交付物清单

| 类别 | 路径 |
|---|---|
| 新增代码 | `api/profile_scope.py`、`api/safe_file_read.py` |
| 修改代码 | `api/config.py`（PROFILE_ENV_LOCK）、`api/streaming.py`（作用域接入/恢复/记忆状态/缓存驱逐）、`api/models.py`（memory_status 字段/持久化/compact）、`api/routes.py`（跨 profile 403 + 技能文件安全读取）、`api/upload.py`（归档限额）、`api/workspace.py`（工作区安全读取） |
| 前端 | `static/index.html`（memoryStatusHint）、`static/ui.js`（渲染函数）、`static/messages.js`（SSE 监听/重放列表）、`static/sessions.js`（加载/新建/登出刷新）、`static/i18n.js`（en/zh 文案）、`static/style.css`（样式） |
| 回归测试 | `tests/test_hermes_batch_a_{iso1_profile_scope,iso2_boundary,sec1_archive_limits,sec4_file_read}.py`（36 例） |
| 测试资产 | `tests/e2e-tests/outline/hermes-batch-a-research.md`、`outline/hermes-batch-a.md`、`cases/hermes-batch-a/TC-BATCHA-*.md`、`fixtures/hermes-batch-a/{make_archives.py,run-batch-a.sh}`、`spec/hermes-batch-a-spec.md`、`results/hermes-batch-a/*.log` |
| 用户手册 | `docs/hermes-batch-a-manual.md` |
| 部署产物 | 源码模式部署真源 `/Users/simon/workspace/intellect-webui`（`dev-loop/start-webui.sh` → `./start.sh` → `bootstrap.py` → `server.py` :9119） |

## 4. 受限注记专节（R6）

| 编号 | 内容 | 处置 |
|---|---|---|
| R6-01 | 上游 MCP 连接表 `tools/mcp_tool.py::_servers` 进程级按名建键，跨 profile 同名服务器可能复用；属 `intellect-team`/`intellect-toolkit` 跨仓范围 | **已关闭**：`intellect-toolkit` `74cb479`（MCP 按 `(profile_home, name)` 建键、凭据/环境隔离）+ `intellect-team` `9363651b`（适配与测试）；本仓 `streaming.py` 说明已同步；运行进程重启后生效 |
| R6-02 | 前端记忆提示采用静态资源契约（DOM 容器/事件监听/i18n 键）+ `node --check` 语法校验，未做真实浏览器截图；本机运行库开启登录重定向且无可用浏览器会话 | 报告如实记录；后续可用已登录浏览器补走查（hint：`memoryStatusHint`、`memory_status` 事件） |
| R6-03 | `tools/skills_tool.py` 的 `INTELLECT_HOME/SKILLS_DIR` 仍为模块级全局；本期通过 ContextVar 作用域 + 快照/恢复修复顺序泄漏，**重叠运行的跨 profile 技能目录竞争**仍需 toolkit 侧改为动态解析 | **已关闭**：`intellect-toolkit` `74cb479` 将技能目录与 `TERMINAL_CWD` 改为调用期 ContextVar 动态解析；`intellect-team` `9363651b` 适配；手册 §1 已同步 |
| R6-04 | 仓库 `.venv` 未安装 pytest；测试进程用系统 `python3 -m pytest`，test server 子进程用 `.venv/bin/python`。并发执行两个 pytest 进程会因共享派生端口导致连接拒绝（已复现并改顺序执行） | 复跑口令已固化在 `run-batch-a.sh`（单进程串行）；脚本注释已明确禁止并行跑本套件；CI 按单进程串行执行 |
| R6-05 | 既有测试 `test_issue2965_streaming_sessiondb_profile_home.py::test_streaming_sessiondb_uses_session_profile_state_db` 与 `test_issue1897_profile_switch_agent_cache.py::test_same_session_profile_switch_rebuilds_agent_under_new_soul_home` 在当前 shell 失败：仓库 `.env` 设 `INTELLECT_WEBUI_AGENT_BACKEND=remote`，`_run_agent_streaming` 在进入本次改动代码前即走 remote 分支（打印 `[remote-stream]`），非批次 A 引入 | **已关闭**：两测试已用 `monkeypatch.setattr(cfg, "agent_backend", lambda: "python")` 锁定后端，并适配 W-2 `build_agent` 边界与 W-1 `intellect_state`/`storage_bridge` 契约；2026-12-17 复跑 `5 passed` |
| R6-06 | 运行库重启后前端静态资源受登录重定向保护，无法直接 curl 反查 JS 新串；已确认进程为源码模式重启（PID 11842→13575，08:45:03），仓库文件含新增符号（`renderMemoryStatusHint`/`memory_status`），`/health` 200 且 uptime 归零 | 部署生效结论基于源码真源 + 重启时间 + 仓库 grep + 健康检查 |
| R6-07 | 用例口径修订 2 处：TC-106（技能恢复封装在 `end_profile_run_scope` 内，静态断言调整到 `profile_scope.py`）；TC-305（原深度 12/长度 501B 未超阈值 32/1024，改为 40 层深与 20 层 >1KB 两样本） | 已在对应 `TC-BATCHA-*.md` 末尾追加「回归修订日期」 |
| R6-08 | 首轮基线日志 `execution-20261217-081938.log`/`081949`/`082006` 含运行器切换与测试自身修正过程（venv 无 pytest、tar 夹具复用目录命名冲突、已验证项静态窗口误定位） | 保留原始日志可追溯；最终基线口径以 `082022.log`（30 FAIL/6 PASS）为准 |

## 5. 遗留建议（不阻塞）

1. `intellect-toolkit`：`tools/skills_tool.py` 改为在调用期用 `get_intellect_home()` 动态解析，消除模块级全局与并发竞争（关闭 R6-03）。
2. `intellect-team`：MCP `_servers` 按 `(profile_home, name)` 建键并隔离子进程环境/凭据（关闭 R6-01）。
3. 前端：用已登录真实浏览器对新增记忆提示做一次视觉/主题（暗色/移动端）走查并归档截图（补齐 R6-02）。
4. 测试卫生：为 `test_issue1897`/`test_issue2965` 显式 monkeypatch backend，避免 `.env` 的 remote 配置导致误报（关闭 R6-05）；CI 固定串行执行本模块套件。
5. 批次 B–E/Backlog 按方案继续推进（CHAT-1、SEC-2/3、SEARCH-1 等）。

## 6. 九步闭环声明

- 步骤 1 调研：`outline/hermes-batch-a-research.md`（前后端/上游定位、运行库真源核实）。
- 步骤 2 手册：`docs/hermes-batch-a-manual.md`（入口/操作/预期/错误路径覆盖）。
- 步骤 3 双向检视：`outline/hermes-batch-a.md` §4 差异 D1–D11（含跨仓受限项）。
- 步骤 4 用例/夹具：四组 TC 文档 + `fixtures/hermes-batch-a/`（R2 直传口径、R3/R5 隔离命名空间）。
- 步骤 5 基线执行：30 FAIL/6 PASS，缺陷编号 F-BATCHA-1~8；Spec 批准门获用户批准（「批准并连续执行」）。
- 步骤 6 修复：按批准范围落地 F-1~8，含自审补强 2 处。
- 步骤 7 审查/构建/部署：`py_compile` + `node --check` + `git diff --check` 通过；自审 P0/P1 清零；源码模式运行库重启 PID 13575，`/health` 200、uptime 归零、backend=remote。
- 步骤 8 回归：本模块 **36/36 PASS**；相关既有回归 **149 PASS / 4 SKIP / 0 FAIL**（`regression-20261217-084514.log`）。
- 步骤 9 终检/报告/归档/记忆：手册↔用例↔实测一致；截图类证据受限如实记录于 R6-02；本报告归档于 `tests/e2e-tests/reports/`；项目记忆已更新。

九步闭环完成。
