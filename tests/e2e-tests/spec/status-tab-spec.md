# Spec：WebUI 状态显示治理 + Workspace Status Tab（九步批准门产物，2026-12-24）

## 范围与依据

- 依据方案：`intellect-team/docs/plans/2026-12-24-webui-workspace-status-tab-plan.md` v1.4，
  按 §6 推荐决策实施：Q1 基于 `main` 新建 `feat/webui-workspace-status-tab`；Q2 完整瞬时文本迁入 Status Activity，composer 仅固定指示点 + sr-only live region + 错误/警告 toast；Q3 字段偏好只过滤 Status 面板不隐藏 composer 控件；Q4 不自动弹面板，点按圆点/页签点提示。
- 实施方式：本次按推荐意见直接落地（用户指令「按九步交付技能基于推荐意见开始实施」= 预授权连续执行），并在代码评审与后续 P1/P2 迭代中补齐 §7 修复项与收尾项。

## 缺陷/需求清单

| # | 级别 | 项 | 处理 | 取舍 |
|---|------|----|------|------|
| F-1 | 需求 | composer footer 被 `#composerStatusBar`/`#composerStatus` 占据，挤压控件 | 移除 statusbar；瞬时状态改固定 16×16 圆点 + sr-only live region；完整状态进 Status Activity | 固定指示点运行期带来固定 24px 占位差，但左侧控件与发送按钮坐标不变（E2E 实测） |
| F-2 | 需求 | 缺少 Status 面板承接指标/活动 | Workspace 新增 Status 页签（三态 Tab 状态机）；指标行按字段顺序增量渲染；Activity 显示当前状态+事件历史 | 事件历史限 5 条、错误/警告保留色标 |
| F-3 | 缺陷预防 | D-03 `_statusBarApplySlotVisibility` 隐藏 composer 模型/上下文/后台/队列控件 | 删除该逻辑及 `.composer-status-slot-hidden`/`.ctx-detail-off` CSS；偏好只过滤 Status 行 | 与 D-03 原设计稿 delegated 隐藏描述不同，按 Q3 推荐以交互可达性优先 |
| F-4 | 缺陷预防 | 状态清除定时器竞态（旧 setTimeout 清掉新状态） | `_setComposerActivity` 内置 seq 守卫 + `{ttl}` 选项；`messages.js` RAG/fallback 裸定时器全部迁移 | 保留 `clearComposerStatusIfSeq` 兼容接口 |
| F-5 | 缺陷预防 | 面板/页签不可见时 duration 计时器与 git_branch 请求空转 | `_statusBarWorkspaceVisible()` 三条件门控；`_onWorkspacePanelVisibilityChange` 在面板开关时同步；重开时一次刷新 | git_branch 仅可见时请求并保留 60s 缓存 |
| F-6 | 需求 | 面板默认关闭时状态不可达 | composer 固定点可点击直达 Status；Status 页签字旁未读/运行/错误色点；不自动弹面板 | 移动端抽屉同源可用 |
| R-1 | major（评审） | 可见性门控只看 JS 状态标记，CSS 隐藏/移动抽屉未 `mobile-open` 时误判可见 | 新增 `_statusBarPanelRendered()` 检查真实渲染态；新增防抖 `resize` 同步 | 修复后隐藏态计时器/请求停止，未读点正常提示 |
| R-2 | minor（评审） | 会话切换未清活动事件历史，上一会话错误文本残留 | `_resetStatusBarSessionState()` 清空活动与事件历史并递增 `seq`，旧 TTL 定时器失效 | 会话活动状态完全隔离，重渲染恢复 Idle |
| R-3 | minor（评审） | 动态活动文本挂静态 `data-i18n`，切换语言被覆盖为 Idle | 移除该节点 `data-i18n`；`applyLocaleToDOM()` 末尾调用 `window._renderWorkspaceActivity()` 刷新文本 | 运行中文本不被覆盖，空闲标签随语言更新 |
| P1-4 | 收尾 | composer 下拉在容器宽度变化时错位 | `ui.js` 新增 ResizeObserver 监听 `.composer-footer`/`.composer-left`/`.rightpanel` 并重定位已打开下拉 | rAF 合并，覆盖 6 类 composer 下拉 |
| P1-2 | 收尾 | 面板关闭时仅有输入框/页签提示 | 增加边缘按钮提示点与移动端工作区按钮提示点，统一由 `_syncActivityHintDot()` 同步 | 三处提示入口状态一致 |
| P1-6 | 收尾 | 4+1 个 locale 缺状态栏/Status 文案 | `it`/`de`/`zh-Hant`/`pt`/`fr` 补齐全部 32 key 并本地化设置说明 | parity 断言提升到 12 locale |
| P2-1 | 收尾 | 纯 UI 面板切换被 `S.busy` 阻断 | `Ctrl/Cmd + 反引号` 移除 `!S.busy`；其余会话写操作/发送路由/刷新守卫保持保护 | 与 `Cmd/Ctrl+K` 保持一致 |
| P2-2/3 | 收尾 | 页签无键盘导航、配置入口缺 aria-label | `workspace.js` 支持左右键/Home/End 切换并聚焦；`Configure fields` 增加 `aria-label` 与 i18n 属性 | 原生按钮保持可聚焦 |
| P2-4 | 决策 | 是否持久化 workspace active tab | 不持久化，仍默认 `Files` | 保持既有首次打开/刷新行为 |

