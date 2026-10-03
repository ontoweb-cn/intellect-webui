# 开源版安全告警对照分析与企业版 WebUI 修复方案

> ⚠️ **本文已被技术评审修订并实施完毕**：多租户/双库视角的评审与**实施记录**见
> [`intellect-agent-security-alerts-remediation-plan-review.md`](intellect-agent-security-alerts-remediation-plan-review.md) —
> **P1-1（全局 j() 脱敏）否决重做、P1-2c（esc 补反斜杠）推翻、P1-4 前提改造、P2-5 需 baseline 先行、P2-6 降级 Backlog、P2-7 改跨仓库协同，另发现 2 个多用户缺陷（test 端点缺 admin 门禁、限流 IP 派生）**。
> 修订清单 10 项已于 2026-10-03 全部落地（见评审文档第五节实施记录），本文仅作背景保留，**执行以评审文档为准**。

> 来源：https://github.com/ontoweb-cn/intellect-agent/security（2026-10-03 快照）
> 对照仓库：本项目（intellect-webui，企业版 WebUI）
> 结论先行：**开源版告警对本项目高度可参考** —— 两仓库同源（`webui/static/*` 与本项目 `static/*` 文件名一致、代码同构），告警类别可逐一映射到本项目；但约 60% 的告警（依赖 CVE）因本项目依赖面极小而**不适用**，真正需要行动的是静态分析类别（XSS、SQL、敏感数据、限流、路径注入）。

---

## 一、开源版告警全景（273 条 open Code Scanning + 1 条 Secret Scanning）

按类别聚合（`gh api code-scanning/alerts` 全量分页拉取）：

| 类别 | 规则 | 条数 | 级别 | 主要位置 |
|---|---|---|---|---|
| 明文日志泄露敏感数据 | `py/clear-text-logging-sensitive-data` | 58 | **error** | `intellect_cli/auth*.py`, `gateway/*` |
| urllib 未校验 scheme | `bandit/B310` | 55 | warning | `intellect_cli/models.py` 等 30 文件 |
| SQL 字符串拼接 | `bandit/B608` | 39 | warning | `intellect_cli/kanban_db.py` 等 |
| 明文存储敏感数据 | `py/clear-text-storage-sensitive-data` | 16 | **error** | `tools/tts_tool.py`, `agent/curator.py` |
| 硬编码 /tmp | `bandit/B108` | 19 | warning | `tools/environments/*` |
| URL 白名单子串校验不严 | `py/incomplete-url-substring-sanitization` | 18 | warning | `run_agent.py`, `providers.py` |
| 绑定 0.0.0.0 | `bandit/B104` | 13 | warning | `plugins/platforms/*` |
| 路径注入 | `py/path-injection` | 3 | **error** | `agent/skill_commands.py` |
| 前端 XSS | `js/xss-through-dom` ×2、`js/xss-through-exception` ×1、`js/incomplete-sanitization` ×2、`js/double-escaping` ×2 | 7 | warning | `webui/static/ui.js`、`canvas.js`、`panels.js`、`wiki-panel.js` |
| 缺少限流 | `js/missing-rate-limiting` | 1 | warning | `scripts/whatsapp-bridge/bridge.js` |
| ReDoS | `py/redos`、`py/polynomial-redos` | 2 | error/warning | `generate-skill-docs.py` |
| 弱哈希 / yaml.load / pickle | `B305/B506/B610` | 4 | warning | `weixin/adapter.py`、`skill_utils.py` |
| 依赖 CVE | package-lock.json ×~35、uv.lock ×6 | ~41 | warning | `website/`、`ui-tui/`、`uv.lock` |
| **密钥泄露** | Secret Scanning | **1** | — | `telegram_bot_token`（2026-06-18，未修复） |

另外：仓库**没有** SECURITY.md 安全政策；Dependabot 已启用但 0 open。

---

## 二、逐类对照本项目（实测结果）

扫描手段：bandit（仅 `api/ server.py bootstrap.py mcp_server.py`，排除 `.venv`）、`pip-audit`、前端 sink 正则、逐点人工核读上下文。

### ✅ 2.1 不适用 / 本项目已做得更好

