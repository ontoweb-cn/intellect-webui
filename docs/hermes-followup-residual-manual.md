# Hermes 后续残留收口手册（2–4：后端冒烟 / 基线清理 / 文档与复跑卫生）

本手册覆盖 `docs/plans/2026-12-17-hermes-updates-improvement-plan.md` 后续残留项的实施与验收口径。

## 1. 三后端冒烟复核

### 1.1 Rust 后端本地 mock 验收（R6B-02）

- 入口对象：真实 WebUI 隔离实例 + 真实 `intellect-agent-rust` 二进制 + 本地 OpenAI 兼容 mock（不出网、不需要 API key）。
- 启动：使用 team 仓 `.venv` Python 启动脚本：
  `R6B_PYTHON=<team>/.venv/bin/python <team>/.venv/bin/python tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py`
- 预期结果：
  - `/health` 返回 `agent_backend=rust`；
  - 浏览器新建会话发送「请只回复：ok」后收到 `ok`；
  - 证据 JSON `result.verdict=PASS`，`mockRequests` 含 `/v1/chat/completions`，截图已归档；
  - 若机器设置了系统代理，脚本内 `NO_PROXY=127.0.0.1,localhost` 确保本地 mock 可达。
- 错误路径：二进制不存在时脚本以退出码 2 明确报错（设置 `R6B_RUST_AGENT_BINARY` 或先构建 `target/debug/intellect-agent-rust`）。

### 1.2 llm-service 后端（R6B-03，2026-12-22 已退役）

- 决策：`llm-service` 仅是早期 Phase 3 的薄直通后端，Rust 后端（`intellect-agent-rust`）与 `remote` 已覆盖完整 Agent 链路；WebUI 不再依赖 Python `intellect_llm` SDK。
- 实施：`_VALID_BACKENDS` 收敛为 `rust`/`remote`（旧值 `llm-service` 回退 `remote` 并告警）；删除 `_run_agent_streaming_llm_service`、Gateway provider 委托、llm-service clarify 分支、`api/intellect_llm_adapters.py`；`suggestions`/`ask_hint` 的 `api/llm_bridge.py` 改为仅用标准库 `urllib` 调 Gateway `/v1/chat/completions`（无需 SDK，未配置或失败时静默降级）。
- 验证：`test_agent_backend_config.py` 断言 `llm-service` 回退 `remote`；全仓 `api/` 不再 import `intellect_llm`；回归套件见 `results/hermes-followup-residual/step8.log`。

## 2. 既有基线失败清理

- 后端配置测试：`python <team>/.venv/bin/python -m pytest -q tests/test_agent_backend_config.py` → **17 passed**；退役 `python` / `llm-service` 值按 `remote` 回退断言。
- 用户资料测试：`tests/test_user_profile.py` → **6 passed**；每个用例前显式确保 `members.enabled=false`。
- 隔离测试服务：`tests/conftest.py` 启动时显式写入 `members.enabled: false`，避免 toolkit `DEFAULT_CONFIG` 默认多用户导致旧 legacy 用例随运行环境漂移。
- 配置热更新：`api/auth.py` 的 auth-enabled 缓存加入配置文件 `(mtime_ns, size)` 指纹；修改 `members.enabled` 后立即生效（同时修复测试间配置泄漏与运维改配置的 60s 缓存窗口）。
- 成员配置泄漏：`tests/test_members_webui.py` 每个用例结束恢复 `members.enabled=false`。
- W-4 退役用例：`tests/test_hermes_batch_a_iso1_iso2`、`tests/test_hermes_batch_b_e_review_fixes.py` 更新为 W-4 契约；`tests/test_issue1897_profile_switch_agent_cache.py`、`tests/test_issue2965_streaming_sessiondb_profile_home.py` 显式模块级 skip 并指向 `tests/test_agent_runtime_boundary.py`。

## 3. 文档与复跑卫生

- `run-batches-b-e.sh` 改为按脚本相对路径推导 `PYTHONPATH`，支持 `INTELLECT_TOOLKIT_DIR`/`INTELLECT_TEAM_DIR`/`PYTHON`/`INTELLECT_WEBUI_PYTHON` 覆盖，不再硬编码旧 `/Users/simon/workspace/...`。
- 回归统计统一：批次 A **36 passed**；批次 B–E **156 passed / 2 skipped**（W-4 旧 Python 路径用例跳过）。
- 计划顶部实施状态表与 followup 文档已同步 R6-01/04/07/08/09、OPT-1~3、EXT-1 决策及 2026-12-22 复跑口径。

## 4. 技术评审修复（2026-12-22）

- **llm_bridge 响应边界**：`api/llm_bridge.py` 响应体读取上限 `MAX_RESPONSE_BYTES=2MB`，按 64KB 分块并以 `timeout` 计算总 deadline 检查；超限/超时抛 `RuntimeError`，不完整缓冲。
- **错误体不回显**：`HTTPError` 最多消费 `MAX_ERROR_BYTES=4KB` 后丢弃，异常消息仅保留 HTTP 状态码，不再拼接上游错误体，避免敏感信息进入日志及内存放大。
- 现有 `test_agent_backend_config.py` / mock provider 测试与 `llm_bridge` 导入回归已验证（复用 team `.venv` pytest）。
