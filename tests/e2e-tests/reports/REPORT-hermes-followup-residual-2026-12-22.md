# 报告：hermes-followup-residual（残留项 2–4 收口，2026-12-22）

## 1. 结论摘要（缺陷 × 修复 × 验收证据）

| 项 | 交付 | 验收证据 |
|---|---|---|
| 2 三后端冒烟 | Rust 后端关闭 R6B-02：真实 `intellect-agent-rust` + 本地 OpenAI 兼容 mock 的桥接测试与真实 Chrome 冒烟；`llm-service` 退役关闭 R6B-03（移除 `intellect_llm` SDK 依赖） | `test_rust_agent_mock_provider.py` 1 passed；`r6b_rust_mock_smoke.py` PASS（`r6b-rust-local-mock-evidence.json` + 截图）；`test_agent_backend_config.py` 断言 llm-service 回退 remote |
| 3 既有基线失败清理 | 退役 python 断言更新；members 配置泄漏 cleanup；conftest 播种 legacy；`is_auth_enabled` 缓存按配置指纹失效；W-4 遗留源码扫描/旧 Python 路径用例更新或显式 skip | `step8.log`：backend 17 passed、user_profile 6 passed、组合 7 passed、batch A 36 passed、B–E 156 passed/2 skipped |
| 4 文档与复跑卫生 | 计划状态表/followup/runbook 口径同步（R6-01/04/07/08/09、OPT-1~3、EXT-1、156/2 skipped）；B–E 脚本去旧 workspace 硬编码并支持 env/Python 自动发现 | `run_checks.sh` exit 0；`run-batches-b-e.sh`；文档 diff |

## 2. 用例执行结果

| 用例 | 基线（修复前观察） | 回归 |
|---|---|---|
| TC-HFR-01 基线测试/泄漏 | backend 3 failed /14 passed；user_profile 组合 4 failed | PASS（16 / 6 / 7） |
| TC-HFR-02 Rust 本地 mock | rust 缺二进制受限（历史 R6B-02） | PASS（bridge 1 passed + 浏览器 PASS） |
| TC-HFR-03 回归套件 | A 6 failed/30 passed；B–E 6 failed/155 passed | PASS（A 36 passed；B–E 156 passed/2 skipped） |
| TC-HFR-04 文档/依赖 | 口径 160/161 不一致、路径硬编码 | PASS（文档同步 + 依赖探测归档） |

## 3. 交付物清单

- 代码：`api/auth.py`（auth 缓存配置指纹）、`tests/conftest.py`（legacy 配置播种）。
- 测试：`tests/rust_tests/test_rust_agent_mock_provider.py`（新增）、`tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py`（新增）、`tests/test_agent_backend_config.py`、`tests/test_user_profile.py`、`tests/test_members_webui.py`、`tests/test_hermes_batch_a_iso1_profile_scope.py`、`tests/test_hermes_batch_a_iso2_boundary.py`、`tests/test_hermes_batch_b_e_review_fixes.py`、`tests/test_issue1897_profile_switch_agent_cache.py`、`tests/test_issue2965_streaming_sessiondb_profile_home.py`。
- 夹具：`tests/e2e-tests/fixtures/hermes-followup-residual/run_checks.sh`、`tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh`。
- 文档/资产：`docs/hermes-followup-residual-manual.md`、outline/cases/spec/本报告、`docs/plans/2026-12-17-*.md`、`docs/r6-backlog-local-manual.md`、`tests/e2e-tests/spec/r6-backlog-local-spec.md`、`results/hermes-followup-residual/`、`results/r6-backlog-local/r6b-rust-local-mock-evidence.json`、截图 `TC-R6B-03-2-backend-rust-local-mock.png`。

## 4. 受限注记专节（R6）

- **R6-HFR-01（R6B-03）**：已关闭（退役）——`llm-service` 从 `_VALID_BACKENDS` 移除，WebUI 不再依赖 `intellect_llm` Python SDK；Gateway provider 委托与 clarify 分支删除，`suggestions`/`ask_hint` 改为标准库 HTTP。
- **R6-HFR-02**：W-4 退役的 `issue1897`/`issue2965` 历史用例保留并显式 skip；W-4 新契约由 `tests/test_agent_runtime_boundary.py` 覆盖。
- 历史统计 160/161 为 2026-12-17（W-4 前）口径；当前 2026-12-22 口径 156 passed / 2 skipped。

## 4.1 质量/安全评审修复（2026-12-22）

- D-HFR-06：`api/auth.py` 缓存指纹含配置路径（`str(path)`）+ `(mtime_ns,size)`，异常兜底避免 `is_auth_enabled()` 每请求抛错。
- D-HFR-07：`r6b_rust_mock_smoke.py` 改为基础环境白名单，不再把宿主 API key/token 透传给隔离 WebUI/Rust。
- D-HFR-08：冒烟判据改单词边界匹配 `ok`；外部 `R6B_OUT_DIR` 下证据路径回退绝对路径。
- 复验：`run_checks.sh` exit 0；外部 `R6B_OUT_DIR` 冒烟 PASS。

## 5. 遗留建议（不阻塞）

1. 部署若仍配置 `INTELLECT_WEBUI_AGENT_BACKEND=llm-service`，请改为 `remote` 或 `rust`（旧值会告警并回退 `remote`）。
2. 后续新增/变更测试时保持 `tests/conftest.py` legacy 播种与 `run_checks.sh` 同批回归。

## 6. 九步闭环声明

步骤 1 调研（anchor + 基线）→ 2 手册 → 3 双向检视 → 4 大纲/用例/夹具 → 5 执行与缺陷清单（预先授权实施）→ 6 修复 → 7 语法/定向构建验证 → 8 全量相关回归（step8 exit 0）→ 9 终检/报告/归档/记忆更新；受限项逐条编号如实登记，无伪造通过。
