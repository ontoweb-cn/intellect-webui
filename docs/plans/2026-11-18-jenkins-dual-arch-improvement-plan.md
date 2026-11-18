# intellect-webui Jenkins 双架构镜像构建 — 差距分析与提升方案

日期：2026-11-18
范围：`intellect-webui` 仓的 `Jenkinsfile`、`ci/build.sh`、`Dockerfile.Jenkins-{arm64,amd64}`、
`deploy/docker/build_nuitka_{arm64,glibc31}.sh`、CI/运行基底镜像。
对照标准：Jenkins Managed file `multi-arch-ci` 公共流水线使用手册（双架构原生构建 + 统一日期标签合并），
以及 intellect-team 仓 `ci/build.sh` 的同链路最佳实践。

---

## 一、现状：已对齐手册契约的部分（保持不动）

| 契约项 | 现状 | 证据 |
|---|---|---|
| 公共逻辑从 Managed file 加载并归档快照 | ✅ | `Jenkinsfile:3-12` |
| 业务脚本只构建、不登录/推送/合并 | ✅ | `ci/build.sh:144` 只写 `ci-images.txt` |
| 平台变量校验（TARGET_ARCH/IMAGE_REF 等） | ✅ | `ci/build.sh:8-17,35` |
| 双架构镜像摘要固定（防 latest 漂移） | ✅ builder + runtime 均按 digest | `ci/build.sh:19-28` |
| 团队源码统一解析为单提交（发布手册 G-1 的管道侧闭环，非本文 §二 的 G-1） | ✅ `additionalRepositories` + TEAM_SOURCE_SHA 40 位校验 | `Jenkinsfile:26-31`、`ci/build.sh:14-17` |
| Git 凭据不进 URL/构建上下文（askpass） | ✅ | `ci/build.sh:80-98` |
| 失败路径容器诊断 + 缓存原子快照 | ✅ | `ci/build.sh:47-74` |
| 镜像仓库双发布（Harbor + 阿里云） | ✅ mirrors/repositoryMap | `Jenkinsfile:33-39` |

结论：**流水线骨架与手册契约一致，无结构性返工**。以下差距集中在"构建产物一致性、
可追溯性、缓存与基底镜像治理"三个层面。

---

## 二、差距分析

### G-1｜编译期依赖逐构建从网络解析 → 双架构产物可能不同源（P0）

`build_nuitka_glibc31.sh:67-74` 与 `build_nuitka_arm64.sh:61-73` 每次构建执行
`pip install -r requirements.txt` + `pip install $TEAM[all]`，其中：

- `requirements.txt` 只有下限约束（`pyyaml>=6.0`、`cryptography>=42.0`），无上限；
- `intellect-team[all]` 的传递依赖按 team 仓 `pyproject.toml` 的约束从 PyPI **实时解析**，
  team 仓的 `uv.lock` 完全没有参与；
- arm64 与 amd64 是两次独立调度，解析时刻不同 → **同一个 `YYYYMMDD` 日期标签下的两个
  架构镜像，传递依赖版本可能不一致**；
- 同一天二次构建（手册允许的索引预检后覆盖）也会引入与首次构建不同的依赖集。

这与 intellect-team 自己的约束方式（`cargo --locked` / `uv --frozen`，见 team 仓
`ci/build.sh:56` 注释）和 AGENTS.md 的依赖上限钉扎政策不一致，是当前链路里
**唯一可能造成"同标签双架构行为漂移"的根因**。

### G-2｜bundle 导入自检失败不阻断（P0）

`build_nuitka_glibc31.sh:77-78`、`build_nuitka_arm64.sh:76-77`：

```python
python3 -c "import agent; import intellect_cli; import api; import gateway" || \
    { echo "WARNING: import sanity check failed (non-fatal, continuing)"; }
```

agent 栈 import 失败（恰好是 `--include-package-data=agent` 打包错误的信号）后编译照常进行，
产出缺 agent 能力的 `server.bin`，缺陷只能到部署后才暴露（`/api/skills`、`/api/plugins` 404 之类）。
这是成本最低、收益最高的修复点。

