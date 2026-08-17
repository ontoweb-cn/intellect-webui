# RAG KB 创建契约下沉网关 — 设计与实施

> 状态：已实施并验证（2026-08-17）
> 涉及仓库：intellect-webui（WebUI）、intellect-team（Rust/Python 网关）

## 1. 背景

WebUI 的 KB 创建面板发送 `visibility`（tenant|team|project|private），但：

- Rust 网关原样转发给 intellect-rag-app 的 `POST /api/v1/datasets`，该接口只接受
  `permission`（me|team），`visibility` 被 Pydantic 忽略，导致创建的 KB 固定为
  private/me，可见性选择失效；
- RAG App 的业务错误以 HTTP 200 + `code != 0` 返回，WebUI 曾把失败当成成功。

此前修复在 WebUI 侧做了契约桥接（`_normalize_rag_kb_create_body` + 前端 code 检查），
本次将其下沉到网关，让 WebUI 只发送语义化字段。

## 2. 契约分层

| 层 | 请求体 |
|---|---|
| WebUI → 网关 | `{name, description, visibility}`（canonical） |
| Rust 网关 → RAG App | `{name, description, permission, ext: {visibility}}` + X-Intellect-* 身份头 |
| Python 网关 → provider | `{name, description, visibility}`（provider 原生契约） |

`visibility` 语义与推导：

- `private` → `permission: "me"`，仅 owner 可访问；
- `tenant` / `team` / `project` → `permission: "team"`（legacy 列），
  现代所有权列由 RAG App 从身份头计算（`build_ownership_fields`）；
- 未传 `visibility` 时：有 team 上下文 → `team`，有 project → `project`，否则 `tenant`；
- `team` 必须有 team 上下文，`project` 必须有 project 上下文，否则 400。

## 3. Rust 网关（intellect-gateway）

### 3.1 `normalize_kb_create_body(auth, body)`

位于 `src/platform/api_server.rs`，在 `handle_rag_kb` 转发前调用：

1. 要求 body 为 JSON object，`name` 必填非空；
2. 解析/推导 `visibility`，校验取值与上下文匹配；
3. 只保留业务字段 `name/description/avatar/embedding_model`；
4. **丢弃客户端传入的 `permission`、`ext`、`owner_user_id`、`team_id`、`project_id`**，
   防止绕过权限注入所有权；
5. 生成 `permission` 与 `ext.visibility` 供 RAG App 使用。

### 3.2 错误码翻译

`send_rag_proxy` 解析成功响应后检查 `code`：

- `code == 0` 或缺失 → 原样透传；
- `code != 0` → 映射为 HTTP 错误（400/401/403/404/409/500 直用，其余按 400），
  错误体 `{"error": {"message": "<message>"}}`。

仅 JSON 端点（KB CRUD、retrieval 等）做此翻译；流式/二进制代理
（`send_rag_proxy_bytes`）不解析 body，保持不变。

## 4. Python 网关（plugins/platforms/api_server/adapter.py）

### 4.1 `_sanitize_kb_create_body(body)`

在 `_handle_kb_create` 中：

1. 只保留 `name/description/visibility`；
2. 显式剥离 `permission`、`ext` 及 ownership 字段（provider 当前不读，防注入）；
3. 前置校验 `visibility` 取值与 team/project 上下文（provider `_check_visibility` 兜底）。

Python 网关本就返回 HTTP 错误语义，无需 code 翻译。

## 5. WebUI（intellect-webui）

1. `_handle_rag_kb_create` 回归只转发 canonical `{name, description, visibility}`，
   移除 `_normalize_rag_kb_create_body` 与映射表；
2. `_rag_kb_gateway_call` 捕获 `RemoteAgentError` 时保留网关返回的 HTTP 状态
   （避免网关已翻译的 400/403 被包成 502）；
3. 保留 `_rag_kb_error_status` 作为旧网关/其他后端的兜底；
4. 前端不变（已检查 `code`/`success`）。

## 6. 安全要点

- 权限字段只能由网关根据 AuthContext/身份头生成，客户端字段一律丢弃；
- Rust 网关仍通过 X-Intellect-* 头传递身份，RAG App 的 ownership 以服务端头为准；
- Python 网关 create/update/delete 的 profile-key 限制保持不变。

## 7. 测试

- Rust：`normalize_kb_create_body`（默认推导、上下文缺失 400、非法值 400、
  敏感字段剥离、permission 推导）+ `rag_error_status`（101→400、403→403、0→透传）；
- Python：canonical 创建、`permission/ext` 被剥离、非法 visibility 400；
- WebUI：canonical 透传、`RemoteAgentError` 状态保留、原映射测试移除。

## 8. 实施记录

- WebUI：`_handle_rag_kb_create` 回归 canonical 透传，移除
  `_normalize_rag_kb_create_body`；`_rag_kb_gateway_call` 保留
  `RemoteAgentError` 的 HTTP 状态；保留 `_rag_kb_error_status` 兜底。
- Rust 网关：`normalize_kb_create_body` + `rag_error_status`，`handle_rag_kb`
  与 `send_rag_proxy` 接入；7 项单测通过。
- Python 网关：`_sanitize_kb_create_body` + visibility/上下文校验，
  `_handle_kb_create` 接入；新增 3 项测试（原 1 项 document-delete 测试
  因外部 `api.db` 依赖未安装而无法运行，与本次改动无关）。
- WebUI 测试 58 项通过；Python 网关测试 22 项通过；
  Rust 网关 `cargo test` 相关单测 7 项通过。
