# 安全修复方案技术评审 — 多租户/多团队/多项目/多用户与双库边界视角

> 评审对象：`intellect-agent-security-alerts-remediation-plan.md`（下称"原方案"）
> 评审方法：全部结论基于本仓库实测（代码逐点核读 + bandit/pip-audit 实跑），非推演
> 评审日期：2026-10-03
> **总结论：原方案 7 项中 1 项否决重做（P1-1）、2 项修改后通过（P1-2 部分、P1-4、P2-5）、1 项降级（P2-6→P3）、1 项改为跨仓库协同（P2-7）、1 项通过（P1-3）。评审另发现 2 个原方案遗漏的多用户缺陷。**

---

## 一、前提核实：双库架构实测

### 1.1 存储归属清单（谁的库、谁在写、多租户特性落在哪）

| 存储 | 物理位置 | 归属与写入方 | 多租户特性数据 |
|---|---|---|---|
| `settings.json` / `projects.json` / `workspaces.json` / `.login_attempts.json` / passkeys / `.pbkdf2_key` | WebUI `STATE_DIR`，本地磁盘 | **WebUI 独有**，仅本仓库读写 | 无（全局偏好、owner 密码散列、项目 JSON 列表） |
| `state.db`（D1 起 **PostgreSQL-only**，SQLite 仅迁移通道） | profile 的 INTELLECT_HOME，经 agent storage factory | **Agent 所有**：schema/DDL 全部由 `intellect_state.SessionDB` + `agent.membership` 创建迁移。实测 `api/` 全目录 **0 处 CREATE TABLE** | **全部多用户/多团队数据在此**：`members`、`teams`、`projects`、`project_memberships`、`team_memberships`、`member_sessions`、`oauth_providers`、`oauth_tokens`、`identities`、`role_definitions`、`sessions`、`messages` |
| `config.yaml`、`.env` | INTELLECT_HOME | **跨进程共享**：agent 的 `intellect_cli.config.save_env_value` 与 WebUI 的 `_write_env_file` 写同一文件（`providers.py:900` 注释实证，原子写模式对齐 #1164），进程内锁不跨进程 | members 开关、平台凭据、RAG/租户配置 |
| `kanban.db` + per-board DBs | INTELLECT_HOME | **Agent 所有**（`intellect_cli.kanban_db` 为唯一真相源），WebUI 经 `kanban_bridge` 双进程并发写 | kanban 任务 `tenant` 字段 |
| WebUI sessions JSON（`SESSION_DIR/*.json`） | INTELLECT_HOME | WebUI 所有；`state_sync.py` 单向**镜像**元数据进 agent 的 state.db（opt-in `sync_to_insights`） | `member_id` / `team_id` 元数据戳（E 阶段隔离，物理分目录暂缓） |

### 1.2 双库边界对本方案的三条硬约束

1. **本仓库改不了 agent 的库与日志**。开源版 58 条 error 级 `clear-text-logging` 告警位置是 `intellect_cli/auth*.py`、`gateway/*`——**都在 agent 仓库**。WebUI 侧任何日志脱敏只覆盖 WebUI 进程；agent 进程的明文日志必须上游到 intellect-agent 仓库修复，不能记在本方案 P1 名下。
2. **state.db 的 schema 演进权在 agent**。WebUI 无建表代码，members/teams/oauth 表结构变更 = 跨仓库改动。本方案任何"加表/加列"类修复都不可行——所幸 7 项修复均无需动 schema（评审通过此项验证）。
3. **`.env` / `config.yaml` 是双进程契约**。单侧改格式（如加密）会让另一侧读到密文当明文用，且两仓库版本发布不同步 → 消息平台静默失效。直接影响 P2-7 与 P1-1 的取舍（见下）。

### 1.3 多租户特性与数据流（影响面评估基础）

- **多用户**：member_id 经 `bind_request_member_context` 每请求注入（thread-local + 会话级缓存），session 可见性 `session_visibility.py` 按 member 过滤；登录限流 per-IP。
- **多团队/多项目**：`teams`/`projects`/`*_memberships` 表 + `/api/teams`、`/api/projects` 路由；remote 模式下 teams/projects 经 `remote_agent_client` 从 **Gateway（第三个服务）** 拉取。
- **多租户**：`INTELLECT_TENANT_ID` → RAG 凭据解析（streaming.py:3691）；`oauth_providers.tenant_config`（header SSO 身份映射）；kanban `tenant`。
- **运行时桥**：`_build_member_context`（member_id/team_id/project_id）打进 agent JSON-RPC —— WebUI 的鉴权结果是 agent 侧隔离的输入。

