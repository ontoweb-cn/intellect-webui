# Settings → 成员与OAuth 多用户开关 开发测试计划

> 日期: 2026-06-01
> 对应 CLI: `intellect members bootstrap`
> 目标: 在 WebUI Settings → System → Members & OAuth 中增加滑动开关控制多用户/团队/项目

---

## 1. 功能设计

### 1.1 UI 布局

```
┌─ Members & OAuth ─────────────────────────────────────┐
│  Multi-user mode uses the same intellect-agent         │
│  membership database. ...                              │
│                                                        │
│  ┌─ Multi-User Mode ─────────────────── [======○] ─┐  │
│  │  Enable multi-user membership system             │  │
│  └─────────────────────────────────────────────────┘  │
│                                                        │
│  ┌─ Teams ─────────────────────────────── [======○] ─┐  │  ← 仅 members=on 时可见
│  │  Enable team collaboration features               │  │
│  └─────────────────────────────────────────────────┘  │
│                                                        │
│  ┌─ Projects ───────────────────────────── [======○] ─┐  │  ← 仅 members=on 时可见
│  │  Enable project workspaces and secrets             │  │
│  └─────────────────────────────────────────────────┘  │
│                                                        │
│  Status: Multi-user · Teams enabled · 3 members        │  ← 状态栏
│  Bootstrap: Create default member/team/project  [Run]  │  ← 首次启用时显示
└────────────────────────────────────────────────────────┘
```

### 1.2 交互逻辑

| 操作 | 行为 |
|------|------|
| 打开 Multi-User 开关 | 调用 API 写入 `members.enabled: true`，显示 Teams/Projects 开关，提示运行 Bootstrap |
| 关闭 Multi-User 开关 | 弹出确认对话框（将禁用所有成员功能），确认后写入 `members.enabled: false` |
| 打开 Teams 开关 | 写入 `members.teams.enabled: true` |
| 打开 Projects 开关 | 写入 `members.projects.enabled: true` |
| 点击 Bootstrap 按钮 | 调用后端执行 `members bootstrap`，刷新状态 |

### 1.3 依赖关系

```
members.enabled ──→ 显示 Teams 开关
                 ──→ 显示 Projects 开关
                 ──→ 显示 Bootstrap 按钮（首次或未 bootstrap 时）
                 ──→ 显示当前成员数/团队数/项目数
```

---

## 2. 后端变更

### 2.1 新增 API: `POST /api/config` — 写入 config.yaml

**文件**: `api/routes.py`（新 handler）+ `api/config.py`（复用已有函数）

```
POST /api/config
Body: {"key": "members.enabled", "value": true}

Response 200: {"ok": true, "key": "members.enabled", "value": true}
Response 400: {"error": "Invalid key"}
```

**实现**:
```python
def _handle_config_set(handler, parsed, body):
    key = str(body.get("key") or "").strip()
    value = body.get("value")
    if not key:
        return bad(handler, "key required", 400)
    # 白名单：仅允许 members.* 配置项
    allowed_prefixes = ("members.",)
    if not any(key.startswith(p) for p in allowed_prefixes):
        return bad(handler, f"Config key {key!r} is not allowed via API", 403)
    try:
        from intellect_cli.config import set_config_value
        set_config_value(key, str(value).lower())
    except Exception as exc:
        return bad(handler, str(exc), 500)
    # 清除 webui 内部 config 缓存
    from api.config import invalidate_config_cache
    invalidate_config_cache()
    return j(handler, {"ok": True, "key": key, "value": value})
```

**安全考虑**:
- 白名单仅允许 `members.*` 路径
- 需要已有的 WebUI auth（session cookie 或 member auth）
- Loopback 检查（仅 localhost 可调用）

### 2.2 新增 API: `POST /api/members/bootstrap` — 触发 bootstrap

