# r6-backlog-local Spec（批准与实施记录，2026-12-17）

范围：`docs/plans/2026-12-17-followup-status.md` §2/§3 中本机可实施项，按九步交付执行。用户已预先确认四项：成员模式 Passkey、R6 夹具参数化、R6-08 第二网关实例验证、本地三后端冒烟。

## 1. 缺陷/能力缺口清单与修复方案

| 编号 | 类型 | 描述 | 修复方案（已落地） | 涉及文件 |
|---|---|---|---|---|
| F-R6B-01 | 功能缺口 | 成员模式无 Passkey 注册入口，凭据不绑定成员，登录无法回到成员会话 | 凭据记录支持 `member_id`；注册/选项/登录/删除按成员绑定与鉴权；登录按成员发放双 Cookie；成员资料菜单新增注册入口（不关全局密码）；登录页 `#login-multi` 新增 Passkey 按钮 | `api/passkeys.py`、`api/routes.py`、`api/user_profile.py`、`static/index.html`、`static/user-profile.js`、`static/panels.js`、`static/login.js`、`static/i18n.js` |
| F-R6B-02 | 可维护性 | R6 夹具硬编码本机路径/端口/Chrome/临时目录 | 抽取 `r6f_common.py`，全部改为 `R6_*` 环境变量/CLI 参数与相对默认值 | `tests/e2e-tests/fixtures/r6-followup/r6f_common.py` 与四脚本 |
| F-R6B-03 | 验证缺口 | R6-08 仅验证共享单网关，未验证并行第二租户网关 | 新增隔离第二网关+隔离 PG 容器+独立租户/Redis DB 验证脚本，双向租户头断言 | `tests/e2e-tests/fixtures/r6-backlog-local/r6b_second_gateway.py` |
| F-R6B-04 | 验证缺口 | 三后端本地可运行性未实证 | 新增三后端隔离实例+真实浏览器冒烟脚本，记录 remote 通过与 rust/llm-service 缺依赖受限 | `tests/e2e-tests/fixtures/r6-backlog-local/r6b_backend_smoke.py` |

## 2. 取舍与边界

- 成员 Passkey 复用现有全局 `passkeys.json` 与挑战文件，新增可选 `member_id` 字段；Legacy 模式输出结构保持兼容（无 `member_id` 时不输出该键）。
- 成员登录页不隐藏密码表单（成员密码仍是主认证方式，Passkey 为附加入口）；仅在 Legacy 无密码时隐藏密码表单的既有逻辑保持不变。
- 成员模式下注册 Passkey 必须已登录成员；未登录会员返回 403，避免产生无法登录成员体系的孤儿凭据。
- 第二网关验证使用一次性 Docker 容器与临时 home，不动生产 PG/配置；迁移 seed 默认租户在引导阶段删除以满足单租户启动断言。
- rust/llm-service 缺本机二进制/SDK，不伪造成功；如实记 R6 受限并保留服务端真实报错日志。

## 3. 自测与验收

- 单元/静态：`pytest tests/test_passkey_auth.py tests/test_hermes_batch_c_sec3_passkeys.py` 18 passed；`node --check` 4 个 JS 文件通过；`py_compile` 通过。
- 真实浏览器 TC-R6B-01：PASS（4 张截图，`passkeys.json` 绑定 `member_id`，登录后 `/api/members/status.actor_member_id` 为原成员）。
- 真实服务 TC-R6B-02：PASS（隔离第二实例 200/403 `tenant_mismatch`，主实例反向 403）。
- 真实浏览器 TC-R6B-03：PASS（remote 回复 `ok`；rust/llm-service 真实报错受限）。
- 参数化 TC-R6B-04：PASS（编译/--help/默认路径/无硬编码 grep）。
- 既有基线与本轮无关的失败：`tests/test_agent_backend_config.py` 3 例仍断言已退役的 `python` 后端（14 passed/3 failed）；`tests/test_user_profile.py` 2 例指向共享测试服务当前为 multi_user 模式（环境基线，非本轮改动引入）。

## 4. 回归命令

- 成员 Passkey 单测：`PYTHONPATH=/Users/simon/workspace/intellect-toolkit:/Users/simon/workspace/intellect-team pytest -o addopts='' tests/test_passkey_auth.py tests/test_hermes_batch_c_sec3_passkeys.py -q`
- 第二网关：`.venv/bin/python tests/e2e-tests/fixtures/r6-backlog-local/r6b_second_gateway.py`
- 三后端冒烟：创建夹具后运行 `.venv/bin/python tests/e2e-tests/fixtures/r6-backlog-local/r6b_backend_smoke.py`
- 成员 Passkey 浏览器：见 `docs/r6-backlog-local-manual.md` §1.4
