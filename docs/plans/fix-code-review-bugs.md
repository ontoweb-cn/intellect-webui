# member_id 迁移 Bug 修复计划

> 日期: 2026-06-01
> 基于: member-id-code-review-findings.md (7 项发现)
> 目标: 修复 3 个 Bug + 3 个维护性问题 + 1 个边界情况

---

## Phase 1 — Bug 修复（P0）

### Fix 1: routes.py `row.get("status")` → `row.get("enabled")`

**文件**: `api/routes.py` L7154, L7203

**当前**:
```python
if row.get("status") != "active":
    return bad(handler, f"Member {display_name!r} is not active")
```

**修复**:
```python
if row.get("enabled") != 1:
    return bad(handler, f"Member {display_name!r} is not active", 403)
```

**影响**: 两处 loopback 登录块，一行改动，立即生效。

---

### Fix 2: `_post_member_login` 重构——先查 login_name，再查 member_id

**文件**: `api/members.py` L1449-1490

**当前问题**:
```python
try:
    mid = validate_member_id(member_id_raw)  # 拒绝大写/空格/Unicode
except ValueError as exc:
    return bad(handler, str(exc))             # ← 直接返回 400，回退不可达
store = _store()
try:
    row = store.get_member(mid)
    if not row:
        row = store.get_member_by_login(member_id_raw)  # ← 不可达！
```

**修复**:
```python
store = _store()
try:
    row = None
    # Step 1: try as login_name (display_name) first — accepts any format
    row = store.get_member_by_login(member_id_raw)
    if row:
        mid = row["id"]
    else:
        # Step 2: try as member_id (hex or slug)
        try:
            mid = validate_member_id(member_id_raw)
        except ValueError as exc:
            return bad(handler, f"Invalid member id: {exc}")
        row = store.get_member(mid)
    # Step 3: verify status
    if not row:
        _record_login_attempt(client_ip)
        return bad(handler, "Invalid member id or password", 401)
    if row.get("enabled") != 1:
```

**设计**: 先用原始输入查 login_name（无格式限制），失败后再走 validate → get_member。enabled 检查统一使用 `enabled` 列。

---

### Fix 3: `hash_password` 元组解包

**文件**: `api/members.py` L1303

**当前**:
```python
password_hash=hash_password(fields["password"]),
```

**修复**:
```python
pw_hash, pw_salt = hash_password(fields["password"])
# ... 然后在 store.create_registration_pending() 调用中：
password_hash=pw_hash,
```

**注意**: `create_registration_pending()` 当前不存在，此修复为防御性——防止 agent 实现该方法后立即触发 bug。

---

### Fix 4: routes.py 两处添加 `_validate_display_name()`

**文件**: `api/routes.py` L7145, L7195

**当前**: 直接将 `member_id_raw` 赋值给 `display_name`，无校验。

**修复**: 在 `create_member` 调用前添加：
```python
from api.members import _store, _validate_display_name

display_name = member_id_raw
try:
    _validate_display_name(display_name)
except ValueError as exc:
    return bad(handler, str(exc), 400)
```

---

## Phase 2 — 代码重构（P1）

### Fix 5: `resolve_member_id` DB 查询缓存

**文件**: `api/members.py` L392-402

**方案**: 在 cookie 解析路径中，先从短期缓存查 member_id 是否已验证。

```python
# 模块级缓存
_member_id_cache: dict[str, str | None] = {}  # cookie_value → hex_member_id | None
_member_id_cache_ttl: dict[str, float] = {}
_CACHE_TTL = 60  # seconds

cookie = req.cookies.get(member_cookie_name(), "").strip()
if cookie:
    now = time.time()
    cached = _member_id_cache.get(cookie)
    if cached is not None and _member_id_cache_ttl.get(cookie, 0) > now:
        return cached if cached != "__none__" else None
    
    try:
        mid = validate_member_id(cookie)
    except ValueError:
        _member_id_cache[cookie] = "__none__"
        _member_id_cache_ttl[cookie] = now + _CACHE_TTL
        return None
    
    store = _store()
    try:
        row = store.get_member(mid) or store.get_member_by_login(mid)
        if row and row.get("enabled") == 1:
            result = row["id"]
        else:
            result = "__none__"
    finally:
        store.close()
    
    _member_id_cache[cookie] = result if result != "__none__" else "__none__"
    _member_id_cache_ttl[cookie] = now + _CACHE_TTL
    return None if result == "__none__" else result
```

**影响**: 将每个请求的 DB 查询降到每个 session 每 60 秒一次。

---

### Fix 6: 抽取共享函数 `_resolve_or_create_member()`

**文件**: `api/members.py`（新增函数），`api/routes.py`（替换三处调用）

```python
def _resolve_or_create_member(store, display_name: str) -> str:
    """Find or create a member by display_name (used as login_name).
    
    Returns the agent-generated hex member_id.
    Raises ValueError if display_name is invalid or member is disabled.
    """
    _validate_display_name(display_name)
    row = store.get_member_by_login(display_name)
    if row:
        if row.get("enabled") != 1:
            raise ValueError(f"Member {display_name!r} is not active")
        return row["id"]
    mid = store.create_member(
        display_name=display_name,
        login_name=display_name,
        platform="webui",
    )
    if not mid:
        raise ValueError("Failed to create member")
    return mid
```

替换 `_post_session` 和 `routes.py` 两处的三处重复代码块。

---

## Phase 3 — 边界情况（P2）

### Fix 7: 扩展 `_validate_display_name` 正则

**文件**: `api/members.py` L32

**当前**:
```python
r'^[\w\s.\-@+\'()一-鿿぀-ゟ゠-ヿ가-힯]{1,128}$'
```

**修复**:
```python
# 允许 Unicode 字母 + 数字 + 空格 + 常用标点 + 世界主要文字
r'^[\w\s.\-@+\'()ऀ-ॿ฀-๿‘’·]{1,128}$'
#                                   ^天城文     ^泰文    ^智能撇号  ^中间点
```

---

## 实施顺序

```
20min:  #1 (routes.py enabled)     — 2 行，立即生效
       #3 (hash_password 解包)     — 防御性，1 行
       #4 (routes.py validate)     — 添加校验，3 行

20min:  #2 (_post_member_login)    — 重构登录流程，~20 行

30min:  #6 (共享函数)              — 抽取 + 替换三处，~40 行

20min:  #5 (DB 缓存)               — 进程内缓存，~20 行

10min:  #7 (正则扩展)              — 1 行 + 测试
```

**总计**: ~2 小时，3 个文件（`api/members.py`, `api/routes.py`, `tests/test_member_id_migration.py` 新增测试）
