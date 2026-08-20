# WebUI Settings 消息平台配置功能设计方案

## 1. 背景与现状

### 1.1 “消息平台”在本项目中的含义

“消息平台”指 Intellect Gateway 接入的即时通讯渠道（Telegram、Discord、Slack、
飞书、钉钉、企业微信、微信、Email 等）。Gateway 负责在这些渠道上收发消息，
WebUI 只是其中的一个会话入口（`webui` 来源）。

### 1.2 WebUI 现状（只读）

- `api/agent_sessions.py` 定义了会话来源归一化：
  `MESSAGING_SOURCES = {dingtalk, discord, email, feishu, slack, telegram, weixin}`，
  以及 `SOURCE_LABELS` 用于会话列表展示。
- `api/routes.py` 提供 `GET /api/gateway/status`：
  - 返回 `running/configured/platforms/session_count/last_active`；
  - `platforms` 来自 gateway 会话 identity map（即“有活跃会话的平台”），
    不是“已配置/已连接平台”的完整清单。
- `static/panels.js::loadGatewayStatus()` 在 Settings → System 中以只读卡片展示
  Gateway 状态和平台徽标。
- 会话列表通过 `gateway_watcher` 同步外部渠道会话，但没有平台配置入口。

### 1.3 Agent/Gateway 侧配置现状

配置事实标准分为两部分：

**凭证（secret）**：统一存放在 `~/.intellect/.env`，Python 与 Rust 两套 Gateway
都读取环境变量：

