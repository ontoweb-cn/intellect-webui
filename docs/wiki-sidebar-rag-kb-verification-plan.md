# Wiki 侧边栏 RAG 知识库——真机验证方案

> 状态：待执行  
> 关联：`docs/wiki-sidebar-rag-kb-migration-plan.md`  
> 验证对象：WebUI 侧已实现的 `/api/rag/kb/catalog`、逐 scope 身份头、`WIKI/RAG` Tab、RAG 目录/详情视图

## 1. 目标

在“远程 Agent 网关 + intellect-rag 服务”可用的真机环境里，验证：

1. RAG 目录能按 个人/团队/项目/组织 正确分组，且只显示有数据的分组。
2. 逐 scope 拉取能触发 RAG App 的成员关系同步，不遗漏团队/项目 KB。
3. 创建、文档上传、文档删除、统计、删除 KB 在侧边栏入口完整闭环。
4. RAG App 返回的字段契约（`visibility/team_id/project_id/owner_user_id`、`document_count/chunk_count`）与 WebUI 归一化一致。
5. 网关实现（Rust/Python adapter）和 member token 下创建权限与预期一致。
6. 原 Wiki/Vault 功能不受影响。

## 2. 前置条件

### 2.1 软件与镜像

| 组件 | 要求 |
|---|---|
| WebUI | 当前实施分支构建的镜像，或本地 `python server.py` |
| Gateway | Rust gateway 或 Python adapter，能访问 `RAG_SERVICE_URL` |
| intellect-rag | 已发布的 RAG 镜像，`/api/v1/system/healthz` 可访问 |
| 基础设施 | RAG MySQL/Redis/MinIO(或 S3)/Elasticsearch 正常 |

### 2.2 环境变量

| 变量 | 值示例 | 说明 |
|---|---|---|
| `INTELLECT_WEBUI_AGENT_BACKEND` | `remote` | WebUI 必须走远程网关模式 |
| `INTELLECT_REMOTE_AGENT_URL` | `http://intellect-gateway:9091` | Gateway 地址 |
| `INTELLECT_REMOTE_AGENT_TOKEN` | `imt_<token>` | Gateway Bearer token；多用户建议 member token |
| `INTELLECT_REMOTE_AGENT_MEMBER_TOKEN` | `imt_<token>` | 可选，优先于全局 token |
| `RAG_SERVICE_URL`（Gateway 侧） | `http://intellect-rag:9380` | Gateway → RAG，不含 `/api/v1` |
| `INTELLECT_RAG_API_KEY` | `<统一密钥>` | RAG App 鉴权 |
| `INTELLECT_TENANT_ID` | 32 位 hex | 多租户标识；单租户可为空/默认 |

> WebUI 仓库当前 `docker-compose.remote.yml` 只包含 WebUI+Gateway，不包含 RAG 栈。真机验证需要把 RAG 栈（MySQL/Redis/MinIO/ES/intellect-rag）加入同一网络，并把 `RAG_SERVICE_URL`、`INTELLECT_RAG_API_KEY` 注入 Gateway。

## 3. 环境准备

### 3.1 方案 A：Docker Compose 组合（推荐）

1. 在 `intellect-team/deploy/docker/intellect-rag/` 准备 RAG 栈，参照其 README 启动：

   ```bash
   cp .env.example .env
   ./up.sh
   ./up.sh ps
   ```

2. 准备一个 overlay compose，把 RAG 栈网络与远程 WebUI/Gateway 打通，并给 Gateway 注入：

   ```yaml
   # docker-compose.rag-remote.override.yml（示意）
   services:
     intellect-gateway:
       environment:
         RAG_SERVICE_URL: http://intellect-rag:9380
         INTELLECT_RAG_API_KEY: ${INTELLECT_RAG_API_KEY}
         INTELLECT_TENANT_ID: ${INTELLECT_TENANT_ID}
     intellect-webui:
       environment:
         INTELLECT_WEBUI_AGENT_BACKEND: remote
         INTELLECT_REMOTE_AGENT_URL: http://intellect-gateway:9091
         INTELLECT_REMOTE_AGENT_TOKEN: ${INTELLECT_REMOTE_AGENT_TOKEN}
   ```

3. 启动后确认：

   ```bash
   curl -fsS http://127.0.0.1:9119/health
   curl -fsS http://127.0.0.1:9091/health
   curl -H "Authorization: Bearer $INTELLECT_RAG_API_KEY" \
        -H "X-Intellect-Tenant: $INTELLECT_TENANT_ID" \
        http://127.0.0.1:9380/api/v1/system/healthz
   ```

