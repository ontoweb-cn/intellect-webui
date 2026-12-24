# TC-status-tab 用例（九步步骤 4；基线与回归共用）

组声明：截图目录 `results/status-tab/`；前置=隔离临时 WebUI（`server.py`，端口 28999，
`INTELLECT_HOME=/tmp/intellect-status-tab-e2e/home`）；隔离 R3/R5（临时状态目录，不触碰真实库）；
原生弹窗路径：无；R6 现状口径见 `spec/status-tab-spec.md` 与报告受限注记。

用例执行结果：28/28 自动化断言 PASS（无头 Chrome 真实鼠标/键盘；见 `results/status-tab/summary.json`）。

## TC-ST-1 Status 页签与布局（桌面 1440）

| # | 操作（UI） | 预期 | 截图 |
|---|-----------|------|------|
| 1 | 新建会话；点右侧边缘按钮打开 Workspace；点 Status 页签 | Status 激活，Files 内容隐藏，Activity=Idle，指标行显示 Model/Duration，无 `#composerStatusBar` | 01-status-tab-1440.png |
| 2 | 检查输入框 footer 与读屏节点 | 无 `#composerStatusBar`；`#composerStatus` 为 `role=status aria-live=polite` sr-only（约 1×1px）；空闲时活动点隐藏 | — |
| 3 | 观察 Duration 2 秒 | 可见时每秒更新（00:00→00:03） | — |
| 4 | 点面板关闭按钮；等待 2 秒；再点边缘按钮打开 | 关闭期间 Duration 不变（计时器停止，`_statusBar.workspaceVisible()=false`）；重开立即刷新且保持 Status 页签 | — |

## TC-ST-2 宽度矩阵

| # | 操作 | 预期 | 截图 |
|---|------|------|------|
| 1 | 1440×900 打开面板 Status | 面板 300px 贴右，文档无横向溢出，Status 可见，Tab 未截断 | 01-status-tab-1440.png |
| 2 | 1024×900 打开面板 Status | 面板 x=724..1024，无溢出，Status 可见 | 02-status-tab-1024.png |
| 3 | 768×900 | 既有 `@media(max-width:900px)` 隐藏 rightpanel（R6-2）；composer footer 无 `#composerStatusBar`、无文档溢出，Status DOM 仍存在 | 02-status-tab-768.png |
| 4 | 375×812 | 点 composer 工作区按钮打开抽屉，点 Status 页签；抽屉 x=75..375，Status 可见，无横向溢出 | 06-status-tab-mobile-375.png |

## TC-ST-3 活动状态与入口联动（桌面 1440，面板关闭）

| # | 操作 | 预期 | 截图 |
|---|------|------|------|
| 1 | 新建会话，关闭面板，输入文字点发送（隔离环境无远程 Agent，进入重连/错误路径） | 输入框出现 16×16 活动圆点；Files 页签旁未读圆点出现；左侧模型 chip x 与发送按钮 x 不变（仅右侧固定 24px 占位差） | — |
| 2 | 点击活动圆点 | 面板打开并切到 Status 页签；Activity 显示 `Reconnecting…` + Updated 时间 + 事件历史（含错误行）；页签未读圆点消失 | 03-status-activity.png |
| 3 | 等待流结束 | `S.busy=false` 后活动圆点自动隐藏，Activity 回到 Idle | — |

## TC-ST-4 字段偏好与设置入口（Q3）

| # | 操作 | 预期 | 截图 |
|---|------|------|------|
| 1 | Status 页签点 `Configure fields` | 打开 Settings → Appearance，状态字段 chips 可见（11 项，model/duration 等为开） | 04-settings-appearance.png |
| 2 | 点 model chip 关闭，等待保存 | aria-checked true→false，无保存失败 toast（POST /api/user/profile/preferences 成功） | — |
| 3 | 切回 Chat | 输入框模型 chip 仍可见；ctx/bgBadge/queuePill 无 `composer-status-slot-hidden`、无 `ctx-detail-off` | — |
| 4 | 打开面板 Status | 指标行 model 行消失，duration 仍在 | 05-status-model-filtered.png |
| 5 | 重新开启 model chip | 偏好恢复 true | — |

## TC-ST-5 评审修复与 P1/P2 收尾（自动化/静态验证）

