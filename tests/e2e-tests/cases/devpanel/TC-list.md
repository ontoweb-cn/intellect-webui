# TC-devpanel 用例（九步步骤 4；基线与回归共用）

组声明：截图目录 results/devpanel/；前置=webui 9119 + gateway 8642 在线、
simongu 已登录；隔离 R3/R5（e2e 前缀，只读观察为主）；无原生弹窗路径；
R6 注记=浏览器快照引擎对折叠 complementary 文本可能产生按钮名歧义，
定位一律用 `nav.rail button[data-panel=…]` CSS。

## TC-DP-1 sidebar 隐藏知识库/Ontology
| # | 操作（UI） | 预期 | 截图 |
|---|-----------|------|------|
| 1 | 打开 / | rail 导航无 Knowledge Base、无 Ontology 按钮；其余 15 入口在 | dp1-rail.png |
| 2 | 直达深链 switchPanel('wiki')（console/hash） | 面板仍可达（只隐藏入口） | dp2-deeplink.png |

## TC-DP-2 Plugins 干净降级
| # | 操作 | 预期 | 截图 |
|---|------|------|------|
| 1 | 点 Plugins | 面板出现可用性提示（503 文案），无 Internal server error | dp3-plugins.png |
| 2 | GET /api/plugins/manage/list（匿名诊断性只读） | 503 + 中文业务文案 | — |

## TC-DP-3 Skills 非空
| # | 操作 | 预期 | 截图 |
|---|------|------|------|
| 1 | 点 Skills | 技能列表非空（≥1 项），搜索可用 | dp4-skills.png |
| 2 | GET /api/skills（只读） | skills 数组长度 ≥1 | — |