| 开源版问题 | 本项目实测 | 结论 |
|---|---|---|
| 依赖 CVE ×41（npm/uv） | `package-lock.json` 为空（无 JS 依赖）；Python 依赖仅 `pyyaml`、`cryptography`，`pip-audit` **0 漏洞** | 不适用 |
| `B104` 绑定全接口 ×13 | 默认 `INTELLECT_WEBUI_HOST=127.0.0.1`；非 loopback 且未设密码时启动显式告警（`server.py:734-742`） | 已优于开源版 |
| `B305/B506/B610` 弱哈希/yaml.load/pickle | 项目代码无 `yaml.load(unsafe)`、无 `pickle.load`；密码 `pbkdf2_hmac(600k)` + HMAC 签名 | 不适用 |
| `py/redos` | 抽样正则（`api/upload.py`、`api/routes.py` 11579-11613 等）均为线性模式，无嵌套量词 | 未发现同类 |
| Secret Scanning（telegram token 入库） | 平台 token 写入 `~/.intellect/.env`，原子写 + `chmod 0600`（`api/providers.py:824-935`） | 存储面已修；**出口面见 2.4-P1-1** |
| 明文存储 error 级 ×16 | provider API key 走 AES-256-GCM（`intellect_cli.secret_crypto`，`provider_store.py:344`）；OAuth token 文件 0600（`oauth.py:184-195`）；密码 PBKDF2；`.env`/state 文件 0600 遍布 15+ 处 | 大部分已修；**遗留见 2.4-P1-3** |
| 登录爆破 | 登录限流 5 次/60s/IP，持久化到 `.login_attempts.json(0600)`（`auth.py:164-225`） | 已有（开源版无此对照） |

### ⚠️ 2.2 同源告警：本项目存在等价代码（修复价值最高）

开源版 7 条 JS 告警的文件与本项目**同名同构**，逐条比对：

1. **`js/xss-through-dom` @ `webui/static/canvas.js:87`**
   本项目 `static/canvas.js:84`：
   ```js
   preview.innerHTML = renderMd(md);   // md 来自 textarea / localStorage / 后端 /api/canvas/load
   ```
   同一行代码。`renderMd`（`static/ui.js:2758`）内部有 esc()/标签白名单，但该函数 570 行、含"entity 先解码再渲染"的复杂管线，CodeQL 无法证明其为 sanitizer，且 canvas 内容可由**后端接口**回灌（跨用户 stored XSS 面）。开源版此告警 open 未修。

2. **`js/xss-through-exception` @ `webui/static/wiki-panel.js:262`**
   本项目 `static/wiki-panel.js:313`：
   ```js
   catalogEl.innerHTML = ... + _wikiEsc(e.message || String(e)) ...
   ```
   形态相同但**本项目已加 `_wikiEsc`**（11 行：`typeof esc==='function' ? esc(s) : String(s||'')`）——降级路径 `String(s)` 仍是未转义的（当 `ui.js` 尚未加载完成时异常文本直接进 innerHTML）。比开源版好，但降级分支仍是缺口。

3. **`js/incomplete-sanitization` ×2 @ `webui/static/panels.js:7980/8495`**
   本项目 `panels.js` 行号已漂移（代码演进），对应模式仍在：全项目依赖 `ui.js:159` 的全局 `esc()`，其正则 `[&<>"']` **不转义反斜杠**——CodeQL 判定为 incomplete sanitization（低危，需人工确认上下文后决定 nosec 还是补 `\`）。

4. **`js/double-escaping` ×2 @ `webui/static/ui.js:3221/3295`**
   本项目 `ui.js:2763/2837/3094` 的 entity 解码链（`&amp;→&`、`&lt;→<`）与开源版同一管线，双反转义风险同源（低危，表现为显示乱码而非可利用 XSS）。

5. **`js/functionality-from-untrusted-source` @ CDN 无 SRI**
   本项目 `static/index.html` 的 5 个 cdn.jsdelivr.net `<script>` **均带 `integrity="sha384-…"` + `crossorigin`** —— 已优于开源版，无需修复，但需在升级 prism/xterm 版本时同步刷新 SRI。

### ⚠️ 2.3 规则同类命中：本项目 bandit 实测（365 条，剔除误报后的真实关注点）

| 规则 | 本项目条数 | 核查结论 |
|---|---|---|
| `B608` SQL 拼接 | 9 | **逐点核读：全部非用户可控**。`agent_sessions.py`/`session_recovery.py` 的插值全部来自 PRAGMA 自省后的固定列名（`_optional_col`）；`oauth_providers.py:357`、`kanban_bridge.py:321` 的列名来自硬编码 key 白名单（`if "title" in body` 等），值走 `?` 占位符。→ 安全，但建议加 `# nosec B608` + 说明注释，避免每次扫描噪音淹没真告警 |
| `B310` urlopen | 16 | 目标 URL 均为内置 provider 端点或管理员配置的 base_url，非匿名用户可控 → 可接受；`oauth.py`、`providers.py` 处建议断言 scheme 为 https |
| `B108` /tmp | 2 | `routes.py:10576` 是**有意**的 allowlist 根（注释已说明），`workspace.py:275` 是 symlink 阻断列表 → 误报 |
| `B607/B603/B606` subprocess | 32 | 多为 git/docker 固定命令，抽样无 shell 拼接用户输入 → 低风险，持续关注 |
| `B110` try/except/pass | 210 | 健壮性噪音，非安全问题；建议维持 bandit 配置跳过或忽略 |
| `B105` hardcoded password | ~50 | 绝大多数为 UI 文案（"密码"/"Confirm password"）误报 |
| `B112` except/continue | 11 | 低危，排期清理 |

