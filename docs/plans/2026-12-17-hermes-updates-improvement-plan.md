# Hermes WebUI 2026-08~12 更新对照与 Intellect WebUI 改进建议

> 对照文档：`/Users/simon/workspace/hermes-webui/hermes-webui-updates-2026-08-30-to-2026-12-17.md`
> 分析对象：Intellect WebUI（HEAD `62bc75e`，2026-12-17）
> 文档状态：修订版（2026-12-17，已按质量/安全评审意见修订）
> 说明：文中行号基于 HEAD `62bc75e`，实施时以符号/函数名为准；跨仓项标注 `intellect-team` 依赖。
> 数值约定：文中 `10000 / 15 分钟 / 1024 条 / 90s / 40 run / 256MB` 等默认值来自 Hermes 参考实现，实施前需按本仓容量与压测结果确认。

## 实施状态（滚动更新）

| 批次 | 条目 | 状态 | 证据 |
|---|---|---|---|
| A | ISO-1 / ISO-2 / SEC-1 / SEC-4 | 已完成 | WebUI `4d58ac4`；报告 `tests/e2e-tests/reports/REPORT-hermes-batch-a-2026-12-17.md`；2026-12-22 复跑 36 passed |
| A 跨仓 | MCP 按 profile 建键 / 技能目录动态解析 / 终端 cwd ContextVar | 已完成 | toolkit `74cb479`、team `9363651b`（R6-01/R6-03 关闭） |
| A 收尾 | R6-05 既有测试固定 backend；R6-04 串行说明 | 已完成 | 2026-12-17 收尾提交；`5 passed` |
| B | CHAT-1 / SEARCH-1 / OPS-1 | 已完成 | 报告 `tests/e2e-tests/reports/REPORT-hermes-batches-b-e-2026-12-17.md`；2026-12-22 复跑 B–E 套件 **156 passed / 2 skipped** |
| C | SEC-2 / SEC-3 / PERF-1 / PERF-2 | 已完成（R6-04 已关闭：Passkey HTTP 路由已接线） | 同上；手册 `docs/hermes-batches-b-e-manual.md` |
| D | PROJ-1 / UX-1 / UX-2 / INS-1 / INS-2 / QUOTA-1 / MEM-1 / MOD-1 | 已完成（真实浏览器走查已补验，R6-01 关闭） | 同上；契约 `docs/model-identity-contract.md` |
| E | KAN-1 / OPS-2 / DOCK-1 / EXT-1 / OPT-1~3 | KAN-1/OPS-2(WebUI+网关)/DOCK-1 已完成；EXT-1 经决策暂不实施；OPT-1~3 已完成 | 同上；`docs/plans/2026-12-17-followup-status.md`（R6-07/R6-08/R6-09 已关闭） |

> **2026-12-22 复核**：残留收口已完成——R6B-02 以本地 OpenAI 兼容 mock 通过真实 Rust 后端浏览器验收（`r6b-rust-mock-evidence.json`），R6B-05 既有基线失败已清理，B–E 复跑脚本去除旧工作区硬编码；**`llm-service` 后端已退役，WebUI 移除 `intellect_llm` SDK 依赖（仅保留 `rust` / `remote` 后端）**，R6B-03 关闭；W-4 移除的旧 Python 流式路径用例显式跳过（2 skipped）。报告见 `tests/e2e-tests/reports/REPORT-hermes-followup-residual-2026-12-22.md`。

## 一、结论摘要

Intellect WebUI 与 Hermes WebUI 在 2026-05 前后分叉，各自演进。Hermes 本期主线是 **profile 级隔离 + fail-closed + 幂等发送契约 + 性能/无障碍专项**；其中 **并发 profile 隔离** 恰好命中 Intellect WebUI 当前最痛的架构点：WebUI 以 `os.environ` 全局变量 + 模块级缓存承载 per-profile 运行时，只有 `_ENV_LOCK` 短临界区保护，且 `_set_thread_env` 在仓内无消费者、技能模块全局变量未在运行结束恢复。

建议优先做 **2 件 P0**（同属 profile 隔离主题，边界见下）；`SEC-1`（上传归档条目上限）为 P1 首批，仅在多成员/多 profile 共享部署时其 DoS 影响放大：

1. **ISO-1 流式运行的 profile 作用域构造（隔离机制）**：去掉/兜底 `os.environ` 竞态，改为 per-run context-local home + 构造期断言 + 失败关闭，并推动 MCP 连接按 `(profile_home, name)` 建键（需 `intellect-team` 配合）。触发前提：多 profile 并发（多用户成员或同一实例多 profile 会话），单 profile 默认部署风险低。
2. **ISO-2 记忆/技能/MCP/密钥边界可观测与授权审计**：不重复隔离机制，聚焦失败关闭的 `memory_status` 投影、跨 profile 写入拒绝与可观测性。

随后 P1 聚焦：`/api/chat/start` 幂等键（复用 `intellect-team` 网关既有 `Idempotency-Key` 语义）、搜索命中定位、运行准入栅栏与有界关停、CSP 远程图片默认拒绝、passkey RPID 取 Origin、技能链接文件读取加固、项目绑定、run-journal 保留策略与 `after_seq` 索引、侧栏轮询零重建、无障碍与移动端补齐。

Hermes 报告中被列为 "不照搬" 的项并非无价值：其中 **Gateway 会话通道/停滞 watchdog/委派唤醒、模型目录三项契约、Docker 运行期依赖重建、Scripts 文件读取安全模式、扩展声明式动作、Insights 逐会话计数器** 均已在本文档中拆为可执行的跨仓参考项（见 OPS-2、MOD-1、DOCK-1、SEC-4、EXT-1、INS-2），无法对应到本架构或已完成项归入第六章。

## 二、优先级总览

