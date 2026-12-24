# 调研笔记：轮 2 余项 → legacy 删除 → 发版 v0.8.25（九步步骤 1）

日期：2026-12-24　模块代号 r2legacy　冻结依据：设计文档 §10.3.2/§10.4（v1.5）

## 批次 A：轮 2 冻结缺口（audit + teams）

- gateway 存储层**已齐备**：teams.rs 12 方法（create/get/list/archive/update/
  add_member/remove_member/get_members/get_member_role/get_teams_for_member/
  get_team_by_source/get_team_by_slug）；members.rs `list_audit_log(limit)`。
- gateway 缺的是**路由**：GET /api/members/audit（admin 闸）+
  /api/members/{id}/teams（GET/POST/DELETE，成员-团队关联管理）。
- webui 侧 python 函数：`_get_member_audit`(4247)、`_get_me_teams`(4801)、
  `_get_team_detail`(4907) → 网关分支（kanban/cron 同模式）。
- 已确认 gateway identities GET+DELETE 路由存在（§10.3.2 已有清单）。

## 批次 B：identities 跨栈契约对齐

- 冲突点：python `provider='oauth:{name}'` vs rust `provider={name}`（identity
  表 provider 列语义），webui `_get_identities`/`_delete_identity`(4505/4565)
  走 python 路径。
- 末身份守卫：webui「末身份无密码不可解绑」gateway 缺失。
- 方案：gateway DELETE identities 补末身份守卫（无密码成员禁删末身份→409）；
  webui 网关分支按 rust 语义适配（provider 不加 oauth: 前缀）；列表代理原样中继。

## 批次 C：legacy resolve 删除（缩水）

- **发现**：legacy python 会话回退已在 W-5 batch 3 删除（resolve_member_id
  docstring 明证）——记忆中的待办实际已过期。
- `_member_login_provider_id`(3462) 非孤儿：3690 推理身份注入（B4/B5 域，
  轮 3 范围）仍消费 → **不删**。
- 批次 C 缩水为：验证性核对（无残余 legacy 句柄解析）+ 记忆修正。

## 批次 D：发版 v0.8.25（发版约定见 release-tag-conventions 记忆）

- team：Rust workspace version + pyproject delivery domain bump → 0.8.25，
  构建，tag v0.8.25 推 Gitee（先于 webui）
- toolkit：version 0.8.24→0.8.25，uv build wheel，GitHub Release 手发 +
  sha256 回填 team lock（share/wheels 校验链）
- webui：bump + tag v0.8.25（禁止同 commit 双标签）
- 生产：手动 values commit（gateway/webui 镜像 tag）→ 集群同步
