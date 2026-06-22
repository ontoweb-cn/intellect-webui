# Rust Agent 后端 TODO

> 对应方案: [docs/plans/rust-agent-backend-plan.md](docs/plans/rust-agent-backend-plan.md)
> 创建日期: 2026-06-21

---

## P0 — Rust 端 agent_rust.rs binary（intellect-team 侧）

- [ ] 在 `intellect-team/intellect-core/src/bin/` 下创建 `agent_rust.rs`
  - [ ] 实现 JSON-RPC over stdin/stdout 事件循环
  - [ ] 实现 `ping` 方法（健康检查 + 版本返回）
  - [ ] 实现 `session.create` + `session.close`（HashMap 会话管理 + `MemberContext` 注入）
  - [ ] 实现 `run_turn` 同步模式（等待完整结果后一次返回）
  - [ ] 实现 `cancel` 方法（`InterruptHandle::cancel()`）
  - [ ] 实现 `get_usage` 方法（`CostTracker` 数据）
  - [ ] 实现 RBAC：`session.create` → `check_session_access()`、`run_turn` → `authorize_role(Chat)`
  - [ ] 实现工具调用时的 `required_action_for_tool()` + `authorize()` RBAC 检查
  - [ ] 编译验证：`cargo build -p intellect-core --bin intellect-agent-rust`
  - [ ] 手动测试：`echo '{"id":"1","method":"ping","params":{}}' | ./intellect-agent-rust`

## P1 — Python 端代理层 + both 模式框架（intellect-webui 侧）

- [ ] 创建 `api/agent_bridge.py`
  - [ ] `RustAgentBridge` 类：子进程生命周期管理（start/stop/restart）
  - [ ] 同步 RPC 方法 `call(method, params)`
  - [ ] 流式 RPC 方法 `start_streaming(run_id, method, params, on_event)`
  - [ ] 事件转换 `_to_sse()`：Rust JSON 事件 → WebUI SSE 格式
  - [ ] stderr 后台线程读取（日志调试）
- [ ] 创建 `api/backend_comparator.py`
  - [ ] `BackendComparator` 类：both 模式下同时启动 Python 和 Rust 后端
  - [ ] 双后端 stream_id 命名规则：`{stream_id}__py` / `{stream_id}__rust`
  - [ ] 独立队列写入：Python → `STREAMS[py_stream_id]`，Rust → `STREAMS[rust_stream_id]`
  - [ ] 单后端失败隔离：一个后端失败不影响另一个
  - [ ] 对比引擎：最终文本、工具调用序列、usage、延迟的对比逻辑
  - [ ] 发出 `backend_comparison` SSE 事件供前端 diff 面板消费
- [ ] 修改 `api/config.py`
  - [ ] 添加 `agent_backend()` 函数（读取 `INTELLECT_WEBUI_AGENT_BACKEND`，支持 `python`/`rust`/`both`）
  - [ ] 添加 `is_compare_mode()` 函数（`agent_backend() == "both"`）
  - [ ] 导入 `RUST_AGENT_BINARY` 环境变量
  - [ ] 注册 Rust binary 到系统依赖检查（可选）
- [ ] 修改 `api/streaming.py`
  - [ ] `_run_agent_streaming()` 中增加 `agent_backend() == "rust"` 分支
  - [ ] Rust 分支：创建 `RustAgentBridge` + 调 `session.create` + 调 `run_turn` + 写入 `STREAMS[stream_id]`
  - [ ] `agent_backend() == "both"` 分支：创建 `BackendComparator`，同时调用 Python 和 Rust
  - [ ] 传入 `member_id`/`member_team_id`/`member_project_id` 到 `member_context`

## P2 — 流式输出完善 + both 模式前端展示