### G-3｜构建产物缺镜像级验收（P0，对齐 team 同链路）

team 仓 `ci/build.sh:113-125` 对两个镜像做容器级断言（`test -x ...`）。
webui 仅 `test -s server.bin`（`ci/build.sh:129`）就进 `docker build`，最终镜像没有：

- ELF 架构校验（防缓存串架构 / 错误 builder 生效）；
- `static/`、`intellect_plugins/`、`intellect_tools/` 非空校验（镜像级）；
  `quartz` 已内嵌 server.bin（`--include-data-dir`），镜像断言够不着，
  校验前移到编译前目录检查（P2-3 的 `test -d quartz`）；
- 版本戳 `/apptoo/api/_version.py` 内容与 `webui_sha` 一致性校验；
- （可选）容器内起进程打 `/health` 的启动探针。

### G-4｜"webui tag ↔ team main 不前进"的约束仍靠人工纪律（P1）

发布手册 §1 ②b 要求"webui 仓先打同号 tag，且 team main 不得前进"，但没有任何机器校验：
`TEAM_SOURCE_SHA` 是构建时由公共库统一解析的，webui 的 tag 里**没有记录**它期望内嵌的
team 提交。tag 与构建之间 team main 前进 → 镜像内嵌了未发布的 team 代码，且事后无从发现。
同时镜像内只写了 webui sha（`Dockerfile.Jenkins-*:43-45` 的 `INTELLECT_VERSION`），
运行中的容器无法自报内嵌的 team 提交，故障表"webui 版本与 team 不配套"只能靠仓库考古排查。

### G-5｜基底镜像源文件与实际部署漂移、无轮换规程（P1）

- `deploy/docker/Dockerfile.runtime-arm64` 基于 `node:22-bookworm-slim`（GLIBC 2.36），
  但 `Dockerfile.runtime-amd64:17` 却写"与 arm64 集群的 runtime-arm64-24 做法一致（GLIBC 2.39）"，
  `ci/build.sh:21` 钉的又是 `runtime-arm64-24` —— 三处口径互相矛盾；
- 4 个被摘要钉死的镜像（builder×2、runtime×2）没有"重建 → 推送 → 摘要回填"的文档化规程，
  也没有 CI 任务保证基底随安全更新轮换，摘要会成为长期僵尸；
- `Dockerfile.Jenkins-arm64:20` 默认 ARG 是 `harbor.test.wust.edu.cn/...:latest`、
  `Dockerfile.Jenkins-amd64:22` 是 `ai-harbor.wust.edu.cn/...:latest` —— 两个过时域名 +
  浮动 `latest`，Jenkins 传参时不生效，但本地/误操作构建会拉错基底。

### G-6｜缓存治理：成功路径非原子、无容量上限、Nuitka 缓存只持久化一半（P2）

- 失败路径有"快照→替换"原子写（`ci/build.sh:60-69`），成功路径却直接
  `docker cp ... "$cache_dir/"`（`ci/build.sh:130`）：构建成功后若流水线被取消/节点中断，
  半份 `server.build` 会污染下一次恢复；
- 恢复时无完整性校验（无 marker）；
- `cache_dir` 无 GC，长期只增不减；
- Nuitka 自己的缓存（ccache、下载件）在容器 HOME 内，每次构建丢弃；只有 `server.build`
  目录被持久化，增量复用不完整；`--assume-yes-for-downloads`（glibc31:94）允许构建期
  联网下载组件，缓存在 HOME 里同样不持久。

### G-7｜与 team 仓同链路的健壮性差异（P2，逐条小改）

