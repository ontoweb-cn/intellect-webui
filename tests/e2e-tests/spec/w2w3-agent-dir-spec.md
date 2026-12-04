# Spec：W-2 / W-3 修复方案（2026-12-04）

- **模块**：`w2w3-agent-dir`
- **仓库**：`/Users/simon/workspace/intellect-webui`（分支 `simon`）
- **上游计划**：`intellect-team/docs/plans/2026-12-04-python-rust-remaining-tasks.md` §5
- **批准门**：用户在本次任务中已明确「调用九步交付技能逐项实施：执行 W-2 并确认行为变更；处理 W-3」，
  视为**预先授权**，批准门后连续执行至归档，不再中途确认（九步法 §1 允许）。

## 1. 缺陷清单（步骤 5 产出）

| 编号 | 缺陷 | 证据 | 级别 |
|---|---|---|---|
| D-01 | `api/config.py::_discover_agent_dir()` 仍探测同级 `REPO_ROOT.parent/intellect-team`，与 `docs/ARCHITECTURE.md:173` 的「不相邻探测」口径冲突 | 改前运行输出 `agent_dir=/Users/simon/workspace/intellect-team`（`00-before.log`） | P0 |
| D-02 | 同一函数把 `REPO_ROOT.parent` 本身当候选（靠 `run_agent.py` 判定），等于允许 WebUI 被放在 agent 仓内运行 | 源码 `if (REPO_ROOT.parent / "run_agent.py").exists()` | P0 |
| D-03 | 同一函数探测 `$XDG_DATA_HOME` 与 `/opt`、`/usr/local`、`/usr/local/share`；容器已显式注入 env，这些猜测只会带来误绑定 | 源码候选列表 7/8 | P1 |
| D-04 | `scripts/build-python-image.sh` 已无流水线消费方（Python 独立镜像停建），仅遗留测试读文本 | `grep` 仅 `tests/test_vault_binary_packaging.py` | P1 |
| D-05 | `docker/compiled/`（Nuitka 编译镜像编排 + 泄漏检查）无 LEGACY 标记，易被误用 | 目录三文件无横幅 | P2 |
| D-06 | `tests/test_agent_backend_config.py` 存在「可能命中同级 checkout」的条件断言，掩盖回归 | 原 `if result_no_dir["dir"] is None: … else: pass` | P1 |
| D-07 | 计划文档把 `ci/build.sh:205` 的 toolkit wheel 自检误列为「源码树耦合」 | `ci/build.sh:201-205` 注释 | P3（文档） |

## 2. 修复方案

| 缺陷 | 改法 | 取舍 |
|---|---|---|
| D-01/D-02/D-03 | `_discover_agent_dir()` 只保留：显式 env → `$INTELLECT_HOME/intellect-team` → `~/.intellect/intellect-team` → `~/intellect-team`；删除同级/父目录/XDG/系统前缀 | 行为变更：本地 rust/python 开发必须显式 `INTELLECT_WEBUI_AGENT_DIR`。容器与 k8s 已注入 env，不受影响；bootstrap（安装引导）本来就合规且保留 CLI shebang 兜底 |
| D-04 | 删除 `scripts/build-python-image.sh`；同步删除/收敛 `tests/test_vault_binary_packaging.py` 中仅针对该脚本的断言 | 该测试文件本身是 Nuitka 时代产物，本次只删「脚本已不存在」的部分，不扩大清理范围 |
| D-05 | 在 `docker/compiled/README.zh-CN.md` 与 `check_image_leaks.sh` 头部加 LEGACY 横幅并指明现役替代（`ci/image-checks-source.sh`） | 不删目录：内含历史编排，删除影响面大于收益，另立项 |
| D-06 | 把条件断言改为确定性断言（未配置 → `dir is None` / `found False`） | 测试更严格，未来再引入隐式发现会立即失败 |
| D-07 | 在计划文档 W-3 条目注明 `ci/build.sh` 自检应保留；不改脚本 | 避免误删发布镜像的依赖完整性门禁 |

## 3. 新增守卫

- `tests/test_agent_binary_resolution.py::test_config_agent_discovery_ignores_sibling_checkout`
- `tests/test_agent_binary_resolution.py::test_config_source_has_no_sibling_or_system_probe`
- 既有 `test_bootstrap_agent_discovery_ignores_sibling_checkout` / `test_bootstrap_source_has_no_sibling_probe` 覆盖 bootstrap 侧。

## 4. 验收判据

1. 无 env、同级存在 checkout 时 `config._AGENT_DIR is None`（TC-01）。
2. 显式 env 时 `_AGENT_DIR` 与 `PYTHON_EXE` 指向该目录（TC-02）。
3. remote 档不触发发现、`found=True`（TC-05）。
4. python 档未配置时 `found=False` 且不崩溃（TC-06）。
5. `scripts/build-python-image.sh` 不存在，相关测试无「文件缺失」错误（TC-07）。
6. `docker/compiled` 两文件含 LEGACY（TC-08）。
7. 回归集无新增失败（TC-10）。

## 5. 不在本次范围

- `deploy/k8s/webui-python.yaml`、`deploy/Dockerfile.intewell`、`tests/test_vault_binary_packaging.py` 其余 Nuitka 断言（另立项）。
- `tests/conftest.py` 的测试夹具仍保留同级探测（测试便利，非产品代码；记 R6-03）。
- `bootstrap.py` 的安装位候选与 CLI shebang（已合规，无改动）。
