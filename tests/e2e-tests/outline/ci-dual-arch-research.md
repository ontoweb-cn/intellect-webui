# 调研笔记 — ci-dual-arch（Jenkins 双架构构建链路改造实施）

日期：2026-11-18 ｜ 依据：`docs/plans/2026-11-18-jenkins-dual-arch-improvement-plan.md`（两轮评审闭环版）

## 1. 模块边界

webui 仓内改造：`ci/build.sh`、`deploy/docker/build_nuitka_{arm64,glibc31}.sh`、
`Dockerfile.Jenkins-{arm64,amd64}`、`requirements.txt`、新增 `docs/ci-dual-arch.md`、
新增 `ci/tag-release.sh`（T-3 帮助脚本）。
不在本次范围（受限/后续）：Jenkins 任务配置（P1-3，运维侧）、基底镜像重建推送
（P1-2 SOP 执行，需 Harbor 权限）、team 仓 T-1/T-2、P2-1/P2-2。

## 2. 注入点定位（行号以 2026-11-18 main 为准）

| 方案项 | 文件 | 注入点 |
|---|---|---|
| P0-1 自检致命 | build_nuitka_glibc31.sh:77-78 / build_nuitka_arm64.sh:76-77 | `|| { echo "WARNING: ... non-fatal"; }` → 失败 `exit 1` |
| P0-2 依赖锁定 | glibc31:66-74 / arm64:60-73 的 pip install 段 | 段首插 `uv export ... -c 约束`；所有 pip install 加 `-c`；uv 缺失走影子模式（警告继续） |
| P0-3 ELF 校验 | 两编译脚本产出 `server.bin` 后（glibc31:101 / arm64:100 附近） | `readelf -h | grep Machine` |
| P0-3 镜像断言 | ci/build.sh:143 之后、144 写 ci-images.txt 之前 | `docker run --rm --entrypoint /bin/sh -e EXPECTED_SHA=...` 断言块 |
| P1-1 锁校验 | ci/build.sh:17 之后（env 校验区） | 读 `ci/team-source.lock`，存在即强制比对 |
| P1-1 双版本戳 | Dockerfile.Jenkins-*:43-45 | `ARG TEAM_SOURCE_SHA` + `_version.py` 双行 + OCI labels |
| P1-1 构建参数 | ci/build.sh:140-143 docker build | `--build-arg TEAM_SOURCE_SHA=...` + `--label` |
| P2-3 零散守卫 | ci/build.sh:40（quartz）、105-106（runtime 预拉）、111-114（tar excludes）、43（workspace 守卫） | 各自小改 |

## 3. 本地验证环境基线（2026-11-18 实测）

| 工具 | 状态 | 对测试的影响 |
|---|---|---|
| bash | 5.1.16 ✅ | 语法/逻辑仿真可用 |
| git | 2.34 ✅ | 锁校验/沙箱仓可用 |
| jq | 有 ✅ | 结果解析 |
| python3 | 3.12.14 ✅ | 夹具生成 |
| **shellcheck** | **缺失** | R6-1：静态检查降级为 `bash -n` + 自写 grep 规则（`set -x`/`echo $VAR` 凭据泄漏扫描） |
| **docker** | **缺失** | R6-2：仿真夹具经 PATH stub 桩接 `docker` 子命令（记录调用/伪造输出），只测纯逻辑 |
| **uv** | 0.12.22（user-site 安装）✅ | 可做真实数据测试 |

## 4. 真实数据验证证据（步骤 5 前置，已先行完成）

- `uv export --project <team> --extra all --no-dev --locked --no-hashes -o /tmp/team-constraints.txt`
  → exit 0，24.4s，293 条约束（requirements.txt 仅 5 条，验收比 59x）。
- `--locked` 通过 ⇒ team 仓 uv.lock 今日与 pyproject 同步（T-1 语义今日为绿）。
- `[all]` extra 抽验 6/6 命中：simple-term-menu==1.6.6、mcp==1.26.0、starlette==1.3.1、
  aiohttp==3.14.1、ptyprocess==0.7.0（`sys_platform != 'win32'`）、pywinpty==2.0.15
  （`sys_platform == 'win32'`）——环境 marker 随约束正确导出。

## 5. 调研期缺陷

- **F-1**（会阻断构建）：方案原文要求 requirements.txt 补上限 `cryptography>=42,<46`，
  但实测锁钉 `cryptography==46.0.7` ——约束生效后 pip 求解必然失败。
  修正：上限 `cryptography>=42,<47`（方案文档同步修订）；影子模式下 requirements
  单独生效时也需兼容锁外版本，同样取 `<47`。

## 6. 受限预声明（步骤 7/8 的 R6 归档来源）

- R6-3：Jenkins cs4 集群、Harbor、gitee runner 均不可从本环境触达——真实双架构构建、
  推送、manifest 合并验证只能由运维在 Jenkins 侧执行（复跑口令见手册 §8）。
- R6-4：Dockerfile.Jenkins-* 的镜像断言块需真实 docker build 才能端到端验证，
  本地仅能桩测断言逻辑本身。

## 7. 步骤 3 差异清单（手册 ↔ 代码双向检视，2026-11-18）

| # | 方向 | 差异 | 处置 |
|---|---|---|---|
| 差异-1 | 手册→代码 | §4/§5/§6/§8 描述的是交付后状态（锁校验/影子模式/自测脚本尚未落地） | 设计使然（手册与代码同提交上 main）；§4/§6 已如实标注现状，无需改 |
| 差异-2 | 手册遗漏 | 缓存目录路径与清理口径、tar 排除清单未写 | 已补入手册 §2（含 GC 属 P2-1 未做的现状口径） |
| 差异-3 | 代码→手册 | requirements.txt 拟加的上限 `cryptography<46` 与实测锁值 46.0.7 冲突（F-1） | 方案文档已修为 `<47`；requirements.txt 落地在步骤 6 |
| 差异-4 | 核对通过 | §3 四个摘要逐字符比对 ci/build.sh:19-28 一致（手册初稿 amd64 runtime 尾串笔误已当场修正）；§1/§2/§5/§7 全部口径有代码依据 | 无需处置 |

代码→手册反向检视：ci/build.sh 现有全部用户可见行为（env 校验、凭据通道、缓存、
ci-images.txt）均有手册条目；无手册遗漏行为。