| ID | 主题 | 优先级 | 现状（证据） | 建议 |
|----|------|--------|--------------|------|
| ISO-1 | 并发 profile 隔离 | P0 | `api/streaming.py:6633-6680` 全局 `os.environ` 在释放锁后仍被并发 run 改写；`_set_thread_env`（`api/config.py:5560-5565`）仓内无读取方；`patch_skill_home_modules`（`api/profiles.py:64-75`）不回滚 | 参照 Hermes `api/memory_profile_scope.py`：构造期 context-local home 覆盖 + 断言；MCP `_servers` 按 `(profile_home, name)` 建键 |
| ISO-2 | 记忆/技能/MCP 边界可观测与授权审计 | P0 | `api/streaming.py:6689-6696` 注释已承认多 profile 并发 MCP 串用；前端无 memory 关闭原因提示；本仓无成文的跨 profile 写入拒绝矩阵 | 失败关闭 + `memory_status(profile, reason)` 写入 session/turn 事件；前端按会话展示提示；跨 profile 写入拒绝审计（不重复 ISO-1 隔离实现） |
| SEC-1 | 上传归档条目炸弹 | P1 | `api/upload.py:150-258` 仅有 `_MAX_EXTRACTED_BYTES` 字节上限，无成员数上限 | 先按中央目录/流式 headers 统计条目，超上限直接拒绝，循环内二次校验；补路径/深度/重复项与 per-member 配额 |
| SEC-2 | CSP 远程图片默认拒绝 | P1 | `api/helpers.py:73` `img-src 'self' data: https: blob:` 允许任意 HTTPS 图片；`server.py:157`、`api/routes.py:10593/10653/10698` 另有独立 CSP 构造 | 抽统一 CSP builder 并审计全部响应（含预览/Report-Only）；默认只允许同源/`data:`，`INTELLECT_WEBUI_CSP_IMG_EXTRA` 校验后显式加白；配灰度开关 |
| SEC-3 | Passkey RPID 取 Origin | P1 | `api/passkeys.py:141-152` 从 `Host` 头推导 RPID 与 origin | Origin 仅在可信代理链下采信，配合显式允许的 origin/rp_id 配置与缺失回退；畸形注册/登录响应返回 400/401，不 500；补升级兼容说明 |
| SEC-4 | 技能/工作区文件读取加固 | P1 | `/api/skills/content?file=`（`api/routes.py:7183-7193`）先 `resolve()` 再 `read_text()`，TOCTOU + 无大小上限；工作区预览 `read_file_content`（`api/workspace.py:798`）经 `_handle_file_read`（`api/routes.py:11158`） | 借用 Hermes scripts 面板模式：受控路径、fd 级 anchored open（`O_NOFOLLOW`+`fstat`）、读后 stat 复核、拒绝硬链接、有界读取、失败诚实报错 |
| CHAT-1 | `/api/chat/start` 幂等键 | P1 | `api/routes.py:14281` 无幂等；前端 `static/messages.js:599` 直接 POST；团队网关已有通用 `Idempotency-Key`（`intellect-gateway/src/platform/idempotency.rs`、`platform/api_server/responses.rs:399-500`） | 作用域含认证主体 `(principal/member_id, effective profile, session_id, key)`；canonical JSON 白名单指纹；重放前重校验权限；明确多副本存储/等待上限/退避重试（详见 CHAT-1） |
| SEARCH-1 | 内容搜索命中定位与高亮 | P1 | FTS 返回 `match_message_id`（`api/routes.py:10016`）但前端丢弃（`static/sessions.js:3024-3055`）；substring 无消息索引（`api/routes.py:10051-10090`） | 统一返回全量会话消息索引；打开即跳转高亮；过期的全历史响应不得覆盖 live transcript |
| OPS-1 | 运行准入栅栏与有界关停 | P1 | `server.py:886-905` 关停仅停 watcher + 排空记忆提交；`api/updates.py:66-84` 仅自更新路径拒绝活跃流 | 关停先闭准入，等待 `INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS`（默认 90s），余者持久化 interrupted；自更新支持 force |
| PERF-1 | run-journal 保留策略与 `after_seq` 索引 | P1 | `api/run_journal.py` 共 284 行，无 TTL/条数/字节清理；`read_run_events`（197-214）即使带 `after_seq` 仍解析整文件 | 可配置 TTL/每会话 run 数/字节预算 + 换行/claim-aware 归档；live JSONL 偏移索引 |
| PERF-2 | 侧栏轮询零重建 | P1 | 30s 轮询（`static/sessions.js:2716-2718`，gateway 轮询 2816）每次走 `renderSessionList`（2615），`list.innerHTML=''`（3710）全量重建 | 列表签名/快照比对，无变化跳过 DOM 重建；空闲轮询限速 |
| PROJ-1 | 项目绑定 workspace/模型/推理档位 | P1 | 项目仅 `project_id/name/color/profile`（`api/routes.py:9263-9287`） | 增加 `workspaces/default_workspace/model/model_provider/reasoning_effort` + `/api/projects/bind`；仅活跃 profile 生效；新建会话预填 |
| UX-1 | 无障碍与键盘/移动端补齐 | P1 | 无 `screen_reader_mode`；无障碍仅少量 `aria-live`；会话行无中键/⌘ 新标签；移动附件无相机选项 | opt-in 屏幕阅读器模式 + 共享 a11y 辅助；关闭面板 `inert` + 焦点归还；中键/⌘ 新标签；相机选择 + 44px 触控 |
| KAN-1 | Kanban Review 列 | P2 | `api/kanban_bridge.py:23` 列为 `triage/todo/ready/running/blocked/done`；`static/panels.js:2224` 可编辑仅 triage/todo/ready；`intellect-team` 网关已有 `review` 状态与 `spawn_review_workers`（`intellect-gateway/src/kanban/spawn.rs:267,287,333`） | 补齐 Review 列 + `request_review` 交接语义、禁止绕过与运行中 reviewer 重复送审；跨仓联调 |
| UX-2 | 对话内 Todos 托盘 | P2 | 已有独立 Todos 面板，从消息历史解析最新 todo 状态（`static/panels.js:2530-2553`） | 可选嵌入聊天区顶部；启用时隐藏侧栏 Todos 防双入口；localStorage 显式 `'1'/'0'` |
| INS-1 | Insights 绝对日期区间 | P2 | `_handle_insights` 仅 `days`（`api/routes.py:4974-4982`）；处理函数直接遍历 `_index.json`，未见成员作用域过滤 | 先补成员/管理员作用域过滤；支持 `start/end`（时区与闭开区间明确，非法成对回退）+ 前端自定义区间控件 |
| INS-2 | Insights 缓存指标与口径 | P2 | `_handle_insights` 只聚合 input/output/cost/model；会话已持久化 `cache_read_tokens`/`cache_write_tokens`（`api/streaming.py:8226-8229`） | 确认索引已投影 cache 字段；补 cache read/write 与命中率展示；加 `prompt = input + cache_read + cache_write` 口径测试（WebUI 与 team 日志口径对齐） |
| QUOTA-1 | 配额窗口/重置时间与更多 provider | P2 | `get_provider_quota`（`api/providers.py:1447-1480`）仅 OpenRouter + 账号用量 provider，其余为 unsupported | 捕获 OpenAI/Anthropic 等 rate-limit headers（解析做边界校验），hover 展示窗口与重置时间；缓存按 profile/凭据隔离 |
| MEM-1 | Profile 技能统计缓存 | P2 | 未见 stale-while-revalidate（Hermes `api/profiles.py:2836...` 思路） | profile 切换保留缓存，后台单飞重探；缓存键必须含 profile id 防串用（详见 MEM-1） |
| MOD-1 | 模型路由/live allowlist/缓存契约 | P2 | legacy `@provider:` 解析（`static/ui.js:1027-1122`）；`_live_models_cache_key` 依赖 active profile 且异常回落 `default`（`api/routes.py:894-908`）；allowlist 规则散落（`api/routes.py:5652,5750`） | 补三份契约文档 + 多 profile 缓存测试；补 live models 抓取 SSRF 防护；缓存键含凭据/成员维度并在 key 删除/编辑时失效 |
| EXT-1 | 扩展声明式消息动作模型 | P2 | 扩展为静态注入 + 全 session 权限（`docs/EXTENSIONS.md`），无动作注册表 | 若路线图需要：声明式注册（服务端角色校验、核心渲染最多 2 个、点击重解析、过期 fail-closed）+ iframe/能力令牌隔离；否则维持现状 |
| OPS-2 | 远程会话通道契约与停滞 watchdog | P2 | 远程路径为 HTTP/NDJSON + 5s `state.db` 轮询 + kanban 结果轮询（`api/remote_agent_client.py`、`api/gateway_watcher.py`、`api/remote_worker_bridge.py`） | 通道生命周期契约、停滞 watchdog（避免误杀慢推理/长工具）、取消对账、事件唤醒替代轮询；明确认证/租户隔离与唤醒载荷最小化 |
| DOCK-1 | 运行期依赖/venv 韧性 | P2 | WebUI `docker_init.bash:350-353` 缺 `.deps_installed` 时运行期 pip 安装；team 存在 `security.allow_lazy_installs` 与可选插件依赖 | staged 重建/保留旧 venv/按 `requires-python` 选解释器 + 供应链加固（锁哈希、固定源、容器默认禁 lazy install、非 root、目录权限） |

