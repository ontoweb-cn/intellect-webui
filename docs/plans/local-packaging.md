# Intellect WebUI 本地二进制打包与发布方案

> 状态: 已确认 | 日期: 2026-06-24

## 1. 核心原则

- **仅二进制制品**，不发布源发布包
- 每个平台仅在自己环境下构建（不交叉编译）
- 归档中只包含影响二进制运行的文件，其余一律排除
- Nuitka `--onefile` 模式将 Python 源码 + 依赖全部编译进单一可执行文件

## 2. 制品形态

```
intellect-webui-<version>-<platform>-<arch>.tar.gz   # Linux / macOS
intellect-webui-<version>-<platform>-<arch>.zip       # Windows
```

归档内部结构：

```
intellect-webui-1.0.0-darwin-arm64/
├── intellect-webui          # Nuitka 编译的二进制 (Linux/macOS)
│                             # 或 intellect-webui.exe (Windows)
├── .env.example             # 环境变量配置模板
├── start.sh                 # 便捷启动脚本 (Linux/macOS)
├── start.ps1                # 便捷启动脚本 (Windows)
├── ctl.sh                   # 守护进程控制脚本 (Linux/macOS)
├── README.md                # 使用说明
└── LICENSE                  # 许可证
```

所有平台脚本统一包含，用户按需选用。体积差异可忽略（脚本均 < 10KB）。

## 3. 二进制构建输入 — 影响运行的必要清单

### 3.1 编译入口

| 文件 | 作用 | 必要性 |
|------|------|--------|
| `server.py` | Nuitka 编译入口，HTTP 服务主进程 | **强制** |

### 3.2 后端模块 — `api/` 目录

`server.py` 直接或间接 import 全部 `api/` 模块。**整个 `api/` 目录必须完整保留。**

| 关键模块 | 大小 | 作用 |
|----------|------|------|
| `__init__.py` | — | 包初始化 |
| `_version.py` | 构建时生成 | 版本号 |
| `config.py` | 225KB | 配置管理 |
| `routes.py` | 671KB | 路由处理 |
| `streaming.py` | 355KB | SSE 流式传输 |
| `members.py` | 159KB | 成员/团队管理 |
| `models.py` | 154KB | 模型注册表 |
| `oauth.py` | 70KB | OAuth 认证 |
| `profiles.py` | — | 多 Profile 管理 |
| `storage_bridge.py` | — | 存储桥接 |
| `agent_health.py` | — | Agent 健康检查 |
| `workspace.py` | — | 工作区管理 |
| `startup.py` | — | 启动安全加固 |
| `goals.py` | — | 目标管理 |
| + ~40 个其他模块 | — | 各功能模块 |

### 3.3 前端资产 — `static/` 目录

通过 `--include-data-dir=static=webui` 嵌入二进制。运行时服务器从内嵌数据目录 `webui/` 提供静态文件。

`static/` 下**所有文件完整嵌入**。前端无编译步骤，每个文件都可能被 `index.html` 引用。

| 关键文件 | 大小 | 作用 |
|----------|------|------|
| `index.html` | ~180KB | SPA 主页面 |
| `style.css` | ~350KB | 样式表 |
| `boot.js` | ~86KB | 引导初始化 |
| `ui.js` | ~403KB | UI 逻辑 |
| `panels.js` | ~403KB | 面板系统 |
| `messages.js` | ~149KB | 消息处理 |
| `i18n.js` | 1.2MB | 国际化 |
| `sessions.js` | ~209KB | 会话管理 |
| `commands.js` | ~60KB | 命令系统 |
| `sw.js` | — | PWA Service Worker |
| `manifest.json` | — | PWA Manifest |
| `vendor/` | — | 第三方 JS 库 |
| `vault/` | — | Quartz wiki vault |

### 3.4 小结：编译输入清单

| 类别 | 路径 | 数量 |
|------|------|------|
| 入口 | `server.py` | 1 个文件 |
| 后端 | `api/**/*.py` | ~55 个文件 |
| 前端 | `static/**` | ~60 个文件 |

**只有这三类文件影响二进制运行。** 其余源文件均不参与 Nuitka 编译。

## 4. 归档辅助文件 — 与二进制一起分发

