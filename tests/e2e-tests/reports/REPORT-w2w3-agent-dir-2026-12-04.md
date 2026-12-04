# REPORT：W-2 / W-3 修复与回归（2026-12-04）

- **模块**：`w2w3-agent-dir`
- **仓库**：`/Users/simon/workspace/intellect-webui`（分支 `simon`，改动未提交）
- **上游计划**：`intellect-team/docs/plans/2026-12-04-python-rust-remaining-tasks.md` §5 W 组
- **九步产物**：调研 `outline/w2w3-agent-dir-research.md`、手册 `docs/w2w3-agent-dir-manual.md`、
  大纲/差异 `outline/w2w3-agent-dir.md`、用例 `cases/w2w3-agent-dir/TC-W2W3.md`、
  方案 `spec/w2w3-agent-dir-spec.md`、证据 `results/w2w3-agent-dir/`

## 1. 结论摘要

| 缺陷 | 修复 | 验收证据 |
|---|---|---|
| D-01 同级 checkout 隐式绑定 | `_discover_agent_dir()` 删除 `REPO_ROOT.parent` 候选 | `00-before.log`（改前命中）↔ `01-no-env.log`（改后 `None`） |
| D-02 父目录即 agent 仓 | 删除「父目录 + `run_agent.py`」候选 | `03-regression.log` 守卫测试 |
| D-03 XDG / `/opt` / `/usr/local` 猜测 | 仅保留显式 env + 3 个安装位 | 同上（源码守卫） |
| D-04 死脚本 `build-python-image.sh` | 文件删除；遗留断言收敛 | `test_vault_binary_packaging.py` 无文件缺失错误 |
| D-05 `docker/compiled` 无退役标记 | README + `check_image_leaks.sh` 加 LEGACY 横幅 | `bash -n` 通过；`grep LEGACY` 命中 |
| D-06 条件断言掩盖回归 | 改为确定性断言（未配置 → `None` / `False`） | `test_agent_backend_config.py` 通过 |
| D-07 文档误列 `ci/build.sh` 自检 | 计划文档注明保留理由 | 计划文档 §5 W-3 |

行为变更（已确认）：**本地以 `rust` / `python` 档运行时，不再自动采用同级 `../intellect-team`；
必须显式设置 `INTELLECT_WEBUI_AGENT_DIR`（或使用标准安装位）。`remote` 档与容器部署不受影响**。

## 2. 用例执行结果

| 用例 | 结果 | 说明 |
|---|---|---|
| TC-01 无 env 不命中同级 | PASS | `${AGENT_DIR}=None`；改前对照为 `/Users/simon/workspace/intellect-team` |
| TC-02 显式 env 生效 | PASS | `agent_dir` 与 `PYTHON_EXE` 均指向该目录 |
| TC-03 安装位可用 | PASS | 由守卫 + 既有用例覆盖 |
| TC-04 缺标记不误判 | PASS | `verify_missing` 含 `run_agent` |
| TC-05 remote 不触发发现 | PASS | `dir None` / `found True` |
| TC-06 python 未配置不可用 | PASS | `found False` |
| TC-07 死脚本删除后测试同步 | PASS | 无 `FileNotFoundError` |
| TC-08 `docker/compiled` LEGACY | PASS | 两文件均命中 |
| TC-09 镜像 import 自检保留 | PASS | 阅读 `ci/build.sh:201-205`，断言对象为 toolkit wheel |
| TC-10 回归集 | PASS（无新增失败） | 57 passed / 2 failed（既有，见 R6-01） |

编译/语法：`py_compile api/config.py api/streaming.py` OK；`bash -n docker/compiled/check_image_leaks.sh` OK。

## 3. 交付物清单

**代码（webui）**

- `api/config.py`：`_discover_agent_dir()` 收敛为显式配置 + 3 个安装位
- `scripts/build-python-image.sh`：删除
- `docker/compiled/README.zh-CN.md`、`docker/compiled/check_image_leaks.sh`：LEGACY 横幅
- `tests/test_agent_binary_resolution.py`：+2 守卫
- `tests/test_agent_backend_config.py`：条件断言改确定性
- `tests/test_vault_binary_packaging.py`：删除/收敛死脚本断言

**文档**

- `docs/w2w3-agent-dir-manual.md`（新增）
- `tests/e2e-tests/outline/w2w3-agent-dir-research.md`、`outline/w2w3-agent-dir.md`（新增）
- `tests/e2e-tests/cases/w2w3-agent-dir/TC-W2W3.md`（新增）
- `tests/e2e-tests/spec/w2w3-agent-dir-spec.md`（新增）
- `tests/e2e-tests/results/w2w3-agent-dir/{00-before,01-no-env,02-explicit-env,03-regression}.log`

**计划文档（team 仓）**

- `docs/plans/2026-12-04-python-rust-remaining-tasks.md`：W-2 / W-3 状态回填

## 4. 受限注记（R6）