> 验收要求：每个条目落地时需给出“验证用例 + 回滚/开关方式”；安全类（SEC-1~4、CHAT-1、MOD-1）必须附越权/畸形输入负向测试。

## 三、P0 详述

### ISO-1 流式运行的 profile 作用域构造（并发隔离）

**Hermes 做法**：`api/memory_profile_scope.py` 在构造 Agent 时安装 context-local home override 并断言 `get_hermes_home()`；失败则 `skip_memory=True` 且不缓存该 Agent；读回 `_memory_manager._bound_scope` 不一致就重建无记忆 Agent。

**Intellect WebUI 现状**：

- `api/streaming.py:6633-6680` 在 `_ENV_LOCK` 内批量写 `os.environ`（profile `.env`/终端环境、`INTELLECT_HOME`、`TERMINAL_CWD`、session 变量），**锁在 Agent 启动前即释放**（6681），并发会话 B 可在会话 A 运行期间把上述全局变量改成 B 的值。上游工具按 `os.environ` 读取（6683-6686 的注释明确 `get_intellect_home()` 读 `os.environ['INTELLECT_HOME']`）。
- `_set_thread_env` 只写 `_thread_ctx.env`（`api/config.py:5560-5565`），本仓无任何读取方（`profiles.py` 仅保存/恢复），对上游 Agent 无效。
- `patch_skill_home_modules`（`api/profiles.py:64-75`）直接改写已导入技能模块的 `INTELLECT_HOME`/`SKILLS_DIR`；`finally`（`api/streaming.py:8680-8698`）只恢复 `os.environ`，**不恢复模块全局**，最终停在最后一个 run 的 profile。
- MCP：`tools/mcp_tool.py` 的 `_servers` 为进程级、按名称建键；`api/streaming.py:6689-6696` 注释已承认 profile A 注册的 `postgres` 会被 profile B 复用。
- 本仓已具备 `api/intellect_home.py:29-49` 的 ContextVar override（`goals.py`、`provider_store.py`、`storage_bridge.py` 已在用），但流式 Agent 路径尚未接入。

**建议**：

1. 流式 run 统一通过 context-local home override 建立 profile 作用域，构造 Agent 时传入/断言 home；不要依赖长期存活的 `os.environ` 写入。
   - **线程传播注意**：流式 run 运行在独立 `threading.Thread`，ContextVar 不会自动继承；必须在目标线程内设置，或在提交线程 `contextvars.copy_context()` 后显式 `run()`，并在 `finally` 清理。需为线程启动路径加单测断言。
2. 对无法隔离的依赖做**失败关闭**：记忆管理器 scope 不一致时不缓存并禁用记忆，同时投影原因（见 ISO-2）。
3. 技能目录解析避免写模块全局；仓库已有 `snapshot_skill_home_modules()` / `restore_skill_home_modules()`（`api/profiles.py:46`、`api/profiles.py:77`，profile 切换上下文用法见 `api/profiles.py:766,795`），建议流式 run 复用该快照并在 `finally` 完整恢复，而不是只 `patch_skill_home_modules` 后依赖进程环境还原。
4. 与 `intellect-team` 协同把 MCP 连接注册表按 `(profile_home, name)` 建键，同时隔离连接凭据与子进程环境继承，连接关闭/切换时清理 per-profile 条目。
5. 新增并发回归测试：两个 profile 同时流式运行，断言各自 `INTELLECT_HOME`、技能目录、MCP 配置、记忆写入均不串台。

### ISO-2 记忆/技能/MCP/密钥边界与可观测性

**现状**：profile 由请求上下文决定（`set_request_profile` / `get_active_profile_name`，`api/profiles.py:288,306`，线程局部 `_tls.profile` 与请求 profile 关联），并发多 profile 必然存在；前端目前无"记忆已关闭/被跳过"的原因提示；跨 profile 写入拒绝与密钥作用域缺少成文清单。

**建议**：

- `memory_status`（仅代码字段，不含路径、token、用户名等敏感信息）写入 session payload 与逐 turn 事件，按 `(profile, reason)` 维度关闭；前端只按当前屏幕会话渲染提示。
- 建立**跨 profile 写入拒绝矩阵**并补测试：Memory 保存、技能开关、MCP 增删改、凭据读写必须显式限定当前 profile；越界返回 403。会话 archive 当前无 all-profiles 路径（本仓不存在该接口），若未来引入须要求已验证的 profile owner。
- 密钥/凭据作用域审计：逐 turn 解析必须绑定 profile home 与 member 上下文；错误信息与日志统一走现有脱敏出口（`api/helpers.py` `_redact_text`），禁止在新增的 `memory_status`/诊断字段中回显路径与密钥。注：本仓未检索到 Hermes 的"模板化凭据展开"实现，该项仅作对照参考，不列为实施项。
- 前端 profile 切换后模型/provider 串台：作为**验证任务**执行一次回归，先给出可复现用例；若无问题则记录为已验证项，不立项开发。

## 四、P1 详述

### SEC-1 上传归档条目数上限

- 现状：`api/upload.py:150-258`（`extract_archive`）已有 zip-slip/tar-slip 与解压字节上限，但 zip 循环（184）与 tar `getmembers()`（218）未限制条目数；上传/解压入口经 `get_session` 已带请求会话访问校验（`api/models.py:2001` `_enforce_request_session_access`），访问控制保持。
- 建议：
  - 解压前先按 zip 中央目录 / tar 流式读取 headers 统计条目，超 `_MAX_ARCHIVE_MEMBERS`（参考 10000）直接拒绝；循环内二次校验；
  - tar 改用流式迭代（避免一次性 `getmembers()` 将全部头读入内存）；统计所有条目（含目录/非普通文件），提取时仍只允许普通文件，显式拒绝符号链接/设备/硬链接；
  - 限制单路径长度、路径层级深度、总解压字节（已有）与重复条目覆盖；
  - 增加 per-member/global 配额与超限清理策略（失败清理目录已有）。