| 项 | team 仓做法 | webui 现状 |
|---|---|---|
| 编译容器用户 | `--user uid:gid` 非 root（team build.sh:60-63） | root（系统 Python 安装所致，build.sh:101-103 注释自认） |
| workspace 路径守卫 | 校验 `/home/jenkins/agent/workspace/*`（team build.sh:24-27） | 无守卫，直接假设 `/home/jenkins/agent/ci-cache` 布局 |
| runtime 基底校验 | — | builder 做了 `linux/$TARGET_ARCH` 检查（build.sh:106），runtime 只靠 digest 未预拉校验 |
| 工具链底座 | 两架构统一 Ubuntu 24.04 | arm64=bookworm(GLIBC 2.36) / amd64=ubuntu24(GLIBC 2.39)，运行时基底口径也未对齐（见 G-5） |
| pip 下载缓存 | UV_CACHE_DIR 持久化到任务卷 | `--no-cache-dir` + 未挂载 pip 缓存，每次全量联网 |
| 超时参数 | Jenkins 任务参数 `MULTI_ARCH_TIMEOUT_MINUTES` 可调 | 保留参数入口存在但 webui 任务未配置（P1-3 补齐；D-2 已定策） |

---

## 三、提升方案

### P0 — 产物正确性（本迭代完成，均为 ci 脚本内小改）

**P0-1 导入自检改为致命**
- 改 `build_nuitka_glibc31.sh:77-78`、`build_nuitka_arm64.sh:76-77`：自检失败
  `exit 1`，错误信息给出"agent 栈未正确安装"的排查提示。
- 验收：人为破坏 team 安装（如卸载 agent 包）后构建在自检步失败，无 `server.bin` 产出。

**P0-2 依赖锁定：把 team 的 `uv.lock` 接进双架构安装**
- team 源码已在 `$TEAM`（构建期已按同一提交检出），在编译脚本安装 `TEAM[all]` 前加：
  ```bash
  uv export --project "$TEAM" --extra all --no-dev --locked --no-hashes \
      -o /build/team-constraints.txt
  ```
  三个旗标缺一不可（2026-11-18 第二轮评审修正）：
  - `--extra all`：精确对应 pip 安装的 `TEAM[all]`。`uv export` 默认只导出基础依赖组
    （漏掉 extra，静默缺失比没有锁更危险）；而 `--all-extras` 会连 `termux-all` 等
    无关 extra 一起拖入，约束面过宽——用 `--extra all` 而非 `--all-extras`。
  - `--locked`（而非 `--frozen`）：lock 与 pyproject 不同步时**报错退出**；`--frozen`
    会静默导出陈旧 lock——那与 §六"webui 构建会在导出步失败"的期望行为直接矛盾。
    T-1 仍保留在 team 侧（归因更早），此处是第二道兜底。
  - `--no-dev`：team 的开发依赖不混入生产约束。
- 之后所有 `pip install` 统一加 `-c /build/team-constraints.txt`，requirements.txt
  按 AGENTS.md 政策补上限（`pyyaml>=6.0,<7`、`cryptography>=42,<47`——上限经
  2026-11-18 实测锁值修正：锁钉 cryptography==46.0.7，原拟 `<46` 会与约束文件冲突，
  见测试报告 F-1）。
- 前置条件：builder 镜像（arm64/amd64 两份）需预装 uv → 必须走一次基底镜像重建
  与摘要回填，即 **P1-2 的轮换 SOP 需先于本项或同批完成**（见 §四 依赖关系修订）。
- 已知局限（接受）：`--no-hashes` 导出只锁版本不锁哈希，供应链校验弱于 team 仓
  `uv sync --frozen` 的哈希级验证。如需补齐，后续可在 builder 内改用
  `uv sync --frozen --extra all` 建 venv、Nuitka 直接指向该 venv（webui 自身
  requirements 仍走 constraints）——列为 P2 备选，本期不展开。
- 效果：两个架构对**同一 team 提交**用**同一份锁**解析，日期标签下双架构依赖集一致。
- 验收：连续两次触发构建（或对比两架构日志），pip 安装清单的版本完全一致；
  且约束文件条目数明显大于 requirements.txt 条目数（证明 `[all]` extra 已覆盖）。

