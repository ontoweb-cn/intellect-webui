# 测试大纲 — ci-dual-arch

模块：intellect-webui Jenkins 双架构构建链路改造（方案 P0-1/P0-2/P0-3/P1-1/P2-3 + T-3 脚本）
口径：本模块为 CI 管道代码，R1（纯 UI 操作）不适用；测试=静态门禁 + 沙箱逻辑仿真 + 真实数据验证。

## 全局约定

- **隔离（R3/R5 适配）**：所有用例在 `mktemp -d` 沙箱内建仓/建树，结束即删；不触碰真实 Jenkins/Harbor/gitee。
- **桩接声明（R6-2）**：本环境无 docker——`docker`/`uv`/`readelf` 经 fixtures PATH 桩接；桩只记录调用与伪造输出，不伪造"通过"（断言逻辑用真实 /bin/sh 执行）。
- **原生弹窗**：不适用（无 GUI）。
- **受限口径**：真实双架构构建属 R6-3（运维侧），不在用例矩阵内；复跑口令见手册 §8。
- 夹具目录：`fixtures/ci-dual-arch/`；执行记录：`results/ci-dual-arch/`。

## 组与用例矩阵

| 组 | 用例 | 验证点 | 实施前预期 |
|---|---|---|---|
| G1 静态门禁 | TC-CI-101/102/103 | bash -n 零错误；凭据不落盘扫描；P0-1 自检致命化 | 103 实施前 FAIL |
| G2 环境契约 | TC-CI-201~204 | 现有 env 校验拒绝路径 | 全过（基线） |
| G3 锁校验 | TC-CI-301~304 | lock 缺失放行/匹配放行/不匹配拒/格式坏拒 | 301~304 实施前 FAIL（逻辑不存在） |
| G4 依赖锁定 | TC-CI-401~403 | uv export 调用形状；影子模式；真实数据绿 | 401/402 实施前 FAIL；403 已先行通过 |
| G5 镜像断言 | TC-CI-501~505 | image-checks.sh good/缺插件/sha 不符/静态空；ELF grep 形状 | 501~504 实施前 FAIL（脚本不存在） |
| G6 发布脚本 | TC-CI-601~604 | tag-release.sh 写锁+tag+push；clear；幂等；坏 sha | 实施前 FAIL（脚本不存在） |
| G7 零散守卫 | TC-CI-701~704 | quartz 缺失拒；tar excludes；runtime 预拉；workspace 守卫 | 701/703/704 实施前 FAIL；702 部分 FAIL |

破坏性用例（拒绝类）收尾执行；每例证据写入 `results/ci-dual-arch/execution-<阶段>.log`。
