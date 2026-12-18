# TC-R6F-03 记忆状态提示（R6-02 真实浏览器走查）

- 截图目录：`tests/e2e-tests/results/r6-followup/`
- 前置依赖：主 WebUI 9119（remote agent backend）+ 网关 8642 + 本地 Qwen 模型；夹具成员 `e2e-r6f-alpha`。
- 隔离声明：R3/R5——使用 `e2e-r6f-alpha` 新建 `e2e` 测试会话，结束后删除会话与成员。
- 原生弹窗约定：无；主题通过页面函数 `_pickTheme`（等价设置面板点击）切换，移动端用 CDP 设备指标模拟 390×844。
- R6 现状口径：提示原因由 remote 后端固定为 `backend_external`；`S.session.memory_status.reason` 诊断字段在快照中为空，不影响页面文案映射验证。

| 目的 | 验证 `memory_status` 事件驱动提示条在亮/暗/移动端的可见性与文案 |
|---|---|
| 优先级 | P1 |
| 夹具/脚本 | `fixtures/r6-followup/r6f_memory_cdp.py` |

| # | 操作（真实 Chrome UI） | 预期结果 | 截图 |
|---|---|---|---|
| 1 | 登录 `e2e-r6f-alpha`，新建会话，模型选 Qwen，发送「请只回复：ok」 | 首轮返回前 SSE 发出 `memory_status`，`#memoryStatusHint` 显示且 `hidden=false` | — |
| 2 | 切暗色主题 | 提示条可见、文案 `Memory is managed by the external agent backend and is not verified by this WebUI.`、无遮挡 | `TC-R6F-03-01-memory-hint-dark.png` |
| 3 | 切亮色主题 | 同上，字号 12px，颜色/边框可读 | `TC-R6F-03-02-memory-hint-light.png` |
| 4 | 切移动端 390×844@2x | 提示条宽度 390、高 47.59、无横向溢出，文字完整换行 | `TC-R6F-03-03-memory-hint-mobile.png` |