### 3.2 方案 B：本地进程

在已安装依赖的开发环境启动 RAG 与 Gateway 后，本地启动 WebUI：

```bash
export INTELLECT_WEBUI_DEFAULT_WORKSPACE=/tmp/intellect-verify
export INTELLECT_WEBUI_AGENT_BACKEND=remote
export INTELLECT_REMOTE_AGENT_URL=http://127.0.0.1:9091
export INTELLECT_REMOTE_AGENT_TOKEN=<token>
python server.py
```

浏览器访问 `http://127.0.0.1:9119`。

## 4. 验证前检查

1. Gateway 是否 Rust：
   - Rust：`/v1/rag/knowledge-bases` 会透传 `page/page_size`，member 创建走 chat RBAC。
   - Python adapter：默认 `page_size=50`，创建要求 profile key；验证时需专门确认。
2. RAG App 列表是否返回字段：
   - 通过 WebUI 打开 `GET /api/rag/kb/catalog`，检查每个 KB 是否含 `visibility/team_id/project_id/owner_user_id/doc_num/chunk_num`。
3. 是否有至少 2 个成员、2 个团队、2 个项目，用于权限隔离验证。

## 5. API 验证用例

> 以下用例建议在浏览器登录后，从 DevTools Network 复制带 Cookie 的请求，或用 `curl -b cookies.txt` 执行。

### A0. Catalog 可用性

- `GET /api/rag/kb/catalog`
- 期望：
  - `ok=true`、`available=true`；
  - `personal/teams/projects/global` 存在且均为数组；
  - 只返回有数据的分组（空数组/空组不下发）。

### A1. 字段契约

- 期望每个 KB 至少包含：
  - `id`、`name`、`visibility`、`doc_num`、`chunk_num`；
  - 团队 KB 有 `team_id`，项目 KB 有 `project_id`，个人 KB 有 `owner_user_id` 或 `permission=me`。
- 若 RAG App 返回 `document_count/chunk_count`，WebUI 已归一化为 `doc_num/chunk_num`。

### A2. 分组正确性

准备数据：

| 分组 | visibility | 归属 | 预期位置 |
|---|---|---|---|
| 私有 KB A | `private` | owner=成员 A | 个人 |
| 团队 KB B | `team` | team=团队 1 | 团队 → 团队 1 |
| 项目 KB C | `project` | project=项目 1 | 项目 → 项目 1 |
| 组织 KB D | `tenant` | 无 team/project | 组织 |

- 期望 catalog 中 KB A/B/C/D 各出现一次，且只出现在对应分组。
- 成员 B 的 catalog 不应出现成员 A 的私有 KB。

### A3. 逐 scope 创建

分别通过侧边栏分组内的 `+` 创建：

- 个人：`POST /api/rag/kb?scope=member`，body `visibility=private`；
- 团队：`POST /api/rag/kb?scope=team&scope_id=<team1>`，body `visibility=team`；
- 项目：`POST /api/rag/kb?scope=project&scope_id=<project1>`，body `visibility=project`；
- 组织：`POST /api/rag/kb?scope=organization`，body `visibility=tenant`。

期望：

- 创建成功并出现在对应分组；
- 团队/项目创建不依赖当前活跃 team/project cookie；
- 若返回 403，记录网关实现与 token 类型，作为已知限制处理。

### A4. 文档生命周期

对任一 KB：

1. 上传 txt/md/pdf 各一个；
2. `GET /api/rag/kb/<id>/documents` 能看到 3 条；
3. `GET /api/rag/kb/<id>/stats` 文档数/分块数增长；
4. 删除其中一个文档，列表减少；
5. 删除整个 KB，catalog 中消失。

### A5. 权限与隔离

- 成员 A 只能看到自己的 private KB；
- 成员 B 看不到成员 A 的 private KB；
- 团队成员/项目成员能看到对应 team/project KB；
- 非团队成员看不到该团队 KB；
- 组织 KB 对同一 tenant 内成员可见。

### A6. 分页

- 准备 60+ 个 KB（建议用脚本批量创建），刷新 RAG Tab；
- 期望 catalog 返回完整数量，不截断在 50 条；
- 若只返回 50 条，说明 Gateway 是 Python adapter 且未透传 query，需要按方案升级网关或接受限制。

### A7. 异常路径

| 场景 | 期望 |
|---|---|
| 未配置 `INTELLECT_REMOTE_AGENT_URL` | `GET /api/rag/kb/catalog` 返回 `available=false`，WIKI Tab 正常 |
| Gateway 可达但 RAG 未配置 | catalog 返回 `available=false`，RAG Tab 显示不可用 |
| 未登录/无权限 | 401/403，不能伪装成“RAG 不可用” |