---

## 二、逐项评审

### P1-1 全局 `j()` 出口脱敏 —— ❌ 否决，必须重做

原方案："在 `j()`/`j_with_cookies()` 增加出口脱敏，默认全开。"

**否决理由（任一即足以否决）：**

**R1. 读改写往返数据损毁（多项目场景直接中招）—— 致命**

实测链路：
- 读：`GET /api/file` → `j(handler, read_file_content(...))`（routes.py:10989）返回 `{"content": ...}`；
- 写：`_handle_file_save` → `target.write_text(body.get("content",""))`（routes.py:15532）**原样落盘**。

若 `j()` 对响应体跑 `_redact_text`：工作区文件里的 `.env`、`docker-compose.yml`、CI 配置、含 `API_KEY=...` 的代码——这些正是多项目工作区的常态文件——**加载即被掩码（`_ENV_RE` 模式 `TOKEN=xxx` 命中率极高），用户随手保存任何无关编辑，掩码文本覆盖写回磁盘，真实密钥永久丢失**。这不是信息泄漏修复，是制造数据破坏。

同类往返（次级风险）：settings GET→整包 POST（panels.js:5561→6491）、`tenant_config` 的 `Object.assign` 回写（oauth-providers.js:401）。目前这些载荷命中脱敏模式概率低，但同属"响应即真相源"的反模式。

**R2. 与多用户规模冲突的性能回归**

`load_settings()` **每次调用都读盘**（config.py:5424 起，无进程级缓存——routes.py:6691 注释亲证"每次 load_settings 都付 config 解析 + mkdir 的磁盘 IO"，侧栏轮询曾因此做按响应单次读取优化）。`j()` 是全站出口：N 个成员浏览器 × 每几秒一次轮询 × 每响应一次 settings 读盘 + 对 multi-MB 会话载荷跑 3-4 遍正则——把刚修好的 O(n) 问题在更高层重造一遍。

**R3. SSE 不走 `j()`，脱敏必然不一致**

`_sse`（streaming.py:3182）直写 wfile。全局 `j()` 脱敏对聊天流完全无效——同一段内容 REST 里被掩码、SSE 里明文。而 streaming 已有自己的 24 处定点 `_redact_text`——说明正确模式早就是**定点**而非**全局**。

**R4. 与双库边界错位**：58 条 error 级日志告警在 agent 进程，`j()` 脱敏一条都覆盖不到（见 1.2-1）。

**修正方案（P1-1a/b/c 替换原 P1-1）：**

| 新编号 | 内容 | 覆盖原 OSS 类别 |
|---|---|---|
| **P1-1a** | WebUI 进程装 `logging.Filter`（root/app logger）复用 `_redact_fn_cached`——日志侧统一脱敏，**不碰任何响应** | clear-text-logging（WebUI 进程份额） |
| **P1-1b** | 把凭据正则并入 `_sanitize_error()` / `bad()`——所有 `str(exc)` 错误出口自动脱敏；单独修 `message_platforms.py:653` 的 `str(exc)[:300]`（telegram URL 含 token） | 同上 + 响应侧错误文本 |
| **P1-1c** | **显式保留**：文件内容、消息体、settings、tenant_config 等读改写载荷**禁止**脱敏——在 helpers.j() 留注释红线，防后人再提全局脱敏 | 防回归 |

---

### P1-2 前端 XSS 三连修 —— ⚠️ 两项通过、一项推翻原修法

**2a. canvas.js（通过，且是多用户安全的正向修复）**
canvas 是 **profile 级单文件**（`_canvas_find_file` → `canvas/canvas.json`，无 member 维度）——多用户模式下**全体成员共享同一 canvas**，存储型 XSS 在此 = 成员 A 投毒、成员 B 打开中招，跨用户攻击面。修复必要性比原方案写的更高。
但修法修正为：**只动 canvas.js，不碰全局 `renderMd`**。`renderMd`（ui.js:2758，570 行）是全体成员聊天消息、wiki、面板的共用渲染管线，内含 mermaid/katex/HTML 白名单（`_tag()` 3083-3190）——改它 = 全站渲染回归风险波及所有团队的会话展示。推荐：canvas 预览走"离线 `<template>` 注入 + 滤除 `script`/`on*` 属性"或 `sandbox` iframe，保住 markdown 预览功能（原方案 textContent 兜底会丢预览功能，功能回归）。

**2b. wiki-panel `_wikiEsc` 降级分支（通过）**
`wiki-panel.js:11-13` 的 `String(s||'')` fallback 内联五字符转义即可，影响面为零。