| 平台 | 关键环境变量 |
| --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN` |
| Discord | `DISCORD_BOT_TOKEN` |
| Slack | `SLACK_BOT_TOKEN`、`SLACK_APP_TOKEN` |
| 钉钉 | `DINGTALK_CLIENT_ID`、`DINGTALK_CLIENT_SECRET` |
| 飞书 | `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_DOMAIN`、`FEISHU_CONNECTION_MODE` |
| 企业微信 | `WECOM_BOT_ID`、`WECOM_SECRET` |
| 微信 | `WEIXIN_ACCOUNT_ID`、`WEIXIN_TOKEN` |
| Email | `EMAIL_ADDRESS`、`EMAIL_PASSWORD`、`EMAIL_IMAP_HOST`、`EMAIL_SMTP_HOST` |

**行为配置（非 secret）**：存放在 `~/.intellect/config.yaml`：

- Python Gateway（`gateway/config.py::load_gateway_config`）读取
  `platforms.<id>`、`gateway.platforms.<id>`，并桥接顶层 `<platform>` 区块的
  `enabled`、`allow_from`、`reply_to_mode`、`require_mention` 等键；
  `home_channel` 等投递字段通过 `<PLATFORM>_HOME_CHANNEL` 环境变量读取；
- Rust Gateway（`intellect-config/src/lib.rs`、`intellect-gateway/src/config.rs`）
  读取顶层区块，如 `telegram.token`、`telegram.allowed_users`、`discord.token`、
  `slack.token`；
- CLI 已有交互式配置入口：`intellect gateway setup`，其平台元数据在
  `intellect_cli/gateway.py::_PLATFORMS` 以及
  `plugins/platforms/*/plugin.yaml` 的 `requires_env` / `optional_env` 中。

### 1.4 主要缺口

1. WebUI 没有任何“消息平台配置”API 或 UI，凭证只能手工编辑 `.env` 或使用 CLI；
2. 无法在 WebUI 看到每个平台是否已配置、已连接、连接失败原因；
3. 修改后是否生效、是否需要重启 Gateway，缺少界面提示；
4. 没有连接测试能力。

### 1.5 可复用的现有资产

- `api/providers.py::_write_env_file`：原子写 `.env`、`0600` 权限、同步
  `os.environ`、跨进程锁，可直接复用于消息平台凭证写入；
- Providers 设置面板的卡片式 UI（`static/panels.js::loadProvidersPanel`）可作为
  交互范式；
- Settings 子菜单机制（`static/index.html` side-menu + `static/panels.js`
  `switchSettingsSection`）可低成本扩展；
- `gateway_state.json`（`gateway/status.py::write_runtime_status`）记录每平台的
  运行时状态：`connected / connecting / disconnected / retrying / fatal / paused`，
  WebUI 可读取用于状态展示；
- 平台元数据（`plugin.yaml`、`gateway.platform_registry`）可作为动态字段来源。

### 1.6 评审发现：Python 与 Rust 的配置读取差异清单

逐行核对 intellect-team 的两套 Gateway 实现后，确认差异不只是“读取位置”，
还包括**键名、启用语义、存储模型**三层不一致：

| 配置项 | Python Gateway | Rust Gateway | 差异结论 |
| --- | --- | --- | --- |
| `enabled` | `PlatformConfig.enabled`，`gateway/run.py` 启动时跳过未启用平台 | Telegram/Discord/Slack 以“token 是否存在”决定是否启动；Feishu/DingTalk/WeCom/Weixin 的 Config 默认 `enabled=false` 且没有任何 env/YAML 注入（实际不可用）；Email 读 `EMAIL_ENABLED` | 启用语义不一致，部分平台在 Rust 侧事实上无法启用 |
| `allowed_users` | 顶层 `allow_from` / env `TELEGRAM_ALLOWED_USERS` 等 | Telegram/Discord 读顶层 `allowed_users` + env；其余平台只读 env | 键名与读取位置不一致 |
| `home_channel` | cron 读 env `<PLATFORM>_HOME_CHANNEL` | 运行时 `home_channels.json` / PostgreSQL（由 `/sethome` 写入），不从 config.yaml 读 | 存储模型不同 |
| 凭证（token/secret） | `.env` 或 `platforms.<id>.token`；顶层 `telegram.token` 不桥接 | `.env` 或顶层 `telegram.token` / `discord.token` / `slack.token` | YAML 位置不一致 |
| 其他行为字段 | 大量通过 `_apply_env_overrides` 从 env 注入 | 只有少量 YAML 字段（telegram/discord 的 allowed_users、webhook 等） | 覆盖面不一致 |

结论：WebUI 若继续“env + config.yaml 双写、两套读取位置都兼容”，只会把差异
固化下来。评审后改为**先统一配置契约，再让 WebUI 只写一个规范位置**。

### 1.7 评审结论速览

| 编号 | 评审结论 | 状态 |
| --- | --- | --- |
| D1 | config.yaml 顶层 `<platform>` 区块作为非凭证行为配置的唯一规范位置；`platforms.<id>` 仅作旧别名 | 建议采纳 |
| D2 | `enabled` 统一为 `env <PLATFORM>_ENABLED` > YAML `enabled` > 凭证默认；显式 `false` 是 kill switch | 建议采纳 |
| D3 | home channel 统一为“config.yaml 操作员默认 + `/sethome` 用户级覆盖” | 建议采纳 |
| D4 | 落地顺序：intellect-team Python/Rust 双端契约先行，WebUI 后置按契约写入 | 建议采纳 |
| D5 | 旧 `platforms.<id>` / `gateway.platforms.<id>` 只读兼容 + 一次性迁移，不做长期双写 | 建议采纳 |
| D6 | 凭证只进 `.env`，config.yaml 不落明文密钥 | 建议采纳 |

---

## 2. 目标与非目标

### 2.1 目标（P0 + P1）

- **完成 Python/Rust 双端统一配置契约（前置项）**：统一读取位置、`enabled`
  语义与 home channel 模型，修复 Rust 侧部分平台 `enabled` 恒 false 的问题；
- 在 Settings 中新增“消息平台”子菜单；
- 展示平台列表及状态：已启用 / 已配置 / 运行连接状态 / 错误；
- 支持配置：
  - 启用 / 禁用；
  - 各平台凭证（Bot Token、App ID/Secret 等）；
  - 通用常用字段：允许用户列表、Home Channel、回复模式等；
- 凭证不回显，只显示“已配置”与掩码提示；
- 支持旧 `platforms.<id>` / 顶层旧 `token` 配置的识别与一次性迁移；
- 保存后提示“需要重启 Gateway 生效”，并展示当前 Gateway 运行状态；
- 完善的权限、CSRF、输入校验与回归测试。

### 2.2 非目标（P1 不做，延后到 P4 等后续阶段）

- 不做平台全部高级行为字段（如 `streaming`、`display`、`slash_access`）的全量表单；
- 不做消息发送 / 测试连接（列为 P4）；
- 不替代 `intellect gateway setup` 的完整引导流程；
- 不直接管理远程 Gateway（`remote` / `llm-service` 模式）的配置，除非 Gateway
  侧提供管理 API（见 §9 待评审问题）。

---

## 3. 总体方案（含统一配置模型）

```
┌──────────────────────────── WebUI ─────────────────────────────┐
│ Settings                                                       │
│ └─ 消息平台 (message-platforms)                                 │
│    ├─ GET  /api/message-platforms                              │
│    ├─ POST /api/message-platforms                              │
│    └─ (Phase2) POST /api/message-platforms/test                │
│         │                                                      │
│         ▼                                                      │
│ api/message_platforms.py                                       │
│  ├─ 平台注册表（内置 + plugin.yaml 动态发现）                    │
│  ├─ 读取：.env + config.yaml + gateway_state.json               │
│  ├─ 写入：.env（secret）+ config.yaml（非 secret）              │
│  └─ 校验 / 脱敏 / reload_config                                │
└────────────────────────────┬───────────────────────────────────┘
                             │ 同一 INTELLECT_HOME
                             ▼
        ~/.intellect/.env / config.yaml / gateway_state.json
                             │
                             ▼
        Intellect Gateway（Python / Rust）重启后生效
```

### 3.1 统一配置契约（推荐方案）

评审结论：**以 config.yaml 顶层 `<platform>` 区块作为非凭证行为配置的唯一规范
位置；`.env` 只放凭证；环境变量降级为兼容性覆盖层；`/sethome` 作为 home
channel 的用户级运行时覆盖。** Python 与 Rust 两套 Gateway 都按同一契约读取，
不再各自维护一套位置。

```yaml
# 规范写法（示例）
telegram:
  enabled: true                  # 可选；显式 false 是 kill switch
  allowed_users: ["123", "456"]  # 允许用户（list 或逗号分隔字符串均可）
  allowed_chats: ["-1001234567"] # 平台专用字段
  home_channel: "123"            # 操作员级默认投递目标
  reply_to_mode: "first"         # 平台专用行为字段
  require_mention: true

feishu:
  enabled: true
  allowed_users: ["ou_xxxx"]
  home_channel: "oc_xxxx"
  domain: feishu                 # 平台专用字段
  connection_mode: websocket     # 平台专用字段
```

统一字段映射（P1 范围）：

| 字段 | 规范 YAML 位置 | env 兼容覆盖 | 说明 |
| --- | --- | --- | --- |
| `enabled` | `<platform>.enabled` | `<PLATFORM>_ENABLED` | 显式 false 是 kill switch |
| `allowed_users` | `<platform>.allowed_users` | `<PLATFORM>_ALLOWED_USERS` | list 或逗号分隔字符串 |
| `home_channel` | `<platform>.home_channel` | `<PLATFORM>_HOME_CHANNEL` | 操作员默认值，`/sethome` 优先 |
| `reply_to_mode` | `<platform>.reply_to_mode` | `<PLATFORM>_REPLY_TO_MODE` | 平台专用 |
| `require_mention` | `<platform>.require_mention` | `<PLATFORM>_REQUIRE_MENTION` | 平台专用 |
| token / app_secret 等凭证 | 不写 config.yaml | `<PLATFORM>_*`（如 `TELEGRAM_BOT_TOKEN`） | 凭证只进 `.env`；旧 YAML 键只读兼容 |

注：`<PLATFORM>_ENABLED` 目前只在 WhatsApp/Email 等少量平台存在，统一契约
落地时在 Python/Rust 双端补齐；WebUI 默认只写 YAML `enabled`，不写该 env。

统一优先级规则（两侧实现完全一致）：

1. **`enabled`**：
   `env <PLATFORM>_ENABLED`（若存在） > `config.yaml <platform>.enabled`
   （若存在） > 默认值“凭证齐备即启用”。
   显式 `enabled: false` 是 kill switch：即使 `.env` 里已有凭证，两侧都不启动。
2. **其他行为字段**（allowlist、home channel、reply_to_mode 等）：
   `env <FIELD_ENV>`（若存在，兼容旧部署） > `config.yaml <platform>.<field>` > 默认值。
3. **home channel 最终取值**：
   运行时 `/sethome`（用户级，`home_channels.json`/PostgreSQL）
   > `env <PLATFORM>_HOME_CHANNEL` > `config.yaml <platform>.home_channel` > 无。
   config.yaml 里的 `home_channel` 只是操作员级默认值，不覆盖用户 `/sethome`。
4. **凭证**：只写 `.env`；`config.yaml` 中的 `token` / `app_secret` 等旧键
   仅作只读兼容，遇到时提示迁移到 `.env`。
5. **旧别名**：`platforms.<id>`、`gateway.platforms.<id>` 标记为 deprecated，
   双端只读不写，WebUI 提供一次性迁移到顶层区块。

核心原则：

1. **凭证只进 `.env`**，`config.yaml` 不落明文密钥；
2. **非凭证配置只写 config.yaml 顶层 `<platform>` 规范区块**；Python 与 Rust
   统一按该位置读取，`platforms.<id>` 仅作旧兼容别名；
3. **运行状态只读展示**，以 `gateway_state.json` 为准，不猜测；
4. **保存不等于生效**，明确提示重启，避免“保存了但没反应”的困惑。

---

## 4. 后端设计

### 4.1 新增模块 `api/message_platforms.py`

#### 4.1.1 平台注册表

```
_PLATFORM_DEFS = {
  "telegram": {
    "label": "Telegram",
    "emoji": "💬",
    "fields": [
      {"key": "token", "env_var": "TELEGRAM_BOT_TOKEN", "secret": True,
       "required": True, "label_key": "message_platforms_field_token"},
      {"key": "allowed_users", "env_var": "TELEGRAM_ALLOWED_USERS",
       "secret": False, "label_key": "message_platforms_field_allowed_users"},
      {"key": "home_channel", "env_var": "TELEGRAM_HOME_CHANNEL",
       "secret": False, "label_key": "message_platforms_field_home_channel"},
    ],
    "yaml_key": {                     # 顶层规范区块的键路径（唯一写位置）
      "home_channel": ["telegram", "home_channel"],
      "allowed_users": ["telegram", "allowed_users"],
      "enabled": ["telegram", "enabled"],
    },
  },
  # discord / slack / dingtalk / feishu / wecom / weixin / email ...
}
```

平台来源：

1. 内置列表以 WebUI `MESSAGING_SOURCES` 为基础（保证会话侧与配置侧一致），
   再补充 `wecom`、`whatsapp` 等常见渠道；
2. 若 `intellect-team` 可用，动态合并 `gateway.platform_registry` 与
   `plugins/platforms/*/plugin.yaml` 的 `requires_env` / `optional_env`，
   使插件平台也能出现在列表中；
3. 解析 `plugin.yaml` 失败时静默降级为内置元数据，不影响页面加载。

#### 4.1.2 读取：`get_message_platforms() -> dict`

每个平台返回：

```
{
  "id": "telegram",
  "label": "Telegram",
  "emoji": "💬",
  "source": "builtin" | "plugin",
  "enabled": true,
  "enabled_source": "yaml",    # env|yaml|credentials，启用状态来源
  "configured": true,          # required 字段是否齐备
  "legacy_source": false,      # true 表示读到旧 platforms.<id>/旧 token 写法
  "connected": "connected",    # connected|connecting|retrying|fatal|paused|
                               # disconnected|down|unknown
  "error": null,               # fatal 时的 sanitized 错误
  "key_source": "env_file",    # env_file|env_var|config_yaml|config_yaml_legacy|none
  "fields": [
    {"key": "token", "label": "...", "type": "password", "secret": true,
     "env_var": "TELEGRAM_BOT_TOKEN", "has_value": true,
     "hint": "123456:ABC..."},
    {"key": "allowed_users", "label": "...", "type": "textarea", "secret": false,
     "env_var": "TELEGRAM_ALLOWED_USERS", "value": "123,456"}
  ],
  "config_section": {          # config.yaml 中的非 secret 值，供表单回填
    "enabled": true,
    "require_mention": false
  }
}
```

读取规则：

- secret 字段只返回 `has_value` 和 6 位以内掩码前缀（如 `123456:...`），
  **绝不返回明文**；
- 非 secret 字段返回 effective value（env > config.yaml 顶层 > 默认），
  并附 `source: env|yaml|default`，让 UI 能提示“当前值来自环境变量”；
- `enabled_source` 返回 `env|yaml|credentials`，与优先级规则一一对应，
  供 UI 展示“启用状态由谁决定”；
- `configured` 由字段表 `required` 判断；
- `connected` 优先读取 `gateway_state.json` 的 `platforms.<id>.state`；
  Gateway 未运行时统一为 `down`；
- `key_source` 区分 `.env`、进程环境变量、config.yaml 顶层规范区块、
  config.yaml 旧 `platforms.<id>` / 顶层旧 `token` 写法，供 UI 显示配置来源；
- 读到旧 `platforms.<id>` / `gateway.platforms.<id>` 时返回
  `legacy_source: true`，UI 提示“该配置位置已废弃，可一键迁移到顶层区块”。

#### 4.1.3 写入：`set_message_platform(platform_id, payload) -> dict`

请求体：

```
{
  "id": "telegram",
  "enabled": true,
  "fields": {
    "token": "123456:ABC...",       # secret：空字符串=保持不变，null=清除
    "allowed_users": "123,456",
    "home_channel": "123"
  }
}
```

写入流程：

1. 校验 `platform_id` 在注册表中、字段名合法、值无换行、长度合理；
2. secret 字段：调用 `api/providers.py::_write_env_file` 写 `.env`，
   `null` 表示删除对应行；
3. 非 secret 字段：
   - 按 `yaml_key` 只写 config.yaml 顶层规范区块（如
     `telegram.allowed_users`、`telegram.home_channel`、`telegram.enabled`）；
   - 默认只写 YAML；仅在双端契约未合入的过渡期，由 feature flag
     （如 `INTELLECT_WEBUI_SYNC_MSG_PLATFORM_ENV=1`）开启 `<FIELD_ENV>`
     同步（如 `TELEGRAM_ALLOWED_USERS`）；契约落地后移除该逻辑；
   - `enabled` 只写顶层 `<platform>.enabled`，不再写 `platforms.<id>.enabled`；
   - 若目标位置存在旧 `platforms.<id>`，写入前将其合并/迁移到顶层区块并标记
     已迁移，避免两侧读到两份值。
4. config.yaml 写入优先使用 `utils.atomic_roundtrip_yaml_update`
   （保留注释与排版）；不可用时回退 `api/config.py::_save_yaml_config_file`；
5. 调用 `api.config.reload_config()` 刷新进程内缓存；
6. 返回更新后的平台状态与 `{"restart_required": true}`；
7. 提供显式迁移动作 `POST /api/message-platforms/migrate`：
   将旧 `platforms.<id>` / `gateway.platforms.<id>` 合并到顶层规范区块
   （键冲突时顶层优先），迁移成功后移除旧键并 `reload_config()`；
   迁移属于可逆操作，执行前在响应中返回迁移摘要供 UI 确认。

#### 4.1.4 禁用与清除语义

- 仅禁用：`enabled=false`，保留 `.env` 凭证，便于重新启用；
- 彻底移除：`fields.<secret>=null` + `enabled=false`；
- UI 提供“禁用”和“清除凭证”两个明确动作，不做隐式删除。

### 4.2 API 路由

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/message-platforms` | 平台列表 + 配置状态 + 运行状态 |
| POST | `/api/message-platforms` | 保存单个平台配置（含启用/禁用） |
| POST | `/api/message-platforms/migrate` | 将旧 `platforms.<id>` / 顶层旧 `token` 一次性迁移到顶层规范区块 |
| POST | `/api/message-platforms/test` | （P4）连接测试 |