新发现产品缺陷：无（首轮浏览器 E2E 28/28 PASS；评审 3 项与 P1/P2 收尾项通过 Node VM harness、静态契约与回归测试验证）。

## 受限注记（R6）

- **R6-1**：临时验收服未配置远程 Agent（`INTELLECT_REMOTE_AGENT_URL`），发送消息走重连/错误路径；实测覆盖 info（`Reconnecting…`）+ error 事件历史 + 自动清理，未覆盖真实模型 `tool_progress`/RAG done/goal 长流；对应渲染与 seq 守卫由 Node harness 覆盖。
- **R6-2**：768px 视口命中既有 `@media(max-width:900px){.rightpanel{display:none}}`，整个右侧面板（含 Files/Artifacts/Status）不可达，属既有 tablet 规则；**已决策维持该规则不变**，Status 抽屉在 ≤640px 正常工作，桌面 ≥901px 正常，见报告遗留建议与方案 §8。
- **R6-3**：临时验收服无 provider 配置，每次 reload 会重新出现首次引导（onboarding）；验收脚本通过真实点击 “Skip setup” 跳过，属环境现象。
- **R6-4**：无头 Chrome 下页面隐藏/离线恢复时 boot 偶发未完成（服务无异常），验收脚本加入 reload 重试后稳定通过；不涉及功能代码。

## 验收口径

- `tests/test_status_bar_d03.py` 20 passed（含评审修复与 P1/P2 收尾断言）；相关回归批次 180 passed, 2 skipped；6 个改动 JS `node --check` 通过。
- 浏览器 E2E 28/28 PASS（`results/status-tab/summary.json` + 7 张截图）：Status Tab 显隐、sr-only、Duration 可见性门控、宽度矩阵 1440/1024/768/375、活动点/页签点/点击直达、事件历史、字段偏好与 Q3 不隐藏控件、无未捕获异常/console.error（首轮验收截图归档；新增 R-1~R-3 与 P1/P2 行为由自动化 harness 与静态契约覆盖，未重新截图）。

## 报告与归档路径

- 报告：`tests/e2e-tests/reports/REPORT-status-tab-2026-12-24.md`
- 截图/结果：`tests/e2e-tests/results/status-tab/`
- 调研/手册/用例：`outline/status-tab-research.md`、`docs/status-tab-manual.md`、`cases/status-tab/TC-list.md`
