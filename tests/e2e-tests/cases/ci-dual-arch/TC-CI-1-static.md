# TC-CI-1 静态门禁组

前置：仓库工作副本；隔离：全部只读源码扫描；R6：shellcheck 缺失，降级 bash -n + 扫描规则。

## TC-CI-101 bash -n 全脚本零错误
| 项 | 内容 |
|---|---|
| 目的 | 语法门禁：被改脚本全部可解析 |
| 前置条件 | bash 5.1 |
| 测试数据 | ci/build.sh、ci/tag-release.sh、ci/export-team-constraints.sh、ci/image-checks.sh、deploy/docker/build_nuitka_{arm64,glibc31}.sh |
| 优先级 | P0 |

| # | 操作 | 预期 | 截图/证据 |
|---|---|---|---|
| 1 | `bash -n <每个脚本>` | 每个退出码 0，无 stderr | `execution-*.log` 中 bash-n 段 |

## TC-CI-102 凭据不落盘扫描
| 项 | 内容 |
|---|---|
| 目的 | GIT_TOKEN/GIT_USER 不进命令参数、URL、镜像上下文 |
| 前置条件 | grep |
| 优先级 | P0 |

| # | 操作 | 预期 | 证据 |
|---|---|---|---|
| 1 | grep 扫描 ci/*.sh、deploy/docker/*.sh 中 `set -x`（显式启用回显） | 0 处 | 执行日志 |
| 2 | grep 扫描 `GIT_TOKEN` 使用点 | 仅出现在 askpass heredoc 内与 `: "${GIT_TOKEN}"` 校验，无 `--token=`/URL 拼接 | 执行日志 |
| 3 | `docker build` 上下文（$context 目录）构造代码行核查 | 仅 server.bin/static/deploy 脚本/Dockerfile/plugins/tools，无 .env、无 askpass 残留 | 执行日志 |

## TC-CI-103 P0-1 自检致命化（实施前预期 FAIL）
| 项 | 内容 |
|---|---|
| 目的 | bundle 导入自检失败必须阻断编译 |
| 优先级 | P0 |

| # | 操作 | 预期 | 证据 |
|---|---|---|---|
| 1 | grep build_nuitka_{arm64,glibc31}.sh | `non-fatal` 字样 0 处 | 执行日志 |
| 2 | grep 自检段 | 失败路径 `exit 1` + 排障提示文案 | 执行日志 |