路由接入位置：

- GET 分支加在 `api/routes.py::handle_get` 的 `/api/gateway/status` 附近；
- POST 分支加在 `api/routes.py::handle_post` 的 `/api/providers` 附近；
- 自动继承现有 CSRF 校验与会话鉴权，不新增豁免路径。

### 4.3 运行状态来源

新增 `api/agent_health.py::gateway_platform_states()`：

- 读取 `gateway_state.json`（复用现有 `_gateway_root_pid_path` /
  `_read_gateway_runtime_status`）；
- 返回 `{platform: {"state": "...", "error": "...", "updated_at": "..."}}`；
- Gateway 进程不存在/未配置时返回空并标记 `gateway_down`；
- 错误信息按现有 `secrets` 脱敏逻辑处理，不返回原始 token。

---

## 5. 前端设计

### 5.1 Settings 子菜单

- 在 `static/index.html` 的 `#settingsMenu` 中，位于“认证服务”之后、“RAG/KAG”
  之前，新增：

```
<button class="side-menu-item" data-settings-section="message-platforms"
        onclick="switchSettingsSection('message-platforms')">
  <svg .../> <span data-i18n="settings_tab_message_platforms">消息平台</span>
</button>
```

- 新增 pane `settingsPaneMessagePlatforms`，与 Providers pane 同级。