- 验收：海量空文件 zip、超长文件名、深层嵌套、重复条目、符号链接 tar 均被拒绝且不残留目录。

### SEC-2 CSP 远程图片默认拒绝

- 现状：`api/helpers.py:73` 当前 `img-src 'self' data: https: blob:`，Markdown 中的远程图片/追踪像素可直连任意主机；CSP 并非单点——`server.py:157`（Report-Only 策略）、`api/routes.py:10593/10653/10698`（文件/内联预览响应）各自构造 CSP，存在策略漂移与绕过面。
- 建议：
  - 抽出**统一 CSP builder**（如 `api/helpers.py` 单一函数），所有响应路径（主页面、Report-Only、文件预览、HTML 内联预览、导出页）共用同一来源；
  - 默认只允许同源 + `data:`（`blob:` 视预览能力保留），通过 `INTELLECT_WEBUI_CSP_IMG_EXTRA` 显式加白主机；解析时严格校验为逗号分隔的 host[:port] 白名单（拒绝通配、分号/换行/引号等头部注入字符），非法项忽略并告警；
  - 滚动兼容：提供配置开关/灰度，先以 Report-Only 观察或默认放行开关过渡，记录被拦请求来源，避免 wiki/头像/图表等既有远程图片被静默破坏；出问题可快速回退；
  - 本仓无分享功能，导出/预览页（非"分享页"）复用同一 allowlist。
- 验收：各 CSP 出口一致；注入字符不进入响应头；开关关闭时行为与现状一致。

### SEC-3 Passkey 加固

- 现状：`api/passkeys.py:141-152` 的 `rp_id` 与 `origin` 都从 `Host` 头推导。
- 建议：
  - `Origin` 与 `Host` 都不可无条件信任：仅在可信代理链（已有 `INTELLECT_WEBUI_TRUSTED_PROXIES`/安全上下文判定）下采信代理转发的 `X-Forwarded-Proto` 等信息；`rp_id` 必须命中显式允许列表（例如由配置 `INTELLECT_WEBUI_PASSKEY_RP_IDS`/现有 allowed origins 派生），未配置时采用安全默认（回退 `Host` 校验并记录告警），避免任意 Host/Origin 生成新凭据；
  - 明确 `Origin` 缺失时的回退策略（如拒绝注册或要求显式配置），并校验 `origin` 与存储的 challenge 绑定；
  - 畸形注册/登录响应必须 400/401 而非 500；登录成功响应补齐 `Content-Length`；COSE key 解析后再处理 extensions；
  - 升级兼容：已注册凭据的 `rp_id` 若与新增校验冲突，需保留原 `rp_id` 匹配（从凭据记录读取）并提供迁移说明，避免锁出。
- 验收：伪造 Host/Origin、缺 Origin、畸形 CBOR/COSE 等负向用例；现有凭据登录不回归。

### SEC-4 技能/工作区文件读取加固

- 现状：`/api/skills/content?file=`（`api/routes.py:7183-7193`）先 `resolve()` 校验包含关系，再做 `read_text()`，存在解析与读取之间的 TOCTOU，且无大小上限、未拒绝硬链接；工作区文件读取经 `_handle_file_read`（`api/routes.py:11158`）调用 `read_file_content`（`api/workspace.py:798`），需一并审计。
- 建议（套用 Hermes scripts 面板安全模式）：
  - 路径白名单与规范化：仅允许 skill 目录内声明/允许的相对路径与扩展名，拒绝绝对路径、`..`、NUL、编码穿越；技能名继续拒绝通配/元字符；
  - fd 级 anchored open：按目录 fd 逐级打开（`os.open(..., dir_fd=..., O_NOFOLLOW)`），拿到 fd 后 `fstat` 校验为普通文件且非硬链接（`st_nlink == 1`），校验最终路径仍在允许目录内；
  - 读后再次 `fstat`/比对 inode+size+mtime，防替换；只从已校验 fd 读取，不二次按路径打开；
  - 有界读取：先 `fstat` 检查大小上限（如 ≤ 1MB）再读，条目扫描也设上限；超限明确报错；
  - 平台差异：Linux 上 `O_NOFOLLOW`/`openat` 语义完整，macOS 需确认等价行为并以测试覆盖；无法提供安全打开能力时诚实返回错误，不降级为裸路径读取。
- 关联：`/api/skills` 已列出 `scripts/` 链接文件（`api/routes.py:371-404`），不需要新增独立 Scripts 页面，重点是读取安全。
- 验收：符号链接指向目录外、硬链接、FIFO/设备文件、超大文件、读取期间替换（模拟）均被拒绝。

### CHAT-1 `/api/chat/start` 幂等与发送契约

- 现状：`_handle_chat_start`（`api/routes.py:14281`）无幂等语义；前端 `static/messages.js:599` 发起 POST，弱网重试/双击可能重复创建 turn。
- 跨仓复用：`intellect-team` 网关已有通用 `Idempotency-Key`（`intellect-gateway/src/platform/idempotency.rs`、`platform/api_server/responses.rs:399-500`）与 kanban `idempotency_key`，建议直接对齐同一套 header 指纹/冲突语义，不另定协议（把 `IdempotencyCache` 语义抽成共享契约文档，两端各自实现）。

**建议（完整设计）**：

1. **认证主体与幂等作用域**
   - 幂等键作用域 = `(principal, effective_profile, session_id, idempotency_key)`。`principal` 取已认证主体：多成员模式用 `member_id`（请求解析出的 actor），单用户模式用本地 principal 标识（如 `local`/密码会话绑定值）；禁止仅用 `session_id` 或客户端自报字段。
   - **先鉴权、后查表**：入口先按现有成员/会话访问控制（`api/session_visibility.py`、`get_session` 的 `_enforce_request_session_access`）确认主体对 `session_id` 有访问权，再读取幂等表；不存在/无权统一返回 404/403，避免通过幂等冲突探测他人 session/key。
   - **principal 隔离命名空间**：key 按 principal 隔离存储，不同成员使用相同 key 互不影响；禁止跨主体回放。
   - **重放前重校验**：回放缓存响应前重新校验主体权限与 session 状态（成员被移除、会话被删除/归档、profile 切换、模型权限变化时不得回放旧响应，返回 403/404/409 并要求新请求）；缓存的响应只含最小结果字段（`status`、`stream_id`、必要的 `session_id`/元数据），不缓存消息正文、附件内容、token、API key。
   - **effective profile 取值**：使用请求经现有 profile 校验后的**实际生效 profile**（而非客户端任意字段），并与服务端解析的请求 profile 一致；跨 profile 不同键空间。
