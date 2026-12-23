# Dev 面板手册：Skills / Plugins / 侧边导航（业务口径 v1.0，2026-12-24）

## 1. 左侧导航

- 导航条固定入口：Chat、知识库(Knowledge Base)、Ontology、Tasks、Kanban、Skills、
  Memory、Spaces、Profiles、Members、Teams、Projects、Todos、Insights、Logs、Plugins、Settings。
- **知识库与 Ontology 当前版本暂不开放（入口隐藏）**：本地部署默认不展示这两个按钮；
  早期深链仍可达，但无导航入口。Teams/Projects 仅多用户模式显示。

## 2. Skills（技能库）

- 入口：导航条 Skills。列表 = 当前运行主目录 `skills/` 下全部技能（含分类子目录嵌套）。
- 操作：搜索过滤、New skill 新建、点选卡片查看内容。
- 空态文案「No skills match.」；新建入口始终可用。

## 3. Plugins（插件管理）

- 入口：导航条 Plugins。列表 = 主程序插件管理器发现的本仓/用户插件，支持
  浏览插件市场、按 URL 安装、搜索、启停/重载/日志。
- **独立工具层环境（未装主程序包）下不可用**：面板提示「插件管理需要主程序包」，
  不再出现 Internal server error。市场/安装按钮可见但操作会得到同样的可用性提示。

## 4. 错误路径口径

| 场景 | 用户看到 |
|------|----------|
| Skills 目录无技能 | No skills match.（正常空态） |
| Plugins 无包环境 | 可用性提示（503 文案），非崩溃 |
| 知识库/Ontology | 无入口（有意隐藏，非故障） |
