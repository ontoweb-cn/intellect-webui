# `auth.json` 全面弃用迁移 PR 计划（W5–W7）

> **Canonical copy lives in intellect-agent:**  
> [`intellect-agent/docs/plans/auth-json-deprecation-pr-plan.md`](../../../intellect-agent/docs/plans/auth-json-deprecation-pr-plan.md)

本文件为 **intellect-webui** 侧 stub。

---

## 修订摘要（2026-06-04）

前置 [oauth-db-only-migration-pr-plan.md](oauth-db-only-migration-pr-plan.md) 已完成 **A4 / W4**（模型 OAuth 双写 DB + Settings `has_token`）。本里程碑完成 **运行时不再依赖 `auth.json`**。

---

## WebUI PR 一览

| PR | 要点 | 依赖 Agent |
|----|------|------------|
| **W5** | Providers / `api/oauth` 状态只认 DB；Model Auth 认证态 | **A5** ✅ |
| **W6** | Onboarding Codex 停写 `auth.json`（`should_write_auth_json`） | **A6** ✅ |
| **W7** | disconnect / persist / onboarding 默认 DB；`tests/test_oauth_disconnect_pool.py` | **A7–A10** ✅ |

---

## 与现网行为对照

| 现状（W4 后） | 目标（W5–W7 后） |
|---------------|------------------|
| Codex 设备码双写 `auth.json` + `oauth_tokens` | 仅写 DB |
| `api/providers.py` 部分仍间接依赖 `get_auth_status` → 文件 | 仅 DB / pool 表 |
| `static/panels.js` 部分 OAuth 提示提及 config.yaml / auth | 文案改为 Settings / `intellect auth` |
| `tests/*credential_pool*` 大量 `auth.json` fixture | isolated DB / tmp `INTELLECT_HOME` |

---

## 联调（WebUI 侧）

1. A6 完成后：Codex onboarding 成功，`~/.intellect/auth.json` mtime 不变。  
2. Settings → Providers：OpenAI Codex 与 Settings → Auth Services → Model Auth 状态一致。  
3. Disconnect OAuth：登录态清除，刷新后模型 picker 无 Codex 凭证。  

完整 10 项清单见 agent 主文档 **§9**；跟进任务见 [oauth-follow-up-tasks.md](oauth-follow-up-tasks.md)。
