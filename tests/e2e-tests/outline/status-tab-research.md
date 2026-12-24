# 调研：WebUI 状态显示治理 + Workspace Status Tab（2026-12-24）

## 目标

将输入框 footer 的 D-03 常驻指标栏 `#composerStatusBar` 与可变长瞬时状态 `#composerStatus`
迁入右侧 Workspace 面板新页签 `Status`，消除 footer 横向挤压；字段偏好只过滤 Status 面板，
不隐藏既有输入框控件；面板关闭时不自动弹出，用固定小圆点/页签点提示。

## 方案依据

- 详细方案：`/Users/simon/workspace/intellect-team/docs/plans/2026-12-24-webui-workspace-status-tab-plan.md`（v1.2，§6 推荐决策）。
- 代码基线：`intellect-webui` `main` @ `00e18fa`，本功能分支 `feat/webui-workspace-status-tab`。

## 前端组件/文件定位

| 文件 | 职责 |
|------|------|
| `static/index.html` | composer `.composer-right`（移除 `#composerStatusBar`，`#composerStatus` 改 sr-only live region，新增 `#composerActivityDot`）；`.workspace-panel-tabs` 新增 `#workspaceStatusTab`；新增 `#workspaceStatusPanel`（Activity + Session metrics + Configure fields） |
| `static/workspace.js` | `WORKSPACE_PANEL_TABS=['files','artifacts','status']` 三态状态机；`switchWorkspacePanelTab` 更新 aria/hidden/dataset 并调用 `_onWorkspaceStatusTabShown/Hidden`；新增 `openWorkspaceStatusTab()` |
| `static/status-bar.js` | D-03 字段契约/偏好 API 不变；渲染目标改为 `#workspaceStatusRows` 垂直行（节点复用增量更新）；`_statusBarWorkspaceVisible()` 三条件门控 duration 计时器与 git_branch 请求；活动状态 `_setComposerActivity`、事件历史、`_renderWorkspaceActivity`；移除 `_statusBarApplySlotVisibility` 隐藏 composer 控件逻辑 |
| `static/ui.js` | `setComposerStatus(t, opts)` 薄包装委托 `window._setComposerActivity`；保留 fallback |
| `static/messages.js` | RAG 临时状态改用 `{ttl}` seq 守卫；warning/error 传 level/toast；移除裸 `setTimeout(()=>setComposerStatus(''),...)` |
| `static/boot.js` | `_setWorkspacePanelMode` 结束时调用 `_onWorkspacePanelVisibilityChange()` 同步计时器/指示点 |
| `static/style.css` | Status 面板/行/指示点/事件样式；`rightpanel[data-active-tab="status"]` 显隐；移除 `.composer-statusbar*`/`.composer-status-slot-hidden`/`.status-bar-explicit`/`.ctx-detail-off`；新增 `.composer-activity-dot` |
| `static/i18n.js` | 7 个含状态栏 key 的 locale 新增 `workspace_tab_status` 等 7 个 key；更新 `settings_desc_status_bar_fields` 文案（zh 本地化，其余英文回退） |
| `tests/test_status_bar_d03.py` | 后端契约保持不变；更新 HTML/CSS wiring、hook wiring、i18n 断言；重写 Node VM harness（Status rows/可见性门控/增量更新/活动状态 seq 竞态/三态 Tab） |

## 数据流

```text
SSE metering/usage ──► _recordStatusBarMetering ──► _scheduleStatusBarRender
SSE tool_progress / retrieval / goal / warning / error / reconnect
        └─► setComposerStatus(text, opts) ──► _setComposerActivity
                ├─ Status Tab Activity（文本/指示点/meta/最近 5 条事件）
                ├─ #composerActivityDot（16×16 固定指示点，可点击进 Status Tab）
                ├─ #composerStatus（sr-only role=status aria-live=polite）
                └─ #workspaceStatusDot（Status 页签不可见时提示）
```

## 真实运行库确认

- 浏览器验收使用隔离临时服：`server.py`，端口 28999，`INTELLECT_HOME`/`STATE_DIR` 指向
  `/tmp/intellect-status-tab-e2e/*`；静态资源直接从本仓库 `static/` 提供，served `status-bar.js` 反向确认包含新逻辑（`_statusBarWorkspaceVisible`/`_setComposerActivity`）。
- 前端自动化：无头 Chrome（CDP，Node 24 内置 WebSocket），真实鼠标/键盘事件驱动。