| # | 验证项 | 预期 | 覆盖 |
|---|-----------|------|------|
| 1 | CSS `display:none`（平板隐藏）/ `visibility:hidden` / fixed 抽屉无 `mobile-open` | `_statusBarWorkspaceVisible()` 返回 false，duration 计时器停止，`git_branch` 不请求 | Node harness `test_status_bar_frontend_visibility_gating_respects_css_layout` |
| 2 | 切换/新建会话（`_resetStatusBarSessionState`） | 清空活动文本与最近事件历史，旧会话 TTL 定时器不清除新会话状态 | Node harness `test_status_bar_frontend_session_reset_clears_activity_events` |
| 3 | 活动状态存在时切换语言 | 动态文本不被静态 `data-i18n` 覆盖；`applyLocaleToDOM` 末尾重渲染当前活动/空闲文本 | 静态契约断言 + 现有活动状态测试 |
| 4 | 焦点在 Files/Artifacts/Status 页签按左右键/Home/End | 循环切换并聚焦目标页签，aria-selected 与面板显隐同步 | Node harness `test_workspace_panel_tabs_three_state_harness` |
| 5 | 面板关闭且有活动状态 | Status 页签点、边缘按钮点、输入框工作区按钮点同时显示；面板打开 Status 后全部隐藏 | Node harness 活动状态断言 |
| 6 | 输入框/右侧面板宽度变化时已打开下拉 | ResizeObserver 触发 `_repositionOpenComposerDropdowns()` 重定位 6 类下拉 | 静态 wiring 断言（`.composer-footer`/`.composer-left`/`.rightpanel`） |
| 7 | 12 个 locale 覆盖 | 32 个状态栏/Status key 每个出现在全部 12 个 locale；设置说明本地化 | `test_status_bar_i18n_keys_and_parity`（≥12） |
| 8 | 流式运行中 `Ctrl/Cmd + 反引号` | 面板切换可用（无 `!S.busy` 阻断）；会话写操作仍保持 busy 保护 | boot.js 静态断言 + S.busy 审计记录（方案 §8） |
| 9 | `Configure fields` | 具备 `aria-label` 与 `data-i18n-aria-label`，语言切换同步更新 | HTML wiring 断言 |

决策记录：workspace active tab 不持久化（默认 `Files`）；641–900px 平板维持既有隐藏右侧面板规则。

## TC-ST-6 本地开发环境端到端回归（9119，2026-12-24）

组声明：本地开发服 `http://127.0.0.1:9119`（`main` @ `bb829c5`，`agent_backend=remote`，auth 关闭）；截图目录 `results/status-tab/dev-e2e/`；
隔离：仅创建名称带 `e2e status tab check` 前缀的会话，执行后经会话操作菜单删除并确认会话数恢复 14；无原生弹窗（删除确认使用站内应用对话框）。

| # | 操作（UI） | 预期 | 结果 / 截图 |
|---|-----------|------|-------------|
| 1 | 加载 9119 首页并检测 DOM 契约 | 无 `#composerStatusBar`；活动点/sr-only live region/三页签/两处新提示点存在 | PASS（d01-initial-1440.png） |
| 2 | 新建 e2e 会话 → 打开面板 → 点 Status → 用方向键/Home/End 切页签 | Status 可见；键盘循环切页签并移动焦点；aria-selected 同步 | PASS（d02-status-tab-keyboard.png） |
| 3 | 观察 Duration；关闭面板；重开；缩窄 768 再回 1440 | 可见走秒、关闭/768 隐藏停止、恢复后继续走秒 | PASS |
| 4 | 打开模型下拉后按 `Ctrl/Cmd+B` 折叠侧栏 | 下拉保持打开且在 footer 内，footer 宽 750→862，left 重新计算 | PASS |
| 5 | 面板关闭发送 `e2e status tab check: 请只回复 OK` | 16×16 活动点 + Status/边缘/工作区三提示点显示；点击活动点打开 Status 并隐藏提示点；`S.busy=true` 时 Ctrl+` 可切回 Chat | PASS（d04-activity-running.png、d05-status-activity-stream.png） |
| 6 | 等待流结束 → 新建会话 | 活动点隐藏、Activity 回 Idle、事件历史保留 2 条；新建会话后事件历史清空 | PASS（d06-status-events-after.png） |
| 7 | 375×812 重载 → 工作区按钮打开抽屉 → 点 Status | 抽屉 x=75..375，Status 可见，无横向溢出 | PASS（d07-mobile-status.png） |
| 8 | 清理 e2e 会话 | 通过会话操作菜单 + 站内确认框删除；会话数恢复 14 | PASS（summary.json） |

R6 注记：本地 RAG/MEM 服务返回 503，真实发送观测到错误级活动状态；真实 `tool_progress`/RAG done/goal 长流仍未观测。

## 自动化回归（非 UI 用例）

- `tests/test_status_bar_d03.py`：20 passed（后端字段契约、偏好 API、HTML/CSS/hook/i18n wiring、Node VM harness：行渲染/opt-in/空态、context_detail、git_branch 与 CSS 真实可见性门控、增量节点复用、活动状态 seq 竞态/事件上限/三处提示点、会话重置清状态、workspace 三态 Tab 与键盘导航、i18n 12 locale parity）。
- 相关回归批次：180 passed, 2 skipped（含 `test_mobile_layout.py`、`test_issue2655_frontend.py`、`test_regressions.py`、`test_run_journal_frontend_static.py`、`test_issue2518_new_session_inflight.py`、`test_goal_command_webui.py` 及多语言 locale 测试）。
- `node --check`：`status-bar.js` / `workspace.js` / `ui.js` / `messages.js` / `boot.js` / `i18n.js` 全通过。
