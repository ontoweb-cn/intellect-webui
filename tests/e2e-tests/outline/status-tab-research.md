# 调研：WebUI 状态显示治理 + Workspace Status Tab（2026-12-24）

## 目标

将输入框 footer 的 D-03 常驻指标栏 `#composerStatusBar` 与可变长瞬时状态 `#composerStatus`
迁入右侧 Workspace 面板新页签 `Status`，消除 footer 横向挤压；字段偏好只过滤 Status 面板，
不隐藏既有输入框控件；面板关闭时不自动弹出，用固定小圆点/页签点提示。

## 方案依据

- 详细方案：`/Users/simon/workspace/intellect-team/docs/plans/2026-12-24-webui-workspace-status-tab-plan.md`（v1.4，§6 推荐决策、§7 评审修复、§8 P1/P2 收尾）。
- 代码基线：`intellect-webui` `main` @ `00e18fa`，本功能分支 `feat/webui-workspace-status-tab`（功能提交 `acb79e9` 已推送；后续收尾改动在工作区）。

## 前端组件/文件定位

| 文件 | 职责 |
|------|------|
| `static/index.html` | composer `.composer-right`（移除 `#composerStatusBar`，`#composerStatus` 改 sr-only live region，新增 `#composerActivityDot`）；`.workspace-panel-tabs` 新增 `#workspaceStatusTab`；新增 `#workspaceStatusPanel`（Activity + Session metrics + Configure fields，带 aria-label）；边缘展开按钮与输入框工作区按钮新增提示点 `#workspacePanelEdgeDot` / `#composerWorkspaceDot` |
| `static/workspace.js` | `WORKSPACE_PANEL_TABS=['files','artifacts','status']` 三态状态机；`switchWorkspacePanelTab` 更新 aria/hidden/dataset 并调用 `_onWorkspaceStatusTabShown/Hidden`；新增 `openWorkspaceStatusTab()`；`_initWorkspacePanelTabKeyboard()` 支持左右键/Home/End 切换并聚焦 |
| `static/status-bar.js` | D-03 字段契约/偏好 API 不变；渲染目标改为 `#workspaceStatusRows` 垂直行（节点复用增量更新）；`_statusBarWorkspaceVisible()` 结合状态标记与 `_statusBarPanelRendered()` 真实渲染可见性（computed display/visibility + fixed 抽屉 mobile-open）门控 duration 计时器与 git_branch 请求；活动状态 `_setComposerActivity`、事件历史、`_renderWorkspaceActivity`、`_syncActivityHintDot()`；`_resetStatusBarSessionState()` 清空活动与事件并递增 seq；防抖 resize 重同步；移除 `_statusBarApplySlotVisibility` 隐藏 composer 控件逻辑 |
| `static/ui.js` | `setComposerStatus(t, opts)` 薄包装委托 `window._setComposerActivity`；保留 fallback；新增 ResizeObserver `_initComposerDropdownResizeObserver()` / `_repositionOpenComposerDropdowns()` 重定位已打开下拉 |
| `static/messages.js` | RAG 临时状态改用 `{ttl}` seq 守卫；warning/error 传 level/toast；移除裸 `setTimeout(()=>setComposerStatus(''),...)` |
| `static/boot.js` | `_setWorkspacePanelMode` 结束时调用 `_onWorkspacePanelVisibilityChange()` 同步计时器/指示点；`Ctrl/Cmd + 反引号` 面板切换移除 `!S.busy` 限制（P2 门禁解耦） |
| `static/style.css` | Status 面板/行/指示点/事件样式；`rightpanel[data-active-tab="status"]` 显隐；移除 `.composer-statusbar*`/`.composer-status-slot-hidden`/`.status-bar-explicit`/`.ctx-detail-off`；新增 `.composer-activity-dot` 与 `.workspace-activity-hint-dot` 系列提示点样式 |
| `static/i18n.js` | 12 个 locale 全量覆盖 32 个状态栏/Status key 与设置说明本地化；`applyLocaleToDOM()` 末尾调用 `window._renderWorkspaceActivity()` 刷新动态活动/空闲文本 |
| `tests/test_status_bar_d03.py` | 后端契约保持不变；更新 HTML/CSS wiring、hook wiring、i18n 12 locale parity 断言；Node VM harness 覆盖 Status rows/真实可见性门控/增量更新/活动状态 seq 竞态/会话重置/三处提示点/三态 Tab 与键盘导航/ResizeObserver wiring |

## 数据流

```text
SSE metering/usage ──► _recordStatusBarMetering ──► _scheduleStatusBarRender
SSE tool_progress / retrieval / goal / warning / error / reconnect
        └─► setComposerStatus(text, opts) ──► _setComposerActivity
                ├─ Status Tab Activity（文本/指示点/meta/最近 5 条事件）
                ├─ #composerActivityDot（16×16 固定指示点，可点击进 Status Tab）
                ├─ #composerStatus（sr-only role=status aria-live=polite）
                ├─ #workspaceStatusDot（Status 页签不可见时提示）
                ├─ #workspacePanelEdgeDot（面板关闭时边缘展开按钮提示）
                └─ #composerWorkspaceDot（面板关闭时输入框工作区按钮提示）

面板开关/页面可见性切换/resize → _onWorkspacePanelVisibilityChange()
        ├─ _statusBarWorkspaceVisible() = 状态标记 + 真实渲染可见性（computed display/position）
        ├─ 启停 duration 计时器 / 触发 git_branch 懒请求
        └─ _renderWorkspaceActivity() 同步三处提示点

composer 容器尺寸变化 → ResizeObserver → _repositionOpenComposerDropdowns()
```

## 真实运行库确认

- 浏览器验收使用隔离临时服：`server.py`，端口 28999，`INTELLECT_HOME`/`STATE_DIR` 指向
  `/tmp/intellect-status-tab-e2e/*`；静态资源直接从本仓库 `static/` 提供，served `status-bar.js` 反向确认包含新逻辑（`_statusBarWorkspaceVisible`/`_setComposerActivity`）。
- 前端自动化：无头 Chrome（CDP，Node 24 内置 WebSocket），真实鼠标/键盘事件驱动。