```
POST /api/members/bootstrap
Body: {"admin_login": "admin", "team": "default", "project": "default"}  # 全部可选

Response 200: {"ok": true, "member_id": "a1b2c3...", "team_id": "...", "project_id": "..."}
Response 400: {"error": "Members not enabled"}
```

**实现**:
```python
def _handle_members_bootstrap(handler, parsed, body):
    from agent.membership import is_members_enabled
    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Enable members.enabled first", 400)
    store = _store()
    try:
        admin_login = str(body.get("admin_login") or "admin")
        team_slug = str(body.get("team") or "default")
        project_slug = str(body.get("project") or "default")
        # 1. Create admin member
        mid = _resolve_or_create_member(store, admin_login)
        # 2. Create default team if teams enabled
        tid = None
        if is_teams_enabled(config):
            tid = store.create_team(team_slug, team_slug, created_by=mid)
        # 3. Create default project if projects enabled
        pid = None
        if is_projects_enabled(config):
            pid = store.create_project(project_slug, project_slug, owner_member_id=mid)
        # 4. Ensure directories
        from agent.membership import ensure_member_dirs
        ensure_member_dirs(mid)
    finally:
        store.close()
    return j(handler, {"ok": True, "member_id": mid, "team_id": tid, "project_id": pid})
```

### 2.3 扩展 `GET /api/members/status` — 添加 `projects_enabled`

在 `get_status()` 返回中添加:
```python
"projects_enabled": is_projects_enabled(config),
"bootstrap_complete": _check_bootstrap_complete(config, store),
```

`_check_bootstrap_complete` 检查是否存在至少一个 active member。

---

## 3. 前端变更

### 3.1 滑动开关 CSS 组件

复用已有的 `.skill-toggle` 样式（`static/style.css` L1196-1199），新增 `.config-toggle` 类：

```css
.config-toggle {
  flex-shrink:0; width:36px; height:20px; border-radius:10px;
  border:1px solid var(--border2); background:var(--border);
  cursor:pointer; position:relative; transition:all .2s;
}
.config-toggle.on { background:var(--accent); border-color:var(--accent); }
.config-toggle::after {
  content:''; position:absolute; top:2px; left:2px;
  width:14px; height:14px; border-radius:50%;
  background:var(--muted); transition:transform .2s;
}
.config-toggle.on::after { transform:translateX(16px); background:#fff; }
```

### 3.2 `loadMembersSetupCard()` 重构

**文件**: `static/panels.js` L7661-7701

当前仅展示状态信息。重构为：

```javascript
async function loadMembersSetupCard() {
  const card = document.getElementById('membersSetupCard');
  if (!card) return;
  try {
    const s = await api('/api/members/status');
    renderMembersSetupCard(card, s);
  } catch (e) {
    card.innerHTML = '<span style="color:var(--muted);font-size:12px">'
      + esc(t('members_setup_unavailable')) + '</span>';
  }
}

function renderMembersSetupCard(card, s) {
  const enabled = s.enabled === true;
  const teamsOn = s.teams_enabled === true;
  const projectsOn = s.projects_enabled === true;
  const agentOk = s.agent_available === true;

  // Build toggle rows
  const rows = [];

  // Row 1: Multi-User Master Switch
  rows.push(buildToggleRow({
    id: 'toggleMembersEnabled',
    label: t('members_toggle_label') || 'Multi-User Mode',
    desc: t('members_toggle_desc') || 'Enable multi-user membership system',
    on: enabled,
    disabled: !agentOk,
    onchange: (on) => handleConfigToggle('members.enabled', on, card, s),
  }));

  // Row 2-3: Teams & Projects (only if members ON)
  if (enabled) {
    rows.push(buildToggleRow({
      id: 'toggleTeamsEnabled',
      label: t('teams_toggle_label') || 'Teams',
      desc: t('teams_toggle_desc') || 'Enable team collaboration features',
      on: teamsOn,
      onchange: (on) => handleConfigToggle('members.teams.enabled', on, card, s),
    }));
    rows.push(buildToggleRow({
      id: 'toggleProjectsEnabled',
      label: t('projects_toggle_label') || 'Projects',
      desc: t('projects_toggle_desc') || 'Enable project workspaces and secrets',
      on: projectsOn,
      onchange: (on) => handleConfigToggle('members.projects.enabled', on, card, s),
    }));
  }

  // Bootstrap button (only if members ON but no members yet)
  if (enabled && !s.bootstrap_complete) {
    rows.push(buildBootstrapRow(s));
  }

  // Status line
  rows.push(buildStatusLine(s));

  card.innerHTML = rows.join('');
}

function buildToggleRow({id, label, desc, on, disabled, onchange}) {
  const dis = disabled ? ' disabled' : '';
  return `<div class="settings-field" style="margin-bottom:8px">
    <div style="display:flex;align-items:center;justify-content:space-between">
      <div>
        <label style="font-weight:500">${esc(label)}</label>
        <div style="font-size:11px;color:var(--muted);margin-top:2px">${esc(desc)}</div>
      </div>
      <span class="config-toggle${on?' on':''}${dis}"
            id="${id}" role="switch" aria-checked="${on?'true':'false'}"
            onclick="${dis?'':`handleConfigToggleClick(this,'${id}')`}"></span>
    </div>
  </div>`;
}
```

