# INTELLECT_HOME 统一解析方案

## 1. 背景与问题

### 1.1 现状

前一阶段的分析发现，当前项目中存在 **37+ 处**代码在不同层级上获取运行目录时不经过 `INTELLECT_HOME` 或其规范解析路径，而是直接使用 `Path.home() / ".intellect"`。这导致：

- **数据分裂**：当 `INTELLECT_HOME` 指向非默认目录时，部分模块读写 `~/.intellect`，另一部分读写 `$INTELLECT_HOME`，状态不一致
- **Profile 失效**：多 profile 场景下，profile 切换后部分模块仍读写默认 profile 的数据
- **容器化偏离**：Docker/K8S 中 `INTELLECT_HOME=/opt/data`，但硬编码路径仍指向 `/home/intellectwebui/.intellect`

### 1.2 根因

根本原因是缺乏一个 **零依赖的单一真相源（Single Source of Truth）** 来解析 `INTELLECT_HOME`。

当前项目有一个 `api/profiles.py::get_active_intellect_home()`，但它存在两个问题：

1. **循环导入风险**：`api/profiles.py` 依赖 `api/config.py`（导入 `_platform_default_intellect_home`），而 `api/config.py` 是项目中最核心的模块，几乎所有其他模块都导入它。其他模块如果要在模块级别获取 `INTELLECT_HOME`，不能安全地导入 `api/profiles`。
2. **随处可见的 try/except fallback**：因为上述循环导入问题，各模块采用了 `try: from api.profiles import get_active_intellect_home` 的模式，并在 import 失败时 fallback 到 `Path.home() / ".intellect"` —— 这正是 27 处重复代码的来源。

### 1.3 参考实现：intellect-team 的 `intellect_constants.py`

intellect-team 项目（`~/workspace/intellect-team/intellect_constants.py`）提供了一个经过验证的参考架构：

- **零依赖**：模块只依赖 `os`、`pathlib`、`contextvars`，可从任何地方安全导入
- **单一真相源**：`get_intellect_home()` 是唯一解析函数，30+ 模块直接导入使用
- **ContextVar 覆盖**：支持同进程内 per-task 的临时覆盖，不污染 `os.environ`
- **Profile 感知**：`get_default_intellect_root()` 正确处理 profile 子目录布局
- **无模块级缓存常量**：每次都重新读取环境变量，确保 profile 切换后正确

```python
# intellect_constants.py 核心接口
def get_intellect_home() -> Path:
    """1. ContextVar override → 2. INTELLECT_HOME env → 3. ~/.intellect"""
    ...

def get_default_intellect_root() -> Path:
    """Profile root: ~/.intellect（处理 Docker /opt/data 和 profiles/ 子目录）"""
    ...
```

## 2. 方案设计

### 2.1 总体思路

**新增 `api/intellect_home.py`**，作为零依赖的 `INTELLECT_HOME` 单一真相源。所有模块统一从此处导入。

```
                    ┌──────────────────────────┐
                    │  api/intellect_home.py   │  ← 新增，零依赖（仅 stdlib）
                    │                          │
                    │  get_intellect_home()     │
                    │  get_default_intellect_   │
                    │    root()                 │
                    │  set_/reset_/get_override│
                    │  display_intellect_home() │
                    │  get_state_dir()          │
                    │  get_config_path()        │
                    │  get_auth_store_path()    │
                    └──────┬───────────────────┘
                           │ import（安全，无循环依赖）
          ┌────────────────┼────────────────────┐
          ▼                ▼                     ▼
   api/config.py    api/profiles.py      api/routes.py
   api/oauth.py     api/workspace.py     api/models.py
   api/startup.py   api/onboarding.py    api/providers.py
   api/rollback.py  api/storage_bridge.py ...
```

### 2.2 新增模块：`api/intellect_home.py`