### 5.2 `static/panels.js` 改动

- `switchSettingsSection()` 的白名单与 section→pane 映射加入
  `message-platforms`；
- 打开该 section 时 lazy-load `loadMessagePlatformsPanel()`，与 Providers 模式
  一致；
- 复用现有未保存变更守卫（`_settingsDirty`）或采用卡片级即时保存（推荐后者，
  与 Providers 一致，避免整页 Save 的歧义）。

### 5.3 平台卡片 UI

参照 Providers 卡片：

- 头部：平台图标 + 名称 + 状态点（已连接 / 重试 / 致命错误 / 未配置 /
  Gateway 未运行）；
- 配置来源徽标：`.env` / 环境变量 / config.yaml 顶层 / 旧 `platforms.<id>`
  （legacy 时显示“旧配置位置”徽标，并提供“迁移到规范位置”按钮）；
- 主体（可展开）：
  - 启用开关；
  - 启用来源提示：`enabled_source=env|yaml|credentials` 时展示
    “由环境变量 / config.yaml / 凭证默认 决定”，显式关闭时提示
    “已禁用，即使凭证存在也不会启动”；
  - 字段由后端返回的 schema 驱动渲染：password（带 Show/Hide）、textarea、
    text、select；
  - secret 字段 placeholder：“已配置，留空保持不变”，并带“清除”按钮；
  - 保存 / 测试连接（P4）按钮；