| 文件 | 必要性 | 说明 |
|------|--------|------|
| `.env.example` | **强制包含** | 用户需据此创建 `.env` 配置环境变量 |
| `README.md` | **强制包含** | 基本使用说明 |
| `start.sh` | 建议包含 | Linux/macOS 一键启动包装器 |
| `start.ps1` | 建议包含 | Windows 一键启动包装器 |
| `ctl.sh` | 建议包含 | Linux/macOS 守护进程管理 |
| `LICENSE` | 建议包含 | 许可证 |

## 5. 明确排除清单

| 排除项 | 理由 |
|--------|------|
| `tests/` | 测试代码 |
| `.github/` | CI/CD 配置 |
| `Dockerfile*`, `docker-compose*.yml`, `.dockerignore` | Docker 部署配置 |
| `pytest.ini`, `pyproject.toml` | 开发工具配置 |
| `bootstrap.py` | 仅用于源/venv 模式 |
| `mcp_server.py` | 独立入口点，server.py 不 import 它 |
| `requirements.txt` | 依赖已编译进二进制 |
| `build.sh`, `build.ps1` | 构建脚本 |
| `scripts/` (全部) | 开发辅助脚本 |
| `default-home/` | 开发模板，运行时代码无引用 |
| `quartz/` | 静态站点生成器配置 |
| `deploy/` | 部署配置模板 |
| `docs/` (全部) | 开发者文档 |
| `.git/`, `.gitignore` | 版本控制 |
| `.env` | 本地开发配置 |
| `__pycache__/`, `*.pyc`, `*.pyo` | 字节码缓存 |
| `.DS_Store`, `Thumbs.db` | OS 文件 |
| `.claude/`, `CLAUDE.md` 等 | AI 助手配置 |

## 6. 打包脚本设计

### 6.1 构建流程

```
┌──────────────┐      ┌──────────────────┐      ┌─────────────────────┐
│ 1. 源码验证   │─────▶│ 2. Nuitka 编译    │─────▶│ 3. 打包归档          │
│ 检查必需文件   │      │ build.sh/ps1      │      │ package.sh/ps1       │
│               │      │ --onefile         │      │ 二进制 + 辅助文件     │
└──────────────┘      └──────────────────┘      └─────────────────────┘
                                                         │
                                                ┌─────────────────────┐
                                                │ 4. 冒烟测试          │
                                                │ 启动 → 健康检查      │
                                                └─────────────────────┘
                                                         │
                                                ┌─────────────────────┐
                                                │ 5. 签名 + 校验和     │
                                                │ sha256sum + GPG      │
                                                └─────────────────────┘
```

### 6.2 现有构建脚本

`build.sh` / `build.ps1` 已满足需求，无需修改：

```bash
./build.sh --onefile --clean    # → server.bin (Linux/macOS)
.\build.ps1 -Onefile -Clean     # → server.exe (Windows)
```

### 6.3 新增脚本

| 文件 | 用途 |
|------|------|
| `package.sh` | Linux/macOS 打包脚本 |
| `package.ps1` | Windows 打包脚本 |
| `scripts/smoke-test-package.sh` | Linux/macOS 冒烟测试 |
| `scripts/smoke-test-package.ps1` | Windows 冒烟测试 |

## 7. 平台差异总结

| 项目 | Linux | macOS | Windows |
|------|-------|-------|---------|
| 构建脚本 | `build.sh` | `build.sh` | `build.ps1` |
| 打包脚本 | `package.sh` | `package.sh` | `package.ps1` |
| 二进制名 | `intellect-webui` | `intellect-webui` | `intellect-webui.exe` |
| 归档格式 | `.tar.gz` | `.tar.gz` | `.zip` |
| 签名工具 | GPG | GPG + codesign | GPG + signtool |

## 8. 完整发布检查清单

```
☐ 1. 工作区干净: git status --porcelain   (无输出)
☐ 2. 版本标签:   git tag vX.Y.Z
☐ 3. 编译二进制: ./build.sh --onefile --clean  (→ server.bin)
☐ 4. 打包归档:   ./package.sh                (→ dist/*.tar.gz)
☐ 5. 冒烟测试:   ./scripts/smoke-test-package.sh dist/*.tar.gz
☐ 6. GPG 签名:   gpg --detach-sign dist/*.tar.gz
☐ 7. 校验和:     sha256sum dist/* > dist/checksums.txt
☐ 8. 上传发布:   将 dist/* 上传到 GitHub Releases / 下载站点
```