### 3.3 开关交互处理

```javascript
async function handleConfigToggleClick(el, id) {
  const current = el.classList.contains('on');
  const next = !current;

  // 关闭 members 时需要确认
  if (id === 'toggleMembersEnabled' && !next) {
    const ok = await showConfirmDialog({
      title: 'Disable Multi-User?',
      message: 'This will disable all member accounts, teams, and projects. Continue?',
      confirmLabel: 'Disable',
      danger: true,
    });
    if (!ok) return;
  }

  await handleConfigToggle(mapToggleToKey(id), next, el.closest('#membersSetupCard'), null);
}

function mapToggleToKey(id) {
  return {
    'toggleMembersEnabled': 'members.enabled',
    'toggleTeamsEnabled': 'members.teams.enabled',
    'toggleProjectsEnabled': 'members.projects.enabled',
  }[id];
}

async function handleConfigToggle(key, on, card, s) {
  try {
    await api('/api/config', {
      method: 'POST',
      body: JSON.stringify({ key, value: on }),
    });
    // Refresh the card
    const status = await api('/api/members/status');
    renderMembersSetupCard(card, status);
  } catch (e) {
    showToast('Failed to update config: ' + (e.message || 'unknown error'), 3000);
  }
}
```

### 3.4 Bootstrap 按钮

```javascript
function buildBootstrapRow(s) {
  return `<div class="settings-field" style="margin-bottom:8px">
    <div style="display:flex;align-items:center;justify-content:space-between">
      <div>
        <label style="font-weight:500">Bootstrap</label>
        <div style="font-size:11px;color:var(--muted);margin-top:2px">
          Create default member, team, and project
        </div>
      </div>
      <button class="btn btn-sm" id="btnMembersBootstrap"
              onclick="handleBootstrap()">Run</button>
    </div>
  </div>`;
}

async function handleBootstrap() {
  const btn = document.getElementById('btnMembersBootstrap');
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/members/bootstrap', { method: 'POST', body: '{}' });
    showToast('Bootstrap complete — member: ' + res.member_id, 3000);
    loadMembersSetupCard();  // refresh
  } catch (e) {
    showToast('Bootstrap failed: ' + (e.message || 'unknown error'), 3000);
  } finally {
    if (btn) btn.disabled = false;
  }
}
```

---

## 4. i18n 新增键

在 `static/i18n.js` 每个 locale 中添加：