**P0-3 镜像级验收（对齐 team 链路）**
- ELF 架构断言放在**编译容器内**（builder 自带 binutils；宿主 Agent 不保证有 `file`），
  编译脚本产出 `server.bin` 后立即校验：
  ```bash
  # build_nuitka_*.sh 末尾；arm64 期望 aarch64，amd64 期望 x86-64
  readelf -h "$OUT/server.bin" | grep -q "Machine:[[:space:]]*<期望架构>"
  ```
- `docker build` 之后、写 `ci-images.txt` 之前增加镜像断言块（变量经 `-e` 传入，
  避免在单引号脚本里拼 Shell 字符串）：
  ```bash
  docker run --rm --entrypoint /bin/sh -e EXPECTED_SHA="$webui_sha" "$IMAGE_REF" -ec '
    test -x /apptoo/server.bin
    test -f /apptoo/api/_version.py
    grep -q "$EXPECTED_SHA" /apptoo/api/_version.py
    test -n "$(ls -A /apptoo/static/ 2>/dev/null)"
    test "$(ls -A /opt/intellect/plugins | wc -l)" -gt 0
    test "$(ls -A /opt/intellect/tools | wc -l)" -gt 0
  '
  ```
- 可选增强（配置开关 `WEBUI_BOOT_SMOKE=1`）：容器内以随机端口起 `server.bin`，
  `curl /health` 通过即销毁；默认关闭以控制构建时长。
- 验收：错误架构二进制 / 空插件目录的故障注入能在构建期被拦截。

### P1 — 版本治理与可追溯

**P1-1 team 提交锁定文件 + 镜像内双版本戳（把 ②b 从纪律变成机器约束）**
- 发版打 tag 的同一步提交 `ci/team-source.lock`：
  ```
  # 由发布脚本写入；构建时 TEAM_SOURCE_SHA 必须与其一致
  TEAM_SOURCE_SHA=<40位>
  ```
- `ci/build.sh` 校验语义（瞬态锁，2026-11-18 第二轮评审修正）：**lock 存在即强制**——
  TEAM_SOURCE_SHA 与 lock 不一致 → 构建失败，提示"存在未消费的发布锁
  `ci/team-source.lock`，team main 已前进"；lock 缺失则跳过（日常 main 构建）。
  不存在"发版构建走 tag"的分支——D-1 已定策构建只走 main。
- **lock 生命周期（关键，初版遗漏）**：lock 只覆盖"打 tag → 发版构建完成"窗口，
  由 T-3 脚本在镜像双戳核验通过后**自动删除**。若锁永久留在 main，两次发版之间的
  所有日常构建都会因 team main 前进而必然失败——首发版即卡死整条流水线。
- `Dockerfile.Jenkins-*` 增加第二个 ARG：`ARG TEAM_SOURCE_SHA=unknown`，版本戳同时写入：
  ```python
  __version__ = '<webui_sha>'
  __team_source_sha__ = '<TEAM_SOURCE_SHA>'
  ```
  并加 OCI labels（`org.opencontainers.image.revision`、自定义 `ai.intellect.team-source-sha`、
  两个基底镜像摘要），Harbor 与运行态均可自查配套关系，故障表排查从"考古"变"一条命令"。
- 验收：lock 与解析 SHA 不一致的故障注入被拦截；`docker inspect` 可读双 sha。
- 已知边界（已定策，2026-11-18 依据 multi-arch-ci 手册 §2/§3 分析）：lock 文件提交在
  main 上，会使发版构建点 = tag 提交 +1（纯文档提交）。**接受该偏移**，发布说明记录
  实际构建提交（T-3 帮助脚本固化）。理由：手册契约下主仓 ref 由任务 SCM 的 Branch
  Specifier（分支语义）决定、`ci.call` 无 ref 入参；且 `additionalRepositories` 仅支持
  `branch: 'main'` 解析——即使主仓走 tag，TEAM 仍解析 main HEAD，偏移防不住。
  保留核实途径：从最近一次构建归档的 `.multi-arch-ci/public-pipeline.groovy` 快照
  （手册 §1）确认内部是否支持附加仓 revision 钉扎；若支持且平台管理员开放，再评估
  tag 构建方案。