2. **请求体 canonical 指纹**
   - 采用**字段白名单**而非整包字符串：仅纳入会影响执行结果的已校验字段（如 `session_id`、`message`、生效 `profile`、`model`/`model_provider`、`reasoning_effort`、`workspace`（若入参）、`attachments`（规范化后的文件名/大小/哈希等元数据，不哈希大文件原文）、`knowledge_base_ids`、`rag_scope`、`toolsets` 等）；忽略无关头/字段（如 `X-Request-Id`、trace headers、客户端时间戳）。
   - **Canonical JSON 规则**：UTF-8 编码；对象键按码点字典序排序；无多余空白（`separators=(",",":")`）；数字统一为整数或固定格式十进制表示；布尔/null 严格小写；字符串不做隐式 Unicode 归一化，按校验后的原值写入；数组保留语义顺序（如 `message`、附件顺序）；对语义为集合的字段（如 `knowledge_base_ids`）先按稳定规则排序去重再编码。
   - 计算 `fingerprint = "sha256:" + sha256(canonical_json_bytes).hexdigest()`；计算前做大小上限校验（canonical 字节数 ≤ 上限，如 1MB），超限返回 400。
   - 同作用域同 key：指纹相等 → 按重放/在途规则处理；指纹不等 → `409 idempotency_conflict`（比较用常量时间比较或哈希比较）。
   - 客户端 key 约束：长度上限（如 ≤ 128 字符）、字符集白名单（如 `[A-Za-z0-9_.:-]`），畸形 → 400；日志只记录 key 哈希或截断值，不记录正文。
3. **响应幂等语义与并发**
   - 仅记录**已准入**响应（2xx 且带 `stream_id`）；失败响应按约定分类：可重试错误（5xx/超时/连接中断）不写入终态，允许同 key 重试；业务拒绝（400/403/404/409 conflict）不缓存为成功重放。
   - 命中成功记录：回放原准入响应（同一 `stream_id`），附 `replayed_from_idempotency_key: true`，**不启动第二次 turn**（不写 session、不触发 agent、不产生新 stream）。
   - 首个请求未决：同 key 后续请求等待完成（等待 ≤10s，可配置），超时返回 `409 idempotency_in_flight` + `Retry-After: 1`；等待必须**有界**（每 key 等待者数与全局等待线程/协程上限，超限直接返回 429/409，禁止无限阻塞耗尽工作线程）；等待用条件变量/异步事件实现，不忙轮询。
   - 存储与容量：TTL 参考 15 分钟、LRU 参考 1024 条，但对于 **K8s 多副本 / 多 worker 进程**，进程内缓存无法跨副本去重——必须明确部署前提：要么单副本 + sticky 路由，要么使用共享存储（Redis/PG，`UNIQUE(principal, profile, session_id, key)` 原子占位 + 在途锁 + 过期清理），否则幂等承诺在滚动发布/多副本下不成立。容量满时拒绝新 key 而非静默淘汰在途项。
4. **前端契约**
   - 每次逻辑发送（Send/重新生成）生成一个新 key（`crypto.randomUUID()` 或同等安全随机），重试期间复用同一 key，用户编辑消息/重新发送才生成新 key；不把 key 持久化到跨会话状态。
   - 仅对网络错误、超时、5xx、`409 idempotency_in_flight` 做有界重试：指数退避 + jitter，总时长上限参考 120s；`409 idempotency_conflict`、400/403/404 不自动重试并展示明确提示；收到 `replayed_from_idempotency_key: true` 按同一次发送的正常响应处理（只渲染一个用户消息）。
   - 新建会话/首条消息路径不要再等待第二次列表读取才聚焦 composer。
5. **验收与测试**
   - 单测：同 key 同 body 重放（只一次 turn/一个 stream）、同 key 异 body 409、畸形/超长 key 400、主体隔离（A 的 key 不影响 B）、越权 session 404、成员撤销后重放失败、canonical 等价 body（键序/空白/集合顺序不同）不冲突、容量与 TTL 淘汰行为、等待上限与并发上限。
   - 并发测试：同一 key 并发 N 个请求仅一个执行；多 profile 同 key 隔离；多进程/多副本下明确根据配置的共享存储行为。
   - 日志/隐私检查：无消息正文与凭据进入幂等日志。

### SEARCH-1 搜索命中定位与高亮

- 现状：FTS 返回 `match_message_id`（`api/routes.py:10016`），前端（`static/sessions.js:3024-3055`）只取 snippet 做侧栏预览，点击会话不跳转；substring 模式只返回首条匹配预览，无全量索引。
- 建议：内容搜索统一返回全量会话的 `match_message_idx`（或稳定的 message id ↔ index 映射）；打开会话后滚动到匹配消息并高亮；跳转前确认目标仍含 query；过期的全历史响应不得覆盖当前 live transcript；暗色主题落地高亮环需满足 3:1 对比度。

### OPS-1 运行准入栅栏与有界关停

- 现状：`server.py:886-905`（`main` 的 `finally`）关停只停 gateway watcher、事件桥并按 `session_lifecycle.drain_all_on_shutdown()` 提交记忆；活跃流被进程退出直接中断。自更新路径（`api/updates.py:66-84`）在存在活跃流时拒绝更新，但没有 force 与排空语义。部署走 K8s 滚动更新时 SIGTERM 会命中该路径。
- 建议：
  - 安装**幂等的 SIGTERM/SIGINT 处理器**（只执行一次关停流程），先关闭运行准入：拒绝新的 `/api/chat/start`、goal 续跑、cron/background 新 run，并返回 503 + 关停中的明确错误；
  - 在 `INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS`（参考 90s，clamp 3600，需小于 K8s terminationGracePeriod）内等待活跃 run 收尾；drain 流程自身有总超时 watchdog，不得无限阻塞退出；
  - 超时余者按现有 journal/事件顺序持久化为 `interrupted`（先落盘再退出，保证重启可恢复/可解释），再执行记忆提交与资源清理；
  - 自更新路径保留“存在活跃流时拒绝”，但提供显式 force（二次确认 + 审计日志）与等价的排空流程；
  - 仅统计 WebUI 自有活跃 run；Gateway/远端已持久化的 run 不重复计数（该判断遵循 OPS-2 的权威边界）。
- 验收：SIGTERM 后新请求 503、存量流正常完成或落盘 interrupted、重启后无悬挂 active 状态；重复信号不二次执行。

### PERF-1 run-journal 保留策略与 `after_seq` 索引

- 现状：`api/run_journal.py` 无清理策略，`read_run_events`（197-214）先整文件解析再按 `after_seq` 过滤；`latest_run_summary` 同样全量读；SSE 重连 `_replay_run_journal`（`api/routes.py:10177-10222`）反复触发。
- 建议：
  - 增加可配置 TTL（参考 14 天）、每会话 live run 数上限（参考 40）、字节预算（参考 256MB），并补全局/每成员磁盘预算与告警，防清理失效导致磁盘耗尽；
  - 归档与 live 边界按换行、可逆、claim-aware，无法判定即 fail-closed；清理必须先检查活跃 writer/run claim，**绝不删除活跃 run**；删除/归档顺序保证崩溃后仍可判定；
  - 为无归档 live `.jsonl` 建进程内偏移索引，`after_seq=N` 直接 seek；索引失效时回退全量解析；JSONL 仍为权威；
  - **安全/隐私**：run journal 可能含提示词、工具输出等敏感内容，归档/保留需复用会话同级的脱敏边界、目录/文件权限保持 0600，并明确保留策略与删除语义（用户删除会话时同步驱逐 writer lock 与 journal 数据）。
