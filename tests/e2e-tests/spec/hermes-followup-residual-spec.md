# Spec：hermes-followup-residual（上一轮残留项 2–4，2026-12-22）

> 状态：步骤 1–9 已完成（用户预先授权实施 2–4 全部项；R6B-03 因缺 SDK 保持受限）。
> 手册：`docs/hermes-followup-residual-manual.md`；调研/大纲：`tests/e2e-tests/outline/hermes-followup-residual{,-research}.md`

## 1. 缺陷/缺口清单与修复方案

| 编号 | 类型 | 描述 | 修复方案（已落地） | 涉及文件 |
|---|---|---|---|---|
| D-HFR-01 | 基线测试失效 | `test_agent_backend_config.py` 仍断言已退役 `python` 后端（3 failed） | 改为断言 `python` 回退 `remote`、found=True、跳过 agent imports | `tests/test_agent_backend_config.py` |
| D-HFR-02 | 测试配置泄漏 | `test_members_webui` 写 `members.enabled=true` 未清理；`is_auth_enabled` 60s 缓存不感知配置文件变化 → `test_user_profile` 401/403 | members 测试 autouse cleanup；user_profile 用例前固定 legacy 配置；conftest 测试服务显式播种 `members.enabled=false`；`is_auth_enabled` 缓存加入配置 `(mtime_ns,size)` 指纹 | `tests/test_members_webui.py`、`tests/test_user_profile.py`、`tests/conftest.py`、`api/auth.py` |
| D-HFR-03 | 后端验证缺口 | R6B-02 rust 后端缺二进制/未验真实对话 | 使用已构建 `intellect-agent-rust` + 本地 OpenAI 兼容 mock；新增桥接测试与真实 Chrome 冒烟（`NO_PROXY` 绕过本机代理） | `tests/rust_tests/test_rust_agent_mock_provider.py`、`tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py` |
| D-HFR-04 | W-4 遗留失效用例 | batch A（2 例）+ B–E（6 例）源码扫描/旧 Python 路径用例在 W-4 后失败 | batch A 断言改 W-4 投影契约；review-fixes reasoning_effort 计数改 >=1；issue1897/issue2965 模块级 skip 指向 W-4 边界测试 | `tests/test_hermes_batch_a_iso1_profile_scope.py`、`tests/test_hermes_batch_a_iso2_boundary.py`、`tests/test_hermes_batch_b_e_review_fixes.py`、`tests/test_issue1897_profile_switch_agent_cache.py`、`tests/test_issue2965_streaming_sessiondb_profile_home.py` |
| D-HFR-05 | 文档/复跑卫生 | 计划顶部状态表滞后；160/161 统计不一致；B–E 脚本硬编码旧 workspace | 同步计划/followup/manual/spec 状态与 156/2 skipped 口径；脚本改相对路径并支持 env 覆盖/自动发现 Python | `docs/plans/2026-12-17-*.md`、`docs/r6-backlog-local-manual.md`、`tests/e2e-tests/spec/r6-backlog-local-spec.md`、`tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh` |

## 2. 决策与取舍

- `intellect_llm` SDK 本机不存在（全部 venv/仓库检索无源码）；2026-12-22 进一步决定**退役 `llm-service` 后端**并移除 WebUI 对 `intellect_llm` 的依赖（仅保留 `rust`/`remote`），不再要求补齐 SDK；`api/llm_bridge.py` 改为标准库 HTTP 仅服务可选 `suggestions`/`ask_hint`。
- Rust 后端验收采用本地 OpenAI 兼容 mock，避免外部模型/网络/费用依赖；真实浏览器仍走完整 WebUI→RustAgentBridge→JSON-RPC→HTTP 流。
- 测试服务显式播种 legacy 配置，避免 toolkit `DEFAULT_CONFIG.members.enabled=True` 让旧用例随环境漂移；生产运行时仍按 toolkit 默认多用户语义，不受影响。
- auth 缓存指纹只影响 `is_auth_enabled` 缓存失效，不改变鉴权逻辑；配置变更可即时生效（同时覆盖 `/api/config` 与外部编辑）。

## 3. 验收结果

- 统一口令 `bash tests/e2e-tests/fixtures/hermes-followup-residual/run_checks.sh` → **exit 0**，日志 `results/hermes-followup-residual/step8.log`：
  - `test_agent_backend_config.py`：**17 passed**（含 `llm-service` 退役回退 remote 用例）
  - `test_user_profile.py`：**6 passed**
  - members→user_profile 组合：**7 passed**
  - `test_rust_agent_mock_provider.py`：**1 passed**
  - `r6b_rust_mock_smoke.py`：**PASS**（mock 收到 1 次 `/v1/chat/completions`，assistant `ok`，截图归档）
  - batch A：**36 passed**
  - batches B–E：**156 passed / 2 skipped**
- 依赖探测：`results/hermes-followup-residual/step5-dependency-probe.log`（`intellect_llm=false`, `team_target_binary=true`）。
- 语法检查：修改后 Python 文件 `py_compile` 通过，`node --check static/boot.js` 通过。

## 4. 受限注记（R6）

- **R6-HFR-01（R6B-03）**：已关闭（退役）——`llm-service` 后端从 `_VALID_BACKENDS` 移除，删除直通路径/gateway provider 委托/clarify 分支/`api/intellect_llm_adapters.py`；`suggestions`/`ask_hint` 改为 stdlib HTTP 直连 Gateway；全仓 `api/` 不再 import `intellect_llm`。
- **R6-HFR-02**：W-4 退役的 `test_issue1897`/`test_issue2965` 历史用例以模块级 skip 保留追溯，新契约由 `tests/test_agent_runtime_boundary.py` 覆盖。
- 历史基线统计 160/161 为 2026-12-17（W-4 前）口径；当前 2026-12-22 口径为 156 passed / 2 skipped。

## 5. 质量/安全评审修复（2026-12-22）

| 编号 | 问题 | 修复 |
|---|---|---|
| D-HFR-06 | auth 缓存指纹未含配置路径（多 profile 可复用旧鉴权状态），且 `_get_config_path()` 非 OSError 会抛到每请求 | 指纹改为 `(str(path), mtime_ns, size)`；路径解析/统计异常时 debug 日志并返回安全 fallback |
| D-HFR-07 | Rust 冒烟夹具 `dict(os.environ)` 透传宿主全部凭据 | 改为基础环境白名单（PATH/HOME/locale/TMP 等）+ 本用例变量 |
| D-HFR-08 | 冒烟 `"ok" in` 可被 token/broken 误判；`relative_to` 在外部 `R6B_OUT_DIR` 时抛异常 | `_reply_is_ok()` 单词边界正则；截图相对路径 `try/except ValueError` 回退绝对路径 |

复验：`run_checks.sh` exit 0（`results/hermes-followup-residual/step8.log` 刷新）；外部 `R6B_OUT_DIR=/tmp/...` 冒烟 PASS 且写入证据/截图。

## 6. 报告/归档

- 报告：`tests/e2e-tests/reports/REPORT-hermes-followup-residual-2026-12-22.md`
- 结果：`tests/e2e-tests/results/hermes-followup-residual/`、`tests/e2e-tests/results/r6-backlog-local/r6b-rust-local-mock-evidence.json`
