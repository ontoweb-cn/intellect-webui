# TC-HFR-02 Rust 后端本地 mock 真实对话（R6B-02 关闭）

- 截图目录：`tests/e2e-tests/results/r6-backlog-local/`
- 前置依赖：`intellect-agent-rust`（`../intellect-team/target/debug` 或 `R6B_RUST_AGENT_BINARY`）、Chrome、team `.venv`（`R6B_PYTHON`）
- 隔离声明：R3/R5，临时 home/state/workspace + 随机 mock 端口；脚本 finally 清理
- 原生弹窗约定：N/A
- R6 现状口径：llm-service 仍缺 `intellect_llm` SDK（R6B-03 保持受限）

| 项 | 内容 |
|---|---|
| 目的 | 验证真实 WebUI + 真实 Rust 代理在本地 OpenAI 兼容 mock 下完成真实对话 |
| 前置条件 | 构建出 `intellect-agent-rust`；本地 127.0.0.1 可监听；`NO_PROXY` 绕过系统代理 |
| 测试数据 | 隔离配置 `model.default=mock-model`、`base_url` 指向本地 mock |
| 优先级 | P0 |
| 关联手册章节 | `docs/hermes-followup-residual-manual.md` §1.1 |

| # | 操作（UI） | 预期结果 | 截图文件名 |
|---|---|---|---|
| 1 | 运行 `python -m pytest tests/rust_tests/test_rust_agent_mock_provider.py` | 1 passed；真实二进制经桥接收 `ok` 与 usage | `step8.log` [4] |
| 2 | 运行 `r6b_rust_mock_smoke.py`（真实 Chrome） | `/health.agent_backend=rust`；发送「请只回复：ok」收到 `ok`；mock 收到一次 `/v1/chat/completions`；verdict PASS | `TC-R6B-03-2-backend-rust-local-mock.png`、`r6b-rust-local-mock-evidence.json` |
