# 交付报告 — ci-dual-arch（Jenkins 双架构构建改造，九步交付法）

日期：2026-11-18 ｜ 实施 commit：`cfc0f93`（gitee main）｜ 方案：`docs/plans/2026-11-18-jenkins-dual-arch-improvement-plan.md`

## 1. 结论摘要

| 缺陷 | 修复 | 用户级验收证据 |
|---|---|---|
| D-01 三个 ci 单元缺失 | export-team-constraints.sh / image-checks.sh / tag-release.sh 落地 | TC-CI-101（bash -n 全绿）+ 401/501/601 全通过 |
| D-02 自检 non-fatal | 两编译脚本改 exit 1 + 排障提示 | TC-CI-103（`non-fatal` 0 处 + 失败路径 exit 1） |
| D-03 沙箱不可完成链路 | WEBUI_CI_CACHE_ROOT / TEAM_REPO_URL / ALLOW_ANY_WORKSPACE 钩子（生产默认不变） | TC-CI-301/302 全链路 exit=0 且 ci-images.txt 产出 |
| D-04 无锁校验 | P1-1 瞬态锁（存在即强制） | TC-CI-303/304 拒绝含文案；302 匹配放行 |
| D-05 无依赖锁定 | P0-2 + 影子模式 | TC-CI-401a 调用形状五旗标全中；403 真实锁 293 条/`--locked` 绿/抽验 6of6 |
| D-06 无镜像验收 | P0-3 image-checks + ELF 断言 | TC-CI-501~505（good 过/缺插件过不了/sha 不符过不了/静态空过不了/readelf 形状实测） |
| D-07 无发版脚本 | T-3 tag-release.sh | TC-CI-601~604（写锁/tag/push 桩/清锁/幂等/坏 sha 拒绝） |
| D-08 三守卫缺失 | P2-3 workspace/quartz/runtime 预拉 | TC-CI-701/703/704 拒绝含提示 |
| D-09 tar 兜底缺失 | node_modules/*.log 排除 | TC-CI-702 grep 断言 |
| F-1 cryptography 上限冲突 | `<47`（方案文档与 requirements.txt 同步修正，附锁值依据注释） | uv.lock 实测 46.0.7 与上限兼容 |

## 2. 用例执行结果

| 组 | 用例数 | 结果 |
|---|---|---|
| G1 静态门禁 | 5 | 全过 |
| G2 环境契约 | 5 | 全过 |
| G3 锁校验 | 6 | 全过 |
| G4 依赖锁定 | 5 | 全过 |
| G5 镜像断言 | 5 | 全过 |
| G6 发布脚本 | 6 | 全过 |
| G7 零散守卫 | 5 | 全过 |
| **合计** | **35**（基线 8/17 → 回归 **35/35**） | **全通** |

执行记录：`results/ci-dual-arch/execution-baseline-prefix-PASS8-FAIL17.log`（实施前）、
`execution-final-PASS35-FAIL0.log`（实施后）；部署后干净树复跑同结果（步骤 8）。

## 3. 交付物清单

| 类型 | 路径 |
|---|---|
| 代码 | `ci/build.sh`（锁校验/守卫/runtime 预拉/镜像断言/labels）、`ci/export-team-constraints.sh`、`ci/image-checks.sh`、`ci/tag-release.sh`、`deploy/docker/build_nuitka_{arm64,glibc31}.sh`（自检/约束/ELF）、`Dockerfile.Jenkins-{arm64,amd64}`（双戳）、`requirements.txt` |
| 手册 | `docs/ci-dual-arch.md`（钉扎清单/轮换 SOP/锁生命周期/影子模式/故障表/复跑口令） |
| 测试 | `tests/e2e-tests/{outline,cases/ci-dual-arch,fixtures/ci-dual-arch,results/ci-dual-arch,spec}`（35 用例 + docker/uv 桩 + 沙箱夹具） |
| 方案 | `docs/plans/2026-11-18-jenkins-dual-arch-improvement-plan.md`（F-1 修订已回灌） |

## 4. 受限注记（R6 专节）

| # | 内容 | 影响/替代 |
|---|---|---|
| R6-1 | shellcheck 本环境缺失 | 静态门禁降级为 `bash -n` + 凭据扫描规则（TC-CI-102）；建议 CI 侧补装 |
| R6-2 | docker 本环境缺失 | docker/uv 桩接仿真（断言逻辑用真实 /bin/sh 执行）；镜像断言的**容器内端到端**（R6-4）未验证 |
| R6-3 | Jenkins/Harbor/gitee runner 不可达 | 真实双架构构建回归由运维执行：触发 webui 任务 → 两架构腿绿 → Harbor 日期标签 → `docker inspect` 双戳对账（手册 §8） |
| R6-5 | 实施前镜像夹具层级建错，502-504 曾反向巧合通过 | 已修正夹具为 apptoo/opt 结构并在本轮回归中按正确口径通过 |
| R6-6 | P0-2 约束在 builder 装入 uv 前处于影子模式 | 影子警告文案已落在构建日志，判定方法见手册 §6；基底轮换后自动生效 |
| R6-7 | P1-3（Jenkins 任务参数）、T-1/T-2（team 仓）、P1-2 SOP 执行、P2-1/P2-2 | 非 webui 仓代码面，按方案排期/归属另行交付 |

## 5. 遗留建议（不阻塞）

- 镜像断言可增选 `-e EXPECTED_TEAM_SHA` 校验 `_team_source.py`（当前只校验 webui sha；team sha 已有锁校验前置兜底）。
- `ci/image-checks.sh` 的 `ls -A` 在超大树时 `wc -l` 计数可改 `find -maxdepth 1 -mindepth 1 | head -n1` 短路。
- 基底轮换时顺手锁定 uv 版本进 builder（配合 `--locked` 旗标兼容性，见方案剩余风险 1）。

## 6. 九步闭环声明

调研（outline/research）→ 手册（docs/ci-dual-arch.md）→ 双向检视（差异 4 项全处置）→
大纲+用例+夹具（35 例）→ 执行（基线 8/17）→ **批准门（用户批准含 push）** →
修复（D-01~D-09 + F-1）→ 审查+构建+部署（commit cfc0f93 → gitee main）→
回归（35/35 全通）→ 终检+报告+归档+记忆（本文 §7）。**九步闭环完成。**

## 7. 项目记忆（运维真相速查）

- 部署通道：push gitee main → Jenkins `H/5` 轮询 → 双架构腿 → 日期标签；改了没生效先确认 Jenkins 轮询已跑新提交。
- 复跑口令：`bash tests/e2e-tests/fixtures/ci-dual-arch/run-selftest.sh`（35 用例，无 docker 依赖）。
- 影子模式判定：构建日志出现"P0-2 影子模式"= 约束未生效（builder 缺 uv）；消失即生效。
- 锁滞留故障：构建报"存在未消费的发布锁"→ 核验双戳后 `ci/tag-release.sh --clear`。
- 桩接怪癖：fixtures/stubs/docker 按镜像名分流 inspect 覆写（builder/runtime 各自独立），全链路用例依赖桩合成伪镜像根（EXPECTED_SHA 写入 _version.py）。
- 测试钩子（生产默认不变）：WEBUI_CI_CACHE_ROOT / TEAM_REPO_URL / WEBUI_CI_ALLOW_ANY_WORKSPACE / REMOTE_PUSH_STUB。