```python
"""
Canonical INTELLECT_HOME resolution for Intellect WebUI.

Import-safe module with no internal dependencies — can be imported from anywhere
without risk of circular imports. Mirrors intellect-team's intellect_constants.py.

Usage:
    from api.intellect_home import get_intellect_home

    home = get_intellect_home()
    config = home / "config.yaml"
"""

import os
from contextvars import ContextVar, Token
from pathlib import Path

_UNSET = object()
_INTELLECT_HOME_OVERRIDE: ContextVar[str | object] = ContextVar(
    "_webui_intellect_home_override", default=_UNSET
)

# ═══════════════════════════════════════════════════════════════════════════════
# Override system (per-task, in-process, does not mutate os.environ)
# ═══════════════════════════════════════════════════════════════════════════════

def set_intellect_home_override(path: str | Path | None) -> Token: ...
def reset_intellect_home_override(token: Token) -> None: ...
def get_intellect_home_override() -> str | None: ...

# ═══════════════════════════════════════════════════════════════════════════════
# Primary resolution
# ═══════════════════════════════════════════════════════════════════════════════

def _platform_default_intellect_home() -> Path:
    """Platform-aware default. Windows: %LOCALAPPDATA%\intellect (with #2905
    migration safety). POSIX: ~/.intellect."""
    ...

def get_intellect_home() -> Path:
    """Return the Intellect home directory.
    
    Resolution order:
    1. ContextVar override (per-task, in-process)
    2. INTELLECT_HOME env var
    3. Platform default (~/.intellect or %LOCALAPPDATA%\intellect)
    """
    ...

def get_default_intellect_root() -> Path:
    """Return the root Intellect directory for profile-level operations.
    
    Standard: ~/.intellect
    Docker: /opt/data (when INTELLECT_HOME is outside ~/)
    Profile mode: ~/.intellect (even if INTELLECT_HOME=~/.intellect/profiles/foo)
    """
    ...

def display_intellect_home() -> str:
    """User-facing display string (uses ~/ shorthand)."""
    ...

# ═══════════════════════════════════════════════════════════════════════════════
# Well-Known Paths — canonical getters replacing scattered Path construction
# ═══════════════════════════════════════════════════════════════════════════════

def get_state_dir() -> Path:
    """INTELLECT_WEBUI_STATE_DIR or <home>/webui"""
    ...

def get_config_path() -> Path:
    """<home>/config.yaml"""
    ...

def get_auth_store_path() -> Path:
    """<home>/auth.json"""
    ...

def get_dotenv_path() -> Path:
    """<home>/.env"""
    ...

def get_profiles_dir() -> Path:
    """<root>/profiles (default root, not the active profile's home)"""
    ...

def get_skills_dir() -> Path:
    """<home>/skills"""
    ...
```

### 2.3 关键设计决策

#### 决策 1：`get_intellect_home()` vs `get_active_intellect_home()`

`api/profiles.py` 中已有 `get_active_intellect_home()`，它考虑了 profile cookie 和线程本地存储。**保留两者**：

| 函数 | 适用场景 | 位置 |
|------|---------|------|
| `get_intellect_home()` | 模块级初始化、没有请求上下文的代码路径、配置文件发现 | `api/intellect_home.py` |
| `get_active_intellect_home()` | HTTP 请求上下文中的代码路径（需要 per-request profile） | `api/profiles.py` |

`api/profiles.py::get_active_intellect_home()` 内部调用 `get_intellect_home()` 获取基础 home，再叠加 profile 逻辑。

#### 决策 2：模块级常量的处理

当前 `api/config.py` 有大量模块级常量：
```python
HOME = Path.home()                              # 模块常量
STATE_DIR = Path(...)                           # 模块常量
SESSION_DIR = STATE_DIR / "sessions"            # 派生常量
```

**处理方式**：
- `HOME` → 删除，全部改用 `get_intellect_home()`
- `STATE_DIR` → 改为惰性函数 `get_state_dir()`，从 `api/intellect_home.py` 导出
- `SESSION_DIR` 等派生路径 → 保留在 `api/config.py`，但基于 `get_state_dir()` 惰性计算，或改为属性访问

#### 决策 3：`api/profiles.py` 的导入链修正

当前：
```
api/profiles.py → api/config.py (import _platform_default_intellect_home)
```