- 验收：长 run 重连 `after_seq` 不再全量解析；超限触发归档/清理且活跃 run 不受影响；删除会话后无残留 journal。

### PERF-2 侧栏轮询零重建

- 现状：30s 外部刷新定时器（`static/sessions.js:2716-2718`）与 gateway 轮询（2816）均触发 `renderSessionList`（2615），其内部 `list.innerHTML=''`（3710）整表重建。
- 建议：
  - 对过滤/排序后的行列表生成轻量签名，签名不变直接返回；变更时做 DOM 增量/快照复用（仓库已有 `_sessionListSnapshotById` 可扩展）；空闲轮询只刷时间标签不重建；
  - **签名必须覆盖所有可见渲染输入**：行顺序/ID、标题、预览/时间文本、归档/pin/项目分组、active 选中态、批量选择态、unread/attention 徽标（审批/澄清 pending）、通道来源、profile 过滤、locale/时区、重命名状态等；任何 SSE 事件（approval/clarify/session update/kanban）或本地状态变更需显式失效缓存，不能让“签名未变”隐藏待审批提示；
  - 重建时保持键盘焦点、滚动位置与 `aria-live` 语义（a11y 回归）。
- 验收：签名跳过路径的视觉/DOM 结果与全量重建一致；新增徽标/审批事件能即时刷新。

### PROJ-1 项目绑定 workspace / 模型 / 推理档位

- 现状：会话项目仅 `project_id/name/color/profile`（`api/routes.py:9263-9287`），新建会话不继承项目级工作区/模型/推理设置；已有项目 profile 归属校验（#1614）可直接复用。注意本仓另有成员项目 `/api/member-projects`，两者语义不同，方案只针对会话侧 `/api/projects`。
- 建议：
  - 项目对象新增 `workspaces`、`default_workspace`、`model`/`model_provider`、`reasoning_effort`；新增 `/api/projects/bind`；
  - **授权边界**：仅项目归属 profile 的 owner/admin（或既有项目写权限）可修改绑定；绑定写入与读取都做 profile 归属校验（复用 #1614）；**只有当前激活 profile 的 project 贡献绑定**，绑定绝不跨 profile 转发；越界统一 404/403；
  - **取值校验**：`workspaces/default_workspace` 复用 `validate_workspace_to_add`（`api/workspace.py:632`）的目录/符号链接/系统路径策略，拒绝不存在或受限路径；`model`/`model_provider` 必须在该 profile/member 当前可用 provider 与 allowlist 内（不得通过绑定绕过模型权限或指向未授权自定义 provider）；
  - 新建会话预填，`auto_assign` 字段可先保存休眠；前端项目/工作区组合框支持键盘导航、焦点保持与视口定位；绑定后的陈旧缓存回退权威加载，并在 per-session 锁下读取权威会话封堵 move-vs-backfill 竞态；
  - 绑定变更记审计日志（不含敏感路径以外的凭据信息），并明确回滚方式（清空绑定字段即恢复默认行为）。
- 验收：跨 profile 绑定/写入 404、无权限成员写入 403、非法 workspace/模型被拒、新建会话正确预填且不覆盖会话显式选择。

### UX-1 无障碍、键盘与移动端补齐

- 新增 opt-in `screen_reader_mode`（含终端 xterm `screenReaderMode`）；抽共享 a11y 辅助模块（标签、tree 语义、tab stop、焦点记忆/恢复）。屏幕阅读器模式下对流式 token 更新做合并/节流，避免 aria-live 逐 token 刷屏。
- 抽屉/面板关闭设 `inert` 移出 tab 序，关闭时焦点归还触发者；审批弹窗 Enter 判定按键目标。
- 侧栏会话行支持中键/Ctrl/Cmd 点击在新标签打开（保留各自 profile）：新标签加载必须复用服务端会话访问校验（无权/不存在统一 404，不泄漏存在性），URL 中的 session/profile 参数做白名单校验与编码；新标签打开后不自动抢占原 tab 的写入/流状态。
- 移动端：附件菜单新增相机选择（`static/index.html:726` 的 `fileInput` 目前无 `capture` 入口）——相机用专用 input（`capture="environment"` + `accept="image/*"`）或菜单项，避免桌面端被强制唤起相机；仅在安全上下文（HTTPS）与授权后可用并有降级提示；本地化且键盘可达；44px 触控目标审计；iPad 软键盘遮挡 composer 修复；审批卡高度适配。
- 转录自动跟随状态机契约化：流中不抖动、不回顶，思考卡 live 流式推理支持 follow/hold。
- 验收：键盘/读屏走查清单、移动端真机/模拟 44px 与相机用例、中键新标签权限用例。

## 五、P2 详述

### KAN-1 Kanban Review 列

- `intellect-team` 网关已有 `review` 状态及 `spawn_review_workers`（`intellect-gateway/src/kanban/spawn.rs:267,287,333`），但 WebUI：`BOARD_COLUMNS`（`api/kanban_bridge.py:23`）无 `review`；弹窗可编辑状态仅 `triage/todo/ready`（`static/panels.js:2224`）；状态按钮列表（2483）无 `review`；通用 PATCH 对状态是客户端可写的（`api/kanban_bridge.py:245` `allowed = set(BOARD_COLUMNS) | {"archived"}`）。
- 建议与团队侧对齐 `request_review` 交接口径后：
  - 新增 Review 列与入口（详情、批量、拖拽），保留 implementer 溯源且 **provenance 字段服务端写入、客户端不可伪造**；
  - 服务端强制状态机：拒绝通过通用状态 PATCH 直接写 `review` 绕过交接；请求交接走专用接口/`request_review` 语义，校验请求者角色（仅 assignee/reviewer/admin）与卡状态，在 DB 事务/claim 锁内完成原子迁移，防并发重复送审；运行中 reviewer 不得再次送审；
  - Agent 不支持时返回 409；批量 null assignee 无变更视为 no-op；状态迁移写审计事件（谁在何时把哪张卡从何状态送到 review）；
  - Review 完成/退回的权限与结果不可抵赖（记录 reviewer run/card 绑定）。
- 验收：直写 Review 被拒、越权送审被拒、并发送审仅一次成功、伪造 implementer 被忽略/拒绝。

### UX-2 对话内 Todos 托盘

- 现状：独立 Todos 面板从消息历史解析最新 todo（`static/panels.js:2530-2553`）。
- 建议：opt-in 可折叠托盘嵌入聊天区顶部；启用时隐藏侧栏 Todos 面板防双入口；支持左/中/右对齐与 44px 手机触控；localStorage 显式 `'1'/'0'`。

### INS-1 Insights 绝对日期区间

