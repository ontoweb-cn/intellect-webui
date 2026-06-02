# Sidebar + Avatar 更新延迟问题 — 分析与修复计划

> 日期: 2026-06-02
> 状态: 4 项优化已完成 ✅

---

## 问题描述

刷新页面后，左侧 sidebar（Members/Teams 标签可见性）和用户 avatar 更新非常慢，通常是等到某个状态刷新事件触发后才改变。

## 根因分析

### 启动时序（当前）

```
boot.js 启动
  │
  ├─ await initMemberAuth()
  │   ├─ initUserProfileMenu()
  │   │   └─ refreshUserProfileChrome().catch()  ← fire-and-forget (A)
  │   │       ├─ fetchUserProfile()              ← GET /api/user/profile (~50ms)
  │   │       ├─ applyUserProfileUi(profile)     ← ★ avatar 在此渲染
  │   │       ├─ fetchMembersStatus()            ← GET /api/members/status (~500ms+)
  │   │       └─ _syncMemberTabsVisibility()     ← ★ sidebar 在此更新
  │   │
  │   └─ await refreshMemberChrome()             ← (B)
  │       ├─ fetchMembersStatus()                ← 又一次 GET /api/members/status
  │       └─ refreshUserProfileChrome()          ← 又一次 fetchUserProfile + fetchMembersStatus
  │
  └─ await renderSessionList()                   ← 等待 (B) 完成后才执行
```

### 三个根因

**1. `GET /api/members/status` 是瓶颈**

每次调用打开 agent DB、查询 members 表、关闭连接。多用户模式下每次耗时 500ms+。

**2. 同一 API 被重复调用 2-3 次**

- `(A)` fire-and-forget 中 1 次
- `(B)` `refreshMemberChrome()` 中 1 次
- `(B)` 中的 `refreshUserProfileChrome()` 再 1 次

**3. `renderSessionList()` 被 `initMemberAuth()` 阻塞**

`boot.js` L1700-1701：`await initMemberAuth()` 在 `await renderSessionList()` 之前，整个会话列表渲染等待 member 状态检查完成。

**4. Sidebar 更新依赖 `fetchMembersStatus()` 的异步结果**

`_syncMemberTabsVisibility` 需要 `status.enabled` 和 `status.teams_enabled`，必须等 API 返回。

---

## 修复方案

### 方案 1：前端缓存 `fetchMembersStatus()` 结果（TTL 30s）

```javascript
// member-auth.js
var _memberStatusCache = null;
var _memberStatusCacheTime = 0;

async function fetchMembersStatus() {
    var now = Date.now();
    if (_memberStatusCache && (now - _memberStatusCacheTime) < 30000) {
        return _memberStatusCache;
    }
    var status = await api('/api/members/status');
    _memberStatusCache = status;
    _memberStatusCacheTime = now;
    return status;
}
```

**效果**：同一次页面加载中避免重复 API 调用，2-3 次降为 1 次。

### 方案 2：将 `renderSessionList()` 提前

`boot.js` 中将 `renderSessionList()` 移到 `initMemberAuth()` 之前：

```diff
- await initMemberAuth();
  await renderSessionList();
+ await initMemberAuth();
```

**效果**：会话列表立即渲染，不被 member 状态 API 阻塞。

### 方案 3：`_syncMemberTabsVisibility` 使用缓存判断

从 cookie 或上次已知状态推断当前模式，不等 API 返回：

```javascript
// 如果有 member cookie，说明之前已启用多用户
var hasMemberCookie = document.cookie.indexOf('intellect_member') >= 0;
if (hasMemberCookie) {
    // 先乐观显示 Members/Teams 标签
    _syncMemberTabsVisibility({ enabled: true, teams_enabled: false });
}
// 再异步获取精确状态更新
```

### 方案 4：`initUserProfileMenu` 不调用 `refreshUserProfileChrome`

```javascript
function initUserProfileMenu() {
    // 只绑定事件，不拉取数据
    // 数据由 refreshMemberChrome() 统一拉取
}
```

---

## 建议实施顺序

```
1. 方案 1（缓存）               — 10min，立竿见影
2. 方案 2（调整 boot 顺序）      — 5min，让 session list 先出现
3. 方案 4（移除重复调用）        — 5min，消除 fire-and-forget 重复
4. 方案 3（乐观更新 sidebar）    — 15min，锦上添花
```

---

## 团队/项目管理角色 — 开发计划

> 日期: 2026-06-02
> 状态: 待开发

### 现状

Agent 已支持双层角色体系：

| 层级 | 存储位置 | 角色 | 说明 |
|------|---------|------|------|
| Profile 级 | `members.role` | owner / admin / member / guest | 系统级权限 |
| Team 级 | `team_memberships.role` | admin / member | 团队内权限 |
| Project 级 | `project_memberships.role` | admin / member | 项目内权限 |

Agent 实现了 **Dual-gating**：当操作者没有 profile 级权限时，检查是否是该团队的 team_admin，是则放行。

### WebUI 缺失功能

| 功能 | 说明 |
|------|------|
| 成员列表显示团队角色 | 每位成员标注在每个团队中的角色（team_admin / member） |
| 设置/取消团队管理员 | owner/admin 在团队详情中可提升/降级团队管理员 |
| 团队管理员审批加入 | Teams 面板中团队管理员可见待审批列表 |
| 团队管理员移除成员 | Teams 面板中团队管理员可移除成员 |
| 项目管理员设置 | 同上逻辑，项目级别 |

### 实施顺序

```
1. 成员列表增加团队角色列                   — 30min
2. Teams 面板增加"设为管理员"/"取消管理员"    — 45min
3. 团队管理员审批/移除权限                   — 30min
4. 项目管理员（同 1-3 逻辑）                 — 45min
```