修改后：
```
api/profiles.py → api/intellect_home.py (import get_intellect_home, get_default_intellect_root)
api/config.py   → api/intellect_home.py (import get_intellect_home, get_state_dir)
```

**解除循环依赖**。

### 2.4 分阶段修改计划

#### 第一阶段：基础设施（零风险，纯增量）

**1.1 新建 `api/intellect_home.py`**

从 `api/config.py` 搬迁以下内容到新模块：
- `_platform_default_intellect_home()` 函数及其辅助 `_intellect_home_has_webui_state()`
- 新增 `get_intellect_home()`、`get_default_intellect_root()`、`set_intellect_home_override()` 等
- 新增 `get_state_dir()`、`get_config_path()`、`get_auth_store_path()` 等 well-known path getter
- 新增 `display_intellect_home()`

**1.2 修改 `api/config.py`**

- 从 `api/intellect_home.py` 导入 `get_intellect_home`、`get_state_dir` 等
- 模块级 `STATE_DIR` 改为惰性属性（使用 `functools.cached_property` 或 `__getattr__` 模式）
  或直接在需要的地方调用 `get_state_dir()`
- `HOME` 模块常量改为调用 `get_intellect_home()`，或保留为兼容性别名标记 deprecated
- `_discover_agent_dir()` 中的 `HOME / ".intellect"` → `get_intellect_home()`

**1.3 修改 `api/profiles.py`**

- `_resolve_base_intellect_home()` 中使用 `api/intellect_home.py` 的 `get_default_intellect_root()` 和 `_platform_default_intellect_home()`，不再导入 `api/config`
- `_DEFAULT_INTELLECT_HOME` 模块常量改用 `get_default_intellect_root()`

#### 第二阶段：消除重复 fallback（中风险，逐文件修改）

对上一阶段分析中标记的 **37 处** fallback 进行替换。按优先级：

**2.1 高优先级（完全绕过 INTELLECT_HOME）**

| 文件 | 行号 | 当前代码 | 修改为 |
|------|------|---------|--------|
| `api/oauth.py` | 28 | `AUTH_JSON_PATH = Path.home() / ".intellect" / "auth.json"` | 删除模块常量，改用 `get_auth_store_path()` |
| `api/workspace.py` | 110 | `Path.home() / '.intellect' / 'profiles'` | `get_profiles_dir()` |
| `api/routes.py` | 11186 | `Path.home() / ".intellect" / "memories"` | `get_intellect_home() / "memories"` |
| `api/routes.py` | 11297,11391,11496,11595 | `Path.home() / ".intellect"` | `get_intellect_home()` |
| `api/routes.py` | 15222 | `Path.home() / ".intellect" / "memories"` | `get_intellect_home() / "memories"` |

**2.2 中优先级（try/except fallback 模式）**

涉及 `api/routes.py`、`api/models.py`、`api/config.py`、`api/startup.py`、`api/onboarding.py`、`api/providers.py`、`api/rollback.py`、`api/storage_bridge.py` 等。

**修改模式**——修改前：
```python
try:
    from api.profiles import get_active_intellect_home
    home = get_active_intellect_home()
except ImportError:
    home = Path.home() / ".intellect"
```

修改后：
```python
from api.intellect_home import get_intellect_home
home = get_intellect_home()
```

#### 第三阶段：Shell 脚本修正（低风险）

| 文件 | 行号 | 当前代码 | 修改为 |
|------|------|---------|--------|
| `scripts/wsl/intellect_webui_autostart.sh` | 15 | `${HOME}/.intellect/webui/logs` | `${INTELLECT_HOME:-${HOME}/.intellect}/webui/logs` |
| `deploy/docker_init_binary.bash` | 79 | 硬编码 `/home/intellectwebui/.intellect/webui` | `${INTELLECT_HOME:-/home/intellectwebui/.intellect}/webui` |
| `ctl.sh` | 274 | 硬编码 `~/.intellect` 注释 | 改为引用 `$INTELLECT_HOME` |

#### 第四阶段：清理与验证

