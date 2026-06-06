# [WebUI] Settings「模型」— DB 真源实施 Issue 模板

**日期：** 2026-06-02  
**设计（agent 仓）：** `intellect-agent/docs/plans/2026-06-02-provider-registry-db-unification-design.md`  
**Runbook：** `intellect-agent/docs/plans/2026-06-02-model-registry-migration-runbook.md`  
**仓库：** intellect-webui

---

## 目标

Settings 使用 **「模型 / Models」** 作为唯一模型与 Provider 配置入口（**替代** Providers 分区）；所有保存操作经 Registry API 写入 agent `state.db`，**不再** 将 `model.*` / `fallback_providers` / `auxiliary` / `providers` / `custom_providers` 写入 `config.yaml`。

---

## 里程碑

### M1 — API 层 + 迁移状态（W0–W1，依赖 agent M1）

- [ ] 新模块 `api/model_registry.py`（或扩展 `api/providers.py`）：
  - [ ] `GET /api/models/config` — 聚合 runtime_profile + fallback + auxiliary + providers 摘要
  - [ ] `GET /api/models/migrate/status`
  - [ ] `POST /api/models/migrate` — 代理 `intellect model migrate`
- [ ] 实现方式：同机 `import` agent `ProviderRegistryService` 或 HTTP 调 agent api_server（与项目现有 webui↔agent 边界一致，见 `docs/rfcs/agent-source-boundary.md`）
- [ ] 测试：`tests/test_model_registry_api.py`

### M2 — Settings UI「模型」页（W1）

- [ ] `static/index.html`：侧栏 `providers` → `models`（`settingsPaneModels`）
- [ ] `static/panels.js`：
  - [ ] `loadModelsPanel()` — 合并原 `loadProvidersPanel()` 凭证卡片 + 模型配置区块
  - [ ] 区块：连接与凭证 | Provider 列表 | 默认主模型 | Fallback | Auxiliary | 目录刷新
- [ ] `static/i18n.js`：`settings_dropdown_models` / `models_*` 中英文
- [ ] `switchSettingsSection`：移除 `providers` 或重定向到 `models` + toast
- [ ] Preferences：删除 default model / aux 重复控件
- [ ] 迁移未完成时：顶部横幅 +「执行迁移」按钮 → `POST /api/models/migrate`

### M3 — 写 API + 废弃 YAML 路径（W2，依赖 agent M3）

- [ ] `PUT /api/models/config/primary`
- [ ] `PUT /api/models/config/fallback`
- [ ] `PUT /api/models/config/auxiliary/{task}`
- [ ] `GET/PUT /api/models/providers`、`POST .../credentials`
- [ ] `GET /api/models/catalog`、`POST /api/models/catalog/refresh`
- [ ] `api/routes.py`：`POST /api/default-model` → 内部转 primary PUT + `Deprecation` 头
- [ ] `POST /api/model/set` → auxiliary PUT 封装
- [ ] 移除 `api/config._save_yaml_config_file` 对 model 相关段的调用
- [ ] 更新 `CHANGELOG.md`、`docs/CONTRACTS.md`（最低 agent 版本）

### M4 — 清理（W3）

- [ ] 删除 `settingsPaneProviders` / `loadProvidersPanel` 死代码
- [ ] Onboarding 最后一步：连接 provider + 选默认模型（单页）
- [ ] 更新 `tests/test_auxiliary_models_settings.py`、`test_sidebar_tab_visibility.py`、`test_model_default_boot_precedence.py`

---

## 验收标准

1. 升级后未完成迁移：横幅可见，完成迁移后横幅消失。  
2. 「模型」页修改默认模型后，**不** 修改 `config.yaml` 的 `model:` 段（文件 mtime / 内容不变）。  
3. `state.db` 中 `inference_runtime_profile` 与 UI 选择一致。  
4. 原 Providers 书签/菜单重定向到「模型」页。  
5. 凭证配置（API Key / OAuth）仍可用，且不在 registry 表存明文 secret。

---

## 与 agent 版本配对

| WebUI | 最低 Agent |
|-------|------------|
| W1 | agent ≥ `vX.Y`（含 migrate + GET config） |
| W2 | agent ≥ `vX.Z`（含 PUT config + 禁止 YAML 写） |

在 release notes 中写明；启动时可选版本探测并 warning。

---

## 非目标

- agent 侧 migration 实现（agent issue）
- 多成员 RBAC 下「仅 admin 可改模型」（后续）

---

## 参考文件（webui）

| 模块 | 路径 |
|------|------|
| 原 Providers UI | `static/panels.js` (`loadProvidersPanel`) |
| Provider API | `api/providers.py` |
| 路由 | `api/routes.py` (`/api/default-model`, `/api/model/set`, `/api/providers`) |
| 默认模型测试 | `tests/test_model_default_boot_precedence.py` |
| Auxiliary 测试 | `tests/test_auxiliary_models_settings.py` |
| i18n | `static/i18n.js` |
