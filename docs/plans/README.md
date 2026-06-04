# intellect-webui 开发计划索引

> 最后更新: 2026-06-03（Profile 管理临时屏蔽恢复手册已录入）

---

## 已完成

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `crystalline-twirling-quilt.md` | hermes-webui 14 项修复移植 + STATE_DIR 漂移修复 | ✅ 完成 |
| `validate-id-fix-plan.md` | member_id 迁移：slug → agent hex id | ✅ 完成 |
| `webui-validate-id-dev-plan.md` | WebUI 端 validate-id 开发计划 | ✅ 完成 |
| `oauth-follow-up-tasks.md` | OAuth v0.4.1 后 agent/webui 待办与联调清单 | 🔄 进行中 |
| `fix-code-review-bugs.md` | member_id 迁移 Code Review 7 项修复 | ✅ 完成 |
| `member-id-code-review-findings.md` | Code Review 发现的 7 项缺陷 | ✅ 完成 |
| `members-toggle-ui-plan.md` | Settings → 多用户开关 + Bootstrap 对话框 | ✅ 完成 |
| `code-review-fixes-2026-06-02.md` | 多用户开关 Code Review 8 项修复 + loopback 敏感 API 测试 | ✅ 完成 |

## 运维 / 临时门控

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `profile-management-disabled-restore.md` | Profile 管理屏蔽 — **WebUI 索引**；完整文件/函数清单见 intellect-agent 同主题文档 | 📋 参考 |

## 进行中 / 待开发

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `oauth-db-only-migration-pr-plan.md` | OAuth 只配 DB + 内置目录（企微/钉钉/飞书）+ `intellect setup` 种子 — **WebUI stub** | 📋 待实施 |
| `sidebar-avatar-slow-fix.md` | Sidebar + Avatar 更新慢修复 + 团队/项目管理员 | 🔄 4 项优化已完成，管理员功能待开发 |
| `webui-agent-gap-analysis.md` | intellect-webui ↔ agent 协议差异分析 | ⏳ 待推进 |
| `session-member-isolation-plan.md` | 多用户会话隔离加固（A–E 阶段） | ⏳ 待实施 |

## 已完成的功能清单

### 多用户系统
- [x] Settings → Members & OAuth 多用户滑动开关
- [x] Bootstrap 对话框（成员 ID + 密码 + Teams/Projects 开关）
- [x] Bootstrap 创建成员 + owner 角色 + 密码
- [x] `members.enabled` 仅在 bootstrap 成功后写入
- [x] 单用户模式无密码时锁定多用户开关
- [x] Loopback 限制：`POST /api/config`（仅 `members.*`）、`POST /api/members/bootstrap`、远程拒绝 `POST /api/members/session`
- [x] `tests/test_loopback_sensitive_api.py` 回归上述限制
- [x] 多用户登录（member_id + 密码）
- [x] 登出（清除所有 session 跳转 /login）
- [x] Login 页面隐藏"本地开发"标签页
- [x] Avatar 显示成员 display_name

### Members 面板
- [x] Settings 风格 side-menu + 内容 panes
- [x] 账号密码修改
- [x] 三方账号绑定/解绑
- [x] API 令牌管理
- [x] 邀请审核（邀请成员 + 审批注册）
- [x] 成员列表（表格 + 操作按钮）
- [x] 防止自我停用/删除

### Agent 端补充
- [x] `MembershipStore(TeamDB)` 子类（35 个 WebUI 兼容方法）
- [x] `validate_member_id` / `validate_team_id`
- [x] `create_member(member_id=)` 参数
- [x] `members_http.py` / `member_session.py` / 桩函数
- [x] `create_member_session` 支持 `provider_id`/`external_id`

### Sidebar / UI
- [x] Members/Teams 标签根据多用户模式自动显示/隐藏
- [x] `fetchMembersStatus` 30s TTL 缓存
- [x] `renderSessionList` 提前到 `initMemberAuth` 之前
- [x] 移除重复的 `refreshUserProfileChrome` 调用
- [x] Cookie 检测乐观显示 sidebar 标签

---

## 待开发清单

### P0 — 多用户会话隔离 ✅（详见 `session-member-isolation-plan.md`）

> 阶段 A–E 已落地（E.1 物理分目录暂缓）。配置：`members.session_isolation.*`；CLI 迁移：`intellect members sessions migrate-ownership`。

---

### P0 — 团队/项目管理角色
- [ ] 成员列表中显示团队角色（team_admin / member）
- [ ] 设置/取消团队管理员
- [ ] 团队管理员审批加入
- [ ] 项目管理员（同上逻辑）

### P1 — 功能完善
- [ ] 团队面板（Teams panel）完善
- [ ] 项目面板（Projects panel）新建
- [ ] 密码重置邮件/通知
- [ ] OAuth 登录流程完善

### P2 — 性能 / 体验
- [ ] `get_status()` 双 `_store()` 连接合并
- [ ] `reload_config` 线程安全
- [ ] i18n 其他语言补全