### ⚠️ 2.4 真实缺口（开源版 error 级同款问题，本项目需要修）

**P1-1｜消息平台 test 接口错误原文外泄（对应 OSS `clear-text-logging` 58 条 + telegram token 泄露事件）**
`api/message_platforms.py:641-655`：token 拼进 URL 后 `urlopen`，异常走 `str(exc)[:300]` **原样返回前端**（`routes.py:7638` 直接 `j(handler, …)`，不经 `_redact_text`）。urllib 的 `URLError`/`HTTPError` 文本在部分场景包含完整 URL（含 bot token）。且全站 `j()` 出口**没有**统一脱敏——`_redact_text` 只在 ~20 个调用点手动挂载（`routes.py:6701/9831/11746…`），属于"点状防御"，与开源版 58 条 error 的成因同构（靠调用方自觉）。

**P1-2｜前端三处 XSS 同源点（对应 OSS 7 条 JS 告警）**
见 2.2-1/2/3：`canvas.js:84`、`wiki-panel.js:313` 降级分支、`esc()` 不转义反斜杠。

**P1-3｜静态文件响应缺安全头**
`_serve_static`（`routes.py:9659`）**不发送** `_security_headers`（实测 grep=0）：`X-Content-Type-Options: nosniff`、`X-Frame-Options`、CSP 均缺失于 JS/CSS/图片响应。主文档和 API 走 `j()/t()` 已带（`helpers.py:100-186`），但静态资源裸奔——nosniff 缺失会放大 MIME-sniffing 型 XSS。

**P1-4｜非登录接口无限流**
已有：登录限流、CSP-report 限流、client-event 限流（`routes.py:1427-1470`）。缺口：**认证前**的其它端点（如 OAuth 回调、passkey 断言校验、`/api/message-platforms/test` 这类会发起外连的接口）无按 IP 节流——对应 OSS `js/missing-rate-limiting` 同类（OSS 是 bridge，本项目是 HTTP 端点）。

**P2-5｜CI 安全扫描"永不失败"**
`.github/workflows/security-scan.yml` 三个 job 全部 `|| true`：bandit/pip-audit/gitleaks 只产报告不阻断合并。开源版 273 条告警长期 open 正是同类"只扫不修"的终态。且 bandit job 排除了 `static/`（前端无静态检查）、没有 CodeQL JS 规则集（OSS 的 7 条 JS 告警正是 CodeQL JS 产出）。

**P2-6｜CSP 含 `script-src 'unsafe-inline'`**（`helpers.py:58`）
`index.html` 共 47 处 `<script>` 标签（5 个 CDN 外链带 SRI，其余为内联），依赖 `unsafe-inline`，收紧需 nonce 化，工程量大 → 列为中期项。

**P2-7｜`.env` 明文存平台 token**
0600 权限已到位，但 provider key 已 AES-GCM 加密、telegram/discord/slack token 仍是明文 `.env` → 与 provider key 对齐是方向（对应 OSS `clear-text-storage` error 级）。

**P3-8｜仓库卫生**
- 无 `.gitleaks.toml`（CI 用默认规则，中文/自定义格式易漏）；
- 未跟踪文件 `st.json`（RAG 平台 API 响应，含 dataset_id/文档名）勿提交；
- 无 `SECURITY.md`（OSS 也无，可顺手补）。

---

## 三、修复方案

### 第一批（P1，1-2 天，直接对应 OSS error 级同款）

1. **API 出口统一脱敏**（修 2.4-P1-1）
   - `api/helpers.py:j()`/`j_with_cookies()` 增加可选的出口脱敏：默认对响应体调 `_redact_text`（受现有 `api_redact_enabled` 开关控制，保持默认开），点状调用保留但不再是唯一防线；
   - `api/message_platforms.py:653` 与 `routes.py:7638` 的 test 结果强制 `_redact_text(str(exc))` 兜底；
   - 日志侧：`message_platforms.py:525` 的 `logger.exception` 输出前过 `_redact_text`。
   - 验收：单测——构造 `URLError(Reason('https://api.telegram.org/bot123:ABC-secret/getMe'))`，断言响应与日志均无 token 原文。