**P1-2 基底镜像治理文档 + 摘要轮换规程**
- 新增 `docs/ci-dual-arch.md`：管道拓扑、环境变量契约、**4 个钉扎摘要清单**、
  "重建基底 → 推送 → 回填摘要"的操作步骤（builder：`Dockerfile.ci-build-*`；
  runtime：`Dockerfile.runtime-*`）、同日重建的索引预检语义、缓存类故障表。
- 同步修订三处 GLIBC 口径矛盾（G-5 第一条），明确 arm64 runtime 基底的真实 GLIBC；
  `Dockerfile.Jenkins-*` 默认 ARG 统一为 `hub.wust.edu.cn/intellect/...` 并注明
  "Jenkins 路径必须传 digest"（或改为缺失即报错）。
- 验收：按文档能由一名不熟悉历史的同事完成一次基底轮换并成功构建。

**P1-3 超时调参入口（已定策，2026-11-18 依据手册 §4：走参数，零仓库改动）**
- 公共库不透传通用 params，但内置保留参数 `MULTI_ARCH_TIMEOUT_MINUTES` 的按任务
  通用读取逻辑（手册 §4："其他任务未设置该参数时，继续读取各自 Jenkinsfile 的
  timeoutMinutes"）。
- 动作：仅在 Jenkins 的 intellect-webui 任务配置加同名字符串参数（默认 720）；
  Jenkinsfile 保持 `timeoutMinutes: 720` 不动——它就是无参数时的兜底，与手册语义一致。
  严禁在 Jenkinsfile 里自行 `params.XXX` 拼接（与公共库的读取逻辑重复且易漂移）。
- P1-2 文档补一行：WebUI 超时参数与 Team 同名同机制，临时拉长构建用任务参数、
  不改仓库。

### P2 — 缓存、资源与长期健壮性

**P2-1 缓存原子化与 GC**
- 成功路径复用失败路径的"快照→替换"模式；恢复前校验 marker 文件
  （`server.build/.cache-complete`，复制完成后写入）。
- 构建开始时检查 `cache_dir` 容量，超过阈值（如 20 GiB）先清后建。
- 编译脚本设置 `NUITKA_CACHE_DIR=/build/server.build/nuitka-cache`（随 server.build 一起
  经 docker cp 持久化；Nuitka 的 ccache/download 子缓存随之落位，无挂载冲突）；
  builder 预装 ccache 后移除 `--assume-yes-for-downloads` 的联网下载需求。
- pip 下载缓存：~~`PIP_CACHE_DIR` 指向挂载卷~~（第二轮评审修正：编译容器按
  `ci/build.sh:101-103` 的设计不挂载任何宿主目录，该项与自家隔离约束冲突）。
  **并入 P2-2**：依赖烘焙进 builder 后构建期 pip 安装消失，pip 缓存失去意义；
  过渡期如需提速，可对 pip 缓存目录做 docker cp 往返（成本收益需实测，非必做）。

**P2-2 编译容器非 root 化（对齐 team）**
- 中期项：把 `pip install` 的固定依赖集烘焙进 builder 镜像（随 P0-2 锁定文件一起重建），
  构建期不再装系统包 → `docker run --user "$uid:$gid"` 可用；连带消除 G-6 的每构建全量
  网络安装，构建时长显著下降。

**P2-3 零散守卫补齐**
- runtime 基底 `docker pull` + `linux/$TARGET_ARCH` 校验（对称于 builder）。
- workspace 布局守卫（对齐 team 的 `/home/jenkins/agent/workspace/*` 前缀检查）。
- tar 兜底排除 `node_modules`、`*.log`；`test -d quartz` 失败前置（Nuitka
  `--include-data-dir=quartz=quartz` 依赖它）。
- 中期：arm64 builder/runtime 底座升级到 Ubuntu 24.04，与 amd64 及 team 链路对齐。

---

## 四、intellect-team 仓配套改造（跨仓工作项）

