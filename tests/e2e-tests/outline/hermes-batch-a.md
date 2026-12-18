# 测试大纲：hermes-batch-a（批次 A：ISO-1 / ISO-2 / SEC-1 / SEC-4）

- 模块：会话 profile 隔离 · 记忆边界可观测/跨 profile 写入拒绝 · 归档解压限额 · 文件安全读取
- 依据：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`（§三/§四/§七批次 A）、`docs/hermes-batch-a-manual.md`
- 调研：`tests/e2e-tests/outline/hermes-batch-a-research.md`
- 覆盖策略：上下文隔离 × 记忆状态契约 × 跨 profile 写拒绝 × 归档条目/类型/配额 × 文件读取 anchored-fd 安全
- 隔离：pytest 独立 test server（自动派生端口/状态目录）；用例数据统一 `e2e-batcha-*` 命名空间，finally 清理
- 取证方式（R6-02）：本模块以真实进程/真实 HTTP/pytest 取证；前端新增提示采用静态资源契约 + 后续浏览器走查（受限注记）

## 1. 用例组

| 组 | 主题 | 用例文件 | 用例 |
|---|---|---|---|
| G1 | ISO-1 profile 作用域构造与并发隔离 | `cases/hermes-batch-a/TC-BATCHA-ISO1.md` | TC-BATCHA-101 ~ 106 |
| G2 | ISO-2 记忆状态可观测与跨 profile 写入拒绝 | `cases/hermes-batch-a/TC-BATCHA-ISO2.md` | TC-BATCHA-201 ~ 209 |
| G3 | SEC-1 归档条目/类型/配额限制 | `cases/hermes-batch-a/TC-BATCHA-SEC1.md` | TC-BATCHA-301 ~ 310 |
| G4 | SEC-4 技能/工作区文件读取加固 | `cases/hermes-batch-a/TC-BATCHA-SEC4.md` | TC-BATCHA-401 ~ 409 |

## 2. 断言口径

- **ISO-1**：
  - 两个并发 run 各自解析到的 WebUI 与 toolkit home 等于各自 profile home，且作用域退出后恢复基线；
  - 作用域不修改 `os.environ`；
  - 技能模块全局变量（`INTELLECT_HOME`/`SKILLS_DIR`）在 run 结束后恢复快照；
  - 记忆提供方 scope 与预期 home 不一致时失败关闭：禁用记忆管理、返回仅含 `enabled`/`reason` 的 `scope_mismatch`，不回显路径；
  - `streaming.py` 接入 `begin/end_profile_run_scope`、`restore_skill_home_modules`、`evaluate_memory_status`。
- **ISO-2**：
  - `Session` 具有 `memory_status` 字段并随 `compact()` 与会话元数据持久化；流式运行发出 `memory_status` 事件；
  - 前端存在 `memoryStatusHint` 容器、`memory_status` 监听与 i18n 文案键；
  - 记忆保存/技能开关/MCP 更新/凭据保存显式携带不匹配 profile 时返回 403，不写目标 profile、不泄漏路径与密钥；
  - 当前 profile 内正常写入只落当前 profile；
  - 既有脱敏出口与 profile 切换模型缓存失效作为回归验证项。
- **SEC-1**：
  - 默认条目上限常量 10000；环境变量可调；
  - 条目超限（zip/tar）、重复条目、过深/过长路径、zip 符号链接、tar 符号链接/硬链接/FIFO/设备均 `ValueError`，且不残留解压目录；
  - 单成员配额超限拒绝；
  - 合法 zip/tar 正常解压（回归）。
- **SEC-4**：
  - 技能链接文件：硬链接、符号链接、FIFO、超大文件、NUL/穿越路径全部 4xx，不泄漏工作区外内容、不 500；
  - 安全读取 helper：固定目录锚点，拒绝 symlink/hardlink/FIFO/穿越/绝对路径/NUL/超限，读后校验变化；
  - 工作区读取：硬链接/FIFO 拒绝、范围内普通文件与范围内符号链接保持可用（回归）。

## 3. 复跑口令

```bash
bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh
# 夹具生成（可选，SEC-1 复现用）
.venv/bin/python tests/e2e-tests/fixtures/hermes-batch-a/make_archives.py /tmp/hermes-batch-a-fixtures
```

## 4. 现状差异（步骤 3 双向检视）

| # | 手册口径 | 代码现状（基线 62bc75e） | 差异 / 缺陷 |
|---|---|---|---|
| D1 | 并发会话各自 profile home 隔离 | 仅锁内写 `os.environ` 后立即释放；ContextVar override 未接入流式线程 | 未实现 |
| D2 | run 结束恢复技能模块全局变量 | `patch_skill_home_modules` 后 finally 不恢复（`profiles.py` 后台 worker 有正确范式） | 未实现 |
| D3 | 记忆 scope 不一致失败关闭不缓存 | 无 scope 断言/失败关闭 | 未实现 |
| D4 | 会话记录记忆状态并向当前屏幕提示 | 无 `memory_status` 字段/事件/前端提示 | 未实现 |
| D5 | 跨 profile 显式写入 → 403 | 端点忽略 `profile` 字段（不越界但未显式拒绝，也无错误码） | 未实现 |
| D6 | profile 切换模型/供应商不串台 | `/api/profile/active` 已 `invalidate_models_cache()`（#1200） | 已验证项（回归确认） |
| D7 | 脱敏出口不回显密钥 | `_redact_text` 已存在 | 已验证项（回归确认） |
| D8 | 归档条目/路径/类型/配额限制 | 仅总字节上限与 zip/tar-slip；无条目、深度、重复、特殊类型、单成员配额限制 | 未实现 |
| D9 | 技能链接文件 anchored 读取/限长/拒绝硬链接等 | resolve 后 `read_text`，TOCTOU、无上限、硬链接/特殊文件/NUL 未处理 | 未实现 |
| D10 | 工作区读取拒绝硬链接/特殊文件/读后变化 | `safe_resolve_ws` + `is_file()` + `read_text`，未校验 `nlink`/读后一致性 | 未实现 |
| D11 | 上游 MCP `_servers` 按 `(profile_home,name)` 建键 | 进程级按名建键（`streaming.py` 注释承认），需 `intellect-team` 配合 | 跨仓受限（R6 注记，本期不做） |
