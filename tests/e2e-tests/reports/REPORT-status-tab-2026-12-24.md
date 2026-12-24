# REPORT：WebUI 状态显示治理 + Workspace Status Tab（九步交付法，2026-12-24）

## 1. 结论摘要

| # | 需求/修复项 | 实现 | 验收证据 |
|---|-------------|------|----------|
| F-1 | composer footer 去除常驻状态栏与可变长文本 | `index.html` 移除 `#composerStatusBar`；`#composerStatus` 改 `sr-only role=status aria-live=polite`；新增固定 16×16 `#composerActivityDot` | E2E：DOM 无 `#composerStatusBar`；live region 1×1px；活动期间模型 chip x 与发送按钮 x 不变（01/03 截图） |
| F-2 | Workspace 新增 Status 页签（Activity + Metrics） | `workspace.js` 三态 Tab；`status-bar.js` 渲染 `#workspaceStatusRows` 增量行 + Activity 文本/时间/最近 5 条事件；`i18n.js` 7 个 locale 新增 7 key 并更新设置文案 | E2E：Status 激活、Files 隐藏、指标行与事件历史显示（01/03 截图）；Node harness 覆盖字段顺序/opt-in/空态/节点复用 |
| F-3 | 字段偏好只过滤 Status 面板，不隐藏 composer 控件（Q3） | 删除 `_statusBarApplySlotVisibility` 与 `.composer-status-slot-hidden`/`.ctx-detail-off`；偏好仅影响 Status 行 | E2E：通过 Settings 关闭 model 后 Status 无 model 行，composer 模型 chip 仍可见且无隐藏类（04/05 截图） |
| F-4 | 修复状态清除定时器竞态 | `_setComposerActivity` 增加 seq 守卫与 `{ttl}`；`messages.js` RAG/fallback 裸定时器替换；warning/error 带 level/toast | Node harness：旧 TTL 定时器不清新状态（`seq` 测试）；静态检查无裸 `setTimeout(()=>setComposerStatus(''),...)` |
| F-5 | 不可见时暂停 duration 计时器与 git_branch 请求 | `_statusBarWorkspaceVisible()` 门控；`boot.js` 面板开关联动；`status-bar.js` visibilitychange 监听；重开刷新 | E2E：可见 00:00→00:03；关闭期间 00:03→00:03；重开→00:07；Node harness 断言隐藏时无 interval 且无 `/api/git-info` 请求 |
| F-6 | 面板关闭时状态可达且不自动弹面板（Q4） | 活动点可点击直达 Status；页签旁未读/运行/错误色点；不自动展开面板 | E2E：面板关闭时发消息显示输入框点 + Status 页签点；点击点后打开面板并切 Status，页签点消失（03 截图，28/28 通过） |

## 2. 用例执行结果

| 组 | 用例 | 结果 | 说明 |
|----|------|------|------|
| TC-ST-1 | Status 页签基础与 Duration 门控 | PASS（8 断言） | 1440 新建会话、切 Status、关闭/重开计时器验证 |
| TC-ST-2 | 宽度矩阵 | PASS（4 断言，含 768 R6 注记） | 1440/1024/375 可见无溢出；768 命中既有 tablet 隐藏规则 |
| TC-ST-3 | 活动状态/指示点/点击直达/事件历史 | PASS（5 断言） | 隔离环境无远程 Agent，走 Reconnecting/错误路径 |
| TC-ST-4 | 字段偏好设置与 Q3 不隐藏控件 | PASS（5 断言） | UI 点击 chip 保存、切回 Chat、恢复偏好 |
| TC-ST-5 | 运行时错误监控 | PASS（2 断言） | 无未捕获异常、无 console.error |
| 自动化 | `pytest tests/test_status_bar_d03.py` | 18 passed | 含后端契约、偏好 API、wiring、Node VM harness |
| 自动化 | 相关前端回归批次 | 145 passed, 2 skipped | mobile layout / issue2655 / regressions / run_journal / new_session / goal 命令 |
| 静态 | `node --check` × 6 文件 + `git diff --check` | PASS | 语法与空白检查通过 |

浏览器验收汇总：无头 Chrome（CDP，真实鼠标/键盘）28/28 PASS，scripts 原始统计见 `results/status-tab/summary.json`。

## 3. 交付物清单

代码（`intellect-webui`，分支 `feat/webui-workspace-status-tab`，基于 `main` @ `00e18fa`，未提交）：
- `static/index.html`、`static/workspace.js`、`static/status-bar.js`、`static/ui.js`、`static/messages.js`、`static/boot.js`、`static/style.css`、`static/i18n.js`
- `tests/test_status_bar_d03.py`（保留后端/偏好契约，更新前端 wiring 与 Node harness，新增活动/Tab/门控测试）