- 现状：`_handle_insights`（`api/routes.py:4974-4982`）只接受 `days`；处理函数直接遍历 `_index.json` 条目聚合，未见 `apply_member_scope_to_session_rows` 之类的成员作用域过滤，多成员部署下可能汇总他人用量。
- 建议：
  - **先补可见性边界**：按当前 actor 的成员作用域过滤（复用 `api/session_visibility.py`），或在产品上明确仅管理员可见并加服务端鉴权；不得依赖前端隐藏；
  - 支持 `start/end`（日期或 Unix 时间戳，成对校验、非法回退），明确时区（沿用现有服务端本地时区并返回时区标识）与区间边界（建议 `[start, end)`），限制跨度过大时的采样/上限；
  - 前端自定义区间控件可访问并本地化；非法/部分缺失参数成对回退到 `days` 行为。
- 验收：多成员下 B 不可见 A 的用量；start/end 边界、时区与非法输入测试。

### INS-2 Insights 缓存指标与口径

- 现状：`api/usage.py:16-27` 的 `prompt_cache_hit_percent` 已是 `min(100, ...)`，不存在 Hermes 的 50% 截断问题；会话结束时也已持久化 `cache_read_tokens`/`cache_write_tokens`（`api/streaming.py:8226-8229`、`api/models.py:848-850`）。但 `_handle_insights` 的聚合只含 input/output/cost/model，未展示缓存指标。
- 建议：
  - 先确认 `_index.json` 条目是否已投影 `cache_read_tokens`/`cache_write_tokens`（`api/models.py:848-850` 的 to_meta 字段与索引投影是否一致）；缺失则先补索引投影，避免改 Insights 时再做一次全量会话读取；
  - 在 Insights 补 cache read/write 与命中率展示（按模型/日/会话聚合），命中率口径复用后端 helper，前端不重复计算；
  - 补 `prompt = input + cache_read + cache_write` 分母口径测试（含 cache write 场景），并与 `intellect-team` `agent/conversation_loop.py:2179-2180` 的日志口径交叉验证；
  - 受 INS-1 的成员作用域约束。
- 验收：无缓存/仅读缓存/含写缓存/零 prompt 四类样本断言；索引与内存字段一致。

### QUOTA-1 配额窗口与 provider 覆盖

`get_provider_quota`（`api/providers.py:1447-1480`）目前仅 OpenRouter + 账号用量 provider，OpenAI/Anthropic 明确返回 unsupported。建议：
- 在 provider 响应元数据中捕获 rate-limit headers（解析数值/时间做范围校验与容错，畸形值忽略不抛错）；
- quota chip hover 列出所有窗口与重置时间（明确时区/本地化）；`quota_chip_window` 可选 `most_constrained | shortest | longest`；
- 扩展 OpenCode Go / Command Code 等额度来源；
- 安全边界：额度查询使用该请求 profile/凭据的 API key，缓存键包含 profile + 凭据指纹，key 被移除/替换/成员切换时失效；响应与日志不回显 API key 或账号敏感标识。
- 验收：多 profile 凭据不串用；畸形 header 不导致接口 500。

### MOD-1 模型路由 / live allowlist / 缓存失效契约

- 现状：WebUI 已有 DB provider registry、`api/model_catalog.py` 生成目录与 live models 缓存，但三块边界缺少成文契约：
  - 选择身份：前端仍解析 legacy `@provider:` 前缀（`static/ui.js:1027-1122`），跨 provider 同名模型易混；
  - live allowlist：`api/routes.py:5652,5750` 注释说明显式 `providers.<pid>.models` 为本地真源，但规则分散；
  - 缓存身份：`_live_models_cache_key` 以 active profile 为键，profile 解析异常回落 `default`（`api/routes.py:894-908`），TTL 内可能误作用域。
- 建议：
  - 补三份契约文档（`(provider, model_id)` 身份、live-models allowlist fail-closed、缓存身份/失效），前端选项值统一带 provider 语义并保留 legacy 读兼容；
  - 缓存键至少包含 `(profile_id/effective profile, provider, base_url 指纹, 凭据指纹/成员上下文)`；profile 解析失败时 **fail-closed**（不返回/不缓存 `default` 的结果）；在 provider 保存、key 增删、profile 切换时显式失效；
  - **SSRF 防护**（live models 与探测会由服务端请求自定义 `base_url`）：仅允许 `http/https`，拒绝或默认禁止 loopback/私网/link-local/云 metadata 地址（管理员显式加白例外）；连接/PIN 解析 DNS 防重绑定、限制超时与响应字节数、不跟随跨源重定向；
  - `intellect-team` 的生成目录脚本与 API 语义对齐同一契约；补多 profile 并发/解析异常/SSRF 负向测试。
- 验收：同 key 缓存不跨 profile/成员；异常 profile 不回落缓存；内网/metadata 地址被拒。

### EXT-1 扩展声明式消息动作模型

- 现状：扩展为静态资源注入 + 全 session 权限（`docs/EXTENSIONS.md`），无动作注册表；扩展若要给消息加按钮，只能直接操作 DOM/API。
- 建议：作为路线图决策项——若确需消息操作，借鉴 Hermes `ext.messages.registerAction({id,label,icon,roles,getPressed,onInvoke})` 的声明式注册：
  - 核心统一渲染（每行最多 2 个按钮、固定 UI 与间距）、角色过滤在**服务端/渲染前**同样校验，不能只做前端隐藏；
  - 点击时重新解析消息与权限，过期/无权 fail-closed；回调返回值（label/pressed）视为不可信输入做转义；
  - **安全边界**：声明式动作本身不能解决"扩展 JS 与页面同源全权限"的问题；若需要更强隔离，应使用 sandbox iframe + `postMessage`（消息来源/消息 origin 校验、只传白名单字段）或短期能力令牌，服务端按动作 ID 校验权限；否则在文档中明确维持现有全权限信任模型并保持默认关闭；
  - 否则维持现状，不立项。

### OPS-2 远程会话通道契约与停滞 watchdog

- 现状：WebUI 远程路径为 HTTP JSON-RPC + NDJSON 流（`api/remote_agent_client.py`）、5s `state.db` 轮询（`api/gateway_watcher.py`）与 kanban 任务结果轮询（`api/remote_worker_bridge.py:1-25`）；不存在 Hermes 的 Unix socket 桥需求，但缺少成文的会话通道生命周期与停滞检测契约。
- 建议（跨仓，`intellect-team` 为主）：
  - 借鉴 Hermes `docs/architecture/session-channel-lifecycle.md`：定义会话通道的准入、回收、死消费者清理与取消对账规则；
  - 借鉴 `gateway_seq`+保活停滞 watchdog 与取消对账，为远程流增加明确停滞判定；阈值需区分"慢推理/长工具无 token"与真实失联（保活心跳独立于 token），避免误杀长任务；
  - 借鉴 delegation wakeup 思路：`remote_worker_bridge` 由轮询改为完成事件/交付行唤醒，不唤醒已清空/回退/封存父会话；唤醒事件载荷最小化（只带 task/run 标识，不携带 prompt/结果/凭据），重试有界且幂等；
  - `intellect-team` 侧可评估 canonical session transport 语义（只持有会话通道，准入/执行/历史归 Gateway；跨容器校验私有路径/UID/权限/profile 白名单），替代任何 WebUI 直读远端会话状态的隐含假设；
  - **认证与隔离**：远程调用继续使用既有 `INTELLECT_REMOTE_AGENT_TOKEN` 与 HMAC 签名（`api/remote_worker_bridge.py:1-25`），通道绑定 member/tenant/profile 上下文并在 Gateway 端复核；输出/事件按会话访问控制过滤，不得跨成员泄露。
