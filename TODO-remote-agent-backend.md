# Remote Agent 后端 TODO

> 对应方案: [docs/plans/remote-agent-backend-plan.md](docs/plans/remote-agent-backend-plan.md)
> 对应评审: Phase 1-5 实施计划已批准
> 创建日期: 2026-06-22

---

## P0 — WebUI 侧 remote 后端（本仓库，已完成）

- [x] `api/remote_agent_client.py` — RemoteAgentClient 类（HTTP/SSE，全部 11 个端点，NDJSON 流式读取，错误层次结构）
- [x] `api/config.py` — `remote` 加入 `_VALID_BACKENDS`，新增 `is_remote_mode()`/`remote_agent_url()`/`remote_agent_token()`，远程模式跳过本地 agent 发现
- [x] `api/streaming.py` — `_run_agent_streaming_remote()` 函数，分发分支，`cancel_stream()` 扩展支持 RemoteAgentClient
- [x] `api/routes.py` — 4 个非流式 AIAgent 调用点增加远程模式分支（更新摘要、Git 提交信息、压缩、Handoff 摘要），`_get_remote_client()` 单例
- [x] `api/agent_health.py` — `build_agent_health_payload()` 远程模式通过 `GET /health` 检测存活
- [x] `api/updates.py` — `_detect_agent_version()` 远程模式通过 HTTP 获取版本
- [x] `api/providers.py` — 远程模式跳过 PYTHONPATH 注入
- [x] `tests/test_remote_agent_client.py` — 27 个测试用例（Mock HTTP Server，覆盖全部端点、流式解析、错误处理）

## P0 — Gateway 侧 HTTP 端点（intellect-agent 仓库）

- [ ] 在 Gateway 进程中新增 HTTP 服务端点（端口 9190）：
  - [ ] `GET /health` — 健康检查 + 能力发现
  - [ ] `GET /version` — 版本信息
  - [ ] `POST /v1/agent/session.create` — 创建/恢复 agent 会话
  - [ ] `POST /v1/agent/run_turn` — 流式对话 turn（NDJSON 响应）
  - [ ] `POST /v1/agent/run_turn/sync` — 同步单轮完成
  - [ ] `POST /v1/agent/cancel` — 中断活跃 turn
  - [ ] `POST /v1/agent/steer` — 注入 steer 文本
  - [ ] `POST /v1/agent/compress` — 上下文压缩
  - [ ] `POST /v1/agent/session.close` — 关闭会话
  - [ ] `POST /v1/agent/session.commit` — 提交会话记忆
  - [ ] `POST /v1/agent/model.catalog` — 模型列表
- [ ] SSE 事件类型与现有 Python/Rust 后端保持一致（token, reasoning, tool, tool_complete, done, stream_end 等 17 种）
- [ ] 会话状态由 WebUI 侧持有，Gateway 会话仅运行时存在

## P1 — 集成测试与 Docker 部署

- [ ] 端到端集成测试：启动 Gateway + WebUI（remote 模式），发送聊天消息，验证 SSE 响应
- [ ] `docker-compose.remote.yml` — 参考两容器部署配置
- [ ] `docs/remote-agent-backend.md` — 部署和配置文档

## P2 — 后续优化

- [ ] 删除 WebUI 中 in-process Python AIAgent 路径（Gateway 成为唯一 Agent 运行时）
- [ ] Gateway 和 WebUI 统一 agent 缓存（消除 SESSION_AGENT_CACHE 与 _agent_cache 的重复）
- [ ] `both` 模式支持 `python` + `remote` 对比

---

## 三种部署模式

### 模式 1: 同节点（默认，不变）
```bash
./start.sh
# INTELLECT_WEBUI_AGENT_BACKEND 默认为 "python"
```

### 模式 2: 跨容器共享卷（不变）
```bash
export INTELLECT_WEBUI_AGENT_DIR=/mnt/agent/intellect-agent
export INTELLECT_WEBUI_PYTHON=/mnt/agent/intellect-agent/venv/bin/python
./start.sh
```

### 模式 3: 远程 Gateway（新增）
```bash
export INTELLECT_WEBUI_AGENT_BACKEND=remote
export INTELLECT_REMOTE_AGENT_URL=http://gateway:9190
export INTELLECT_REMOTE_AGENT_TOKEN=secret-token  # 可选
./start.sh
```

Docker Compose 参考:
```yaml
services:
  gateway:
    image: ontoweb/intellect-agent:latest
    environment:
      - INTELLECT_GATEWAY_HTTP_PORT=9190

  webui:
    image: ontoweb/intellect-webui:latest
    environment:
      - INTELLECT_WEBUI_AGENT_BACKEND=remote
      - INTELLECT_REMOTE_AGENT_URL=http://gateway:9190
    ports:
      - "9119:9119"
```

---

## 变更清单

| 文件 | 变更 | 说明 |
|------|------|------|
| `api/remote_agent_client.py` | **新增** | RemoteAgentClient 类，全部 11 个端点 |
| `api/config.py` | ~15 行 | remote 后端模式，新辅助函数 |
| `api/streaming.py` | ~300 行 | `_run_agent_streaming_remote()`，分发分支 |
| `api/routes.py` | ~100 行 | 4 个非流式调用点远程分发，`_get_remote_client()` |
| `api/agent_health.py` | ~20 行 | 远程模式健康检查 |
| `api/updates.py` | ~15 行 | 远程模式版本检测 |
| `api/providers.py` | ~10 行 | 远程模式跳过 PYTHONPATH |
| `tests/test_remote_agent_client.py` | **新增** | 27 个测试用例 |
