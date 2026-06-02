# Multi-User Toggle — Code Review 修复计划

> 日期: 2026-06-02
> 审查范围: `f56a8906..4a97b5b4`（6 个 commit）
> 发现: 3 Bug + 4 关注项 + 1 改进项

### 实施状态（2026-06-02）

| 项 | 状态 | 说明 |
|----|:---:|------|
| #1–#3 | ✅ | i18n 缩进/重复键；`get_status()` 双 store 按方案 B 接受 |
| #4 | ✅ | `POST /api/config`、`POST /api/members/bootstrap` loopback 限制（`api/auth.py` + `routes.py` / `members.py`） |
| #4 测试 | ✅ | `tests/test_loopback_sensitive_api.py`（handler mock + `test_server` 集成） |
| #5 | 暂缓 | `reload_config` 线程安全（单用户 localhost 风险可接受） |
| #6–#7 | ✅ | `bootstrap_complete` 一致性；zh 引导表单键 |
| #8 | ✅ | 多用户开关乐观 UI（`panels.js`） |

运行 loopback 测试：

```bash
cd intellect-webui && python -m pytest tests/test_loopback_sensitive_api.py -q
```

（需可导入的 intellect-agent，与 `test_members_webui.py` 相同。）

---

## 🔴 Bug

### 1. `members_toggle_label` 缩进缺失（en + zh）

**根因**: i18n 脚本在插入新键时未正确保留缩进，导致该键在 LOCALES 对象之外无法被 `t()` 访问。

**影响**: 所有语言下的 Multi-User 开关标签回退到硬编码 fallback 字符串 `'Multi-User Mode'`，无法本地化。

**修复**: 
- 在 en 和 zh 的 `members_toggle_label` 前补 4 空格缩进
- 在其他 10 个语言环境 `members_setup_mode` 行后插入相同的新键（当前完全缺失，虽然 `t()` 会 fallback 到 en，但控制台可能有 warning）

### 2. `en` 语言环境 7 个重复键

**根因**: i18n 键插入脚本执行了两次（cleanup + proper insert），未在第二次前清理第一次的结果。

**影响**: 死代码，无运行时错误（JS 对象后出现的键覆盖前面的），但占用 7 行。

**修复**: 删除 L729-735（7 个重复行）。

### 3. `get_status()` 打开两个 `_store()` 连接

**根因**: `bootstrap_complete` 检查和 `capabilities`/`password` 检查分属两个独立的 `if` 块，各开一个 store。

**修复**:
```python
# 方案 A: 合并为单个 store（推荐）
if enabled:
    store = _store()
    try:
        members_list = store.list_members(enabled_only=True)
        payload["bootstrap_complete"] = len(members_list) > 0
    finally:
        store.close()

# actor 块中的 store = _store() 改为复用上面的 store（需调整作用域）

# 方案 B: 如果方案 A 太复杂，接受现状（每次连接 ~265μs 开销可忽略）
```

**建议**: 方案 B。这两个 `if` 块的顺序关系（actor 为 None 时第二个块完全跳过）使得合并需要引入额外的 `store = None` 初始化 + 条件判断。收益微乎其微（单次请求省 ~265μs），不值得增加代码复杂度。

---

## 🟡 应关注

### 4. `/api/config` 和 `/api/members/bootstrap` 在 auth 禁用时无认证

**根因**: CSRF 检查对非浏览器请求（curl、MCP）在 `_check_csrf` L1321 直接返回 `True`。当 `is_auth_enabled()` 为 `False` 时，没有任何认证层防护。

**攻击场景**:
```
curl -X POST localhost:8787/api/config -d '{"key":"members.enabled","value":true}'
curl -X POST localhost:8787/api/members/bootstrap -d '{"admin_login":"hacker","password":"12345678"}'
```

**修复方案**:

**方案 A: 仅允许 loopback（推荐）**
```python
if not is_loopback_client(handler):
    return bad(handler, "Config changes require localhost access", 403)
```
与 `_post_session` 的 loopback 限制一致。本地开发环境可正常使用，远程攻击者无法通过。

**方案 B: 要求 WebUI auth**
```python
from api.auth import is_auth_enabled, verify_session, parse_cookie
if is_auth_enabled():
    cv = parse_cookie(handler)
    if not (cv and verify_session(cv)):
        return bad(handler, "Authentication required", 401)
```
但如果 auth 根本没启用（默认状态），此检查无效——用户无法设置密码，攻击者同样不受限。所以方案 B 必须配合 loopback 限制才有效。

**建议**: 方案 A。简洁、有效，与已有的 `_post_session` 限制模式一致。