本方案的多项前提落在 intellect-team 仓，webui 单侧无法闭环。已核实的事实：
team 构建自身走 `uv sync --frozen --extra production`（锁是权威），但 **scripts/ 与
.github/workflows/（含 tests.yml、supply-chain-audit.yml 等 10 个 workflow）均无
`uv lock --check` 类新鲜度校验**；team 的 4 份 `Dockerfile.Jenkins-*`（python/gateway
× arm64/amd64）**均无** git revision 标签；发布流程（发布手册 §1 ②b）是纯人工步骤，
无 webui 打 tag 自动化。

**T-1｜CI 增加 `uv.lock` 新鲜度校验（P1，webui P0-2 的前提保护）**
- team 仓 CI（`scripts/run_tests.sh` 或对应 workflow）增加 `uv lock --check`：
  pyproject 与 lock 不同步时失败。
- 动机：webui 构建将改为消费 team 的 `uv.lock`（P0-2），若 team 侧允许 lock 漂移，
  webui 双架构构建会在 export 步随机失败。校验放在 team 侧失败，比在 webui
  构建期失败更早、更可归因。
- 验收：人为修改 pyproject 依赖不更新 lock，team CI 红灯。

**T-2｜team 镜像补 git revision 标签（P1，与 webui P1-1 对账对称）**
- `Dockerfile.Jenkins-*` / `Dockerfile.gateway.Jenkins-*` 增加
  `ARG SOURCE_SHA` + OCI label `org.opencontainers.image.revision`（ci/build.sh
  传入 `git rev-parse HEAD`）。
- 动机：当前 webui 镜像内嵌 team **源码 sha**，而 team 镜像只有**日期版本**，
  两侧无法直接对账"这组镜像是否同一 team 提交"——只能查 Jenkins 的
  `source-locks.json` 归档。两端都打 sha 后，一条 `docker inspect` 完成配套审计。
- 验收：team 镜像 `docker inspect` 可读 revision，且与**该次构建的
  `source-locks.json` 记录一致**。不与 webui 镜像的 team-source-sha 直接画等号——
  同日两次构建之间 team main 可能推进，相等是巧合而非契约（第二轮评审修正）；
  配套审计的正确姿势是两端各自"label ↔ 各自 source-locks.json 条目"对账。

**T-3｜发布手册 ②b 增补（P1，把新约束写进操作规程）**
- §1 ②b 打同号 tag 的同一步，增加"写入 `intellect-webui/ci/team-source.lock` 并提交"
  （内容 = 当时 team main 的 `git rev-parse HEAD`）；可顺手提供一个
  `scripts/tag-webui-release.sh` 帮助脚本把打 tag、写 lock、push 三步固化。
- §4 故障表"webui 版本与 team 不配套"的排查动作更新为：
  `docker inspect <webui镜像>` 读双 sha 与 team 镜像 revision 对账（替代仓库考古）。
- 验收：按更新后的手册执行一次发版演练，lock 写入与对账命令均可用。

**不改造项（确认无需 team 侧动作）**
- `[all]` extra 与 `uv.lock` 覆盖：已核实存在且 lock 在仓内（626 KB），P0-2 直接可用。
- 团队镜像交付方式（Nuitka 二进制、日期标签）：webui 消费的是 team 源码而非镜像，
  构建链路无需 team 改动。

---

## 五、落地顺序与依赖关系

```
第一批（立即，互不依赖）
  P0-1（10 分钟）┐
                ├──→ 不再产出坏镜像
  P0-3（半天）  ┘

第二批（P0-2 的两个前置，互不依赖）
  P1-2 轮换 SOP（半天，builder 重建加 uv）┐
                                          ├──→ P0-2（1 天）
  T-1（team 侧，半小时，lock 校验先行）   ┘

第三批（互为对账两端，同批合入）
  P1-1（1 天，webui）↔ T-2（team 侧，半天）

其余（无相互依赖）
  P1-2 文档部分（半天，口径修订）
  P1-3（半小时，纯 Jenkins 任务配置）
  T-3（team 侧，1 小时，依赖 P1-1；含 lock 生命周期自动化——写入/核验/删除）
P2-*（按迭代排期；P2-2 依赖 P0-2 的锁定机制）
```