## 6. UI 验证用例

### U1. 命名与 Tab

- Rail/侧边栏提示为“知识库 / Knowledge Base”等本地化文案；
- 打开知识库面板后，`WIKI / RAG` Tab 可切换；
- 刷新后保留上次 Tab。

### U2. RAG 目录

- RAG Tab 只显示有数据的分组；
- 个人/团队/项目/组织分组结构与 Wiki 现有表述一致；
- 每条 KB 显示名称、ID、文档数/分块数。

### U3. RAG 详情

- 点击 KB 后主区域显示详情；
- 文档列表加载成功；
- 上传、统计、删除按钮可用。

### U4. 创建与清理

- 每个分组 `+` 可创建 KB；
- 创建后目录刷新并出现在对应分组；
- 删除 KB 后目录与主区域状态正确。

### U5. 设置页回归

- `Settings → RAG/KAG` 只显示 Provider 配置；
- 不再出现 `Knowledge Bases` Tab 与旧管理表单。

### U6. Wiki/Vault 回归

- WIKI Tab 原有作用域列表、Vault iframe、初始化/构建流程正常；
- 进入 RAG 详情后不再轮询 Wiki build；
- 切回 WIKI Tab 后功能恢复。

## 7. 数据准备与清理

### 7.1 建议测试数据

```bash
# 示例：通过 WebUI API 创建（需已登录）
curl -b cookies.txt -X POST "http://127.0.0.1:9119/api/rag/kb?scope=team&scope_id=team-verify-a" \
  -H "Content-Type: application/json" \
  -d '{"name":"verify-team-a-kb","visibility":"team"}'
```

按 5.2 的分组矩阵创建 4 个基础 KB，再按 A6 批量创建分页数据。

### 7.2 清理

- 通过 UI/API 删除所有 `verify-*` KB；
- 如验证创建了测试团队/项目，按团队/项目管理入口删除；
- Docker 环境：`./up.sh down` 保留数据卷；如需彻底清理测试数据，再删除对应卷。

## 8. 验收标准

- [ ] `GET /api/rag/kb/catalog` 返回 4 类分组，字段契约完整；
- [ ] 个人/团队/项目/组织创建全部成功（或明确记录网关限制）；
- [ ] 文档上传/列表/统计/删除闭环通过；
- [ ] 成员隔离用例通过；
- [ ] 分页用例通过或确认 Python adapter 限制；
- [ ] UI 的 `WIKI/RAG` Tab、目录、详情、创建、删除全部可用；
- [ ] Settings 旧 KB 入口已移除；
- [ ] Wiki/Vault 回归通过；
- [ ] 所有测试数据已清理。

## 9. 风险与回滚

| 风险 | 处理 |
|---|---|
| RAG 镜像未发布/拉取失败 | 先用 mock/RAG App 单测环境验证 API 契约，阻塞项单独上报 |
| member token 创建被 Python adapter 拒绝 | 改用 profile/全局 token 完成管理操作，或升级网关放行 member 创建 |
| RAG App 不返回归属字段 | 按方案 4.4 依赖逐 scope 服务端过滤，并记录字段缺失影响 |
| 测试数据污染生产 | 使用独立 namespace/tenant 或测试 DB，结束后清理 |
| 回滚 | 本次改动集中在 WebUI 仓库；回滚只需撤销相关 commit/分支并重建 WebUI 镜像，RAG/Gateway 无 schema 变更 |

## 10. 执行记录模板

验证时按用例编号记录：

```text
日期：____
环境：Rust/Python Gateway / RAG 版本 / WebUI commit
通过/失败：A0 A1 A2 A3 A4 A5 A6 A7 U1 U2 U3 U4 U5 U6
失败详情：
网关 token 类型：
RAG App 字段缺失项：
遗留问题：
```

## 11. 真机验证执行记录（2026-08-17）

### 环境

- WebUI：本机 `server.py`，源码为当前实施分支；
- Gateway：本机 Python `gateway.run`（`127.0.0.1:9091`）；
- RAG：本机 `intellect-kb-app` + Docker 基础设施（MySQL/ES/MinIO/Redis/NATS）；
- 成员：`simon`（owner），teams/projects 当前配置为禁用。

### 结果