- 保存成功 Toast：“已保存，重启 Gateway 后生效”；
- 顶部汇总条：已配置平台数、已连接平台数、Gateway 运行状态；
- 点击“刷新状态”重新拉取 `GET /api/message-platforms`。

### 5.4 i18n

在 `static/i18n.js` 新增 key（英文为默认，中文同步翻译，其余语言自动 fallback）：

- `settings_tab_message_platforms`
- `settings_section_message_platforms_title` / `_meta`
- `message_platforms_connected` / `retrying` / `fatal` / `not_configured` /
  `gateway_down`
- `message_platforms_saved` / `restart_required`
- 各字段 label（token、app id、secret、allowed users、home channel 等）

---

## 6. 安全与兼容性

### 6.1 安全

- secret 只写 `.env`（0600，原子替换，复用 `_write_env_file`）；
- API 永不返回明文密钥，只返回 `has_value` + 掩码；
- 校验：字段名白名单、拒绝换行注入、长度上限；
- 写接口沿用 CSRF 与会话鉴权；多用户模式下建议要求 admin 角色；
- 错误日志与接口错误信息经 `secrets` 脱敏，不打印 token。

### 6.2 兼容性

- 兼容旧 `telegram.token` / `discord.token` 写法的读取（标记为
  `key_source=config_yaml`，提示可迁移到 `.env`）；
- Python 与 Rust 的差异不再靠“双写”掩盖，而是由 §3.1 统一配置契约解决：
  非 secret 只写顶层 `<platform>` 区块，两侧按同一优先级读取；
- `platforms.<id>` / `gateway.platforms.<id>` 标记为 deprecated，双端只读兼容，
  WebUI 提供一次性迁移；迁移完成后可彻底移除读取逻辑；
- `enabled` 采用统一判定（env `<PLATFORM>_ENABLED` > YAML > 凭证默认），
  显式 `false` 在 Python/Rust 两侧都是 kill switch；
- `home_channel` 统一为“config.yaml 操作员默认 + `/sethome` 用户覆盖”，
  cron 与 Rust 投递解析同一来源；
- `intellect-team` 不可用时，平台列表使用内置注册表，功能不退化；
- 远程模式（`remote` / `llm-service`）下，写接口返回
  `{"ok": false, "error": "remote_gateway_unsupported"}`，UI 转为只读提示，
  不伪装成功。

---

## 7. Python/Rust 双端改造清单（跨仓，intellect-team）

统一契约需要先落在 intellect-team，再让 WebUI 只写规范位置。建议作为独立的
跨仓 PR 先行评审，避免 WebUI 侧先实现“双写兼容”把差异固化。

### 7.1 Python 侧（`gateway/config.py`、`cron/scheduler.py`）

1. 以顶层 `<platform>` 区块为唯一规范来源构建 `PlatformConfig`：
   `enabled`、`allowed_users`、`allowed_chats`、`home_channel`、
   `reply_to_mode`、`require_mention` 及平台专用 `extra` 字段；
2. `enabled` 按统一规则判定：
   `env <PLATFORM>_ENABLED` > YAML `enabled` > “凭证齐备即启用”；
3. `platforms.<id>` / `gateway.platforms.<id>` 降级为 deprecated 别名：
   只读合并 + warning，不再作为写入目标；
4. `cron/scheduler.py` 的 home channel 解析改为：
   `config.yaml <platform>.home_channel` → env `<PLATFORM>_HOME_CHANNEL` → 无，
   与 Rust 侧启动预置逻辑对齐；
5. 插件 `apply_yaml_config_fn` 统一只接收顶层 `<platform>` 区块，
   删除对 `platforms.<id>` 的兜底读取。

