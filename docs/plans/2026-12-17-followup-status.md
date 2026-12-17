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
| 评审 8 项修复 + 回归 | 完成 | 8 项修复补 `tests/test_hermes_batch_b_e_review_fixes.py`（20 例）；批次 A 36 passed、批次 B–E 160 passed；已提交推送 |
| P2 收尾 | 完成 | Passkey HTTP 路由/登录页/无密码注册接线；`test_kanban_ui_static.py` 既有 2 失败修复（43 passed）；网关重建+plist 修复重启（v0.8.18，kanban dispatcher 运行中） |
| 评审 26 项修复（2026-12-17 复审） | 完成 | 9 major + 17 minor 全量修复：`api/profile_scope.py`/`api/streaming.py`（fail-closed 作用域、技能栈、ContextVar 能力检测+环境回退）、`api/passkeys.py`/`api/routes.py`（直连 TLS 判断、Passkey 注册鉴权、日期溢出、reasoning_effort、项目 provider 绑定、跨 profile 类型与 OAuth 守卫）、`api/live_models_guard.py`（默认拒绝非全局、元数据/ULA/CGNAT 拒绝）、`api/shutdown_gate.py`/`api/updates.py`/`api/run_journal.py`/`api/idempotency.py`（先 fetch 后排水、取消后持久化、隐藏会话持久化、日志 seq 一致、abort 唤醒、在途 TTL、后台 prune）、`api/kanban_bridge.py`/`api/workspace.py`、前端 `static/{ui,sessions,panels,i18n}.js`/`style.css`；网关补齐 `set_terminal_cwd`/`reset_*` 接口；新增回归 `tests/test_review_fixes_2026_12_17.py`（17 passed），批次 A 36 passed、批次 B–E 161 passed |

## 2. 跨仓后续（未在本期改动）

- **OPS-2 网关侧**：通道生命周期契约、停滞 watchdog 接入调度器、事件唤醒替代轮询、租户/认证隔离需在 `intellect-team` 网关实现并在联调环境验证；本期仅落地 WebUI 侧纯函数契约与测试，避免在未验证网关行为前改变线上轮询策略。
- **KAN-1 联调**：网关已重建并重启至最新二进制（含 `spawn_review_workers`/review 认领），`kanban dispatcher` 与 `kanban notifier` 运行中；端到端联调（真实网关认领→审核→完成）需在带已登录成员会话的联调环境补测（本机认证+成员模式无凭据，记 R6-07）。
- **DOCK-1 team 侧**：已核实部署清单 `intellect-team/deploy/helm/intellect/values-aiwust.yaml` 设置了 `security.allow_lazy_installs: false` 及 `intellect_DISABLE_LAZY_INSTALLS=1`/`INTELLECT_DISABLE_LAZY_INSTALLS=1`，部署面已与 WebUI fail-closed 对齐；代码默认 True 为本地开发约定（有既有单测契约），保持不变。
- **CHAT-1 多副本约束**：幂等存储为单进程内存（有界 LRU 1024 / TTL 900s / 在途等待 10s）；多 worker/多副本部署前必须升级为 Redis/PG 共享存储（按 `(principal, profile, session_id, key)` 唯一约束）或明确冻结 `webui_workers=1`。

## 3. 路线图决策（EXT-1）

**决策：暂不实现扩展声明式消息动作模型，维持现静态注入方案。** 理由：
1. 当前扩展模型全量注入且权限为 session 级，声明式动作需服务端角色校验、核心渲染数量上限、点击重解析与过期 fail-closed，属于新子系统；
2. 现有需求的扩展入口数量与交互复杂度未达到需要 iframe/能力令牌隔离的阈值；
3. 建议触发条件：出现第三方扩展需要按角色渲染不同消息动作，或扩展数量 > 5 且需要独立权限边界时再立项；届时按 plan 中的服务端校验 + 最多 2 个核心动作 + 过期 fail-closed + 能力令牌方案实施。

## 4. Backlog（OPT-1~3）

- **OPT-1 续写谱系（continuation lineage）**：待定。现有 lineage report 已覆盖父子会话，但「同一会话续写/分支」尚无稳定关联字段；建议在会话模型增加 `continuation_of` 并在归档/搜索中展示谱系，需先评估与 CLI 会话同步契约的兼容性。
- **OPT-2 委派可观测性（delegation observability）**：待定。需要 `intellect-team` 在委派事件中输出结构化 trace（父/子 run、工具调用、耗时）并由 WebUI 消费；建议与 OPS-2 网关改造同批。
- **OPT-3 INSTANCE 设置文件与环境变量优先级**：待定。建议定义 `INSTANCE` 配置文件优先级（配置 < 环境变量 < 请求级 profile 绑定），需先梳理现有 `config.yaml`/`.env`/profile `.env` 的覆盖顺序，避免破坏现有部署；本期不改变现有加载逻辑。