- 验收：断流/停滞/取消三类场景；长耗时工具不被误判；成员隔离与签名负向测试。

### DOCK-1 运行期依赖 / venv 韧性

- 现状：WebUI 镜像构建期预建 venv（`Dockerfile:210-225`），但 `docker_init.bash:350-353` 缺 `.deps_installed` 时仍走运行期 pip 安装；`intellect-team` 存在运行期 lazy installs（`security.allow_lazy_installs`、`intellect_DISABLE_LAZY_INSTALLS`）及插件可选依赖（discord/dingtalk/postgres/azure 等）。
- 建议：
  - 借鉴 Hermes Docker venv 生命周期——按 `requires-python` 选择解释器、staged 重建且成功前保留旧 venv、不信任陈旧 `.previous`、重建写 journal、`DISABLE_LAZY_INSTALLS` POSIX 化；优先加固 team 容器/compiled 路径与 WebUI 运行期 fallback；
  - **供应链与最小权限**：运行期安装必须来自锁定依赖/哈希校验（requirements/uv.lock），固定索引源并支持离线模式；容器/compiled 部署默认禁用 lazy install（fail-closed 并给出安装指引）；安装目录/临时目录权限 0700 且以非 root 运行，安装失败清理半成品目录；
  - WebUI `.deps_installed` 缺失时的运行期 pip 安装应显式告警并可关闭（配置开关），不静默联网升级。
- 验收：模拟缺 marker、安装中断、只读/离线环境、权限不足等场景；旧 venv 在重建失败后仍可用。

### MEM-1 Profile 技能统计缓存

- 现状：未见 stale-while-revalidate；Hermes 在 `api/profiles.py` 对 profile 技能统计做“旧值立即返回 + 后台单飞重探”，profile 切换保留缓存。
- 建议：技能统计按 **profile id 维度的键**缓存（键中不得省略 profile，避免切换串用），旧值立即返回、后台单飞重探并限制重探频率；profile 删除/技能增删改时精准失效对应键；返回内容不含路径外泄敏感信息。
- 验收：两个 profile 切换不串数据；并发请求只触发一次后台重探；技能修改后最终一致。

### Backlog（未编入批次）

- **OPT-1 外部压缩续写提示**：WebUI 已桥接 CLI 会话，若展示经 CLI/Gateway 压缩的会话，可参考 Hermes `api/compression_continuation.py` 做只读血统查询，绝不重开已封存父会话；当前 `api/compression_anchor.py` 只负责 UI 锚点；`intellect-team` 若由 SQLite/adapter 持有压缩血统，可定义只读查询接口。
- **OPT-2 异步委派可观测性**：仅在 `intellect-team` 暴露异步委派账本后，再补只读 `/api/session/delegations`（数量/元数据，来源不可用返回 `unknown`，不含 prompt/结果/秘密）；结合 OPS-2 的唤醒/释放租约语义。
- **OPT-3 实例级配置**：`SETTINGS_FILE` 固定为 `STATE_DIR/settings.json`（`api/config.py:381`），可加 `INTELLECT_WEBUI_SETTINGS_FILE` 让设置独立于 state 目录（启动读一次，改动需重启）；需注意文件权限与配置注入边界。

## 六、已覆盖 / 不适用 / 低优先项

> 以下项经复核**不需要动作**或与当前架构无对应关系；其余 Hermes 项已分别提升为正文中的可执行条目：跨容器/会话通道/watchdog/委派唤醒 → OPS-2，Scripts 安全实现 → SEC-4，扩展消息动作 → EXT-1，模型目录契约 → MOD-1，Docker 动态 venv → DOCK-1，Insights cache 口径 → INS-2。

| Hermes 项 | 判断 | 说明 |
|-----------|------|------|
| Passkey `client_secret_basic` OIDC | 无需动作 | `api/oauth_providers.py:415,1113` 已支持按 discovery 选择 |
| 登录限速可信代理 IP | 无需动作 | CHANGELOG 已记录完成（`client_ip_for_rate_limit`） |
| 分享归属 / fork 不算压缩链 | 不适用 | 本仓无分享功能，member 作用域由 `api/session_visibility.py` 承担 |
| Edge TTS 多语言音色 | 低优先 | 当前为浏览器 `speechSynthesis`；服务端 TTS 成本高、非迫切 |
| i18n 15 locale / zh-Hant 拆简繁 | 无需动作 | 已有 `zh` + `zh-Hant` 与 `scripts/patch_i18n_parity.py`，保持增量补齐即可 |
| Scripts 独立子页（`~/.hermes/scripts/`） | 不新增页面 | 无独立 scripts 目录；skills 面板已列 `scripts/` 链接文件，安全加固见 SEC-4 |
| 扩展归档 dotfile 白名单 | 不适用 | 本仓扩展无归档安装/卸载路径（`docs/EXTENSIONS.md` 仅静态资产注入） |

## 七、建议落地批次

> 通用要求：每个条目动工前补齐“验收用例 + 开关/回滚方式”；安全条目必须有越权/畸形输入负向测试；跨仓项先在 `intellect-team` 确认接口/契约文档。

1. **批次 A（正确性/隔离）**：ISO-1、ISO-2、SEC-1、SEC-4。
2. **批次 B（发送与搜索体验）**：CHAT-1（对齐网关幂等语义，含 member 认证与 canonical 指纹）、SEARCH-1、OPS-1。
3. **批次 C（安全与性能）**：SEC-2（统一 CSP builder）、SEC-3（可信代理+白名单+兼容）、PERF-1、PERF-2。
4. **批次 D（功能补齐）**：PROJ-1、UX-1、UX-2、INS-1、INS-2、QUOTA-1、MEM-1、MOD-1（文档+测试）。
5. **批次 E（跨仓协同，先对齐接口）**：
   - `intellect-team`：MCP 连接按 `(profile_home, name)` 建键与凭据隔离、Kanban Review 服务端状态机与 `request_review` 口径（KAN-1）、会话通道与停滞 watchdog/委派唤醒（OPS-2）、Docker 运行期 lazy install/venv 韧性与供应链加固（DOCK-1）、模型目录契约语义（MOD-1）。
   - `intellect-webui`：EXT-1 先做路线图决策，决定是否引入声明式扩展动作及隔离方案。
6. **Backlog（按需启动）**：OPT-1 外部压缩续写提示、OPT-2 异步委派可观测性、OPT-3 实例级配置。

每批次补充对应回归测试；跨仓项在动工前先由两端确认接口/契约文档。