- [ ] Rust 端：`run_turn` 改为流式模式（边处理边输出事件行）
  - [ ] `StreamEvent::TextDelta` → `{"type":"message.delta","text":"..."}`
  - [ ] `StreamEvent::ToolCallStart` → `{"type":"tool.start",...}`
  - [ ] `StreamEvent::ToolCallResult` → `{"type":"tool.complete",...}`
  - [ ] `StreamEvent::ReasoningDelta` → `{"type":"reasoning.delta",...}`
  - [ ] `StreamEvent::Done` → `{"type":"message.complete",...}`
  - [ ] 错误事件 `{"type":"error","code":...,"message":"..."}`
- [ ] Python 端：验证事件转换覆盖上述所有事件类型
- [ ] 端到端验证：浏览器中看到打字机效果 + 工具卡片 + reasoning 展示
- [ ] both 模式前端（修改 `static/sessions.js`）
  - [ ] `both` 模式检测：识别 `backend_mode`，同时订阅 `stream__py` 和 `stream__rust`
  - [ ] 两个后端的事件分别写入独立渲染面板（双栏布局）
  - [ ] 监听 `backend_comparison` SSE 事件，渲染对比摘要
  - [ ] 单后端失败时显示降级提示
- [ ] both 模式前端样式（修改 `static/style.css`）
  - [ ] 双栏布局（Python 左 / Rust 右）
  - [ ] 差异高亮（文本差异、工具序列差异）
  - [ ] 响应式适配（窄屏时切换为上下布局）

## P3 — RBAC E2E 测试

- [ ] 修改 `tests/conftest.py`：添加 `rust_bridge` 和 `both_bridge` fixture
- [ ] 创建 `tests/test_rust_agent_rbac.py`
  - [ ] `test_owner_access_private_session`
  - [ ] `test_intruder_denied_private_session`
  - [ ] `test_viewer_cannot_chat`
  - [ ] `test_team_member_access_team_session`
  - [ ] `test_other_team_member_denied`
  - [ ] `test_member_write_own_member_dir`
  - [ ] `test_member_write_other_member_dir_denied`
  - [ ] `test_admin_can_manage_project`
  - [ ] `test_member_cannot_delete_project`

## P4 — 功能完整性与 both 模式对比测试

- [ ] 创建 `tests/test_rust_agent_base.py`
  - [ ] 基础对话（单轮）
  - [ ] 多轮对话（3+ 轮）
  - [ ] cancel 中断（响应 < 500ms）
  - [ ] get_usage 正确性
- [ ] 创建 `tests/test_rust_agent_streaming.py`
  - [ ] 流式 delta 事件顺序正确
  - [ ] 工具调用事件完整
  - [ ] reasoning 事件完整
- [ ] 创建 `tests/test_rust_agent_comparison.py`
  - [ ] `test_tool_call_sequence_match` — 工具调用序列完全一致
  - [ ] `test_event_order_consistency` — 事件类型序列一致
  - [ ] `test_both_mode_one_fails_gracefully` — 单后端失败降级
  - [ ] `test_final_semantic_similarity` — LLM-as-judge 语义一致性 ≥ 0.8
  - [ ] `test_usage_stats_both_backends` — 两个后端 usage 数据完整
  - [ ] `test_streaming_latency_comparison` — Rust 端首 token 延迟 ≤ Python
- [ ] 多轮对话历史正确传递
- [ ] context 压缩触发测试
- [ ] 错误处理：无效 API key、网络中断、provider 降级

## P5 — 边界与部署

- [ ] Rust binary 可重复启动/停止（子进程 crash 恢复）
- [ ] 超大对话（100+ 轮）稳定性
- [ ] 并发会话（多用户同时请求）压力测试
- [ ] WebUI 可优雅降级：Rust binary 不存在时自动回退 Python
- [ ] both 模式 API 费用控制：文档说明 both 模式下 API 调用翻倍，建议仅用于测试/验证
- [ ] 文档：在 `INTELLECT.md` 或 README 中说明环境变量用法（python/rust/both）

## P6 — i18n 国际化缺口

