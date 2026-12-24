# Spec：devpanel 三问题修复（九步批准门产物，2026-12-24）

## 缺陷/需求清单

| # | 级别 | 问题 | 修复方案 | 取舍 |
|---|------|------|----------|------|
| F-1 | UX 需求 | sidebar 需暂时隐藏知识库/Ontology | index.html 4 处按钮加 `nav-tab-hidden`（rail+sidebar-nav 各 2） | 深链保留；恢复=删类名 |
| F-2 | P1 缺陷 | plugins_manage 双重 host-import → 裸 500 | `_map_plugin_error` import 防御 + `_get_manager` 前置 host 探测 → 503 中文文案 | dev 无包无真实插件数据可代理（gateway 无插件路由），降级是唯一正确形态；生产有包零变化 |
| F-3 | 环境缺陷 | skills 空（webui-home/skills 空目录） | 环境配置：删空目录 + symlink → ~/.intellect/skills（一次性；报告留痕） | 非代码修复；与 gateway 技能集保持同源 |

## 验收口径
- TC-DP-1/2/3 全过；修复后 `/api/plugins/manage/list` 匿名=503 中文、`/api/skills` ≥1 项、
  rail 无 KB/Ontology 按钮；`grep nav-tab-hidden` 于 served index.html 反查生效。

## 报告与归档路径
- 报告 reports/REPORT-devpanel-2026-12-24.md；截图 results/devpanel/；记忆更新见步骤 9。

批准：用户指令「调用九步交付技能分析上述问题，并逐项实施」= 预授权连续执行至完成。