**2c. `esc()` 补反斜杠 —— ❌ 推翻原方案**
原方案建议 `ui.js:159` 的 `esc()` 正则补 `\`。实测 `esc()` 输出全部进入 **HTML 文本/属性上下文**（`innerHTML`、`value="${esc(...)}"`）——HTML 上下文中反斜杠**不是元字符**，转义它会让每个反斜杠显示成两个：Windows 路径（本仓库 `build.ps1`/`start.ps1`/`Dockerfile.Jenkins-*` 证明 Windows 是一等公民）在文件树、消息、路径展示中全部变成 `C:\\Users\\...`，全站可见的 UX 损坏，且换不来任何安全收益。
CodeQL `js/incomplete-sanitization` 判定的是 **JS 字符串上下文**的 sanitizer；对 HTML escaper 属误报。修正做法：核读两处 OSS 告警（panels.js:7980/8495，本地行号已漂移）的实际 sink——若确为 HTML 上下文则 dismiss 并留 justification；若个别输出确实进了 JS 字符串，为该点单独写 `escJs()`，**不动全局 esc()**。

---

### P1-3 静态文件安全头 —— ✅ 通过（补 3 个回归项）

- `nosniff` 安全：`_STATIC_MIME` 对 js/css/html/svg/图片/字体全覆盖（routes.py:9627-9640），未覆盖的 json/xml 默认 `text/plain`——JSON 走 `fetch()` 不受 nosniff 约束；manifest 有专用 handler（application/manifest+json）。
- `X-Frame-Options: DENY` 安全：全仓未发现 iframe 加载 `/static/` 的链路——两个预览流已核实：HTML 预览用 `srcdoc`（ui.js:7707，不发请求）、PDF 预览用 `api/file/raw`（走 `_serve_file_bytes`，其 10410 注释表明该路径**有意**用 CSP frame-ancestors 而非 XFO——本次改动不触碰它）。
- CSP 对 js/css 响应是无操作；对 `static/vault/*.html`（188 个知识库页面，**多项目内容**）生效但兼容：现有 CSP 含 `script-src 'unsafe-inline'` 且允许 `cdn.jsdelivr.net`（vault 的 katex 来源实测在此白名单内）。

**新增回归项**：① vault 页面加载冒烟；② PDF/HTML 预览冒烟；③ `sw.js`（6012 独立 handler，本次不改，确认不受牵连）。

---

### P1-4 认证前端点限流 —— ⚠️ 修改后通过（先修 IP 派生，否则恶化多用户）

**前提缺陷（评审新发现，原方案未识别）**：现有全部限流键用 `handler.client_address[0]`（`_client_ip_for_rate_limit` routes.py:1417、owner 登录 routes.py:9389、member 登录 members.py:3330——**三处均无 XFF 解析**）。反向代理/K8s ingress 后（本项目的标准部署形态，server.py:316 已有 XFF 解析先例但限流没用它）**全体成员共享同一代理 IP**：

- 登录限流 5 次/60s 已是隐患：一名成员输错密码 5 次，**全公司成员登录锁 60 秒**；
- 原方案再给 OAuth 回调、passkey、platforms test 叠 per-IP 限流 → 团队高峰一个成员的正常流量触发 429，**波及全体成员**——限流本身变成多用户可用性攻击面。

**修正后的 P1-4：**
1. 先修 IP 派生：XFF-aware（仅信任直连代理链首跳，配置 trusted proxy），或认证端点**直接用 member_id 做键**（比 IP 更准，天然跨代理正确）；
2. `message-platforms/test` 的正解不是限流而是**补 `_require_admin`**——见下"评审新发现"；
3. 认证前通用限流采用宽松阈值并按 (XFF-IP, endpoint) 维度，避免共享 NAT 误伤。

---

### P2-5 CI 门禁 —— ⚠️ 修改后通过（baseline 先行）

实测项目内 bandit：**0 HIGH / 27 MEDIUM / 338 LOW**。直接"去 `|| true` + MEDIUM 阻断"= 每个 PR 立即红，团队的必然反应是加回 `|| true` 或批量 nosec——门禁形同虚设（开源版 273 条长期 open 就是只扫不修的终态）。
修正：**先落 nosec/注释**（27 条 MEDIUM 已逐条核读：9×B608 全为白名单列名、16×B310 为固定端点/管理员配置 URL、2×B108 为有意 allowlist——均可带说明 nosec），**再**开 `-ll` 阻断（MEDIUM+；注意 bandit 语义是 `-l`=LOW、`-ll`=MEDIUM、`-lll`=HIGH，本行原写 `-lll` 为笔误，已修正——`-lll` 只挡 HIGH 会漏掉全部 MEDIUM）；LOW 永不阻断；gitleaks 规则需 allowlist `tests/`（测试夹具含假 token，`imt_` 自定义规则尤其容易误伤）。bandit job 本身当前 `|| true` 保持到 baseline 落地为止。

### P2-6 CSP nonce 化 —— ⚠️ 降级 P3 / Backlog

原方案低估量级一个数量级：实测内联事件处理器 **422 处**（index.html 212 + panels.js 56 + ontology 系列 ~90 + …），且大量是 JS 拼进 `innerHTML` 字符串的 `onclick="..."`（panels.js 内 56 处）——script-src 去 `unsafe-inline` 不仅打掉 11 个内联 script，**打掉全站所有 onclick**，整个多团队 UI（看板、本体编辑器、成员面板…）直接瘫痪。`'unsafe-hashes'` 也盖不住动态拼接的 handler。这是全前端事件模型重构（全面改 addEventListener/事件委托），不是"中期项一周可完成"。维持现状 CSP（已有 SRI + 域名白名单），列入 Backlog 并在原方案标注真实规模。

### P2-7 平台 token 加密 —— ⚠️ 改为跨仓库协同项，本仓库不单方面实施

双库/双进程契约（1.2-3）：`.env` 由 WebUI 写、**agent 进程读**（平台适配器从 env 取 token）。WebUI 单方面加密 = agent 把密文当 token 发给 Telegram → 消息平台全断，且两仓库版本错窗期必现。P1-1 的审查同时表明 `.env` 已 0600 原子写（providers.py:903-935）。
修正：本仓库动作收敛为"维持 0600 + 出口/日志脱敏（P1-1a/b）"；加密落盘列为 **intellect-webui × intellect-agent 联合设计项**（agent 已有 `secret_crypto`/INTELLECT_SECRET_KEY 体系，provider key 已用——扩展到 `.env` 需 agent 读取端同步改造 + 兼容期）。

---

## 三、评审新发现（原方案遗漏）

| # | 发现 | 多用户影响 | 建议 |
|---|---|---|---|
| N1 | **`POST /api/message-platforms/test` 无 `_require_admin`**（set/migrate/rollback 三处都有，test 漏了；实测 routes.py:7635 无门禁）。任何已登录普通成员可触发外连并读取 `str(exc)` 错误——叠加 P1-1 的 token 泄漏路径 = **低权限成员读到平台凭据** | 跨权限级泄漏 | 补 `_require_admin`（比限流更根本）；归入 P1-1b 同批 |
| N2 | 登录限流三处均为 `client_address` 裸值，代理后全局锁（详见 P1-4） | 一名成员失败 → 全体锁 60s | 随 P1-4 第 1 步修复；属既有缺陷，修限流时一并 |
| N3 | `GET /api/message-platforms` 无 admin 门禁（返回已脱敏：secret 字段只有 `has_value`/`hint`，实测 366-380 行）——普通成员可见平台"启用/已配置"状态 | 轻微信息暴露 | 可接受（管理页 UX）；如收紧需评估设置页对普通成员的可见性预期 |

---

## 四、修订后执行清单（替代原方案第一批）

1. **P1-1a**：WebUI 进程日志 `logging.Filter` 脱敏 —— 无响应面风险，多库无涉
2. **P1-1b**：`_sanitize_error`/`bad()` 凭据正则 + `message_platforms.py:653` 定点修复 + **N1 补 `_require_admin`**
3. **P1-1c**：helpers.j() 留"读改写载荷禁止脱敏"注释红线
4. **P1-2a**：canvas.js 定点 XSS 修复（不动 renderMd；保留预览功能）
5. **P1-2b**：wiki `_wikiEsc` fallback 转义
6. **P1-2c**：核读两处 CodeQL sink 上下文 → dismiss 或点状 `escJs()`（**不改全局 esc()**）
7. **P1-3**：`_serve_static` 补 `_security_headers` + 三项回归冒烟（vault/PDF/sw）
8. **P1-4**：限流键改造（XFF-aware 或 member_id 键）→ 再叠加认证前端点限流（宽松阈值）
9. **P2-5**：27 条 MEDIUM nosec 注释落地 → bandit `-ll` 阻断 + gitleaks allowlist
10. **降级/外移**：P2-6 → Backlog（标注 422 handler 规模）；P2-7 → 跨仓库联合项；agent 侧 58 条日志告警 → 上游 intellect-agent 仓库 issue

**回归基线不变**：修订清单每批合入后跑 bandit 项目内全量 + `curl -I` 头检查 + 前端 XSS 单测 + 上述三项预览冒烟。

---

## 五、实施记录（2026-10-03）

第四节 10 项已全部落地，验证通过。逐项：

| 项 | 落地内容 | 验证 |
|---|---|---|
| P1-1a | `api/helpers.py` 新增 `CredentialRedactionFilter`（消息 + exc_text 双通道）+ `install_log_redaction()`；`server.py:main()`、`mcp_server.py:__main__` 入口安装（幂等） | 单测 4 条（见下） |
| P1-1b | `bad()`/`_sanitize_error()` 接入 `_redact_text`；`message_platforms.py` telegram test 错误出口定点脱敏（该出口走 `j()` 非 `bad()`）；fallback `_CRED_RE` 补 `\d{8,}:…{30,}` telegram 形态；**N1**：`/api/message-platforms/test` 补 `_require_admin`（与 set/migrate 对齐） | 单测 4 条 |
| P1-1c | `j()` docstring 红线：读改写载荷禁止脱敏，附 round-trip 损毁理由 | 单测断言 payload 逐字透传 |
| P1-2a | `canvas.js` 新增 `_canvasSanitize()`（template 惰性解析 + 剥 script/iframe/on*/javascript:），仅作用于 canvas preview，**不动全局 renderMd** | `node --check` + 存在性断言 |
| P1-2b | `wiki-panel.js` `_wikiEsc` 降级分支内联五字符转义 | 存在性断言 |
| P1-2c | `ui.js` 新增 `_jsAttr`（反斜杠先行，镜像上游）；checkpoint 两 sink（`panels.js:9340/9343`）与 `plugins-manage.js` 7 处 onclick 插值改用；`encodedName` sink **dismiss**（`encodeURIComponent` 已把 `\` 编码为 `%5C`，替换无歧义——附说明注释）。**全局 `esc()` 未动** | `node --check` + sink 断言 |
| P1-3 | `_serve_static` 304/200 两分支补 `_security_headers`（nosniff/XFO/CSP） | 单测断言三个头 |
| P1-4+N2 | `auth.py` 新增 `client_ip_for_rate_limit()`（**最后一跳** XFF、仅信任 loopback/RFC1918/link-local/ULA 或 `INTELLECT_WEBUI_TRUSTED_PROXIES` 显式列表——刻意不用 `is_private`，因其自 CPython 3.12.4 起含 CGNAT，carrier-NAT 客户端可轮换 XFF 逃桶）+ `preauth_rate_limited()`（默认 30/min/IP/桶）；owner/member 登录 3 处换用；密码改密端点改 `member:{actor}` 键；OAuth authorize/callback 接宽松限流 | 单测 6 条 |
| P2-5 | 27 条 MEDIUM 全部 `# nosec <testid>`（多行 f-string 落**闭合引号行**——bandit 按字符串节点范围匹配；首版误落 `f"""` 行内会污染 SQL，已修正）；`security-scan.yml`：bandit 拆报告/门禁两步（`-ll` 阻断、`|| true` 仅留 SARIF 上传）、pip-audit 直审 requirements 并阻断；新增 `.gitleaks.toml`（默认规则 + `imt_` 自定义 + tests/allowlist） | `bandit -ll` **exit=0**；自定义规则 grep 全仓仅命中 allowlist 路径 |
| 降级/外移 | P2-6/P2-7/agent 侧 58 条：维持评审结论，未动代码 | — |

**测试**：新增 `tests/test_security_review_fixes.py` 19 条全过；回归集（auth 49、message-platforms 27、worktree/settings 44、既有 `test_security_redaction` 60）通过。4 个失败（`test_api_memory_redacts_via_write_read` 401、`test_session_member_scope` 12 errors、`test_client_event_diagnostics` messages.js ×2）均在 **git stash 干净树复现**，为既有环境问题（测试 PG 库唯一约束残留 / 测试服务器 401），非本次引入。

**bandit 实测补充**（写入本节以免后人重踩）：
- nosec 必须落在 bandit 报告行或其**多行字符串节点范围内**；`execute(` 行无效。
- 多行 `f"""` 的 nosec 放闭合 `"""` 行尾，不能放起始行（起始行在字符串内部，注释会成为 SQL 文本）。
- 门禁语义：`-ll`=MEDIUM+（本文档原 `-lll` 为笔误，`-lll`=HIGH only 会漏掉全部 27 条 MEDIUM）。
