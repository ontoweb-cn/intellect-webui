# WebUI 状态显示与 Workspace Status Tab 手册（业务口径 v1.1，2026-12-24）

## 1. 功能概述

- 输入框底部不再常驻指标栏与可变长状态文本；常驻指标迁入右侧 Workspace 面板的 **Status** 页签。
- 输入框仅在运行/异常时显示固定 16×16 状态指示点（不改变左侧控件与发送按钮位置）；完整状态进入 Status 页签 Activity 区。
- 状态字段偏好（Settings → Appearance → Chat status bar fields）只决定 Status 页签显示哪些指标，**不再隐藏**输入框的模型、上下文、后台任务、队列等既有控件。

## 2. Workspace → Status 页签

### 2.1 入口

- 右侧 Workspace 面板顶部页签：`Files` / `Artifacts` / `Status`。
- 输入框运行中点击状态指示点，会打开右侧面板并切到 `Status` 页签（无需手动找入口）。
- 面板打开但不在 Status 页签时，`Status` 页签文字旁显示状态小圆点（运行中/警告/错误色）；切到 Status 页签后小圆点消失。
- 面板关闭/不可见且有活动状态时，右侧边缘展开按钮与输入框工作区按钮也会显示同色提示点；点击任一入口打开面板后切到 Status 页签，提示点消失。
- 键盘操作：焦点在三页签按钮上时，左右方向键循环切换 `Files` ↔ `Artifacts` ↔ `Status`，`Home` / `End` 跳到首/末页签，焦点随新页签移动。

### 2.2 Activity（当前活动）

- 空闲：显示 `Idle`，不显示状态指示点。
- 运行/重连/检索/压缩等瞬时状态：显示指示点（info 脉冲、warning 橙、error 红）+ 当前状态文本 + `Updated HH:MM:SS`。
- 最近事件：保留最近 5 条状态记录（时间 + 文本），错误/警告行带对应颜色。
- 运行结束、取消、切换会话或新建会话后回到 `Idle`；临时状态（如检索完成提示）到期自动清除，且旧定时器不会覆盖更新的状态。

### 2.3 Session metrics（会话指标）

- 按固定字段顺序逐行显示已启用且有值的指标：Model、Duration、Context usage、Cache hit、Throughput、Latency、Context detail、Background tasks、Queued messages、Total tokens（opt-in）、Git branch（opt-in）。
- 无任何可用指标时显示 `No session metrics yet`。
- 页脚 `Configure fields` 直达 Settings → Appearance 的状态字段配置区（按钮带无障碍 `aria-label`，并随语言切换更新）。

### 2.4 刷新与可见性

- Duration 只在「右侧面板打开 + 当前为 Status 页签 + 页面可见」时每秒走表；面板关闭或切走时暂停，重新打开/切回时立即刷新为当前值。
- Git branch 仅在 Status 页签可见时按需请求并有 60 秒缓存；切会话清空缓存。
- 面板关闭期间的指标/活动更新仍在内存中保留，切换页签时一次性渲染最新快照。
- 面板被 CSS 隐藏（如平板断点）或移动端抽屉未打开时同样视为不可见；视口跨越断点后自动重新同步计时器、提示点与指标刷新。
- 输入框/右侧面板宽度变化（面板开关、活动点出现、侧栏折叠）时，已打开的模型、推理、工具集、Profile、工作区、知识库下拉会重新对齐到各自触发按钮。

## 3. 输入框状态指示点与提示

- 空闲：不显示（不占位）。
- 运行中/信息：金色脉冲圆点；title 与 aria-label 为当前状态文本；点击进入 Status 页签。
- 警告/错误：对应颜色圆点；错误/警告类提示同时通过 toast 弹出，避免必须打开面板才能看到。
- 面板关闭时，右侧边缘展开按钮与输入框工作区按钮同步显示运行/警告/错误提示点；三条提示入口（Status 页签点、边缘按钮点、工作区按钮点）随活动状态与面板可见性统一刷新。
- 读屏：`#composerStatus` 保持 `role="status" aria-live="polite"` 的视觉隐藏 live region，写入当前状态文本，不占布局宽度。
- 切换界面语言时，进行中的活动文本不会被静态翻译覆盖；空闲标签随语言刷新。
- 切换/新建会话时清空上一会话的活动状态与最近事件历史，旧会话的临时状态定时器不会清除新会话状态。

## 4. 字段偏好配置

- 入口：Settings → Appearance → Chat status bar fields；也可从 Status 页签 `Configure fields` 进入。
- 11 个支持字段的开关 chips；固定顺序渲染；未知字段保留存储但不显示；至少保留 1 个字段；`Reset to default` 恢复默认字段集。
- 语义（Phase 2 起）：偏好只过滤 Status 页签的指标行，输入框模型 chip / 上下文环 / 后台任务徽标 / 队列徽标始终可见可用。

## 5. 错误路径与空态

| 场景 | 用户看到 |
|------|----------|
| 无会话 / 无指标 | Activity = Idle；Session metrics 显示 `No session metrics yet` |
| 流断开/重连 | Activity 显示重连/连接丢失文本，圆点为运行色；恢复后更新或结束清空 |
| 服务端 warning / 错误 | 指示点变对应颜色 + toast + Activity 事件记录（错误保留在事件历史） |
| 偏好保存失败 | 保持上次确认状态 + toast `Could not save status bar preferences.` |
| 取消最近字段 | 阻止关闭最后一个字段并提示至少保留一个字段 |
| 右侧面板不可见（桌面关闭 / 手机抽屉未开） | 输入框状态点 + Status 页签未读点 + 边缘/工作区按钮提示点；不自动弹出面板 |

## 6. 视口与状态保留说明

- 桌面 ≥901px：右侧面板常驻可折叠，Status 页签随面板开关。
- 手机 ≤640px：右侧面板为右侧抽屉，点输入框工作区按钮打开，Status 页签可用且无横向溢出。
- 641–900px：应用既有 `@media(max-width:900px)` 规则隐藏整个右侧面板（Files/Artifacts/Status 均不可见）；经评审决定维持该既有平板布局规则不变，Status 页签可通过 ≥901px 或 ≤640px 视口访问。
- 页签选择不持久化：首次打开/刷新后仍默认 `Files`，保留既有行为；需要回到 Status 可点活动点或页签。
- 运行中的纯 UI 面板切换（Ctrl/Cmd + 反引号）不再被 `S.busy` 阻断；会修改会话/消息的操作（编辑、重生成、rewind、fork、工作区切换等）仍在流式运行期间保持禁用。
