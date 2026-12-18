# Hermes 批次 B–E 测试大纲

- 测试资产目录：`tests/e2e-tests/`（本大纲、`cases/hermes-batches-b-e/`、`reports/`、`results/`、`spec/`）
- 证据目录：`tests/e2e-tests/results/hermes-batches-b-e/`
- 前置依赖：系统 Python 3.11、node、`PYTHONPATH=/Users/simon/workspace/intellect-toolkit:/Users/simon/workspace/intellect-team`
- 隔离声明（R3/R5）：所有用例仅使用 pytest tmp_path / 内存假对象 / 配置 monkeypatch，不触碰共享演示数据与真实用户会话；命名均带 `hermes`/`e2e` 语义。
- 原生弹窗约定：后端路由测试使用 FakeHandler，不触发浏览器原生 alert/confirm。
- R6 口径：前端交互项（UX-1/UX-2、搜索高亮、侧栏零重建）以 JS 语法校验 + 源码契约测试 + 现有 DOM 契约单测验证；受本机登录重定向与无可用浏览器会话限制，未采集真实截图，统一登记为 R6-01。

## 覆盖矩阵（五轴：正常 × 边界 × 错误 × 跨模块联动 × 直达入口）

| 组 | 模块 | 用例文件 | 覆盖重点 |
|---|---|---|---|
| B1 | CHAT-1 | `tests/test_hermes_batch_b_chat_idempotency.py` | 同 key 重放、不同体 409、并发单飞、等待超时、waiter 上限、TTL/容量淘汰、key/载荷校验、路由顺序与前端接线 |
| B2 | SEARCH-1 | `tests/test_hermes_batch_b_search_jump.py` | 全历史消息索引、FTS 索引回填、消息 ID/query 回退、前端跳转与过期 query 守卫 |
| B3 | OPS-1 | `tests/test_hermes_batch_b_ops1_shutdown.py` | 准入栅栏、排空等待、超时 interrupted 持久化、信号幂等、force update drain 确认 |
| C1 | SEC-2 | `tests/test_hermes_batch_c_sec2_csp.py` | 默认拒绝 https 图片、白名单校验注入拦截、回滚开关、安全头统一 |
| C2 | SEC-3 | `tests/test_hermes_batch_c_sec3_passkeys.py` | 伪造转发头忽略、可信代理采信、RPID/Origin allowlist、畸形载荷 400/401 |
| C3 | PERF-1 | `tests/test_hermes_batch_c_perf1_journal.py` | after_seq 偏移索引、半行容忍、TTL/数量/字节归档、活跃写入保护 |
| C4 | PERF-2 | `tests/test_hermes_batch_c_perf2_sidebar.py` | 签名前置跳过重建、分钟桶时间刷新、gateway 轮询退避与文档隐藏跳过 |
| D1 | INS-1/2 | `tests/test_hermes_batch_d_insights.py` | 成员作用域、日期闭区间/非法回退、缓存口径、前端自定义区间 |
| D2 | QUOTA-1 | `tests/test_hermes_batch_d_quota1.py` | 头解析边界、凭据/profile 隔离、过期、quota 投影、前端窗口展示 |
| D3 | PROJ-1 | `tests/test_hermes_batch_d_proj1.py` | 字段校验、清空、越界路径、bind 归属校验、session/new 预填 |
| D4 | MEM-1 | `tests/test_hermes_batch_d_mem1.py` | 缓存首填/命中、切换隔离、过期 stale-while-revalidate 单飞、失效 |
| D5 | MOD-1 | `tests/test_hermes_batch_d_mod1.py` | 缓存键凭据/成员维度、解析失败 fail-closed、SSRF 校验、重定向拒绝、文档 |
| D6 | UX-1/2 | `tests/test_hermes_batch_d_ux.py` | a11y 助手/inert/中键/相机/44px、todos 托盘开关与双入口抑制 |
| E1 | KAN-1/OPS-2/DOCK-1 | `tests/test_hermes_batch_e_kanban_ops2_dock1.py` | Review 列与状态机拒绝路径、通道取消对账/watchdog、docker fail-closed |
| R | 回归 | 既有相关测试集（见报告） | CSP/insights/live cache/journal/issue1897/2965/kanban 等回归 |
