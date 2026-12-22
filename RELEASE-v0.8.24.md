# v0.8.24 发布注记（2026-12-22）

随 intellect-team v0.8.24（`99acec4a`）与 intellect-toolkit v0.8.24（`7227012`）同号发版。

- 退役 `llm-service` 后端与 Python `intellect_llm` SDK 依赖：`api/llm_bridge.py` 改为标准库 `urllib` 调用 Gateway `/v1/chat/completions`；`INTELLECT_WEBUI_AGENT_BACKEND` 仅保留 `rust`/`remote`，旧值回退 `remote` 并告警。
- `suggestions` / `ask_hint` 接入标准库 HTTP 桥接，失败静默降级。
- 技术评审修复：`llm_bridge.chat_completion` 响应体上限 2MB + 总 deadline，错误体最多消费 4KB 且异常消息不回显上游错误内容。
- 构建校验：`ci/team-source.lock` 锁定 team main `99acec4ac2d1aa75e11dd1095b25c26fee6cebc8`，发版镜像内嵌 team v0.8.24。
