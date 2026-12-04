# 测试大纲：W-2 / W-3（WebUI agent 目录解析与 python 镜像遗留脚本）

- **模块**：`w2w3-agent-dir`
- **用例目录**：`tests/e2e-tests/cases/w2w3-agent-dir/`
- **截图/日志目录**：`tests/e2e-tests/results/w2w3-agent-dir/`
- **隔离声明**：本模块为后端配置解析，不产生业务数据；除临时 `INTELLECT_HOME` 外不写共享资源（R3/R5）。
- **R1 适配说明（R6-02）**：改动点是 import 期配置解析与脚本清理，没有用户可输入的业务路径，
  因此以「真实进程 + 真实配置」取证替代浏览器点击；不构造伪造通过。
- **原生弹窗**：无。
- **现状口径**：后端默认 `remote`，目录解析差异只在 `rust` / `python` 档暴露。

## 1. 手册 ↔ 代码双向检视（步骤 3）

| 手册条目 | 代码依据 | 结论 |
|---|---|---|
| 三种后端模式 | `api/config.py:541-552`（remote 跳过发现） | 一致 |
| 4 条查找顺序 | `api/config.py::_discover_agent_dir()`（改后） | 改前多出 4 条猜测，已修 |
| 「不相邻探测」 | `docs/ARCHITECTURE.md:161-178` | **文档先行、代码违约** → 本任务修复 |
| bootstrap 追加 shebang 兜底 | `bootstrap.py::discover_agent_dir/_agent_dir_from_intellect_cli` | 一致（已合规） |
| 镜像 env 注入 | `Dockerfile:230`、`deploy/k8s/*.yaml` | 一致 |
| `build-python-image.sh` 已删 | 文件已移除 | 手册与仓库一致 |
| `docker/compiled/` LEGACY | README / 脚本头部横幅 | 一致 |

代码 → 手册反向检查：`_discover_python()` 的 `.venv` 回退属 WebUI 自身环境，
不属于跨仓发现，手册 §2 已注明「查找顺序」仅针对 agent 目录。

## 2. 用例矩阵

| 编号 | 主题 | 类型 | 优先级 | 关联手册 |
|---|---|---|---|---|
| TC-W2W3-01 | 无 env 时不再命中同级 checkout | 正常/回归 | P0 | §2 |
| TC-W2W3-02 | 显式 env 生效 | 正常 | P0 | §2 |
| TC-W2W3-03 | `$INTELLECT_HOME/intellect-team` 生效 | 正常 | P1 | §2 |
| TC-W2W3-04 | 目录缺标记文件时判定未找到 | 错误 | P1 | §4 |
| TC-W2W3-05 | remote 档不触发发现 | 正常 | P1 | §1 |
| TC-W2W3-06 | python 档未配置时 `_INTELLECT_FOUND=False` | 错误 | P0 | §4 |
| TC-W2W3-07 | 删 `build-python-image.sh` 后遗留断言同步 | 构建 | P1 | §5 |
| TC-W2W3-08 | `docker/compiled` 标记 LEGACY | 文档 | P2 | §5 |
| TC-W2W3-09 | 现役镜像 import 自检保留（toolkit wheel） | 构建 | P1 | §5 |
| TC-W2W3-10 | 回归集无新增失败 | 回归 | P0 | — |

## 3. 执行顺序

01 → 02 → 05 → 06 → 03 → 04 → 10 → 07 → 08 → 09（破坏性/文件级检查放后）。
