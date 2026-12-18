# TC-BATCHA-ISO1：ISO-1 并发 profile 作用域构造

- 截图/日志目录：`tests/e2e-tests/results/hermes-batch-a/`
- 测试文件：`tests/test_hermes_batch_a_iso1_profile_scope.py`
- 前置：`.venv/bin/python -m pytest`；无需真实 LLM
- 隔离声明（R3/R5）：临时目录 `tmp_path/profiles/e2e-*`；不写生产目录；monkeypatch 恢复 `sys.modules`
- 原生弹窗约定：无（无浏览器文件/对话框操作）
- R6 现状口径：取证为真实 Python 进程 + 真实模块；并发线程用 barrier 构造重叠窗口

| 用例 | 目的 | 步骤（操作） | 预期结果 | 优先级 | 手册 |
|---|---|---|---|---|---|
| TC-BATCHA-101 | 并发 run context-local home 隔离 | 两线程各自 `begin_profile_run_scope(home_a/home_b)`，barrier 同步后分别读取 WebUI/toolkit `get_intellect_home()`，退出作用域后再读取全局 | 线程内解析各自 home；结束后恢复基线 | P0 | §1.1 |
| TC-BATCHA-102 | 作用域不改写 `os.environ` | 进入作用域前后比较 `os.environ['INTELLECT_HOME']` | 前后一致 | P0 | §1.1 |
| TC-BATCHA-103 | 技能模块全局变量恢复 | 注入假 `tools.skills_tool` 模块（哨兵 `INTELLECT_HOME/SKILLS_DIR`），进入/退出作用域 | 作用域内指向 profile home；退出后恢复哨兵 | P0 | §1.1/§1.3 |
| TC-BATCHA-104 | 记忆 scope 不一致失败关闭 | 构造 provider.profile_home 与预期不一致的假 Agent，调用 `evaluate_memory_status` | `enabled=False`、`reason=scope_mismatch`、`_memory_manager=None`、字段白名单、无路径回显 | P0 | §1.3 |
| TC-BATCHA-105 | 正常/跳过记忆状态码 | 匹配 home + 未跳过 → 期望 `{enabled:true,reason:ok}`；`skip_memory=True` → `{enabled:false,reason:skip_memory}` | 完全相等 | P1 | §2.1 |
| TC-BATCHA-106 | streaming 接入静态门禁 | 读取 `api/streaming.py` 与 `api/profile_scope.py` 源码 | streaming 含 `begin_profile_run_scope(`、`end_profile_run_scope(`、`evaluate_memory_status(`；profile_scope 含 `restore_skill_home_modules(` | P0 | §1.1 |

> 回归修订日期：2026-12-17（实现将 skill 恢复封装在 `end_profile_run_scope` 内，修订 TC-106 断言到 profile_scope 源码）
