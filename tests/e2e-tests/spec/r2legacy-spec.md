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
