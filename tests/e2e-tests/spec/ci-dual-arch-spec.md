# Spec — ci-dual-arch 改造实施（步骤 5 批准门）

日期：2026-11-18 ｜ 基线：实施前自测 PASS=8 / FAIL=17
（执行记录：`results/ci-dual-arch/execution-*.log`，取最新；夹具/harness 见 `fixtures/ci-dual-arch/`）

## 1. 缺陷清单（FAIL 用例 → 根因 → 处置）

| 缺陷号 | 用例 | 根因 | 修复项 | 取舍 |
|---|---|---|---|---|
| D-01 | TC-CI-101 | ci/tag-release.sh、ci/export-team-constraints.sh、ci/image-checks.sh 不存在（bash -n 缺文件） | T-3 脚本 + P0-2/P0-3 抽出单元 | 无 |
| D-02 | TC-CI-103 | 编译脚本自检 `non-fatal` 继续执行 | P0-1 两脚本改 `exit 1` | 无 |
| D-03 | TC-CI-301/302 | 放行链路在沙箱不可完成：cache 根写死 `/home/jenkins/...`、team 仓 URL 写死 gitee、无锁校验 | WEBUI_CI_CACHE_ROOT / TEAM_REPO_URL 测试钩子（生产默认不变）+ 锁校验 | 钩子为测试专用，手册记录 |
| D-04 | TC-CI-303/304 | 无锁校验逻辑 | P1-1 瞬态锁（存在即强制） | 无 |
| D-05 | TC-CI-401/402 | 约束导出与影子模式不存在 | P0-2（uv 缺失=警告继续，锁不静默失效于将来轮换） | 影子模式=方案既定取舍 |
| D-06 | TC-CI-501/505 | 镜像断言与 ELF 校验不存在 | P0-3 image-checks.sh + 编译脚本 readelf 段 | 无 |
| D-07 | TC-CI-601 系列 | 发布脚本不存在 | T-3 ci/tag-release.sh（写锁/tag/push/clear/幂等/坏 sha 拒绝） | push 走 REMOTE_PUSH_STUB 桩 |
| D-08 | TC-CI-701/703/704 | quartz 守卫、runtime 预拉校验、workspace 守卫缺失 | P2-3 | workspace 守卫配 WEBUI_CI_ALLOW_ANY_WORKSPACE 放行钩子 |
| D-09 | TC-CI-702 | tar 缺 node_modules/*.log 兜底排除 | P2-3 tar 行补齐 | 无 |
| F-1 | （调研期） | 方案拟 `cryptography<46` 与实测锁 46.0.7 冲突 | requirements.txt 上限 `<47`（方案文档已修） | 无 |

## 2. 本期实施范围（批准对象）

- **代码**：P0-1、P0-2（影子模式）、P0-3、P1-1（锁+双戳+labels）、P2-3；新增 3 个 ci 脚本单元
- **文档**：docs/ci-dual-arch.md（已写，随代码一并提交）；方案文档已含评审修订
- **测试**：outline/cases/fixtures/harness（已写，随代码一并提交）
- **部署**：commit + push 到 gitee main（触发 Jenkins 下一次轮询构建——**真实双架构构建验证由运维按手册 §8 执行**）

## 3. 明确不做（受限注记来源）

| 项 | 原因 |
|---|---|
| P1-2 SOP 执行（重建/推送 4 个基底镜像） | 需 Harbor 权限，运维侧执行；手册 §4 已给步骤 |
| P1-3 Jenkins 任务参数 | Jenkins UI 配置，运维侧 |
| T-1/T-2（team 仓 lock 校验/revision 标签） | team 仓独立交付 |
| P2-1/P2-2 | 方案排期后置 |
| 真实双架构构建回归 | R6-3：本环境无 Jenkins/Harbor 通道 |

## 4. 批准后执行声明

批准后连续执行步骤 6-9（修复→审查构建部署→回归→终检报告），不再中途确认。
