# member_id 迁移 Code Review 发现 — 待修复清单

> 审查时间: 2026-06-01
> 审查范围: commit `4e5d4be5` (api/members.py, api/routes.py, tests/test_member_id_migration.py)
> 方法: 7 角度 × 4 验证器

---

## 🔴 应修复（Bug）

### 1. routes.py 使用 `row.get("status")` 而非 `row.get("enabled")`

- **文件**: `api/routes.py` L7154, L7203
- **问题**: members 表的列名是 `enabled` (INTEGER 0/1)，不是 `status`。`row.get("status")` 始终返回 `None`，`None != "active"` 始终为 `True` → 所有已存在 member 被 403 拒绝。
- **对比**: `api/members.py:_post_session` L1187 正确使用了 `row.get("enabled") != 1`
- **修复**: 将两处 `row.get("status") != "active"` 改为 `row.get("enabled") != 1`，并添加 `status=403`

### 2. `_post_member_login` 拒绝带大写/空格/Unicode 的 display_name

- **文件**: `api/members.py` L1466-1474
- **问题**: 用户以 display_name="Alice" 注册后，登录时输入 "Alice" → `validate_member_id("Alice")` 因大写字母抛出 `ValueError` → 返回 400。L1474 的 `get_member_by_login` 回退在 `validate_member_id` 成功后才会执行，对非法 slug 格式的输入不可达。
- **修复**: 登录时改为两步：先用原始输入直接查 `get_member_by_login`（不走 validate），查不到再用 `validate_member_id` → `get_member` 路径

### 3. `hash_password` 返回元组但作为单值传入

- **文件**: `api/members.py` L1303
- **问题**: `hash_password(fields["password"])` 返回 `(hash, salt)` 元组，整个元组被传给 `password_hash=` 参数。密码验证将永远失败。
- **当前状态**: `create_registration_pending()` 在 agent 端尚不存在，此路径暂不可达，但一旦 agent 实现该方法就会立即生效
- **修复**: 解包：`pw_hash, pw_salt = hash_password(fields["password"])`，分别传入

---

## 🟡 应关注（维护性）

### 4. routes.py loopback 登录缺少 `_validate_display_name()`

- **文件**: `api/routes.py` L7145, L7195
- **问题**: routes.py 两处 loopback 登录块直接将原始用户输入传给 `get_member_by_login` 和 `create_member`，未调用 `_validate_display_name()`
- **修复**: 在 `create_member` 调用前添加 `_validate_display_name(display_name)` 校验

### 5. `resolve_member_id` 每个请求新增一次 DB 查询

- **文件**: `api/members.py` L392-402
- **问题**: cookie 解析路径新增 `_store()` → `get_member()` → `get_member_by_login()` → `close()` 链，`bind_request_member_context()` 在每个 HTTP 请求上调用 `resolve_member_id()`，增加了每个请求一次 SQLite 连接开销
- **修复**: 添加短期进程内缓存（TTL 60s），或仅在每个 session 首次请求时查 DB

### 6. 三个相同的 create_member 代码块且 status/enabled 检查不一致

- **文件**: `api/members.py` L1183-1197, `api/routes.py` L7149-7164, L7198-7214
- **问题**: 相同的 `get_member_by_login → create_member` 模式在三处逐字重复，但 enabled/status 检查不一致（routes.py 的副本有 bug #1）
- **修复**: 抽取共享辅助函数 `_resolve_or_create_member(store, display_name) -> str`

---

## 🟢 可改进（边界情况）

### 7. `_validate_display_name` 正则排除天城文/泰文/智能引号

- **文件**: `api/members.py` L32
- **问题**: Python 3 的 `\w` 已覆盖 CJK/西里尔文/带重音拉丁文，但不覆盖天城文 (U+0900-U+097F)、泰文 (U+0E00-U+0E7F)、智能撇号 (U+2019)、中间点 (U+00B7)
- **修复**: 扩展正则或改用 `str.isprintable()` + 控制字符黑名单
