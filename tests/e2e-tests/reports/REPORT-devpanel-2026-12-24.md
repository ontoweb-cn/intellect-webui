# REPORT：devpanel 三问题交付（九步交付法，2026-12-24）

## 1. 结论摘要

| # | 问题 | 缺陷定性 | 修复 | 验收证据 |
|---|------|----------|------|----------|
| F-1 | sidebar 知识库/Ontology 需暂时隐藏 | UX 需求 | index.html 4 处加 nav-tab-hidden + style.css 按 data-panel 强制隐藏（boot.js 功能门控会清静态类，CSS !important 才稳） | rail 可见按钮 17→15，wiki/ontology visible=false（截图 results/devpanel/dp1-rail-final.png） |
| F-2 | Plugins 面板 Internal server error | P1 缺陷（双重 host-import：_get_manager + _map_plugin_error 都 import intellect_cli.plugins，后者把已捕获的异常再次抛出） | plugins_manage.py：入口 _host_plugins_available() 探测 → 503 中文文案；_map_plugin_error import 防御 | 匿名/成员均 503 `PLUGIN_HOST_UNAVAILABLE`；面板无崩溃，插件市场列表正常渲染（dp3-plugins.png） |
| F-3 | Skills 面板空 | 环境缺陷 + 代码缺陷复合：① webui-home/skills 为空目录（初判）；② 真因 = `_skills_list_from_dir` 顶层 `from agent.skill_utils import …` 被 toolkit host_api 拦截 → ImportError 降级分支 → 空 | routes.py 4 处 agent.skill_utils 导入加 toolkit fallback（`intellect_toolkit.agent.skill_utils` 随 toolkit 分发，同实现）；环境侧 symlink 方案废弃（daemon INTELLECT_HOME=~/.intellect，无需） | GET /api/skills → 118 skills（apple/creative/devops… 分类齐全）；面板分类分组渲染（dp4-skills.png） |

## 2. 用例执行

TC-DP-1×2、TC-DP-2×2、TC-DP-3×2 全部 PASS（含修复前基线取证）。

## 3. 交付物

- 代码：`static/index.html`、`static/style.css`、`api/plugins_manage.py`、`api/routes.py`
- 环境：无（symlink 方案废弃，见受限注记 R6-2）
- 文档：docs/devpanel-manual.md、outline/devpanel-research.md、cases/devpanel/TC-list.md、spec/devpanel-spec.md

## 4. 受限注记

- **R6-1**：boot.js 功能门控（Teams/Projects 多用户开闭）会重算 nav-tab-hidden，
  静态 HTML 隐藏类被清除——已由 CSS data-panel 规则兜底；恢复 KB/Ontonomy 入口 =
  删 style.css 该规则 + index.html 4 处类名。
- **R6-2**：skills 首修走了 symlink 弯路（webui-home/skills → ~/.intellect/skills），
  后确认 daemon INTELLECT_HOME=~/.intellect（ps -E 实证），symlink 已移除。
- **R6-3**：F-3 修复中途曾试「remote 分支也注入 agent_dir 到 sys.path」（config.py），
  实测把 agent.membership 也点亮 → /api/members/status mode 从 multi_user 翻成
  multi（C11 回归 FAIL）→ **已回滚**，改用 toolkit 直导入收窄方案。教训：agent.*
  可用性是模式判定的隐式开关，注入必须逐模块收窄。
- **R6-4**：Plugins 市场列表不受 F-2 影响（市场目录走独立数据源）；管理面
  （启停/安装/配置）在无包环境全部 503——属架构性不可用（插件宿主是 python 栈概念，
  gateway 无对应路由），生产有包环境不受影响。

## 5. 遗留建议

- 知识库/Ontology 正式上线时删除 style.css 隐藏规则并评估入口位。
- plugins_manage 的 manage 面若未来要在 dev 可用，需 gateway 侧补插件管理路由
  （python 插件宿主走 stdio，远程管理面另立设计）——当前不建议。

## 6. 九步闭环声明

九步全部执行：调研→手册→检视→用例→基线执行→spec 批准门（用户预授权）→修复→
部署验证（served 反查）→回归（TC 全过 + run_checks 48/48 + 前四轮修复面全绿）→
报告+记忆。回归基线：register 200 / kanban 7 列 / crons 1 job / skills 118 /
mode=multi_user / plugins 503。
