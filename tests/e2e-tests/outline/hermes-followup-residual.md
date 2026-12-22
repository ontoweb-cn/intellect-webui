# hermes-followup-residual 测试大纲（步骤 3–4）

> 证据目录：`tests/e2e-tests/results/hermes-followup-residual/`、`results/r6-backlog-local/`、`results/hermes-batch-a/`。
> 隔离声明：R3/R5——所有数据位于临时 home/state 与 e2e 隔离环境，脚本结束清理。
> 原生弹窗：N/A。

## 1. 手册↔代码双向检视差异清单

| 差异 | 处置 |
|---|---|
| 计划顶部状态表仍写 R6-01/R6-04 受限、OPT 入 Backlog | 已更新为 R6-01/04/07/08/09 关闭、OPT-1~3 完成、EXT-1 暂不实施 |
| followup/runbook 存在 160/161 两种 B–E 统计口径 | 统一为 2026-12-22 实际复跑 **156 passed / 2 skipped** |
| 手册仅描述缺依赖受限，未覆盖当前可本地 mock 验证 rust | 补 Rust 本地 mock 冒烟入口与预期 |
| 旧脚本依赖 `/Users/simon/workspace` | 改为相对当前 checkout 推导，支持环境变量覆盖 |

## 2. 用例矩阵

| 编号 | 主题 | 正常 | 边界/错误 | 跨模块 | 回归基线 |
|---|---|---|---|---|---|
| TC-HFR-01 | 既有基线测试与配置泄漏 | 退役 python 回退 remote；user_profile legacy | 缺成员配置/旧配置残留 | members 测试→user_profile 顺序 | 批次 A/B–E |
| TC-HFR-02 | Rust 后端真实本地 mock | bridge + 浏览器收到 `ok` | 缺二进制报错；系统代理阻断 | 真实 WebUI→bridge→mock HTTP | agent_bridge/rust_tests |
| TC-HFR-03 | 回归套件与脚本 | batch A 36 passed；B–E 156/2 skipped | W-4 旧用例显式跳过 | 跨仓 Python 依赖路径 | hermes 批次套件 |
| TC-HFR-04 | 文档与依赖登记 | 文档口径同步；依赖探测归档 | llm-service 缺 SDK 记 R6 | 计划/followup/manual/spec | 文档一致性 |

## 3. 夹具

- `tests/e2e-tests/fixtures/hermes-followup-residual/run_checks.sh`（统一回归口令）
- `tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py`（Rust 本地 mock 浏览器冒烟）
- `tests/rust_tests/test_rust_agent_mock_provider.py`（RustAgentBridge 本地 mock 单测/集成测试）