- 删除 `api/config.py` 中不再需要的兼容性别名（如 `HOME`）
- 全量回归测试
- 多 profile 场景端到端验证
- Docker/K8S 部署验证

### 2.5 兼容性保障

为避免破坏现有代码，采用以下兼容性措施：

1. **`api/config.py` 中的模块级常量保留过渡期**：
   ```python
   # 在 api/config.py 中
   from api.intellect_home import get_intellect_home as _get_home
   
   # Deprecated: use get_intellect_home() instead
   HOME = _get_home()  # 保持模块级可访问，但新增 getter 函数
   ```

2. **`api/oauth.py` 中的 `AUTH_JSON_PATH`**：改为属性访问或函数调用。对于外部使用者（测试代码），先标记 deprecated。

3. **`api/profiles.py` 的 `_DEFAULT_INTELLECT_HOME`**：保留变量名，值从 `get_default_intellect_root()` 获取。

### 2.6 测试策略

| 测试场景 | 验证点 |
|---------|--------|
| 默认场景 | `INTELLECT_HOME` 未设置时，所有模块解析到 `~/.intellect` |
| 显式设置 | `INTELLECT_HOME=/custom/path` 时，所有模块解析到同一路径 |
| 容器场景 | `INTELLECT_HOME=/opt/data` 时，state/config/auth 路径均正确 |
| Profile 切换 | 切换 profile 后，`get_active_intellect_home()` 返回新路径，`get_intellect_home()` 反映 `os.environ` 变化 |
| ContextVar 覆盖 | 设置 override 后，同线程内 `get_intellect_home()` 返回覆盖值 |
| Windows 迁移 | `%USERPROFILE%\.intellect` 有 WebUI 状态时，自动检测并回退 |
| 向后兼容 | 现有 import 路径不报错（过渡期） |

## 3. 影响范围

| 模块 | 修改量 | 风险 |
|------|--------|------|
| `api/intellect_home.py` | **新增** ~180 行 | 低（纯增量） |
| `api/config.py` | 修改 ~10 处 | 中（核心模块） |
| `api/profiles.py` | 修改 ~3 处 | 中（导入链变更） |
| `api/routes.py` | 修改 ~15 处 | 中（调用量大） |
| `api/oauth.py` | 修改 ~2 处 | 低 |
| `api/workspace.py` | 修改 ~1 处 | 低 |
| `api/models.py` | 修改 ~3 处 | 低 |
| `api/startup.py` | 修改 ~2 处 | 低 |
| `api/onboarding.py` | 修改 ~1 处 | 低 |
| `api/providers.py` | 修改 ~1 处 | 低 |
| `api/rollback.py` | 修改 ~1 处 | 低 |
| `api/storage_bridge.py` | 修改 ~1 处 | 低 |
| 3 个 Shell 脚本 | 各修改 ~1 处 | 低 |

**总计**：新增 1 个文件，修改 12 个文件，约 40 处变更点。

## 4. 风险与缓解

| 风险 | 缓解措施 |
|------|---------|
| `api/config.py` 模块级常量的惰性化可能影响启动顺序 | 保留立即求值，仅将值源从 `Path.home()/.intellect` 改为调用 `get_intellect_home()` |
| `api/profiles.py` 的导入链变更可能影响 profile 初始化 | `init_profile_state()` 在 `api/config.py` 模块加载末尾调用，新模块在此之前已完全可用 |
| 大批量修改可能引入回归 | 分阶段进行，每个文件独立提交，全量测试后再进入下一阶段 |
| 第三方或插件代码依赖 `HOME` 模块常量 | 保留 `HOME` 为兼容性别名，标记 deprecated，给 1-2 个版本过渡期 |

## 5. 参考资料

- intellect-team 参考实现：`~/workspace/intellect-team/intellect_constants.py`
- 上一阶段分析结果：共发现 61 处非规范路径引用，其中 37 处需要修改
- 相关 Issue：`#749`（profile root resolution）、`#1612`（根 profile 重命名）、`#18594`（INTELLECT_HOME fallback 警告）