> 参考: [WebUI i18n 框架分析](../../intellect-team/docs/plans/rust-agent-2nd-llm-hang-analysis.md) (对话 2026-06-22)

### TUI 终端界面 i18n

- [ ] **现状**: `/Users/simon/project/intellect-team/ui-tui/` 使用 TypeScript/React (ink)，所有文本硬编码英文
- [ ] **WebUI 对照**: `static/i18n.js` 已有 10 语言自定义框架 (`t()` + `data-i18n` DOM 属性)
- [ ] **方案**: 将 i18n 框架提取到共享包，或 TUI 独立实现翻译层
- [ ] **范围**: 所有 TUI 组件中的用户可见字符串——菜单、状态栏、提示、错误信息、工具输出标签
- [ ] 创建 `ui-tui/src/i18n/` 目录，复用 `i18n.js` 的 LOCALES 翻译键结构
- [ ] TUI 启动时从 `static/i18n.js` 加载语言包，或维护独立翻译文件
- [ ] 添加 `setLocale()` + `t()` 函数到 TUI 渲染管道
- [ ] 语言切换通过 WebUI settings API 同步

### thinking.progress 事件 i18n

- [x] **现状**: Rust agent 发出的 `thinking.progress` 消息为硬编码英文 ✅ 已修复
- [x] **方案 A (前端翻译)** ✅ 已实施
  - 详见 commit `30e1183` (Rust) + `7b2ca0c` (WebUI)
- [ ] **方案 A (前端翻译)**:
  - `thinking.progress` 事件携带结构化字段 (`elapsed_s`, `silent_s`) 而非英文消息
  - `messages.js` 收到事件后调用 `t('thinking_progress', elapsed_s, silent_s)` 生成本地化文本
  - 优点: 翻译集中在 i18n.js，易于扩展；Rust 端不感知语言
- [ ] **方案 B (后端翻译)**:
  - 在 `agent_rust.rs` 中通过 `session.create` 参数传入 `language` 字段
  - Rust 端根据 language 生成对应语言的消息
  - 缺点: Rust 端需维护翻译表，增加复杂度
- [ ] **推荐方案 A**:
  - [x] 修改 `provider.rs`: `ThinkingProgress` 携带 `elapsed_s` + `silent_s` 替代 `message: Option<String>`
  - [x] 修改 `agent_rust.rs`: `thinking.progress` 事件发送结构化 JSON `{"elapsed_s": N, "silent_s": N}`
  - [x] 修改 `messages.js`: `thinking.progress` handler 调用 `t('thinking_progress', ...)` 
  - [x] 在 `i18n.js` 的 10 个语言包中添加 `thinking_progress` 翻译键
  - [x] 编译验证 + 单元测试通过

## P7 — 打包发布后续问题

> 评估日期: 2026-06-22
> 来源: Session fcc78cdc0823 延伸分析

### 🔴 阻塞项

- [ ] **WebUI commits 未推送** — 4 个 commit 在本地 (feat/rust-agent-backend)，Gitee SSH 不可达
  - `7b2ca0c` feat(i18n): localized thinking.progress
  - `7685edf` docs: add P6 i18n gaps
  - `8f66b7f` fix(bootstrap): Gitee raw URL
  - `13e9c0d` feat(frontend): thinking.progress SSE handler
  - [ ] 方案: 添加 GitHub remote (`git@github.com:ontoweb-cn/intellect-webui.git`) 或排查 Gitee SSH

- [ ] **Release CI 4 个 gated job 缺 secrets**
  | Job | 需要的 Secret/Var | 用途 |
  |-----|-------------------|------|
  | `mirror-gitee` | `GITEE_TOKEN` + `GITEE_REPO` | Gitee Release 二进制镜像 |
  | `mirror-docker-aliyun` | `ALIYUN_REGISTRY` + credentials | 阿里云容器镜像同步 |
  | `update-infra` | `INFRA_PAT` + `INFRA_REPO` | K8s ArgoCD 自动部署 |
  | `notify-webui` | `INFRA_PAT` + `WEBUI_REPO` | WebUI 同版本发布通知 |
  - [ ] 配置 Gitee token (Settings → 私人令牌, repo 权限)
  - [ ] 开通阿里云容器 registry (杭州 region)
  - [ ] 在 GitHub repo Settings → Secrets/Vars 中填入

