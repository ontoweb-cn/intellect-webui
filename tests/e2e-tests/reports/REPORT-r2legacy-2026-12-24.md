# Spec：轮 2 余项 → legacy 删除 → 发版 v0.8.25（九步批准门，2026-12-24）

## 批准（owner 选定）
全量范围；发版按手动流（toolkit wheel GitHub 手发 + sha256 回填 lock；
标签按 team→webui 顺序推 Gitee）；生产 values 准备后集群部署由 owner 手动。

## 批次与交付

| 批次 | 内容 | 状态 |
|------|------|------|
| A1 audit | gateway GET /api/members/audit（manager 闸 + list_audit_log_filtered 过滤查询 + display_name 网关侧富化）+ webui `_get_member_audit` 网关分支 | ✅ 实机验证（admin 200 富化条目/成员 403） |
| A2 teams | **调研推翻前提**：api_server 面已有完整 /api/teams CRUD（list/create/get/patch/delete，{team_ref} 解析 id+slug）——members_api 重复注册引发路由冲突 panic，已回退；webui `_get_me_teams`/`_get_team_detail` 网关代理直连 api_server 既有面；闸补 teams 前缀通道 | ✅（teams 域随 members.teams.enabled 配置关闭而隐藏，开启即生效） |
| B identities | gateway DELETE identities 补末身份守卫（无密码成员删末身份→409 last_identity）；webui `_get_identities`/`_delete_identity` 网关代理（provider oauth: 前缀剥除镜像 rust 语义） | ✅（守卫特定状态构造见 R6-1） |
| C legacy | 核对结论：python 会话回退 batch 3 已删（docstring 明证）；`_member_login_provider_id` 非孤儿（推理身份注入仍消费）——不删，记忆已修正 | ✅ |
| D 发版 | toolkit v0.8.25（pyproject bump+tag+wheel 构建+GitHub Release 手发）→ team 8 版本位 bump + ci/toolkit-wheel.lock 重锁（sha256=e0b34e68…，GitHub 主源/wust 边缘回退）+ tag → webui ci/team-source.lock 重建（team main@81a05ce6）+ tag | ✅ 三仓标签全推 Gitee |

## 受限注记
- R6-1：identity 末身份守卫的实机 409 验证需「无密码成员+恰好 1 个身份」状态，
  dev 环境未构造（代码级验证+编译通过）；生产验证留给真实 SSO 流程。
- R6-2：Jenkins（cs4.wust.edu.cn）评审期间不可达——v0.8.25 镜像构建未触发，
  values-aiwust.yaml 的 tag bump 与构建号注释待网络恢复后由 owner 执行：
  gateway tag "0.8.24"→"0.8.25"（~#74）、webui tag "0.8.24-arm64"→"0.8.25-arm64"（~#32）。
- R6-3：toolkit github main 与 gitee main 历史分叉（ontoweb-cn 独立演进）——
  Release 挂 tag 不受影响；main 对齐另行处理。
- R6-4：teams 面板在本部署随 members.teams.enabled=false 隐藏；代理分支已就位，
  开启配置即走 gateway 面。

## 验证
run_checks 48/48；audit/teams/identities 经 webui 代理实机全通；三仓标签：
toolkit v0.8.25（91ce02e）、team v0.8.25（81a05ce6）、webui v0.8.25（0996236）。

## v0.8.26 滚进与生产发版（2026-12-24 续）

- 触发：v0.8.25 标签（team 81a05ce6 / webui 0996236）未产出可用镜像——team-release #74/#75/#76 失败（buildx 无输出 / 工具层 wheel GitHub 拉取超时或 sha 不符且 lock 无 url_fallback）；webui-release #33 失败（team main 已前进 0161dae3 触发锁校验）；且 webui v0.8.25 含 Plugins 侧栏 `_PLUGIN_HOST_UNAVAILABLE_MSG` 自赋值 NameError（`api/plugins_manage.py`，27ae17e 引入）——所有 `/api/plugins/manage/*`（含 `/list`）导入即 500。
- Plugins 侧栏修复：`7f60617` 恢复中文 503 业务文案常量 + `tests/test_plugins_manage_runtime.py` 2 条回归（常量非空字符串 + 宿主缺失 GET 503 而非 500）；合入 webui main `68cc74b`（含 `1c737a0` 文档归档）。
- 轮 2 余项收口：gateway `9feab9a0`（DELETE `/api/members/me/identities` 末身份守卫→409 `last_identity`；audit `actor_display_name`/`target_display_name` 优先级 display_name→login_name→id 对齐 python）；webui `0d5a6cb`（`_gateway_managed_member_path` DELETE identity 路径闸长 3→4 修正，无包形态不再 503）。
- 发版 v0.8.26：toolkit 沿用 v0.8.25；wheel 发布到边缘 `https://ai.wust.edu.cn/wheel/`（sha256=e0b34e68…）；team `ff5a460d`（版本 8 位 bump + lock 补 `url_fallback`）tag v0.8.26；webui `294cba1`（`ci/team-source.lock`=ff5a460d）tag v0.8.26 → 构建后清锁 `9c34345`。
- Jenkins 构建（owner 授权全自动到部署验证）：
  - team-release **#78 SUCCESS**（20261224-78-ff5a460d-8dde4fa7d6ff，别名 `0.8.26`，digest `sha256:2d7c1c2b…`，linux/arm64+amd64；arm64 分支 GitHub 下载 wheel 3 连超时后 `url_fallback` 命中边缘源并 sha 校验通过；#77 因 huawei 节点通道断连卡死 ABORTED）。
  - webui-release **#34 SUCCESS**（`0.8.26-arm64`，digest `sha256:6fa669a0…`；双戳核验 revision=294cba14/team-source-sha=ff5a460d/release-tag=v0.8.26）。
- 生产部署：team main `3f2acd29` 提版 `values-aiwust.yaml`（gateway 0.8.26 / webui 0.8.26-arm64）；ArgoCD `intellect-team` sync **Succeeded**（3m26s，PostSync `intellect-postsync-verify` Succeeded）；线上 Pod 运行 gateway v0.8.26（日志 `Intellect Gateway v0.8.26`，2/2）与 webui 0.8.26-arm64；webui pod 内 `api/_version.py` 双戳匹配且 `import api.plugins_manage` 成功（`_PLUGIN_HOST_UNAVAILABLE_MSG` 为 str）；`deploy/verify-deployment.sh`：PASS=24 FAIL=0 WARN=2 SKIP=5（F①/②/③/⑤ 全 PASS）。
- 受限注记：R6-1 实机 409 需「无密码成员+恰好 1 身份」构造（代码级单测 `last_identity_guard_matrix` 覆盖）；`deploy/verify-deployment.sh` 两项 WARN 为脚本 E 段源码读取项（本次仅验证部署态）。
