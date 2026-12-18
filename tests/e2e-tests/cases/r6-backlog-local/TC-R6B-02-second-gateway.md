# TC-R6B-02 R6-08 第二隔离网关实例租户边界

- 截图目录：无浏览器 UI；证据 JSON 存 `tests/e2e-tests/results/r6-backlog-local/`
- 前置依赖：`target/debug/intellect-gateway`、Docker（本地 `postgres:16-alpine` 镜像）、主网关 8642、源配置 `~/.intellect/config.yaml/.env`（仅读取，不外泄）。
- 隔离声明：独立 Docker 容器与数据库 `intellect_team_r6b`（127.0.0.1:55432）、临时 `INTELLECT_HOME`、Redis DB7、端口 8643、独立 32 位 hex 租户；结束后删除容器/临时目录并清 Redis DB7。
- R6 现状口径：迁移种子会写入默认租户，脚本引导迁移后删除非本实例租户行，使单租户启动断言（1 行）成立；不修改主网关与主 PG。

| 项 | 内容 |
|---|---|
| 目的 | 验证第二网关实例以不同租户并行启动时，`X-Intellect-Tenant` 双向隔离 |
| 前置条件 | 主网关 8642 运行；Docker 可用 |
| 测试数据 | 驱动 `r6b_second_gateway.py`（全参数由 `R6B_*` 覆盖） |
| 优先级 | P0 |
| 关联手册章节 | `docs/r6-backlog-local-manual.md` §3 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | 启动隔离 PG 容器 + 复制配置改写 DSN/Redis DB + 生成新租户 | 容器 ready，`/health` 200（`INTELLECT_TENANT_STARTUP_ASSERT=1` 通过） | evidence `.secondInstance` |
| 2 | 请求第二实例 `/v1/models` 带自身租户头 | 200，返回模型列表 | `.checks.secondModelsWithOwnTenant` |
| 3 | 请求第二实例 `/v1/models` 带主/默认租户头 | 403，错误码 `tenant_mismatch` | `.checks.secondModelsWithOtherTenant` |
| 4 | 请求主实例 8642 `/v1/models` 带自身租户头 | 200 | `.checks.primaryModelsWithOwnTenant` |
| 5 | 请求主实例 8642 `/v1/models` 带第二租户头 | 403，错误码 `tenant_mismatch` | `.checks.primaryModelsWithSecondTenant` |

证据：`results/r6-backlog-local/r6b-second-gateway-evidence.json`（`RESULT: PASS`）。
