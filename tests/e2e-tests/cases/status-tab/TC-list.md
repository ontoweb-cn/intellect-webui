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

## 自动化回归（非 UI 用例）

- `tests/test_status_bar_d03.py`：18 passed（后端字段契约、偏好 API、HTML/CSS/hook/i18n wiring、Node VM harness：行渲染/opt-in/空态、context_detail、git_branch 可见性门控、增量节点复用、活动状态 seq 竞态/事件上限/圆点与页签点、workspace 三态 Tab）。
- 相关前端回归批次：145 passed, 2 skipped（含 `test_mobile_layout.py`、`test_issue2655_frontend.py`、`test_regressions.py`、`test_run_journal_frontend_static.py`、`test_issue2518_new_session_inflight.py`、`test_goal_command_webui.py`）。
- `node --check`：`status-bar.js` / `workspace.js` / `ui.js` / `messages.js` / `boot.js` / `i18n.js` 全通过。
