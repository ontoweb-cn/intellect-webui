# Hermes 后续计划状态与决策（2026-12-17）

配套文档：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`、`tests/e2e-tests/reports/REPORT-hermes-batches-b-e-2026-12-17.md`

## 1. 已落地（WebUI 仓）

| 条目 | 状态 | 实现/验证入口 |
|---|---|---|
| 一 近期收尾 | 完成 | R6-01/R6-03 由 toolkit `74cb479` + team `9363651b` 关闭；R6-05 两测试固定 python 后端并适配 build_agent/storage_bridge；R6-04 串行约束写入 `run-batch-a.sh`；R6-02 仍受限（见报告） |
| CHAT-1 / SEARCH-1 / OPS-1 | 完成 | `api/idempotency.py`、`api/shutdown_gate.py`、`api/routes.py`、`static/{workspace,messages,sessions,ui}.js` |
| SEC-2 / SEC-3 / PERF-1 / PERF-2 | 完成 | `api/csp.py`、`api/passkeys.py`、`api/run_journal.py`、`static/sessions.js` |
| PROJ-1 / INS-1 / INS-2 / QUOTA-1 / MEM-1 / MOD-1 / UX-1 / UX-2 | 完成 | `api/routes.py`、`api/rate_limits.py`、`api/profiles.py`、`api/live_models_guard.py`、`docs/model-identity-contract.md`、前端相应文件 |
| KAN-1 / DOCK-1 / OPS-2(WebUI) | 完成 | `api/kanban_bridge.py`、`api/remote_channel_contract.py`、`docker_init.bash` |

## 2. 跨仓后续（未在本期改动）

- **OPS-2 网关侧**：通道生命周期契约、停滞 watchdog 接入调度器、事件唤醒替代轮询、租户/认证隔离需在 `intellect-team` 网关实现并在联调环境验证；本期仅落地 WebUI 侧纯函数契约与测试，避免在未验证网关行为前改变线上轮询策略。
- **KAN-1 联调**：网关 `spawn_review_workers` 已能在任务状态为 `review` 时认领；WebUI 已支持 review 列与送审；端到端联调（真实网关认领→审核→完成）需在运行网关重启后手工/集成环境验证，受当前无浏览器会话限制记入 R6。
- **DOCK-1 team 侧**：`tools/lazy_deps.py::_allow_lazy_installs` 现有测试契约固定默认允许且配置读取失败 fail-open；改为容器默认禁用需同步调整 team 单测与部署配置，留待安全基线专项。WebUI 侧已 fail-closed `.deps_installed`。

## 3. 路线图决策（EXT-1）

**决策：暂不实现扩展声明式消息动作模型，维持现静态注入方案。** 理由：
1. 当前扩展模型全量注入且权限为 session 级，声明式动作需服务端角色校验、核心渲染数量上限、点击重解析与过期 fail-closed，属于新子系统；
2. 现有需求的扩展入口数量与交互复杂度未达到需要 iframe/能力令牌隔离的阈值；
3. 建议触发条件：出现第三方扩展需要按角色渲染不同消息动作，或扩展数量 > 5 且需要独立权限边界时再立项；届时按 plan 中的服务端校验 + 最多 2 个核心动作 + 过期 fail-closed + 能力令牌方案实施。

## 4. Backlog（OPT-1~3）

- **OPT-1 续写谱系（continuation lineage）**：待定。现有 lineage report 已覆盖父子会话，但「同一会话续写/分支」尚无稳定关联字段；建议在会话模型增加 `continuation_of` 并在归档/搜索中展示谱系，需先评估与 CLI 会话同步契约的兼容性。
- **OPT-2 委派可观测性（delegation observability）**：待定。需要 `intellect-team` 在委派事件中输出结构化 trace（父/子 run、工具调用、耗时）并由 WebUI 消费；建议与 OPS-2 网关改造同批。
- **OPT-3 INSTANCE 设置文件与环境变量优先级**：待定。建议定义 `INSTANCE` 配置文件优先级（配置 < 环境变量 < 请求级 profile 绑定），需先梳理现有 `config.yaml`/`.env`/profile `.env` 的覆盖顺序，避免破坏现有部署；本期不改变现有加载逻辑。
