# Hermes 批次 B–E 实施 Spec（2026-12-17）

> 用户已预先授权「调用九步交付技能实施一至五」，批准门沿用既有授权，全程自主执行并在报告留痕。

## 1. 范围与缺陷/缺口清单

| 编号 | 条目 | 问题 | 修复取舍 |
|---|---|---|---|
| B-CHAT-1 | `/api/chat/start` 幂等 | 网络重试/双击可能创建重复 turn | 进程内有界 LRU（默认 1024 条/TTL 900s/等待 10s），拒绝在途项被静默淘汰；多副本依赖共享存储，文档注明 |
| B-SEARCH-1 | 搜索命中定位 | FTS 丢弃消息 id，子串仅扫前 depth 条且无索引 | 统一返回 `match_message_idx`，全历史扫描；前端校验当前 query 后跳转高亮 |
| B-OPS-1 | 优雅关停 | 关停直接中断，无新 run 栅栏、无有界排空 | SIGTERM/SIGINT 幂等栅栏 + 90s 可配排空 + 超时持久化 interrupted；自更新 force 需显式 drain |
| C-SEC-2 | CSP 图片源 | 多处手写且允许任意 `https:` | 统一 `api/csp.py`；默认同源/data/blob；白名单校验 + 回滚开关 |
| C-SEC-3 | Passkey RPID | 无条件信任转发头、Host 未校验、畸形输入可 500 | 可信代理门控 + Host 规范化 + RPID/Origin allowlist + 载荷校验 400/401 |
| C-PERF-1 | Journal 保留与索引 | 无限增长；after_seq 仍读全文件 | TTL/数量/字节归档（活跃与非终态不清理）；偏移索引 + 半行容忍 |
| C-PERF-2 | 侧栏轮询重建 | 每轮 innerHTML 清空重建 | 渲染签名前置短路 + 空闲退避（最多 5 分钟，隐藏跳过） |
| D-PROJ-1 | 项目绑定 | 项目仅有名称/颜色 | 增加 workspaces/default_workspace/model/model_provider/reasoning_effort + `/api/projects/bind`（活跃 profile 限定） |
| D-UX-1/2 | 无障碍与 Todos | 缺屏幕阅读器模式、inert、中键、相机、触控、托盘 | opt-in localStorage 模式；模态 inert+焦点归还；中键/⌘ 新标签；相机采集；44px；托盘开关与双入口抑制 |
| D-INS-1/2 | Insights | 无成员过滤、仅 days、无缓存口径 | 成员作用域 + start/end（本地时区闭区间、非法回退）+ cache 字段与 prompt 分母 |
| D-QUOTA-1 | 配额 | 仅 OpenRouter/账号用量 | 捕获响应头（边界校验/profile+凭据隔离），失败快照兜底；前端窗口+hover |
| D-MEM-1 | Profile 技能缓存 | 每次扫描 | 按 profile 缓存 + stale-while-revalidate 单飞刷新；切换保留、增删失效 |
| D-MOD-1 | Live models | 缓存键不含凭据/成员，profile 异常回退 default；自定义抓取无 SSRF 防护 | 键含 profile+member+cred hash；异常 fail-closed；SSRF guard；契约文档；凭据变更清缓存 |
| E-KAN-1 | Review 列 | 缺 review 列与交接语义 | 增加 review + request_review 状态机（拒绝重复/running/claimed/绕过 done） |
| E-OPS-2 | 远程通道契约 | 缺取消对账/停滞观测/最小唤醒 | WebUI 侧契约模块；网关侧跨仓契约留待后续（见状态文档） |
| E-DOCK-1 | 运行时依赖 | 缺 marker 仅告警 | 容器默认 fail-closed；保留显式开发开关；umask 077 |
| E-EXT-1/OPT-1~3 | 路线图/Backlog | 需决策与优先级 | 记录于 `docs/plans/2026-12-17-followup-status.md` |

## 2. 风险与回滚

- CHAT-1：进程内存储；单副本部署无额外依赖；如需回滚可移除 `Idempotency-Key` 头（服务端向后兼容未带 key 的请求）。
- SEC-2：默认收紧图片远程源；`INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS=1` 一键回滚；`INTELLECT_WEBUI_CSP_IMG_EXTRA` 显式加白。
- OPS-1：`INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS=0` 可立即退出；仍会持久化 interrupted。
- PERF-1：`INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS=0` 等置 0 可关闭对应清理维度；归档为移动非删除。
- MOD-1：模型端点默认只允许全局可路由地址；私网/本地推理需显式 `INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE=1`，且仅放行 loopback/RFC1918（元数据 ULA、CGNAT 等仍拒绝）；缓存失败自动回退静态模型列表。
- 复审修复（2026-12-17）：Passkey 注册需已认证会话或本机引导；自更新先 fetch 校验再排水，排水超时先取消流再持久化；幂等 abort 立即唤醒等待者、在途声明按 TTL 回收；搜索跳转按 `_oldestIdx` 换算并加载历史；关停持久化覆盖隐藏会话且先取消写线程；看板 review 状态拒绝 ready/todo/triage/blocked/done 直改；工作区列表标记越界符号链接为不可预览。
- KAN-1：`review` 列由后端列表现驱动；无需数据迁移；已存在任务状态不受影响。

## 3. 归档路径

- 测试实现：`tests/test_hermes_batch_{b,c,d,e}_*.py`
- 执行日志：`tests/e2e-tests/results/hermes-batches-b-e/`
- 报告：`tests/e2e-tests/reports/REPORT-hermes-batches-b-e-2026-12-17.md`
- 用户手册：`docs/hermes-batches-b-e-manual.md`
