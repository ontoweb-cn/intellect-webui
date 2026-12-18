# TC-BATCHA-ISO2：ISO-2 记忆状态可观测与跨 profile 写入拒绝

- 截图/日志目录：`tests/e2e-tests/results/hermes-batch-a/`
- 测试文件：`tests/test_hermes_batch_a_iso2_boundary.py`
- 前置：pytest 自动启动独立 test server（`INTELLECT_WEBUI_TEST_STATE_DIR` 隔离）
- 隔离声明（R3/R5）：profile 名 `e2e-batcha-{a,b,scope,other}`，写入文件位于测试状态目录 `profiles/e2e-batcha-*`，用例 finally `shutil.rmtree`
- 原生弹窗约定：无
- R6 现状口径：真实 HTTP 请求（urllib）；前端提示为静态资源契约检查（浏览器实拍见报告 R6 注记）

| 用例 | 目的 | 步骤（操作） | 预期结果 | 优先级 | 手册 |
|---|---|---|---|---|---|
| TC-BATCHA-201 | Session 字段与 compact 载荷 | 构造 `Session`，设置 `memory_status={'enabled':False,'reason':'scope_mismatch'}`，调用 `compact(include_runtime=True)` | 对象有字段；payload 含同值 `memory_status` | P0 | §2.1 |
| TC-BATCHA-202 | 元数据持久化与 SSE 事件 | 静态检查 `models.py` 元数据字段与 `streaming.py` 发出 `memory_status` 事件 | 字段与 `put('memory_status', ...)` 存在 | P0 | §2.1 |
| TC-BATCHA-203 | 前端提示资源契约 | 检查 `static/index.html`、`static/messages.js`、`static/i18n.js` | 存在 `id="memoryStatusHint"`、`memory_status` 监听、`memory_status_disabled` 文案键 | P0 | §2.1 |
| TC-BATCHA-204 | 跨 profile 写入 403（记忆/技能/MCP/凭据） | Cookie profile=A，对 4 类写入端点显式传 `profile=B` | 全部 403；响应无路径/密钥；B 的 MEMORY.md 未生成 | P0 | §2.2 |
| TC-BATCHA-205 | 当前 profile 正常写入隔离 | Cookie profile=A，无 `profile` 字段写入记忆 | 200；仅 A 的 `profiles/A/memories/MEMORY.md` 含标记，B 不存在 | P0 | §2.2 |
| TC-BATCHA-206 | 错误脱敏出口 | 调用 `api.helpers._redact_text` 传入 sk-/Bearer 形状 | 密钥被替换 | P1 | §2.2/§2.3 |
| TC-BATCHA-207 | profile 切换模型缓存失效（回归） | 静态检查 `/api/profile/active` 处理块 | 含 `invalidate_models_cache()` | P1 | §2.3 |