文档/归档（`intellect-webui`）：
- 方案：`/Users/simon/workspace/intellect-team/docs/plans/2026-12-24-webui-workspace-status-tab-plan.md`
- 手册：`docs/status-tab-manual.md`
- 调研：`tests/e2e-tests/outline/status-tab-research.md`
- 用例：`tests/e2e-tests/cases/status-tab/TC-list.md`
- Spec：`tests/e2e-tests/spec/status-tab-spec.md`
- 报告：`tests/e2e-tests/reports/REPORT-status-tab-2026-12-24.md`
- 结果：`tests/e2e-tests/results/status-tab/`（7 张截图 + summary.json）

## 4. 受限注记

- **R6-1（环境）**：临时验收服未配置远程 Agent（`INTELLECT_REMOTE_AGENT_URL`），无法驱动真实模型长流；运行态用重连/错误事件路径 + Node harness 验证。真实模型下的 `tool_progress` / `retrieval` done / `goal` 状态渲染逻辑未在浏览器实测。
- **R6-2（既有规则）**：768px 视口被既有 `@media(max-width:900px){.rightpanel{display:none}}` 隐藏整个右侧面板，Files/Artifacts/Status 均不可达；≤640px 抽屉与 ≥901px 桌面均正常。本次未修改该既有 tablet 规则。
- **R6-3（环境）**：临时验收服无 provider 配置，reload 后首次引导（onboarding）会再次出现；脚本以真实点击 “Skip setup” 跳过，不影响功能验收。
- **R6-4（工具）**：无头 Chrome 偶发 reload 后 boot 未完成（无异常无请求），脚本重试 reload 后稳定；不涉及功能代码。
- **R6-5（验收范围）**：未部署到生产/真实运行库；本次使用隔离临时服验证，尚未在团队部署环境做真实库回归。

## 5. 遗留建议（不阻塞）

1. 复核 641–900px tablet 视口是否应开放 Workspace 右侧抽屉（当前只有 ≤640px 抽屉与 ≥901px 桌面面板；若需要，可把 mobile drawer 规则扩展到 `max-width:900px` 或调整 compact 断点）。
2. 是否在 composer 空闲时也保留指示点占位（当前空闲隐藏，运行期仅增加固定 24px 右组宽度；实测左侧控件与发送按钮不动）。
3. 合并 `feat/webui-workspace-status-tab` 后若部署 `simon` 分支，需 cherry-pick 本功能提交（Q1 推荐路径）。

## 6. 九步闭环声明

本次按九步交付法在既定方案基础上完成实施与回归：调研/手册/检视/用例/执行（含隔离临时服浏览器验收）/修复（含方案推荐项落地）/静态检查与回归/报告归档；
批准门因用户指令「按九步交付技能基于推荐意见开始实施」视为预授权。

## 7. 后续 P1/P2 收尾迭代（2026-12-24）

### 7.1 代码评审修复（对应评审报告 3 项 finding）

| # | 级别 | 评审问题 | 修复与验收 |
|---|------|----------|------------|
| R-1 | major | `_statusBarWorkspaceVisible()` 只看 JS 状态标记，CSS 隐藏/移动抽屉未 `mobile-open` 时误判可见，导致计时器/请求空转、未读点被抑制 | 新增 `_statusBarPanelRendered()` 检查 computed `display`/`visibility` 与 fixed 抽屉的 `mobile-open`；新增防抖 `resize` 监听重同步；Node harness `test_status_bar_frontend_visibility_gating_respects_css_layout` PASS |
| R-2 | minor | 切换/新建会话未清 `_composerActivity`/`_composerActivityEvents`，上一会话错误历史残留 | `_resetStatusBarSessionState()` 清空活动与事件历史、递增 seq 使旧会话 TTL 定时器失效并重渲染；`test_status_bar_frontend_session_reset_clears_activity_events` PASS |
| R-3 | minor | `#workspaceStatusActivityText` 挂静态 `data-i18n`，切换语言会把进行中活动文本覆盖为 Idle | 移除动态节点 `data-i18n`；`applyLocaleToDOM()` 末尾调用 `window._renderWorkspaceActivity()` 刷新当前文本；静态契约断言 + 活动测试 PASS |

安全复核：新增 DOM 写入均使用 `textContent`/`setAttribute`，未发现新增 XSS/注入/不安全 URL 拼接；R-2 的跨会话事件残留已修复。

### 7.2 P1/P2 收尾项