关键依赖修订（相对初版）：**P1-2 的轮换 SOP 提前**——P0-2 要在 builder 镜像里预装
uv，而 builder 是摘要钉扎的，必须先有"重建→推送→回填摘要"的规程再动它；
**T-1 提前到 P0-2 生效前合入**——否则 webui 构建开始消费 lock 后，team 侧 lock
漂移会直接打挂 webui 构建且无人归因。

## 六、风险与边界

- 跨仓库发布无事务回滚（手册明示）：P1-1 只能保证"配套关系可发现、可拦截构建"，
  不能回滚已推送的镜像 —— 发布顺序（②b 先行）仍需保留在发布手册。
- `uv export --frozen` 要求 team 仓 `uv.lock` 与 `pyproject.toml` 同步；若 team 侧出现
  lock 漂移，webui 构建会在导出步失败 —— 期望行为是**漂移先在 team CI 被拦截**（T-1），
  webui 构建期失败只是兜底（失败仍早于坏镜像，但归因成本更高）。
- 启动探针（P0-3 可选项）会拉长构建 ~1-2 分钟，默认关闭、按需开启。

---

## 七、决策记录（2026-11-18，遗留开放问题全部处置）

| # | 问题 | 决策 | 依据与影响 |
|---|---|---|---|
| D-1 | 公共库能否支持从 tag 构建 | **不能（按手册契约）。接受 tag+1 偏移**，发布说明记录实际构建提交 | 手册 §2：Branch Specifier 为分支语义，`ci.call` 无 ref 入参；§3：`additionalRepositories` 仅按 `branch: 'main'` 解析——主仓走 tag 也防不住 TEAM 解析 main HEAD，tag 构建无法消除偏移根源。发布说明记录由 T-3 帮助脚本固化。保留核实途径：从构建归档的 `public-pipeline.groovy` 快照确认内部是否支持附加仓 revision 钉扎；若支持且平台管理员开放，再评估 tag 构建方案（届时 D-1 可翻案） |
| D-2 | 公共库是否透传 Jenkins params | **不透传通用 params；保留参数 `MULTI_ARCH_TIMEOUT_MINUTES` 按任务通用生效**。P1-3 走参数、零仓库改动 | 手册 §4："其他任务未设置该参数时，继续读取各自 Jenkinsfile 的 timeoutMinutes"。动作：仅 Jenkins 任务配置加同名字符串参数（默认 720）；Jenkinsfile 保持 `timeoutMinutes: 720` 兜底；严禁 Jenkinsfile 自行 `params.XXX` 拼接（与公共库读取逻辑重复且易漂移） |
| D-3 | hash 级供应链校验（P0-2 已知局限的 venv 路线） | **本期不做**，保留为 P2 备选 | 版本级一致性（本期目标）已由 P0-2 的 constraints 达成；哈希校验属供应链纵深，改动面横跨两架构编译脚本 + builder 镜像重建。重估触发条件：① 组织级供应链政策（AGENTS.md 钉扎政策同类）明确扩展到 webui 仓；② P0-2 落地后仍观测到版本级漂移事故 |
| D-4 | 启动探针（P0-3 可选项）默认关闭 | **接受，默认关闭** | 构建期职责止于结构断言（ELF 架构/版本戳/静态资源/插件工具非空）；在线行为验证归部署面——team 仓 `verify-deployment.sh` F⑤ 与 PostSync Job② 已覆盖 webui 在线探针，双层职责不重复。开启条件：同一缺陷类别连续两次穿透构建期验收直达部署期，届时把探针纳入必选 |

处置汇总：4 项全部关闭——D-1/D-2 由 multi-arch-ci 手册证据定策，D-3/D-4 按防线分析
采纳默认方案，均附重估触发条件。原"需要平台管理员拍板"的事项仅剩一项且为可选项：
**取回一次构建归档的 `public-pipeline.groovy` 快照核实附加仓 revision 钉扎能力**
（影响 D-1 是否翻案，不影响本期实施）。
