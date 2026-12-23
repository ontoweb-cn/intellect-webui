# TC-R6B-03 本地三后端冒烟（remote / rust / llm-service）

> 2026-12-22 更新：`llm-service` 已退役，WebUI 移除 `intellect_llm` SDK 依赖；本用例保留历史记录，当前有效后端为 `remote`/`rust`，R6B-03 按“已退役”关闭。

- 截图目录：`tests/e2e-tests/results/r6-backlog-local/`
- 前置依赖：e2e 成员夹具 `e2e-r6b-alpha`；主网关 8642 与本地 Qwen3-30B；隔离 WebUI 实例端口 9140-9142（独立 home/state/workspace）；Chrome CDP。
- 隔离声明：R3/R5，e2e 前缀成员；每个后端独立临时目录与端口；结束后删除临时目录与 e2e 成员团队。
- 原生弹窗约定：无系统弹窗。
- R6 现状口径：最终隔离实例模型列表对 rust/llm-service 显示默认 GPT 列表（无 Qwen3），仅用于触发后端路径；本机缺 rust 二进制与 `intellect_llm` 模块，属受限项。

| 项 | 内容 |
|---|---|
| 目的 | 确认三种 `INTELLECT_WEBUI_AGENT_BACKEND` 均可启动并由真实浏览器发起对话，记录实际结果与受限根因 |
| 前置条件 | 夹具创建成功；网关 8642 健康 |
| 测试数据 | 驱动 `r6b_backend_smoke.py` |
| 优先级 | P0 |
| 关联手册章节 | `docs/r6-backlog-local-manual.md` §4 |

| # | 操作（UI） | 预期结果 | 截图文件名 |
|---|---|---|---|
| 1 | 以 `remote` 启动隔离实例；/health 检查；浏览器登录成员→新会话→选 Qwen3-30B→发送「请只回复：ok」 | `/health.agent_backend=remote`；收到 assistant 回复 `ok` | `TC-R6B-03-1-backend-remote.png` |
| 2 | 以 `rust` 启动隔离实例；同样发送消息并观察 | `/health.agent_backend=rust`；日志 `[RustAgentBridge] starting binary=intellect-agent-rust`，本机缺二进制 → R6 受限，等待 14s 无回复 | `TC-R6B-03-2-backend-rust.png` |
| 3 | 以 `llm-service` 启动隔离实例；同样发送消息并观察 | `/health.agent_backend=llm-service`；日志 `ModuleNotFoundError: No module named 'intellect_llm'` → R6 受限，无回复 | `TC-R6B-03-3-backend-llm-service.png` |

证据：`results/r6-backlog-local/r6b-three-backends-evidence.json`（`RESULT: PASS`，remote PASS + 两项 RESTRICTED_EXPECTED）。
