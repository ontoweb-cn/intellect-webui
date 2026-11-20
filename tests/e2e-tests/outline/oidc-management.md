# OIDC 管理 — 测试大纲

- 日期：2026-11-20
- 截图目录：`tests/e2e-tests/results/oidc-management/`
- 隔离：E2E 数据前缀 `e2e-oidc-`；共享 Provider 只读。
- 原生弹窗：无文件上传/系统对话框；删除确认使用应用内 `showConfirmDialog`。
- R6 声明：本机无运行中的 WebUI/PG，浏览器级用例未执行；以单测 + API 单测替代。

## 用例矩阵

| 编号 | 主题 | 类型 | 优先级 | 关联手册 |
|------|------|------|--------|----------|
| TC-OIDC-01 | 添加 OIDC Provider（合法 discovery） | 正常 | P0 | §2 |
| TC-OIDC-02 | 缺 openid scope 拒绝 | 错误 | P0 | §2/§8 |
| TC-OIDC-03 | issuer 与 discovery 不一致拒绝 | 错误 | P0 | §8 |
| TC-OIDC-04 | 私网 IdP 默认拒绝 / 勾选放开 | 边界 | P0 | §8 |
| TC-OIDC-05 | Enable 缺凭据拒绝 | 错误 | P0 | §3 |
| TC-OIDC-06 | 重新解析成功/失败 | 正常/错误 | P1 | §4 |
| TC-OIDC-07 | ID Token 验签（签名/aud/exp/nonce） | 安全 | P0 | §2 |
| TC-OIDC-08 | 角色映射优先级/owner 护栏/缺失 groups | 正常/边界 | P0 | §5 |
| TC-OIDC-09 | 单点登出 URL 构建/无 end_session | 正常/边界 | P0 | §6 |
| TC-OIDC-10 | DCR 未开启/成功（mock） | 错误/正常 | P1 | §7 |
| TC-OIDC-11 | 通用列表不重复展示 OIDC 行 | 回归 | P1 | §1 |
| TC-OIDC-12 | 非 owner 403 | 权限 | P0 | §1 |

## 执行命令

```bash
# team
cd /workspace/intellect-team
python3 -m pytest tests/agent/test_oidc_discovery.py tests/agent/test_oidc_verify.py -q

# webui（sqlite preload + agent root）
cd /workspace/intellect-webui
INTELLECT_AGENT_ROOT=/workspace/intellect-team \
LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libsqlite3.so.0 \
python3 -m pytest tests/test_oidc_management.py -q
```

## 用例文件

- `cases/oidc-management/TC-OIDC-01-12.md`（合并用例，含步骤/预期/证据要求）
