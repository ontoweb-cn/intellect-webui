# hermes-followup-residual 调研笔记（步骤 1）

- 时间：2026-12-22
- 仓库：`/Users/simon/project/intellect-webui`，基线 HEAD `e1df6f5`（main 与 origin/main 同步）；关联仓 `intellect-team`、`intellect-toolkit`。
- 范围：上一轮分析受限项 2–4（三后端冒烟、既有基线失败、文档与复跑卫生）。

## 1. 关键代码/资产锚点

- 后端配置与退役 python：`api/config.py::_VALID_BACKENDS`（`rust/remote/llm-service`）；`tests/test_agent_backend_config.py` 仍断言 python（3 例失败）。
- 用户资料/配置泄漏：`api/auth.py::is_auth_enabled` 60s 进程缓存；`tests/test_members_webui.py::_bootstrap_config` 直接写 `TEST_STATE_DIR/config.yaml` 且多例未清理；`tests/test_user_profile.py` 依赖 legacy 单用户模式。
- 隔离测试服务：`tests/conftest.py::test_server` 未播种 `config.yaml`，toolkit `DEFAULT_CONFIG.members.enabled=True` 使 legacy 用例随 agent 是否可导入漂移。
- Rust 后端：`api/agent_bridge.py::RustAgentBridge`；`api/streaming.py::_run_agent_streaming_rust`；team 二进制 `/Users/simon/project/intellect-team/target/debug/intellect-agent-rust` 已构建；本机系统代理拦截 127.0.0.1，需要 `NO_PROXY`。
- llm-service：`api/llm_bridge.py` 顶层 `from intellect_llm import LlmClient`；`importlib.util.find_spec("intellect_llm")` 为空（所有 venv/仓库均无源码）。
- W-4 遗留：`e1df6f5` 移除进程内 Python AIAgent 路径，`test_issue1897`、`test_issue2965`、batch A/Review fixes 中针对已删符号的源码扫描用例失效。
- 复跑脚本：`tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh` 硬编码 `/Users/simon/workspace/...`；docs 统计 160/161 两口径不一致。

## 2. 运行库与基线确认

- 测试环境：无 webui `.venv`；使用 team `.venv/bin/python`（3.13，含 pytest/yaml/cryptography/websockets）作为 pytest 与隔离服务 Python；Chrome 位于 `/Applications/Google Chrome.app`。
- 预修复失败基线：
  - `tests/test_agent_backend_config.py`：3 failed / 14 passed（退役 python 断言）。
  - `tests/test_members_webui.py::test_oauth_canonical_redirect_localhost_host_header` + `tests/test_user_profile.py`：用户资料 4 failed（401/403，auth 缓存 + 成员配置泄漏）。
  - 批次 A：6 failed / 30 passed（2 例 W-4 旧 streaming 符号 + 4 例测试服务环境漂移）。
  - 批次 B–E：6 failed / 155 passed（1 例源码扫描 + 5 例 W-4 已删 Python 路径用例）。
- 外部依赖：`intellect_llm` 缺失，R6B-03 无法真实对话；`intellect-agent-rust` 存在，可本地 mock 验证。
