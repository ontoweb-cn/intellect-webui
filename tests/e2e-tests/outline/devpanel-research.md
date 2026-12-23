# 调研笔记：dev 无包环境三问题（sidebar 隐藏 / plugins 报错 / skills 空）

日期：2026-12-24　环境：本地 dev（webui 9119 无 team 包 + gateway 8642）
九步交付法步骤 1 产物。模块代号 `devpanel`。

## 问题 1：左侧 sidebar 的 Knowledge Base / Ontology 按钮需要暂时隐藏

- 导航结构：`static/index.html` 两套导航——`nav.rail`（桌面图标条，行 219 起）与
  `.sidebar-nav`（窄屏文字列表）。两处各有 wiki / ontology 按钮。
- 既有隐藏机制：`.nav-tab-hidden{display:none!important}`（style.css:3097/5779），
  Teams/Projects 的多用户门控就用它（boot.js 动态加减）。
- 方案：两处按钮 HTML 直接加 `nav-tab-hidden` 类（静态、可逆、零 JS 改动）。
  深链/switchPanel('wiki') 功能保留（只隐藏入口）。
- 影响面：index.html 4 个按钮标签（rail 2 + sidebar-nav 2）。

## 问题 2：Plugins 面板「Error: Internal server error」

- 复现：rail → Plugins → 面板显示 Internal server error；日志 `GET /api/plugins/manage/list 500`。
- 根因（双重 host-import）：
  1. `api/plugins_manage.py:243 _get_manager()` → `from intellect_cli.plugins import get_plugin_manager`
     → toolkit host_api 抛 HostCapabilityUnavailable（intellect_cli 是宿主能力）。
  2. `handle_get` 捕获后调 `_map_plugin_error()`（:300）——该函数**自己又 import**
     `intellect_cli.plugins` 的异常类 → 二次抛出 → 裸 500。
- 数据面判断：插件体系（PluginManager/plugins/<name>/register(ctx)）是 python 栈概念，
  gateway 无插件管理路由 → dev 无包形态无真实数据可代理（与 kanban/cron 不同源）。
- 方案：干净降级——host 能力探测，无包时 `/api/plugins/manage/*` 返回 503 + 中文
  业务文案（「插件管理需要主程序包，当前为独立工具层环境」），前端 toast 正常呈现；
  `_map_plugin_error` 的 import 也加防御。生产有包 → python 路径零变化。

## 问题 3：Skills 面板空（「No skills match.」）

- 复现：rail → Skills → 列表空；`GET /api/skills` 返回 **200** + `{"skills":[]}`（API 正常）。
- 根因（环境数据，非代码缺陷）：webui dev 守护进程的 INTELLECT_HOME =
  `~/workspace/dev-loop/webui-home`，其 `skills/` 目录为**空**；
  真实技能集在 `~/.intellect/skills/`（apple/creative/devops… 分类目录，嵌套
  `<分类>/<技能>/SKILL.md`）。
- 扫描器 `iter_skill_index_files`（toolkit skill_utils.py:532）os.walk 递归 +
  followlinks=True → symlink 根目录可完整遍历。
- 方案（环境配置，非代码）：`ln -s ~/.intellect/skills ~/workspace/dev-loop/webui-home/skills`
  （webui-home/skills 已存在且为空 → 先删空目录再 symlink）。一次修复持久生效，
  与 gateway 侧技能集保持同源。

## 环境基线（核对于 2026-12-24）

- webui：ctl.sh daemon（pid 见 ~/.intellect/webui.pid），9119，INTELLECT_WEBUI_STATE_DIR=
  webui-home/webui，daemon 进程 env 无 INTELLECT_HOME（webui-home 由 state dir 推导）。
- gateway：launchd ai.intellect.gateway，8642，INTELLECT_HOME=~/.intellect。
- 部署真源：webui 改动 = 静态文件（index.html 即时生效需强刷）+ api/*.py（ctl.sh restart）；
  从 served 页面反查生效（grep 新类名/新串）。