### 7.2 Rust 侧（`intellect-config`、`intellect-gateway`）

1. `IntellectConfig` / `ConfigParts` 增加各平台行为字段：
   `enabled`、`allowed_users`、`home_channel` 及平台专用字段
   （`feishu.domain`、`feishu.connection_mode`、`email.*` 等），
   统一从顶层 `<platform>` 区块解析；
2. env 覆盖保持现有优先级；`enabled` 采用与 Python 相同的
   `env <PLATFORM>_ENABLED` > YAML > 凭证默认；bool 解析统一为
   `true/1/yes/on`（Python 的 `_coerce_bool` 与 Rust `parse_bool_env` 对齐）；
3. 修复 Feishu / DingTalk / WeCom / Weixin 平台 Config `enabled`
   恒为 `false` 的缺陷：由 YAML/env 注入，不再硬编码；
4. runner 启动条件改为“凭证齐备 AND `effective_enabled`”：
   显式禁用时既不注册也不启动；
5. 启动时用 `config.yaml <platform>.home_channel` / env 预置
   `HomeChannelStore`（无运行时条目时），`/sethome` 仍优先；
6. 删除或仅由迁移工具读取 `platforms.<id>`，运行时代码不再依赖。

### 7.3 双端契约测试

- 同一份 config.yaml 样本在 Python/Rust 两侧得到相同 effective config
  （enabled、allowlist、home_channel、平台专用字段）；
- `enabled: false` + `.env` 有凭证 → 两侧都不启动；
- `env <PLATFORM>_ENABLED=false` → 两侧都禁用；
- env 行为字段覆盖 YAML → 两侧行为一致；
- `/sethome` 覆盖 config.yaml `home_channel` → 两侧投递目标一致；
- 旧 `platforms.<id>` 配置可被读取并一次性迁移到顶层区块，迁移摘要正确、
  键冲突时顶层优先；
- 过渡期 feature flag 开启时 env 同步开启，关闭时只写 YAML。

---

## 8. 分阶段实施与评审门

### 8.0 阶段总览

| 阶段 | 名称 | 主要范围 | 前置依赖 | 实施前评审 | 合入前验收 |
| --- | --- | --- | --- | --- | --- |
| P0 | 契约定义与双端改造（intellect-team） | 统一配置契约、Python/Rust 读取改造、契约测试 | 无（契约源头） | G0 | A0 |
| P1 | WebUI 后端配置 API（本仓库） | `api/message_platforms.py`、路由、读写/脱敏/校验、状态合并 | P0 合入 | G1 | A1 |
| P2 | WebUI 前端配置页（本仓库） | Settings 子菜单、平台卡片、表单、i18n、状态与迁移入口 | P1 合入 | G2 | A2 |
| P3 | 旧配置迁移与兼容收尾（本仓库） | `migrate` 接口/UI、legacy 清理、env 同步收尾 | P1/P2 合入 | G3 | A3 |
| P4 | 连接测试、重启与远程模式（可选增强） | 平台探测、Gateway 重启、远程管理 API 对接 | P0–P2 合入；P4 需 intellect-team 新端点 | G4 | A4 |

评审流程约定：

1. **实施前评审（Go/No-Go）**：每个阶段开工前，先评审该阶段的范围、接口契约、
   设计/原型与验收标准；评审通过后才允许写实现代码。
2. **合入前验收（Accept）**：实现完成后进行代码评审、测试与契约基线核对，
   通过后才允许合入并启动下一阶段。
3. **允许并行准备，禁止跨阶段合入**：相邻阶段可以提前做设计草案，但任何实现
   代码不得越过未通过的前置评审。
4. **评审记录**：每次评审的结论、遗留项与责任人写入 PR 描述或评审单，
   作为下一阶段的输入。

评审单模板（每次评审至少包含）：

- 阶段与评审门：如 `P1 / G1`；
- 评审对象：契约文档 / API 设计 / UI 原型 / 迁移方案 / 安全边界；
- 评审结论：`Go` / `No-Go` / `Go with changes`；
- 遗留项、责任人与需在哪个阶段关闭；
- 评审人与签署日期。

### Phase 0（P0）：契约定义与 Python/Rust 双端改造

**目标**：把 §3.1 统一配置契约落到 intellect-team，形成可执行的契约基线。

**交付物**：

- 契约说明：顶层 `<platform>` 规范区块、字段映射表、优先级规则、deprecated
  别名（可直接引用本文档 §3.1，并在 intellect-team 文档中同步一份）；
- Python 侧：`gateway/config.py` 统一读取；`cron/scheduler.py` home channel
  解析；插件 `apply_yaml_config_fn` 只接收顶层区块；
- Rust 侧：`intellect-config` 行为字段解析；平台 Config `enabled` 由
  YAML/env 注入；runner 启动条件改为“凭证齐备 AND effective_enabled”；
  `HomeChannelStore` 启动预置；修复 Feishu/DingTalk/WeCom/Weixin
  `enabled` 恒 false；
- 双端契约测试（§7.3）：同一 YAML 样本在两侧得到相同 effective config。

**实施前评审 G0**：

- 评审项：契约位置与字段命名、`enabled` 优先级、home channel 模型、
  旧别名兼容策略、Rust 改造范围与兼容风险；
- 通过条件：§1.7 D1–D6 全部确认；契约测试用例清单经双端维护者认可。

**验收标准 A0**：