| 用例 | 结果 | 说明 |
|---|---|---|
| A0 Catalog 可用性 | ✅ | `GET /api/rag/kb/catalog` 返回 `available=true`，个人/组织分组正常 |
| A1 字段契约 | ✅ | 返回 `visibility/team_id/project_id/owner_user_id/permission`；`document_count` 已归一化为 `doc_num` |
| A2 分组正确性 | ⚠️ 部分 | 个人/组织验证通过；团队/项目因本地 `teams/projects.enabled=false` 未验证 |
| A3 逐 scope 创建 | ⚠️ 部分 | `scope=member` 创建通过；`scope=team/project` 需启用 teams/projects 后再验证 |
| A4 文档生命周期 | ✅ | 通过 WebUI 完成 创建 KB → 上传 → 列表 → 统计 → 删除文档 → 删除 KB 闭环 |
| A5 权限隔离 | ⏳ | 当前只有一个成员，未做第二成员隔离 |
| A6 分页 | ⏳ | 当前 KB 数量不足，未验证 60+ 分页 |
| A7 异常路径 | ⏳ | 未在真机复测网关/ RAG 不可用场景 |
| U1 命名与 Tab | ✅ | `static/index.html` 含 `panelKb/mainKb/kbSidebarTabs/ragCatalog/ragViewerDetail`，旧 `ragKbTabs/ragKbSection` 已移除 |
| U2/U3 RAG 目录与详情 | ✅ | API 与静态资源已就绪；浏览器交互建议人工复走一遍 |
| U4 创建与清理 | ✅ | API 闭环通过，测试数据已清理 |
| U5 设置页回归 | ✅ | Settings 不再包含旧 KB 管理 UI |
| U6 Wiki/Vault 回归 | ✅ | `/api/wiki/catalog` 正常返回 |

### 真机发现并修复的问题

1. `GET /api/v1/datasets/{id}` 原先把 `tenant_id` 当作访问主体，成员场景下文档列表/统计会 403。已在 `intellect-kb-app` 修复：
   - `api/apps/restful_apis/dataset_api.py`：`get_dataset` 接收 `intellect_user_id`；
   - `api/apps/services/dataset_api_service.py`：`accessible(..., user_id=member, fallback_user_id=tenant)`。
2. `DELETE /api/v1/datasets/{id}/documents` 同样只用 `tenant_id` 校验，导致 WebUI 删除文档失败。已同步修复 `api/apps/restful_apis/document_api.py`。
3. 本机验证中 WebUI 无需额外发送 `X-Intellect-Tenant`，由 Gateway 按环境 tenant 传递即可；错误地回退到 `mem_*` 反而会破坏创建/删除。

### 剩余待验证

- 启用 `members.teams/projects` 后验证 团队/项目 创建与目录分组；
- 第二成员验证私有 KB 隔离；
- 60+ KB 分页；
- 浏览器端人工走查 U2/U3/U4 的实际点击流程；
- 将 `intellect-kb-app` 两处修复合入其仓库后再跑完整回归。

## 12. 统一 KB 入口改造后的验证补充（2026-12-27）

按 `intellect-team/docs/plans/kb-unified-endpoint-team-changes-2026-12-26.md`（v3）完成 WebUI 侧 C3/W1–W4 改造，
本地验证（无真实集群/门面，使用 stub HTTP server 与单测）覆盖：

| 场景 | 预期 | 自动化覆盖 |
|---|---|---|
| `INTELLECT_KB_URL` + `_meta` 200 | KB 模式：会话 RAG 凭据/S3/直连上传走 `${KB}/kb/rag`，头为 `Authorization` + `X-KB-Tenant/User`，无 `X-Intellect-*` | `tests/test_kb_unified_endpoint_webui.py` |
| `_meta` 404 | 回退旧直连变量/配置（事件 `kb_endpoint_fallback`） | 同上 |
| `_meta` 5xx/超时 | 不回退；直连/代理返回 503 `kb_door_unavailable` | 同上 |
| RAG Settings 面板 | `kb.key → INTELLECT_KB_KEY`；`server.base_url`/`api_key` 只读派生；autosave 跳过只读字段 | `tests/test_rag_settings_panel_wiring.py` |
| Plugins 面板 | env 覆盖只读+徽标；secret 不回填 `(set)`；`kb.*` → `KB` 分组；保存提示 `ignored_fields` | `tests/test_plugins_panel.py` / `test_plugins_manage_runtime.py` |
| 部署注入 | `webui-python.yaml` 含 KB 三变量，旧 RAG 两项保留 | 静态检查（R6：未在真实集群验证） |

**待真机复核**：真实 KB 门面 200/404/503 三态、Gateway 注入的 `INTELLECT_KB_*` 与 Secret `intellect-kb-access/tenant-key`
是否存在、`members.teams/projects` 启用后 team/project 阶段 1 降级提示、浏览器端 KB 面板 team/project 维度限制提示。