**已实现（2026-06-02）**

| 端点 | 非 loopback | loopback 额外约束 |
|------|-------------|-------------------|
| `POST /api/config` | 403 `Config changes require localhost access` | 仅允许 `members.*` 键前缀 |
| `POST /api/members/bootstrap` | 403 `Bootstrap requires localhost access` | 常规 bootstrap 校验（`admin_login`、密码长度等） |
| `POST /api/members/session` | 403（picker 禁用文案） | 与既有 localhost dev 登录一致 |

Loopback 判定：`api/auth.py` 中 `is_loopback_host()` / `is_loopback_client()`（`127.0.0.1`、`localhost`、`::1`，含带端口形式）。

**回归测试：** `tests/test_loopback_sensitive_api.py` — 单元（host/client）、handler 模拟远程 `client_address`、以及绑定 `127.0.0.1` 的 `test_server` 正向路径。

用户文档：`docs/members-oauth-webui.md` § Loopback-only sensitive endpoints。

### 5. `reload_config` 线程安全

**根因**: `_cfg_cache.clear()` + `_cfg_cache.update()` 分两步执行，中间态暴露给无锁的读线程。

**修复方案**:

**方案 A: 原子替换（推荐）**
```python
with _cfg_lock:
    _cfg_cache.clear()
    # ... load new config ...
    _cfg_cache.update(loaded)
    # 改为:
    # new_cache = {}
    # new_cache.update(loaded)
    # 模块级 _cfg_cache 重新绑定:
    # global _cfg_cache
    # _cfg_cache = new_cache
```
但 `cfg = _cfg_cache` 别名在 L451 已经做了引用绑定——如果改 `_cfg_cache` 指向新 dict，已有引用不受影响。正确做法是让 `get_config()` 在锁内返回 snapshot。

**方案 B: 接受当前风险**
窗口极小（YAML 解析 + dict update < 10ms），且当前部署为单用户 localhost——不存在真正的并发读写。列为技术债务，在扩展到多用户生产部署前修复。

**建议**: 方案 B（暂缓）。当前风险低，但记录到技术债务。

### 6. `get_status()` 在 `enabled=False` 时缺少 `bootstrap_complete`

**根因**: `bootstrap_complete` 仅在 `if enabled:` 块内设置，`enabled=False` 时没有 else 分支。

**修复**:
```python
# 在 enabled=False 的路径上显式设置
if not enabled:
    payload["bootstrap_complete"] = False
```

### 7. `zh` 语言环境缺少 7 个引导表单键

**影响**: 中文用户看到英文占位符和验证消息。

**修复**: 在 zh 语言环境的 `members_bootstrap_ok` 行后插入 7 个中文翻译：
```
members_bootstrap_dialog_title: '创建管理员账户',
members_bootstrap_id_placeholder: '成员 ID（如 admin）',
members_bootstrap_pw_placeholder: '密码',
members_bootstrap_pw_confirm_placeholder: '确认密码',
members_bootstrap_id_required: '成员 ID 不能为空',
members_bootstrap_pw_short: '密码至少需要 8 个字符',
members_bootstrap_pw_mismatch: '两次输入的密码不一致',
```

---

## 🟢 可改进

### 8. Toggle 开关无乐观 UI 反馈

**根因**: `handleConfigToggleClick` 等待两轮 API 调用成功后才调用 `renderMembersSetupCard` 重建 DOM。

**修复**:
```javascript
// 在 API 调用前立即切换视觉状态
el.classList.toggle('on', next);
el.setAttribute('aria-checked', next);
try {
    await api('/api/config', ...);
    var s = await api('/api/members/status');
    renderMembersSetupCard($('membersSetupCard'), s);
} catch (e) {
    // 回滚视觉状态
    el.classList.toggle('on', !next);
    el.setAttribute('aria-checked', !next);
    showToast('Failed: ' + (e.message || 'unknown error'), 3000);
}
```

---

## 实施优先级

```
立即修复 (20min):
  □ #1 缩进修复 (i18n.js 2 行)
  □ #2 删除重复键 (i18n.js 7 行)
  □ #6 bootstrap_complete 一致性 (members.py 1 行)
  □ #7 zh 翻译补全 (i18n.js 7 行)

短期修复 (30min):
  ☑ #4 loopback 限制 (routes.py + members.py) + tests/test_loopback_sensitive_api.py
  ☑ #8 乐观 UI 反馈 (panels.js 4 行)

暂缓:
  □ #3 双 store 连接 (收益太小，接受)
  □ #5 reload_config 线程安全 (当前单用户部署未触发)
```