- 双端契约测试全绿；
- 旧 `platforms.<id>` 读取兼容且输出 warning；
- Rust 侧修复后 Feishu/DingTalk/WeCom/Weixin 可按契约启用；
- 无 WebUI 代码依赖未合入的契约行为。

### Phase 1（P1）：WebUI 后端配置 API

**目标**：在 WebUI 实现消息平台配置的读写 API，作为前端页面的后端契约。

**交付物**：

- `api/message_platforms.py`：平台注册表（内置 + `plugin.yaml` 动态发现）、
  读取、写入、脱敏、校验、旧别名识别；
- 路由：`GET /api/message-platforms`、`POST /api/message-platforms`、
  `POST /api/message-platforms/migrate`（基础迁移：合并到顶层、返回摘要）；
- 运行状态合并：复用 `gateway_state.json` / `api/agent_health.py`；
- feature flag：`INTELLECT_WEBUI_SYNC_MSG_PLATFORM_ENV` 控制迁移期 env 同步；
- 单测：`.env` 原子写入/删除、config.yaml 顶层单写、reload、注入校验、
  明文不回显、状态合并、CSRF/鉴权。

**实施前评审 G1**：

- 评审项：API 请求/响应结构（含 `enabled_source`、`legacy_source`）、字段
  注册表与 `yaml_key` 映射、错误语义、权限与 CSRF、与 P0 契约的一致性；
- 通过条件：API 契约评审通过；P0 验收 A0 已完成。

**验收标准 A1**：

- API 测试全绿；写接口只写顶层规范区块 + `.env`；
- 旧配置可读且返回 `legacy_source`，不产生二次写入；
- 不依赖前端即可用 `curl` 完成配置、禁用、清除凭证。

### Phase 2（P2）：WebUI 前端配置页

**目标**：在 Settings 新增“消息平台”子菜单，完成平台卡片交互。

**交付物**：

- `static/index.html` 菜单项与 pane；`static/panels.js` section 切换与
  lazy-load；`static/message-platforms.js` 卡片渲染；
- 平台卡片：状态点、启用开关与来源提示、schema 驱动表单、secret 显示/清除、
  保存 Toast、刷新状态；
- legacy 徽标与“迁移”入口（调用 P1 的 `migrate` 接口）；
- i18n：en + zh-CN 及 fallback。

**实施前评审 G2**：

- 评审项：菜单位置、卡片布局与状态语义、表单交互（secret 留空语义、
  禁用 vs 清除）、legacy 提示文案、移动端适配；
- 通过条件：UI 原型/设计评审通过；P1 验收 A1 已完成。

**验收标准 A2**：

- 页面可完成：查看状态、启用/禁用、保存凭证与常用字段、识别 legacy 配置；
- `node -c` 语法检查与 i18n parity 通过；
- 无未保存变更歧义（采用卡片级保存）。

### Phase 3（P3）：旧配置迁移与兼容收尾

**目标**：提供一次性迁移能力，并逐步移除迁移期兼容逻辑。

**交付物**：

- 完善 `POST /api/message-platforms/migrate`：在 P1 基础实现上补齐备份/回滚、
  幂等与冲突摘要；旧 `platforms.<id>` / `gateway.platforms.<id>` / 顶层旧
  `token` 合并到顶层规范区块，键冲突时顶层优先，成功后移除旧键并
  `reload_config()`；
- 前端迁移向导：预览迁移摘要 → 确认 → 展示结果；
- 迁移完成后清理：关闭 `INTELLECT_WEBUI_SYNC_MSG_PLATFORM_ENV` 默认值、
  移除 WebUI 写 `<FIELD_ENV>` 的同步逻辑、更新文档；
- 兼容回归：旧配置在未迁移时仍可读（只读），迁移后可写。

**实施前评审 G3**：

- 评审项：迁移冲突规则、回滚/备份策略、迁移摘要字段、legacy 只读期限、
  是否在某个版本后停止读取旧别名；
- 通过条件：迁移行为与回滚方案评审通过；P1/P2 验收已完成。

**验收标准 A3**：

- 迁移测试全绿（含键冲突、空配置、重复迁移幂等）；
- 迁移前有摘要、迁移后可回滚（如备份 `config.yaml.bak`）；
- 迁移完成后 WebUI 不再写旧位置，旧别名读取逻辑可按计划移除。

### Phase 4（P4）：连接测试、重启与远程模式（可选增强）

**目标**：提供连接探测、Gateway 重启入口，并视需要接入远程管理 API。

**交付物**：

- `POST /api/message-platforms/test`：按平台实现轻量探测（Telegram `getMe`、
  Discord REST、Slack `auth.test`、飞书/钉钉 token、Email IMAP 等）；
- `POST /api/gateway/restart`：本地模式调用 `intellect gateway restart` 或
  SIGUSR1（drain-aware），受权限/频率限制；
- 远程模式：若 intellect-team 提供 Gateway 平台管理 API，则 WebUI 改为
  代理调用；否则保持只读提示；
- 插件平台动态 schema 完整支持与高级字段表单。

**实施前评审 G4**：

- 评审项：探测接口的网络安全边界（SSRF、超时、凭据不落日志）、重启权限
  模型、远程 API 契约、插件字段 schema 稳定性；
- 通过条件：P0–P2 验收完成；新增 intellect-team 端点（如需要）已评审。

**验收标准 A4**：