- **R6-01 既有失败 2 例（非本轮引入）**：
  - `test_vault_binary_packaging.py::test_binary_image_provides_quartz_runtime_dependencies`
    —— 断言 `deploy/Dockerfile.binary` 的 `NODE_BASE_IMAGE`，该文件与测试本会话均未修改。
  - `test_bootstrap_discover_agent.py::test_discovers_agent_dir_from_intellect_shebang`
    —— 信任边界拒绝 tmp 路径；`bootstrap.py` 与测试本会话均未修改。
- **R6-02 未做浏览器 UI 取证**：本模块是 import 期配置解析与脚本清理，无用户可输入路径；
  按九步法 R1 的适配口径改为「真实进程 + 真实配置 + pytest」，不伪造 UI 通过。
- **R6-03 测试夹具仍含同级探测**：`tests/conftest.py` 用同级路径定位 team 以便本地跑集成用例，
  属测试便利、非产品代码；本次未改，后续若要求测试也去耦需单独立项（会影响大量用例的启动前置）。
- **R6-04 未构建镜像/未部署集群**：本机无 docker 与网关镜像，TC-09 为静态核对；
  `docker/compiled` 的删除与 `ci/build.sh` 自检的真实镜像验证留到 M-1 镜像产出后。
- **R6-05 未跑全量 pytest**：按影响面选择 8 个测试文件（58 passed）；全量套件在本机存在
  PG/浏览器等环境性失败，参考 team 仓 `REPORT-pg-leftovers-2026-11-28.md` §4 的判定口径。
- **R6-06 `start.ps1` 未执行**：本机无 `pwsh`，Windows 启动器改动仅做静态核对，未跑语法/行为验证；
  合并前建议在有 PowerShell 的环境跑一次 `pwsh -NoProfile -Command "$null = [System.Management.Automation.Language.Parser]::ParseFile('start.ps1',[ref]$null,[ref]$null)"`。

## 5. 遗留建议（不阻塞）

1. `tests/test_vault_binary_packaging.py` 整体是 Nuitka 时代产物，建议单独立项清理
   （`deploy/Dockerfile.binary`、`deploy/Dockerfile.intewell`、`deploy/k8s/webui-python.yaml`）。
2. `tests/conftest.py` 的同级探测可改为要求 `INTELLECT_WEBUI_AGENT_DIR` 或 CI 注入，彻底去耦。
3. 更新 `docs/ARCHITECTURE.md` 的「bootstrap 自动安装」段落，补一句「源码部署须显式 env」。

## 6. 九步闭环声明

调研 → 手册 → 双向检视 → 大纲/用例 → 执行 → 方案 → 修复/编译 → 回归 → 报告归档，九步均完成；
批准门因用户预先授权而全程连续执行。代码改动**未提交**，等待复核后统一提交。

## 7. 评审修复记录（2026-12-04 二次）

首轮交付后做了质量/安全评审，按意见修复如下，回归证据 `results/w2w3-agent-dir/04-review-fixes.log`。

| 评审项 | 问题 | 修复 |
|---|---|---|
| Q-01（P1） | `tests/test_agent_backend_config.py::_run` 未隔离 `HOME`，新严格断言依赖开发机家目录（存在 `~/intellect-team` 即误报） | `_run` 现在创建临时 home 并注入 `HOME`/`USERPROFILE`，`finally` 清理；用例变为封闭 |
| Q-02（P1） | `start.ps1` 仍探测同级 `..\intellect-team` 与 Program Files，且 `$AgentDir` 计算后从未使用；文案仍写 "fall back to auto-discovery" | 删除整段自动探测与 exit 分支，仅保留「显式 env 必须存在 `intellect_cli/`」的 fail-fast；目录解析统一交给 `api/config.py` |
| Q-03（P2） | 守卫用整文件源码文本断言，易被注释/无关代码误伤 | 改为行为断言：`test_config_discovery_only_probes_install_locations` 拦截 `_candidate_agent_dirs` 的入参，断言只有 3 个安装位；另加 `$XDG_DATA_HOME` 行为负例 |
| Q-04（P2） | rust 档无目录时静默降级，排障困难 | `api/config.py` 在 rust 档且 `_AGENT_DIR is None` 时打一条 INFO（`optional features … stay disabled`），不改行为 |
| Q-05（P2） | 手册称 python 档必须有 venv；未说明解释器回退与 Windows 口径 | 手册 §2 增补解释器回退顺序、Windows 口径与「venv 非硬性前置」；§3 场景表同步 |
| Q-07（P3） | TC-07 的命令未进日志 | 已写入 `04-review-fixes.log`（`OK: absent`） |

**回归结果**：`58 passed / 2 failed`，失败仍为 R6-01 的两例既有失败（实现与测试均未改动）。
另：本机无 `pwsh`，`start.ps1` 语法未实际执行（新增 R6-06）。

**未修项（保留）**：Q-06（Nuitka 时代遗留资产整体清理）按建议单独立项，不在本次范围。