| Key | English | 中文 |
|-----|---------|------|
| `members_toggle_label` | `Multi-User Mode` | `多用户模式` |
| `members_toggle_desc` | `Enable multi-user membership system` | `启用多用户成员系统` |
| `teams_toggle_label` | `Teams` | `团队` |
| `teams_toggle_desc` | `Enable team collaboration features` | `启用团队协作功能` |
| `projects_toggle_label` | `Projects` | `项目` |
| `projects_toggle_desc` | `Enable project workspaces and secrets` | `启用项目工作区和密钥` |
| `members_bootstrap_label` | `Bootstrap` | `初始化` |
| `members_bootstrap_desc` | `Create default member, team, and project` | `创建默认成员、团队和项目` |
| `members_bootstrap_btn` | `Run` | `执行` |
| `members_bootstrap_ok` | `Bootstrap complete` | `初始化完成` |
| `members_disable_confirm_title` | `Disable Multi-User?` | `禁用多用户？` |
| `members_disable_confirm_msg` | `This will disable all member accounts, teams, and projects. Continue?` | `这将禁用所有成员账户、团队和项目。继续？` |

---

## 5. 测试计划

### 5.1 后端测试

**文件**: `tests/test_members_config_toggle.py`（新）

| 测试 | 描述 |
|------|------|
| `test_config_set_members_enabled_true` | POST /api/config members.enabled=true → config.yaml 更新 |
| `test_config_set_members_enabled_false` | POST /api/config members.enabled=false → 确认需要 auth |
| `test_config_set_teams_enabled` | POST /api/config members.teams.enabled=true |
| `test_config_set_projects_enabled` | POST /api/config members.projects.enabled=true |
| `test_config_set_rejects_non_members_key` | POST /api/config some.other.key → 403 |
| `test_config_set_requires_auth` | 无 auth → 401 |
| `test_members_bootstrap_creates_admin` | POST /api/members/bootstrap → 返回 member_id |
| `test_members_bootstrap_creates_team` | teams enabled → bootstrap → team 存在 |
| `test_members_bootstrap_creates_project` | projects enabled → bootstrap → project 存在 |
| `test_members_bootstrap_fails_without_members_enabled` | members disabled → 400 |
| `test_members_status_includes_projects_enabled` | GET /api/members/status → 包含 projects_enabled |
| `test_members_status_includes_bootstrap_complete` | bootstrap 后 → bootstrap_complete=true |

### 5.2 前端测试

| 测试 | 描述 |
|------|------|
| `test_toggle_members_on_shows_teams_projects` | 打开 members → Teams/Projects 开关出现 |
| `test_toggle_members_off_hides_teams_projects` | 关闭 members → Teams/Projects 开关隐藏 |
| `test_toggle_members_off_shows_confirm` | 关闭 members → 弹出确认对话框 |
| `test_bootstrap_button_visible_when_no_members` | 无 member → Bootstrap 按钮可见 |
| `test_bootstrap_button_hidden_after_bootstrap` | bootstrap 完成 → 按钮隐藏 |
| `test_toggle_triggers_api_call` | 开关点击 → POST /api/config 被调用 |

---

## 6. 实施步骤

```
Phase 1 — 后端 (1.5h):
  □ 1.1 POST /api/config 端点 (routes.py + config.py)             30min
  □ 1.2 POST /api/members/bootstrap 端点 (members.py)              30min
  □ 1.3 get_status() 添加 projects_enabled + bootstrap_complete    15min
  □ 1.4 后端测试 (12 个)                                           15min

Phase 2 — 前端 (2h):
  □ 2.1 CSS .config-toggle 组件 (style.css)                        15min
  □ 2.2 loadMembersSetupCard 重构 (panels.js)                      45min
  □ 2.3 开关交互 + Bootstrap 按钮 (panels.js)                      30min
  □ 2.4 i18n 12 locale × 12 keys (i18n.js)                         20min
  □ 2.5 前端测试验证                                                10min

Phase 3 — 集成验证 (0.5h):
  □ 3.1 端到端: 打开开关 → bootstrap → 登录
  □ 3.2 端到端: 关闭开关 → 确认对话框 → 状态恢复 legacy
```

**总计**: ~4h, 5 个文件变更