- 探测失败/成功均不泄露凭据；重启入口有确认与频率限制；
- 远程模式行为与本地模式行为在文档中明确区分；
- 高级字段表单不影响 P1/P2 已保存的规范配置。

### 8.5 当前实施状态（2026-08-20）

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| P0 Python | ✅ 已实现 | `gateway/config.py` 统一顶层 `<platform>` 读取、`enabled` 统一语义、cron home channel 回退；新增契约测试 10 个，相关 gateway 配置测试共 88 个通过 |
| P0 Rust | 🚧 部分实施（R1–R3） | `intellect-config` 统一行为结构 + YAML/env 解析 + `GatewayConfig` 暴露已通过编译与测试；R4–R8 待实施 |
| P1 | ✅ 已实现 | `api/message_platforms.py` + GET/POST/migrate 路由；API 测试 4 个通过 |
| P2 | ✅ 已实现 | Settings“消息平台”子菜单、平台卡片、schema 驱动表单、i18n；静态接线测试通过 |
| P3 | ✅ 已收尾 | migrate dry-run/预览/回滚 UI/幂等/边界测试已完成；env 同步移除与旧别名退役待 P0 双端契约合入 |
| P4 | 🚧 部分实施（P4-1） | Telegram 连接测试已实现；其余平台探测、Gateway 重启、远程模式待评审后实施 |

### 8.6 细化任务清单（P0–P4）

#### P0 Rust（契约双端一致，独立 PR）

- [x] P0-R1：`intellect-config` 增加统一的平台行为结构（`enabled`、
  `allowed_users`、`home_channel`、平台专用 extra），list 与逗号分隔字符串
  均可解析；
- [x] P0-R2：`ConfigParts` / `IntellectConfig` 从顶层 `<platform>` 区块读取
  行为字段，并保持 env > YAML 覆盖规则；
- [x] P0-R3：`GatewayConfig` 暴露统一平台行为（typed 字段或
  `HashMap<String, PlatformBehavior>`），runner 与平台模块共用；
- [ ] P0-R4：Feishu / DingTalk / WeCom / Weixin / Email 平台 Config 改为从
  统一配置注入 `enabled` / `allowed_users` / `home_channel`，修复
  `enabled` 恒 false；
- [ ] P0-R5：runner 启动条件改为“凭证齐备 AND `effective_enabled`”，
  显式禁用时不注册、不启动；
- [ ] P0-R6：`HomeChannelStore` 启动时用 config.yaml / env `home_channel`
  预置，`/sethome` 仍优先；
- [ ] P0-R7：双端契约测试：同一 YAML 样本在 Python/Rust 两侧得到相同
  effective config（enabled / allowlist / home_channel）；
- [ ] P0-R8：G0 评审记录 + A0 验收（cargo test + Python 契约测试对照）。

#### P3 收尾（WebUI）

- [x] P3-1：迁移 dry-run / 预览摘要：`POST /api/message-platforms/migrate`
  支持 `dry_run`，返回将迁移的平台、冲突键、备份路径；
- [x] P3-2：前端迁移向导：先展示摘要 → 确认 → 执行 → 展示结果与备份路径；
- [x] P3-3：前端回滚按钮：调用
  `POST /api/message-platforms/migrate/rollback`，带二次确认；
- [ ] P3-4：双端契约合入后，将 `INTELLECT_WEBUI_SYNC_MSG_PLATFORM_ENV`
  默认改为关闭并最终移除 env 同步逻辑；
- [ ] P3-5：旧 `platforms.<id>` / `gateway.platforms.<id>` 退役计划：文档、
  版本 gate、迁移完成后停止读取；
- [x] P3-6：边界测试：键冲突、空配置、重复迁移幂等、回滚覆盖、dry-run
  与执行结果一致。

#### P4 可选增强

- [x] P4-1：连接测试框架：`POST /api/message-platforms/test`，按平台实现
  轻量探测（Telegram `getMe`、Discord `/users/@me`、Slack `auth.test`、
  飞书/钉钉 token、Email IMAP/SMTP 等），超时、SSRF 防护、凭据不落日志；
  当前仅 Telegram `getMe` 已实现；
- [ ] P4-2：Gateway 重启：`POST /api/gateway/restart`，本地模式调用
  `intellect gateway restart` 或 SIGUSR1，带权限与频率限制；
- [ ] P4-3：远程模式：接入 intellect-team 的 Gateway 平台管理 API（新端点
  需跨仓评审），否则保持只读提示；
- [ ] P4-4：插件平台动态 schema：从 `plugin.yaml` 渲染任意字段；
- [ ] P4-5：高级行为字段表单（`streaming` / `display` / `slash_access`）。

---

## 9. 待评审问题

1. **平台范围与远程模式**：P1 是否只做 WebUI 已知的 7 个来源平台？
   远程 Gateway 模式是否需要 intellect-team 提供管理 API？
2. **重启入口与菜单位置**：WebUI 是否提供“重启 Gateway”按钮？菜单放在
   “认证服务”之后是否合适？
3. **高级字段**：`reply_to_mode`、`require_mention` 等是否在 P1 一并提供
   （建议允许列表 + home channel 先做，其余 P4）。
4. **迁移触发方式**：旧配置迁移是“保存时自动迁移”，还是仅在用户点击
   “迁移”按钮时执行（推荐后者，迁移前展示摘要）？
