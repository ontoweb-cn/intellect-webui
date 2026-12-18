# TC-BE 批次 B–E 用例集（汇总）

> 说明：本批次以单元/接口/静态契约自动化用例承载，pytest 文件即用例实现；下表列出用户级验收断言与对应用例 ID。
> 截图目录：`tests/e2e-tests/results/hermes-batches-b-e/`（本批次无真实浏览器截图，见 R6-01）。
> 隔离：tmp_path + monkeypatch + 内存假对象，无共享数据写入。

| 用例 ID | 目的 | 步骤（自动化等价） | 预期结果 | 关联手册章节 |
|---|---|---|---|---|
| TC-B-CHAT-001 | 同幂等键重放不重复执行 | 两次 `begin` 同 key/同指纹，首次 complete | 第二次返回 Replay + 原 stream_id | §2.1 |
| TC-B-CHAT-002 | 同 key 不同内容冲突 | 同 key 改 message | 409 `idempotency_conflict` | §2.1 |
| TC-B-CHAT-003 | 并发同 key 单飞等待 | 线程持有 claim，第二请求阻塞等待后重放 | 仅一次 Claim，等待方得到 Replay | §2.1 |
| TC-B-CHAT-004 | 在途等待超时 | wait_seconds=0.05 不完成 | 409 `idempotency_in_flight` + Retry-After | §2.1 |
| TC-B-CHAT-005 | 非法 key / 超大载荷 / 容量上限 | 空/空格/超长/分号；>1MiB；在途填满 | 400/400/429，不误淘汰在途项 | §2.1 |
| TC-B-SEARCH-001 | 全历史子串命中索引 | 第 8 条消息命中、depth=3 | `match_message_idx=7` 且预览脱敏 | §2.2 |
| TC-B-SEARCH-002 | FTS 命中索引与跳转 | FTS 返回 message id | 结果带 `match_message_idx`，前端加载后跳转高亮 | §2.2 |
| TC-B-SEARCH-003 | 过期 query 守卫 | 源码契约检查 | 当前搜索框与跳转 query 不一致时不跳转 | §2.2 |
| TC-B-OPS-001 | 排空期拒绝新 run | begin_draining 后 POST 受控路径 | 503 `shutting_down` | §2.3 |
| TC-B-OPS-002 | 有界排空与持久化 | 模拟 active run 延迟清除 / 超时残留 | 等待结束返回报告；超时调用中断修复并写 journal | §2.3 |
| TC-B-OPS-003 | 自更新 force drain | 活跃流+未带 drain / 带 drain | 前者拒绝；后者排空+审计日志+返回 drain_report | §2.3 |
| TC-C-CSP-001 | 默认拒绝远程 https 图片 | 清空 env 构建 CSP | 仅 `'self' data: blob:` | §3.1 |
| TC-C-CSP-002 | 白名单注入拦截 | `; script-src *` 等非法条目 | 整值忽略并告警 | §3.1 |
| TC-C-CSP-003 | 回滚开关 | `INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS=1` | 恢复 `https:` | §3.1 |
| TC-C-PASSKEY-001 | 伪造转发头 | 非可信 peer + XFP=https | origin 仍为 http | §3.2 |
| TC-C-PASSKEY-002 | 可信代理与 allowlist | 可信 peer + XFH/XFP；配置 RPID/Origins | 正确采信；越界 403；RPID 不匹配 400 | §3.2 |
| TC-C-PASSKEY-003 | 畸形载荷 | None/str/list/坏 base64/超大串 | PasskeyError status=400（注册）/401（登录） | §3.2 |
| TC-C-JOURNAL-001 | after_seq 增量读取 | 写 6 条读 after_seq=3；追加后读 after_seq=6 | 仅返回增量；偏移索引单调 | §3.3 |
| TC-C-JOURNAL-002 | 半行写入容忍 | 追加未换行 JSON | 不返回半行；补全后可读 | §3.3 |
| TC-C-JOURNAL-003 | 保留归档与活跃保护 | TTL/数量/字节阈值 + 活动/未终态 journal | 仅归档终态非活跃；_archive 留档 | §3.3 |
| TC-C-SIDEBAR-001 | 无变化零重建 | 断言签名检查先于 `innerHTML=''` | 相同签名直接 return | §3.4 |
| TC-C-SIDEBAR-002 | 空闲轮询退避 | 递归定时器 + 空闲计数 + 隐藏跳过 | 最大 5 分钟、命中变化归零 | §3.4 |
| TC-D-INS-001 | 自定义日期区间 | start=2026-05-01&end=2026-05-03 | 3 天闭区间，范围外排除 | §4.1 |
| TC-D-INS-002 | 非法区间回退 | 单边/逆序/超 10 年 | 回退 days 模式 | §4.1 |
| TC-D-INS-003 | 成员作用域 + 缓存口径 | 两成员条目 + cache 字段 | 仅 m1 统计；prompt=input+cache_read+cache_write | §4.1 |
| TC-D-QUOTA-001 | 头解析与隔离 | OpenAI/Anthropic 头、负值/超界、换凭据 | 有效窗口解析；非法忽略；跨凭据/profile 不串 | §4.2 |
| TC-D-QUOTA-002 | 配额接口与展示 | 未捕获→unsupported；捕获后→available/exhausted | 返回 rate_limits 且前端渲染 hover 明细 | §4.2 |
| TC-D-PROJ-001 | 绑定校验与越权 | 非法路径/模型/档位/超 32 项；非本 profile 项目 | 400/404；合法字段归一保存 | §4.3 |
| TC-D-PROJ-002 | 新会话预填 | session/new 缺省 workspace/model + 项目档位 | 回填项目绑定并设置推理档位 | §4.3 |
| TC-D-MEM-001 | 技能统计缓存 | 首次/二次调用；切换 profile；过期并发 | 首次后命中缓存；切换隔离；过期立即旧值+单飞后台刷新 | §4.4 |
| TC-D-MOD-001 | 缓存键与 fail-closed | 旋转凭据/换成员/profile 异常 | 键变化重取；异常跳过缓存 | §4.5 |
| TC-D-MOD-002 | SSRF 防护 | metadata/loopback/非 http/userinfo/3xx | 拒绝 metadata 与重定向；私有地址可控 | §4.5 |
| TC-D-UX-001 | 无障碍与移动端 | 静态契约 + 语法检查 | live region/inert/焦点归还/中键新标签/相机/44px | §4.6 |
| TC-D-UX-002 | 聊天 Todos 托盘 | localStorage '1'/'0' + 侧栏入口隐藏 | 启用显示托盘并隐藏侧栏入口，禁用恢复 | §4.6 |
| TC-E-KAN-001 | Review 列与状态机 | ready→review；review 重复/运行中/claimed/done→review；review→done | 合法流转带 review_requested 事件；其余拒绝 | §5.1 |
| TC-E-OPS2-001 | 通道对账与 watchdog | 取消幂等、迟到 done、阈值开关、长工具宽限 | 取消终态不可覆盖；默认关闭；宽限生效 | §5.2 |
| TC-E-DOCK-001 | 镜像依赖 fail-closed | 源码检查 docker_init | 缺 marker 时 error_exit（除非显式开关） | §5.3 |

> 回归修订日期：2026-12-17 初版创建，与实现同步。