- P1 下拉重定位：`ui.js` 新增 ResizeObserver（`.composer-footer` / `.composer-left` / `.rightpanel`）重定位已打开的 composer 下拉。
- P1 入口提示：`index.html`/`status-bar.js`/`style.css` 为边缘展开按钮与移动端工作区按钮增加运行/警告/错误提示点，与 Status 页签未读点统一同步。
- P1 i18n parity：补齐 `it` / `de` / `zh-Hant` / `pt` / `fr` 全部 32 个状态栏/Status key 并本地化设置说明；parity 断言提升为 12 个 locale 全覆盖。
- P2 门禁审查：完成 `S.busy` 使用点审计；移除无会话副作用的 `Ctrl/Cmd + 反引号` 面板切换的 busy 门禁，其余会话/消息写操作、发送路由与刷新守卫保持原有保护。
- P2 无障碍：Status 页签支持左右方向键/Home/End 切换并移动焦点；`Configure fields` 补 `aria-label` 与 `data-i18n-aria-label`。
- 决策：workspace active tab 不持久化（仍默认 `Files`）；641–900px 平板维持既有隐藏 rightpanel 规则；真实 Agent 流式 E2E 仍受 R6-1 环境限制；PR 创建/合入 `main` 与 `simon` cherry-pick 待发布操作。
- 验证：`tests/test_status_bar_d03.py` 20 passed；相关回归批次（前端布局/回归/多语言）180 passed, 2 skipped；`node --check` 与 `git diff --check` 通过。
- 提交状态：`acb79e9` 已推送 `origin/feat/webui-workspace-status-tab`；后续 `27b263c` 已合入 `main`（PR `!4`，合并提交 `bb829c5`）。

## 8. 本地开发环境端到端验证（2026-12-24）

### 8.1 环境

- 本地开发服务：`server.py` 运行于 `http://127.0.0.1:9119`（PID 41196，`agent_backend=remote`，auth 关闭），静态资源来自本仓库 `main` @ `bb829c5`；通过 `curl /static/status-bar.js` 反查确认已提供新代码（`_statusBarPanelRendered` / 提示点逻辑）。
- 浏览器自动化：无头 Chrome CDP（实时页面），真实鼠标点击、键盘输入与按键事件；隔离 R3：仅新建带 `e2e` 前缀的会话，用例末尾通过会话操作菜单删除，会话总数恢复 14。
- 证据归档：`results/status-tab/dev-e2e/`（6 张截图 + `summary.json`）。

### 8.2 执行结果（20/20 PASS）

- 基线 DOM 契约：无 `#composerStatusBar`、活动点与 sr-only live region 存在、三页签、边缘/工作区提示点存在、`Configure fields` aria-label。
- 三态页签与键盘导航：真实 `ArrowLeft`/`ArrowRight`/`Home`/`End` 切换页签并移动焦点，`aria-selected` 同步。
- Duration 门控：可见时走秒（00:02→00:05），关闭面板停止（00:05→00:05），重开恢复（00:05→00:10）。
- 平板 768 CSS 隐藏：`_statusBar.workspaceVisible()=false`、duration 停止，resize 回桌面后自动恢复（00:10→00:14）。
- 下拉重定位：打开模型下拉后用 `Ctrl/Cmd+B` 仅折叠侧栏（无点击关闭/无窗口 resize），footer 宽度 750→862，下拉保持打开且在 footer 内，left 由 426→451.172px（ResizeObserver 生效）。
- 真实发送流：面板关闭发送 e2e 消息，活动点 16×16 + Status/边缘/工作区三处提示点同时显示；点击活动点打开 Status 并隐藏提示点；流式期间 `Ctrl/Cmd + 反引号` 在 `S.busy=true` 时仍可切回 Chat；流结束后 `S.busy=false`、活动点隐藏、Activity 回 Idle、事件历史保留（2 条）；新建会话后事件历史清零。
- 移动端 375：抽屉打开 Status，面板 x=75..375，无横向溢出，无 `#composerStatusBar`。
- 运行时无未捕获异常、无预期外 `console.error`。

### 8.3 受限注记

- **R6-6**：本地开发环境 RAG/MEM 服务未配置（Gateway 返回 503），本次真实发送观测到的活动状态为错误级 RAG 检索失败提示 + 流正常完成（`S.busy` 翻转、messages=2、Activity 回到 Idle）；真实模型长流中的 `tool_progress`/RAG done/goal 状态仍未在本轮观测到。
- **R6-7**：新建但未发送消息的空会话不出现在 `/api/sessions` 与会话侧栏中；带消息的 2 个 e2e 会话已通过界面删除并确认会话数回到 14。