### 🟡 重要

- [ ] **版本不一致** — Rust workspace `0.6.3` vs Python `0.6.2`
  - `Cargo.toml`: workspace `version = "0.6.3"`
  - `pyproject.toml`: `version = "0.6.2"`
  - `scripts/release.py` 只管理 Python 版本
  - [ ] 统一版本号或建立同步机制
  - [ ] `release.py` 增加 `--bump-cargo` 选项同时更新 Cargo.toml

- [ ] **intellect-agent-rust binary 未加入 CI 打包**
  - CI 只编译 `intellect-core`/`intellect-gateway`/`intellect-tui`
  - `intellect-agent-rust` JSON-RPC binary 是 WebUI `rust` backend 的核心入口
  - [ ] `release.yml` 的 `rust-binaries` job 中增加 `-p intellect-agent-rust`
  - [ ] 确保 binary 放入 `.tar.gz` 打包

- [ ] **二进制平台矩阵窄** — 仅 Linux amd64 + arm64
  - 缺失: macOS arm64 (Apple Silicon), macOS x86_64, Windows x86_64
  - macOS 本地编译: `target/debug/intellect-agent-rust` 已可用
  - [ ] CI 增加 `x86_64-apple-darwin` target (需 macOS runner 或交叉编译)
  - [ ] CI 增加 `aarch64-apple-darwin` target
  - [ ] 评估 Windows `x86_64-pc-windows-msvc` target

- [ ] **安装脚本不下载 Rust 二进制**
  - `install.sh` / `install.ps1` 只从源码 pip install Python 版本
  - 用户无法通过安装脚本获取 Rust backend
  - [ ] 增加 `--rust-backend` 选项: 自动检测平台 → 下载对应 binary → 放入 PATH
  - [ ] `--china-mirror` 时从 Gitee Releases 下载
  - [ ] 默认从 GitHub/Gitee Releases 获取最新版本

### 🟢 改进

- [ ] **Cargo.lock 未同步** — 依赖版本变更未提交
  - `git status` 显示 `Cargo.lock` modified
  - [ ] 提交最新 `Cargo.lock` 确保 CI 编译确定性

- [ ] **无版本化二进制下载 URL**
  - 当前 GitHub Release 附件需手动页面下载
  - 缺少固定 URL: `https://releases.example.com/latest/intellect-agent-rust-linux-amd64`
  - [ ] 利用 GitHub `latest` redirect: `https://github.com/ontoweb-cn/intellect-team/releases/latest/download/intellect-linux-amd64.tar.gz`
  - [ ] 文档化下载链接

- [ ] **无自动更新机制**
  - 用户切换 `INTELLECT_WEBUI_AGENT_BACKEND=rust` 需手动下载 binary
  - [ ] `RustAgentBridge.start()` 启动前自动检测 binary 版本
  - [ ] 可选: 自动下载最新 binary 到 `~/.intellect/bin/`

- [ ] **intellect-team 有 10+ 个未提交的预修改文件**
  - `intellect-core/src/commands.rs`, `compressor.rs`, `copilot.rs`, `sanitize.rs`, `lib.rs` 等
  - `intellect-gateway/src/http_limits.rs`, `teams.rs`, `sms.rs`, `msgraph_webhook.rs`
  - [ ] Review 后提交或 revert

### 优先级建议

1. **立即**: P7 阻塞项 — WebUI push + CI secrets 配置
2. **本周**: P7 重要项 — 版本同步 + binary 打包 + 安装脚本
3. **下个迭代**: P7 改进项 — 平台扩展 + 自动更新