2. **前端 XSS 三连修**（修 2.4-P1-2）
   - `canvas.js:84`：`preview.innerHTML = renderMd(md)` → 复用现成 sanitizer 边界（若项目已有 `_sanitizeSmdLinks` 类钩子则挂上；否则将 renderMd 输出经一次性 `<template>` 白名单过滤断言，或对 canvas preview 改 `textContent`+独立轻量 markdown 渲染）；
   - `wiki-panel.js:11-13`：`_wikiEsc` 降级分支 `String(s||'')` → 内联一个最小转义（`&<>"'` 五字符 replace），消除对 `ui.js` 加载顺序的依赖；
   - `ui.js:159`：`esc()` 正则补反斜杠 `\\`（`[&<>"'\\]`），一次性消掉 OSS 同款 `incomplete-sanitization` ×2；顺带全项目 grep 确认无绕过 `esc()` 的局部 escaper（已确认仅 `plugins-manage.js:25` 局部定义，同构，可一并补）。
   - 验收：`tests/` 增加 DOM 断言用例（canvas 内容 `<img src=x onerror=alert(1)>`、wiki 异常消息含 `<svg>`，断言渲染后无事件处理器）。

3. **静态文件补安全头**（修 2.4-P1-3）
   - `_serve_static` 响应前调用 `_security_headers(handler)`（`X-Content-Type-Options`/`X-Frame-Options`/`Referrer-Policy` 对静态资源同样适用；CSP 对 JS 文件无意义但无害）。
   - 验收：`curl -I /static/ui.js` 见 `X-Content-Type-Options: nosniff`。

4. **认证前端点通用节流**（修 2.4-P1-4）
   - 以现有 `_client_event_rate_limited` 为模板，新增认证前请求（OAuth 回调、passkey、message-platforms test）按 IP 的固定窗口限流（建议 30 次/分钟，超限 429）；外连型接口（test）额外做目标 host 白名单，禁止管理员之外的自定义 URL 外呼。

### 第二批（P2，1 周内）

5. **CI 从"报告"变"门禁"**（修 2.4-P2-5）
   - bandit：去掉 `|| true`，改为 `SEVERITY.MEDIUM+` 阻断（`-ll` 阈值——bandit 语义 `-l`=LOW/`-ll`=MEDIUM/`-lll`=HIGH，原稿误写 `-lll`；解析 SARIF 摘要亦可），既有 365 条历史告警用 `nosec`/`skips` 显式豁免而非整体关闭；
   - pip-audit：对 `requirements.txt` 直接 `-r` 审计并阻断（当前 `|| true` + freeze 全环境审计噪音大）；
   - gitleaks：新增 `.gitleaks.toml`（扩展自有规则：`imt_` 前缀、webui session token 形态）；
   - 增加 **CodeQL JS**（或 `semgrep --config p/javascript`）job——覆盖 OSS 那 7 条 JS 告警的检测能力，本项目前端体量（30+ 文件、1000+ innerHTML）完全依赖它兜底。
6. **B608/B310 显式注释化**：9 处 SQL 拼接加 `# nosec B608 — 列名来自 PRAGMA/硬编码白名单`（或将 `updates` 构造收口成一个 `build_set_clause(allowed, updates)` 小 helper，彻底消除规则命中）；`oauth.py`、`providers.py` urlopen 前断言 `scheme == 'https'`。
7. **平台 token 加密落盘**（修 2.4-P2-7）：`message_platforms` 的 secret 字段复用 `intellect_cli.secret_crypto` 与 provider key 同存储（DB encrypted 列），`.env` 仅作进程注入的过渡副本；保留 0600 兜底。

### 第三批（P3，排期项）

8. CSP 收紧：内联 script nonce 化（`index.html` 内联 `<script>` → 外链或加 nonce 属性），去掉 `script-src 'unsafe-inline'`。
9. `esc()` 统一收口：把 `ui.js:159` 提升为唯一实现，删 `plugins-manage.js` 局部副本与各 `_esc` 变体（ontology 系列 5 处），减少漏网概率。
10. 补 `SECURITY.md`（报告渠道 + 支持版本）；`.gitignore` 收纳 `st.json` 类临时导出。
11. B110/B112（221 条 except-pass/continue）作为代码质量债单独排期，不混入安全批次。

### 明确不修（记录免得反复讨论）

- `B105` 文案误报、`B108` allowlist /tmp、`B603/B607` 固定命令 subprocess——加 `nosec` 或维持现状；
- 开源版 41 条依赖 CVE——本项目依赖面不覆盖，`pip-audit` 持续在 CI 跑即可；
- `js/double-escaping` ×2——纯显示层乱码，随 renderMd 管线重构顺带处理。

---

## 四、度量与回访

- 每批修复合入后跑同一套基线（bandit 项目内全量 + `curl -I` 头检查 + 前端 XSS 单测），本文档第一节的 OSS 规则表即回归清单；
- CI 门禁上线后，以「新增告警 72h 内 triage」为 SLO，避免复刻开源版 273 条长期 open 的状态。
