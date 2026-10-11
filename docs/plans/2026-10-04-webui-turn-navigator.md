# WebUI 提问导航（Turn Navigator）设计方案

> 状态：**P0/P1/P2 已实施（2026-10-04，实施记录见文末）** · 评审记录 R1–R10 已吸收进正文
> 参照实现：[DeepMentor](../../../DeepMentor/web/)（本地，React 版原型） · [gitee.com/ontoweb/intellect-agent](https://gitee.com/ontoweb/intellect-agent)（开源版，v0.7.0 刚落地的原生 JS 移植）
> 开源版对应文档：`docs/superpowers/plans/2026-10-03-webui-turn-navigator.md`（含完整评审记录，本文与其保持行为对齐）
> 结论先行：**本项目的提问导航 = 开源版 v0.7.0 的刻度轨减去虚拟窗口逻辑、加上既有 `session_jump_buttons` 开关，是一次对齐移植**。P0 纯前端、零新 API；P1/P2（LLM 增强）为独立可选增量。

---

## 一、参照实现分析

两个参照项目实现的其实是同一套功能的三个形态；开源版设计文档明确写着「参照 DeepMentor `web/lib/chat-outline.ts` + `web/components/chat/home/TurnNavigator.tsx`，只借行为不搬组件」——**开源版就是 DeepMentor 刻度轨向原生 JS 的移植**，而本项目与开源版 webui 同构（同为 `ui.js / sessions.js / messages.js / panels.js / boot.js` 全局函数体系）。

| 形态 | DeepMentor（React） | intellect-agent 开源版（原生 JS） | 本项目 |
|---|---|---|---|
| ① 提问刻度轨（点击跳转到第 N 个提问） | ✅ `TurnNavigator.tsx` | ✅ Turn Navigator | ❌（本方案 P0） |
| ② AI 生成首屏推荐提问 | ✅ LLM + 记忆素材 + 6h 缓存 | ⚠️ 仅 3 条硬编码静态建议 | ⚠️ 同开源版（硬编码，`index.html:560`） |
| ③ AI 预测「下一句追问」做输入框提示 | ✅ Ask Hint（Tab 补全） | ❌ 无 | ❌（本方案 P2 可选） |

### 1.1 核心形态：提问刻度轨（两参照实现一致）

**UI 与交互**：

- 会话滚动区左侧留白（gutter）里一列短横线刻度，每条对应一次用户提问；静息态几乎隐身（14×2px），当前视口所在轮的刻度加长变亮（`aria-current="true"`）。
- 点击刻度 → 滚动到对应提问气泡（距容器顶 56px）并高亮脉冲 1.3~1.8s；
- 悬停/键盘聚焦刻度 → 右侧浮出预览卡：问题全文（截 96 字）+ 该轮助手回复首段（截 160 字，无回复显示占位文案）；
- `Alt+↑ / Alt+↓` 在提问间逐条跳转；
- 提问数 **≥3** 才显示轨和快捷键；窄屏（视口 <600px 或左 gutter <52px）藏轨但快捷键保留；
- 会话被截断（首屏只载尾部窗口）时轨顶放「更早」按钮，点击翻出上一页，轨自动变长。

**生成方式：纯前端规则计算，无后端、无 LLM、无新 API。** 目录 = 从消息数组取每条 `role==='user'` 的消息做 title（剥工作区前缀/markdown 壳/截 96 字），向后扫到下一提问前第一条非空 assistant 做 reply（截 160 字）。

### 1.2 开源版移植时已定下的工程决策（本项目必须继承）

来自开源版设计文档「评审记录」，均为踩坑后的结论：

1. **轨挂 `.messages-shell`（`#messages` 的兄弟节点），不进滚动层**。`#messages` 是 `overflow-y:auto`，放进去会跟着内容滚走、被当成消息高度。
2. **`rawIdx` 不持久化**。它是当前 `S.messages` 数组下标，向上翻页整表替换后下标漂移；每次目录签名变化按当前数组重算，点击把**当前** rawIdx 交给跳转函数。
3. **禁止为填满轨调 `_ensureAllMessagesLoaded()`**——该路径与进行中的翻页有代际竞争（agent 侧 issue #1937），也会把超长会话一次性灌进 DOM。轨只覆盖已加载部分 + 「更早」按钮。
4. **跳转必须先松开滚动钉**：`_scrollPinned=false; _messageUserUnpinned=true; _programmaticScroll=true`，并用 `#messages.scrollTop` 直接写入而非 `scrollIntoView`。否则平滑滚动的中间 scroll 事件会被当成「接近底部」重新 `_scrollPinned=true`，下一个 token 的 `scrollIfPinned()` 会把视口拽回底部——流式场景下这是必然复现的回归。
5. **流式不重绘**：目录签名 = 条数 + 末条用户 `rawIdx` + 各条 title 长度序列；签名不变只刷 `aria-current` 和 reply 摘要，且 `S.activeStreamId` 存在时不写摘要。
6. **等长刻度，不做长度加权**：DeepMentor 的 `sqrt(titleLen/longest)` 会在翻页后整体重排、刻度乱跳，开源版已否决。
7. **文案只加 en + zh**，`t()` 缺键回落英文。

### 1.3 DeepMentor 独有的两个 LLM 形态（P1/P2 素材）

- **首屏推荐**（`StarterSuggestions` + `deepmentor/services/suggestions.py`）：长期记忆 + 近 30 天痕迹做素材，LLM 生成 3 条 `{label, prompt}`；JSON 缓存 TTL 6h、stale-while-revalidate（`stale:true` 时前端 3.5s×4 次重读）、严格净化（恰 3 条、label 8–20 字、prompt 长度上限、必须可溯源）。点击走正常发送路径。**空素材缓存空结果、生成失败不缓存重试、永不阻塞首屏。**
- **Ask Hint**（`deepmentor/services/chat_hints.py`）：取会话**尾部 4 条** user/assistant 消息（每条截 700 字），LLM 预测「用户下一句会打什么」（temperature 0.7、max_tokens 120、12s 超时、单飞 TTL 缓存 30min、空会话不调 LLM）；显示为输入框空态覆盖层，**Tab 接受填入、不自动发送**。净化极严：单行、≤25 字、拒收元描述句式（"你可以问…"）、助手口吻、与上条用户消息复读。

---

## 二、本项目现状盘点：已完成一半

开源版的刻度轨分两阶段落地，**本项目已有第一阶段全部基础设施**：

| 基础设施 | 状态 | 位置 |
|---|---|---|
| 用户消息稳定锚点 `id="msg-user-{rawIdx}"` | ✅ | `static/ui.js:400`（`_userMessageDomId`） |
| 「回到问题」按钮（turn 末条 assistant footer） | ✅ | `static/ui.js:404`（`_questionJumpButtonHtml`）、注入点 `ui.js:6413` 附近 |
| 跳转+高亮 `jumpToTurnQuestion()`（含扩窗） | ✅ | `static/ui.js:419` |
| 问题→回复映射 `questionRawIdxByAssistantRawIdx` | ✅ | `static/ui.js:6292` 附近 |
| 设置开关 `session_jump_buttons`（`session-nav-enabled` 类） | ✅ | `static/ui.js:357`、设置页 `panels.js:6498` |
| 顶部浮动跳转按钮（Start / Bottom） | ✅ | `index.html:553-554`、`style.css:1276-1282`（z-index 10/11） |
| 截断翻页 `_loadOlderMessages()` / `_messagesTruncated` | ✅ | `static/sessions.js:1582` / `:1469` |
| 全量加载 `_ensureAllMessagesLoaded()`（Start 跳转用） | ✅ | `static/sessions.js:1714` |
| 渲染窗口化 + HTML 缓存 `_sessionHtmlCache` | ✅ | `static/ui.js:6136` / `:6161` |
| 空状态静态建议卡 | ✅ | `index.html:560-564`、点击处理 `boot.js:1276` |
| LLM 后端通道（供 P1/P2） | ✅ | `api/llm_bridge.py:27`（`LlmServiceBridge.chat`） |
| **提问刻度轨（本方案 P0 要补的）** | ❌ | — |
| 虚拟窗口 `transcript_virtual_window` | ❌ 无（开源版有） | **移植时可整体简化掉，见 §3.6-1** |

---

## 三、方案总览与分期

| 分期 | 内容 | 依赖 | 工作量 |
|---|---|---|---|
| **P0（本方案核心）** | 提问刻度轨 | 无新 API，纯前端 + pytest 镜像 | 1~1.5 天 |
| **P1（可选）** | 首屏建议升级为 LLM 生成 | `api/llm_bridge.py` | ~1 天 |
| **P2（可选）** | Ask Hint 输入框追问预测 | `api/llm_bridge.py` | ~1 天 |
| 不做 | 相关历史提问推荐、服务端问题索引 API、刻度长度加权、13 语种一次翻完、framer-motion 动效、分支树 | | |

---

## 四、P0：提问刻度轨（详细设计）

### 4.1 UI 与交互规格

- **DOM**：`.messages-shell` 内、`#messages` 之外：

  ```html
  <nav id="turnNavigator" class="turn-nav" hidden role="navigation"
       aria-label="本次会话的提问" data-i18n-aria-label="turn_nav_label">
    <div class="turn-nav-track" id="turnNavTrack"></div>
    <div class="turn-nav-card" id="turnNavCard" hidden></div>
  </nav>
  ```

- **样式**：`position:absolute; left:8px; width:36px; top:16px; bottom:16px; z-index:8`（低于 Start/Bottom 按钮的 z-index 10/11，互不遮挡）。每条提问一个刻度按钮（14×2px 短横线），当前项加长变亮；超过 24 条行高 22px→16px，超过 40 条→12px；轨道 `max-height:62vh; overflow-y:auto`，自身滚动用 `scrollTop`，不 `scrollIntoView`（避免带动 `#messages`），wheel 事件在捕获阶段被 `_recordNonMessageScrollIntent` 豁免（开源版做法：不 `stopPropagation`，看见 `#turnNavigator` 直接 return）。
- **预览卡**：悬停/键盘聚焦时浮出，显示 title（截 96）+ reply（截 160，空则 `turn_nav_reply_empty`）；`pointer-events:none`、不进 tab 序；`textContent` 填充防注入；靠近视口上下边时夹住不溢出 shell。
- **可见性**：提问数 ≥3 且左 gutter ≥52px 且 `window.innerWidth ≥600px` 才显示；gutter 用 ResizeObserver/resize 时量 `#msgInner` 相对 `.messages-shell` 的左缘距离。gutter 不足时藏轨但保持 DOM（快捷键仍可用）。与 `.msg-question-jump-btn` 的移动端隐藏断点（`style.css:3831`）一致。
- **开关**：并入既有 `session_jump_buttons`——轨、快捷键、「回到问题」按钮、Start/Bottom 按钮统一由 `session-nav-enabled` 门控。设置页只改文案（见 §4.3）。

### 4.2 目录提取规则（与开源版 `turn_outline.py` 逐字对齐）

从 `S.messages` 按数组顺序扫描，跳过 `role==='tool'`、压缩占位消息（context compaction / preserved task list）、去前缀后为空的用户消息。每条用户消息产出一条：

| 字段 | 规则 |
|---|---|
| `rawIdx` | 在 `S.messages` 中的下标（**不持久化**，见 §1.2-2） |
| `title` | 正文（content 为数组时只拼 `type==='text'` 分支）→ `_stripWorkspaceDisplayPrefix` 同规则剥 `[Workspace::v1: …]` / 旧 `[Workspace: …]` → 链接剥壳留文字、去 `` ` * # `` → 折叠空白 → 截 96 字；纯附件消息用第一个附件文件名 |
| `reply` | 本条提问到下一条提问之间第一条有正文的 assistant 消息，同样清洗，截 160 字；无则空串 |

少于 3 条仍返回条目（隐藏是 UI 层的事）；不读分支（本项目会话线性）；不拉全量历史。

### 4.3 文件清单

**新增（3 个）**：

| 文件 | 内容 |
|---|---|
| `static/turn-outline.js`（新，~150 行） | IIFE 挂 `window`，无 DOM：`buildTurnOutline(messages)`、`pickActiveTurn(candidates, threshold=140)`、`scrollTopForTurn(scrollTop, rowTop, topOffset=56)`（返回 `max(0, scrollTop + rowTop − topOffset)`，不读 DOM） |
| `api/turn_outline.py`（新） | 上面 JS 的 **Python 镜像**（`build_turn_outline` / `pick_active_turn` / `scroll_top_for_turn`），文件头互相注明 "keep in sync"；唯一用途是 pytest 锁行为（开源版同款做法，不暴露 HTTP 端点） |
| `tests/test_turn_outline.py`（新） | pytest：空列表；<3 条仍返回条目；tool/空用户跳过；工作区前缀不进 title；reply 不跨下一条用户消息；无正文的 tool-call assistant 不算 reply；截断长度；`pick_active_turn` 三分支（线上最后一条 / 全在线下取最小 / 两条同线时取后）；`scroll_top_for_turn` 下限 0。另加**源码契约测试**（本仓库无 jsdom，读源码文本断言）：`ui.js` 的 `jumpToTurnQuestion` 函数体含 `_scrollPinned=false` 与 `scrollTopForTurn`、不含 `scrollIntoView`；`index.html` 的 `#turnNavigator` 在 `.messages-shell` 内且不在 `id="messages"` 的 div 内部；`_syncTurnNavigator` 函数体内不出现 `_ensureAllMessagesLoaded` |

**修改（6 个）**：

| 文件 | 改动 |
|---|---|
| `static/index.html` | ① `:1760` 附近加 `<script src="static/turn-outline.js?v=__WEBUI_VERSION__" defer>`（在 `ui.js` 之前，与 i18n/icons 同层）；② `.messages-shell` 内（`:552` 附近、`#messages` 之外）加 §4.1 的 `<nav>` |
| `static/ui.js` | 状态 `_turnNavEntries / _turnNavSig / _turnNavActiveRaw`；函数 `_turnNavStructureSig / _renderTurnNavigator / _showTurnNavCard / _updateTurnNavigatorReplies / _syncTurnNavigator / _updateTurnNavigatorActiveFromScroll / _scheduleTurnNavigatorActive / _applyTurnNavigatorChrome / _onTurnNavigatorKeydown`；**重写 `jumpToTurnQuestion`**（见 §4.4）；`#messages` scroll 事件经 rAF 接入（现有滚动处理附近，`_programmaticScroll` 为真时也要更新当前刻度，但不改 `_scrollPinned`）；`_syncTurnNavigator()` 挂到 `renderMessages()` 末尾 **和** `_sessionHtmlCache` 命中路径（两处都要） |
| `static/style.css` | `.turn-nav / .turn-nav-tick / .turn-nav-card` 系列 + `@media (max-width:600px)` 隐藏 |
| `static/i18n.js` | `en` / `zh` 各加 3 键：`turn_nav_label`（Questions in this chat / 本次会话的提问）、`turn_nav_earlier`（Earlier / 更早）、`turn_nav_reply_empty`（No reply yet / 还没有回复）；`to question` 复用已有 11 语种全译的 `jump_to_question`（评审修订 R5），其余 locale 由 `t()` 回落英文（i18n.js:21534 已证实），补译另开任务 |
| `static/panels.js` | 现有 `session_jump_buttons` 复选框（`:6498` 附近）的 label/desc 文案扩展为覆盖刻度轨，**不新增设置项** |
| `static/boot.js` | 全局 `keydown` 绑定（Alt+↑/↓），放现有快捷键块 |

### 4.4 跳转函数重写（`jumpToTurnQuestion`，轨与「回到问题」共用）

现状 `static/ui.js:419-435` 用 `scrollIntoView({block:'center',behavior:'smooth'})` 且未设 `_programmaticScroll`——按 §1.2-4 是必须修的缺陷。重写后（**评审修订 R1：瞬时写入，不做平滑滚动**）：

```
1. 进入函数即：_scrollPinned=false; _messageUserUnpinned=true; _programmaticScroll=true。
   所有失败/提前返回路径都要清 _programmaticScroll（try/finally 或显式清）。
2. 目标在 DOM：#messages.scrollTop = max(0, scrollTopForTurn(scrollTop, rowTop, 56))。
   rowTop = 目标行 getBoundingClientRect().top − 容器 top。瞬时写入，无平滑滚动。
   理由：本仓库既有清法惯例是 rAF + setTimeout(0)（ui.js:2586/6117，_setMessageScrollToBottom
   同款），平滑滚动的中间 scroll 事件会与 #1360 的钉状态机互相干扰；开源版「实施修订」
   最终同样放弃了 smooth/scrollend/400ms（其设计文档实施修订第 1 条）。
3. 目标不在 DOM：保持现有两条路——扩 _messageRenderWindowSize（ui.js:430 逻辑）后重渲再滚，
   重渲后目标行要等一帧才在 DOM 里，滚动放在 rAF 里再执行一次 rAF+setTimeout(0) 清标志。
   本项目无虚拟窗口，无第三条路（对照开源版 _messageVirtPinIndex，见 §3.6-1）。
4. 收尾：requestAnimationFrame(()=>setTimeout(()=>{_programmaticScroll=false;},0))；
   _lastScrollTop = container.scrollTop；
   _highlightQuestionRow(row)（现有 1.8s 高亮不变）；_setTurnNavigatorActive(rawIdx)。
```

验收硬指标：**流式输出中点击刻度，视口不被拽回底部**。

当前刻度挂点（评审修订 R3 精确化）：`#messages` 的 scroll 处理器在 `ui.js:2172-2201`，其 `if(_programmaticScroll) return;` 早退（`:2174`）会吞掉跳转过程中的刻度跟随——当前刻度更新须挂在早退**之前**，用独立的 rAF 合并（`_scheduleTurnNavigatorActive`），只切 `aria-current`，不碰 `_scrollPinned`。

### 4.5 数据流

```
loadSession()（sessions.js:711，两阶段加载）
 └ S.messages → renderMessages()（ui.js:6136）
    ├ 渲染窗口重建 #msgInner，行 id = msg-user-{rawIdx}
    └ _syncTurnNavigator()（末尾 + HTML 缓存命中路径）
       └ buildTurnOutline(S.messages) → 签名对比
          ├ 变了 → _renderTurnNavigator() 重建刻度（截断时轨顶插「更早」→ _loadOlderMessages()）
          └ 没变 → 只刷 reply 摘要（S.activeStreamId 存在时不写）
点击刻度 / Alt+↑↓ / 「回到问题」按钮
 └ jumpToTurnQuestion(rawIdx)【§4.4】
滚动 → #messages scroll → rAF 合并 → _updateTurnNavigatorActiveFromScroll
 └ 收集已渲染 msg-user-* 的 relTop → pickActiveTurn(·, 140) → 只切 class/aria-current
「更早」→ _loadOlderMessages() → S.messages 变长 → 签名变化 → 轨自动变长，视口不跳
```

### 4.6 与开源版实现的有意差异（写进 PR 说明）

| # | 开源版 | 本项目 | 理由 |
|---|---|---|---|
| 1 | 虚拟窗口合成候选（`relTop=-1`） | **砍掉** | 本项目无 `transcript_virtual_window`（已 grep 确认），视口外消息不替换成垫片，滚出视口的提问元素仍在 DOM、`relTop` 为负即正确命中。将来若做 J-2「消息真虚拟滚动」（见 `docs/plans/README.md` 性能 backlog）再补此逻辑 |
| 2 | 不做设置开关 | **挂既有 `session_jump_buttons`** | 本项目已有该开关管辖跳转按钮与 Start 按钮，UX 一致、零成本；开源版当时是从零加开关才选择不做 |
| 3 | 跳转瞬时 `scrollTop` | **对齐开源版（瞬时写入）**，改掉现有 `scrollIntoView` smooth，清 `_programmaticScroll` 复用本仓库 `rAF+setTimeout(0)` 惯例（ui.js:2586/6117） | DeepMentor 的 smooth 方案在流式场景与钉底打架，开源版评审已推翻；本项目 `jumpToTurnQuestion` 存在同样缺陷，借本次一并修（轨与「回到问题」按钮共用该函数，一起受益） |
| 4 | `webui/api/turn_outline.py`、`tests/webui/` | `api/turn_outline.py`、`tests/` | 目录结构差异 |
| 5 | 文案 en + zh-Hans | en + zh（同策略） | 实际 11 个 locale（en/it/ja/ru/es/de/zh/pt/ko/fr/tr），其余 10 个由 `t()` 回落英文 |

### 4.7 手工验收清单（不新增 e2e，记入 PR 说明）

1. ≥3 个提问的会话：轨出现、点击跳转并高亮、**流式输出中视口不被拽回底部**；
2. 窗口拉窄到消息列贴边（<600px 或 gutter<52px）：轨消失，`Alt+↑/↓` 仍能跳；
3. 首屏截断的长会话：轨只列已加载提问，轨顶「更早」翻出上一页后轨变长、视口不跳；
4. 切到短会话（<3 提问）：轨隐藏；关闭 `session_jump_buttons` 设置：轨与快捷键一并关闭；
5. 流式进行中：刻度不因 token 重绘闪烁；流式结束后 reply 摘要出现。

### 4.8 移植来源（开源版已实现代码，可直接对照搬运）

| 本项目目标 | 开源版参照（`/tmp/intellect-agent/webui/static/`） |
|---|---|
| `turn-outline.js` | `turn-outline.js`（144 行，整文件可搬，删虚拟窗口无关项——纯函数本身无虚拟窗口逻辑） |
| `ui.js` 导航函数群 | `ui.js:577-879`（jump/渲染/同步/滚动/键盘），状态变量 `:660-663`；**删除** `_updateTurnNavigatorActiveFromScroll` 里虚拟窗口合成候选分支 |
| `index.html` nav 结构 | `index.html:449-452` |
| CSS | `style.css:1275`（轨定位）、`:1283`（当前刻度）、`:3720-3751`（预览卡） |
| i18n | `i18n.js:162-166`（en）、`:1958-1962`（zh-Hans） |
| Python 镜像 | `api/turn_outline.py`（161 行）+ `tests/webui/test_turn_outline.py`、`test_turn_navigator_contract.py` |

---

## 五、P1：首屏建议升级为 LLM 生成（可选，独立 PR）

- **后端** 新增 `api/suggestions.py`：
  - 素材：本项目对等物 = 会话标题列表（`/api/sessions` 同源）+ 项目/团队上下文（DeepMentor 用长期记忆 recall，本项目暂无 L3 档案，先只做会话标题 + 工作区上下文，去占位标题、去重、限条数）；
  - LLM：走 `api/llm_bridge.py` 的 `LlmServiceBridge.chat`，temperature 0.8、max_tokens 500、25s 超时；prompt 要求输出 JSON 数组、恰 3 个 `{label, prompt}`、label 8–20 字、prompt 为第一人称完整消息、必须可溯源素材；
  - 缓存：JSON 文件 TTL 6h + stale-while-revalidate（读缓存立即返回，`stale:true` 时后台重生成，每用户每分钟最多探测一次）；空素材缓存空结果；生成失败不缓存、下次重试；**任何失败回落到现有硬编码三条，永不阻塞首屏**；
  - 净化：恰 3 条、label/prompt 长度上限（zh 160 / en 400）、JSON 严格解析失败即拒。
- **端点**：`GET /api/suggestions`、`POST /api/suggestions/refresh`，挂 `api/routes.py` 的 `handle_get/handle_post` 链（`routes.py:5713` / `:7281`）。
- **前端**：`index.html:560` 的 `.suggestion-grid` 改为加载时拉取渲染（保留硬编码三条作为加载失败/无数据回落），点击仍走 `boot.js:1276` 的「填入并发送」；`stale:true` 时按 3.5s×4 重读；设置里可选「隐藏新会话建议」暂不做（开源版有 `hide_empty_state_suggestions`，等有真实数据后再评估）。
- **工作量**：~1 天（后端 0.5 + 前端 0.25 + 测试 0.25）。

## 六、P2：Ask Hint 输入框追问预测（可选，独立 PR）

- **后端** `GET /api/session/ask-hint?session_id=…`（新处理函数，挂 `routes.py` GET 链）：
  - 取该会话尾部 4 条 user/assistant 消息（每条截 700 字，`models.py` 的 session messages 直读）；空会话直接返回空、不调 LLM；
  - `llm_bridge.chat`：temperature 0.7、max_tokens 120、12s 超时；prompt 核心约束：「预测**用户**接下来最可能打出的一句话，不是助手会回的话，不能是元描述（如『你可以问问重试上限』），≤25 字」；
  - 净化：恰一行、去代码栅栏/引号/项目符号；超长（zh 44 字）拒收；三个拒收正则组——元描述句式（`你可以|建议问`）、助手口吻（`好的|作为AI`）、与用户上条消息互相包含（复读）；
  - 缓存：进程内单飞 TTL 缓存，key = `session_id\0transcript_length`，TTL 30min，只缓存非空 hint；任何失败返回空串，前端静默。
- **前端**：会话有消息、非流式、输入框为空时拉取（会话切换清空、流式期间不请求）；`#msg`（`index.html:718`）上叠 placeholder 式覆盖层显示 hint + 「Tab 补全」提示；按 Tab 填入输入框，**不自动发送**。
- **工作量**：~1 天。

## 七、落地顺序与 PR 划分

1. **PR-1（P0）**：`feat/webui-turn-navigator` —— `turn-outline.js` + `api/turn_outline.py` + 测试 + `ui.js`/`index.html`/`style.css`/`i18n.js`/`panels.js`/`boot.js` 接线。行为对齐开源版 v0.7.0，风险最低、价值最直接；评审时对照本文 §4.6 逐条核对差异。
2. **PR-2（P1）**：`feat/webui-llm-starter-suggestions` —— 独立端点 + 前端回落逻辑，不碰发送主链路。
3. **PR-3（P2）**：`feat/webui-ask-hint` —— 同上，静默失败。

P1/P2 共同前提：`llm_bridge` 依赖 Gateway 可用；两者都必须做到「Gateway 不可用 = 功能静默消失，页面其余不受影响」。

---

## 附：参照实现代码位置索引（2026-10-04 快照）

**开源版**（gitee.com/ontoweb/intellect-agent，main）：

| 内容 | 位置 |
|---|---|
| 设计文档（行为规格 + 评审记录） | `docs/superpowers/plans/2026-10-03-webui-turn-navigator.md` |
| 纯函数目录 | `webui/static/turn-outline.js`（144 行） |
| 轨渲染/同步/滚动/键盘 | `webui/static/ui.js:577-879` |
| nav DOM | `webui/static/index.html:449-452` |
| 「回到问题」按钮注入 | `webui/static/ui.js:7546` 附近 |
| CSS | `webui/static/style.css:1275,1283,3720-3751` |
| Python 镜像 + 测试 | `webui/api/turn_outline.py`、`tests/webui/test_turn_outline.py`、`tests/webui/test_turn_navigator_contract.py` |
| i18n | `webui/static/i18n.js:162-166`（en）、`:1958-1962`（zh-Hans） |

**DeepMentor**（本地 `~/projects/DeepMentor`）：

| 内容 | 位置 |
|---|---|
| 刻度轨组件 | `web/components/chat/home/TurnNavigator.tsx`（387 行） |
| 大纲纯函数（含加权/分支，本项目不采） | `web/lib/chat-outline.ts` |
| 接线 | `web/features/chat/components/ChatWorkspace.tsx:1006-1028, 2473-2477` |
| 首屏推荐组件 | `web/components/chat/home/StarterSuggestions.tsx` |
| 首屏推荐服务 | `deepmentor/services/suggestions.py`（710 行）、`deepmentor/api/routers/dashboard.py:50-64` |
| Ask Hint 服务 | `deepmentor/services/chat_hints.py`（312 行）、`deepmentor/api/routers/sessions.py:376-382` |
| Ask Hint 前端 | `web/lib/session-api.ts:281-294`、`ChatWorkspace.tsx:786-803` |

> 外部仓库行号为快照参考，实现时以现场代码为准；本项目自身的 `file:line` 均已在 2026-10-04 于 main 工作区核实。

---

## 评审记录（2026-10-04，实施前评审）

评审方式：对方案中每一承重假设逐条对照 main 工作区代码核实；外部参照（开源版 `/tmp/intellect-agent`）已在克隆快照上核实。结论分「✅ 证实」「✏️ 修订」两类。

| # | 假设/条目 | 结论 | 依据与处理 |
|---|---|---|---|
| R1 | §4.4 跳转用「一次性 smooth + scrollend/400ms 收尾」 | ✏️ 修订 | 本仓库 `_programmaticScroll` 的既有清法是 `rAF + setTimeout(0)`（ui.js:2586/6117），且平滑滚动中间事件会与 #1360 钉状态机互相干扰；开源版「实施修订」第 1 条最终同样放弃 smooth/scrollend。**改为瞬时 `scrollTop` 写入**，§4.4 已更新 |
| R2 | `_syncTurnNavigator` 需要「renderMessages 末尾 + HTML 缓存命中」两个调用点 | ✅ 证实 | 缓存命中提前返回在 ui.js:6166-6180（已调 `_applySessionNavigationPrefs()`，`_syncTurnNavigator` 插同一位置）；完整渲染结尾在 ui.js:6829 |
| R3 | 滚动监听「经 rAF 接入现有滚动处理」 | ✏️ 精确化 | `#messages` scroll 处理器在 ui.js:2172-2201，`:2174` 的 `if(_programmaticScroll) return;` 会吞掉跳转中的刻度跟随；当前刻度更新须挂早退**之前**、独立 rAF，已写入 §4.4 |
| R4 | 目录提取可复用与 `renderMessages` 同源的过滤函数 | ✅ 证实 | `msgContent`（ui.js:5196）、`_isContextCompactionMessage`（ui.js:5596）、`_isPreservedCompressionTaskListMessage`（ui.js:5610）、`_stripWorkspaceDisplayPrefix`（ui.js:185，正则已抄录供 Python 镜像）与 `vis` 过滤（ui.js:6202-6210）同源，保证轨上每刻度都对应可见气泡 |
| R5 | i18n 新增 4 键（含 `turn_nav_to_question`） | ✏️ 修订 | `jump_to_question` 已有 11 语种全译且正在被 `_questionJumpButtonHtml`（ui.js:406）使用，复用即可，**只加 3 键** |
| R6 | 「13 语种」 | ✏️ 修正 | 实际 LOCALES 键为 11 个：en/it/ja/ru/es/de/zh/pt/ko/fr/tr；`t()` 英文回落已证实（i18n.js:21534） |
| R7 | `Alt+↑/↓` 无快捷键冲突 | ✅ 证实 | boot.js 全局键仅 Cmd/Ctrl+B（:1168）、sessionSearch Arrow（:1238）、命令下拉 Arrow（:1132），均有各自守卫条件 |
| R8 | P1 前端「点击仍走 boot.js:1276 绑定」 | ✏️ 修订 | `boot.js:1276` 是对静态 DOM 的一次性绑定；建议改为动态渲染后**必须在渲染时绑定**，且静态三键的翻译 `<span data-i18n>` 需改为渲染时 `t()`。P1 素材范围明确为当前 member 的会话标题（与 `/api/sessions` 同源可见性过滤） |
| R9 | P1/P2 后端调用 LLM 与缓存落盘 | ✏️ 精确化 | routes.py 为纯同步 http.server（无事件循环），async 调用在服务模块内 `asyncio.run`（llm_bridge.py:45 `get_models` 同款）；P1 缓存仿 auth.py `STATE_DIR/'.login_attempts.json'` 模式落 `STATE_DIR`，按 member_id 分键；P2 进程内缓存在 `INTELLECT_WEBUI_WORKERS` 多进程下按 worker 独立，仅影响命中率不影响正确性 |
| R10 | 测试文件命名 | ✅ 证实 | `tests/` 同时存在编号（`test_1003_*`）与描述性（`test_loopback_sensitive_api.py`）两种惯例，新测试用描述名 `test_turn_outline.py` / `test_suggestions_api.py` / `test_ask_hint_api.py` |

**修订汇总**：跳转改瞬时写入（R1）→ 实现更简且与两仓库最终实践一致；i18n 减 1 键（R5）；P1 前端动态绑定（R8）。其余假设全部证实，方案骨架不变。

---

## 实施记录（2026-10-04，P0/P1/P2 全部落地）

**新增文件**：`static/turn-outline.js`（P0 纯函数）、`api/turn_outline.py`（P0 Python 镜像）、`api/suggestions.py`（P1 服务）、`api/ask_hint.py`（P2 服务）、`tests/test_turn_outline.py`（10）、`tests/test_turn_navigator_contract.py`（9，含 node 对拍 JS/Python 镜像一致性）、`tests/test_suggestions_api.py`（14）、`tests/test_ask_hint_api.py`（13）。

**修改文件**：`static/ui.js`（导航函数群 + 重写 `jumpToTurnQuestion` 瞬时滚动 + renderMessages 双出口/滚动 rAF/`_applySessionNavigationPrefs`/`setBusy` 接线）、`static/index.html`（nav DOM + turn-outline.js 脚本 + ask-hint 覆盖层）、`static/style.css`（turn-nav 系列 + suggestion-refresh + ask-hint 覆盖层）、`static/i18n.js`（en/zh 各 5 键 + 设置项文案更新）、`static/boot.js`（动态首屏建议 + Ask Hint 输入/Tab 逻辑）、`api/routes.py`（3 个新端点：`GET /api/suggestions`、`POST /api/suggestions/refresh`、`GET /api/session/ask-hint`）、`tests/test_issue2246_question_jump.py` 与 `tests/test_session_jump_buttons.py`（钉旧行为断言更新到新契约）。

**验证**：受影响的 78 项测试全绿（新增 46 + 既有回归 32）；对 116 个读静态源码的契约测试做了分文件回归，其中 28 个文件存在失败，已逐一在纯净 HEAD 基线（worktree + 强制 `INTELLECT_WEBUI_AGENT_DIR` 同条件）上复现且**失败数量完全一致**——全部为 agent 集成模式下的既有失败（如 401 vs 400 的鉴权断言、login 语言属性、ja locale parity），与本方案改动无关。

**与设计的实施期偏差**：
1. P0「当前刻度合成候选」实际**保留**了（评估时发现它依赖渲染窗口边界而非虚拟窗口，本项目同样适用——读首条已渲染回复时上一提问仍需点亮）；
2. Ask Hint 触发点采用 `renderMessages` 尾部（每会话一次守卫）+ `setBusy(false)` 延迟强制刷新，而非逐事件挂 `done`/`stream_end`（双路径易漏挂）；
3. P1 缓存按 member 分键（`resolve_actor_member_id_for_state_db_reads`）+ 全局单文件 `STATE_DIR/suggestions_cache.json`；P2 进程内缓存按 worker 独立（仅影响命中率）。

**待人工核对**（无浏览器 e2e，本地起 WebUI 走一遍 §4.7 的五条 + 建议/Ask Hint 各一条：空会话看到 LLM 建议、点击发送；长会话流式结束后输入框空态出现 hint、Tab 补全、输入即消失）。i18n 其余 9 语种的 5 个新键回落英文，补译另开任务。

---

## 评审修复记录（2026-10-04 第二轮，F1–F9 全部处置）

代码评审提出 9 项发现，处置如下：

| # | 发现 | 处置 |
|---|---|---|
| F1(P1) | suggestions 后台线程无 TLS 成员作用域，多用户下可能跨可见性收集素材 | **已修**：素材与指纹一律在请求线程收集，`_kick_regen(titles=)` / `_regenerate(titles=)` 改为必传参数，worker 只做 LLM 调用与落盘；新增 `test_material_is_collected_in_the_caller_thread`、`test_regenerate_uses_kick_time_titles_only` 锁定 |
| F2(P2) | `get_suggestions` 每次 GET 全量扫描会话算指纹 | **已修**：指纹重查按成员节流（`FINGERPRINT_CHECK_INTERVAL=300s`），窗口内沿用缓存条目的 stale 标志；新增节流与到期重查两个测试 |
| F3(P2) | 刻度轨可见窗口过窄（`session_jump_buttons` 默认 false + gutter 仅 ≥1400px 存在） | **已修（含产品决策）**：① `.messages-inner` 增加 1200–1399px 视口的 `max-width:1000px` 中间档（顺带改善该区间的行长），轨从约 1100px shell 宽即可见，`test_sprint35` 的既有宽度断言不受影响；② **2026-10-04 产品决策：`session_jump_buttons` 默认改为 `true`**（api/config.py + boot.js 离线回退分支同步翻转，`test_session_jump_buttons` 的 opt-in 断言更新为默认开启契约）。注意迁移语义：曾在设置页保存过的用户 settings.json 里已持久化 `false`，保持其显式选择；新用户/从未保存过设置的用户默认看到导航 |
| F4(P2) | 三个新端点无 HTTP 层测试 | **已修**：新增 `tests/test_suggestions_ask_hint_endpoints.py`（FakeHandler 直调 `routes.handle_get/handle_post`，仓库既有模式）；平台认证门禁不在被测路径内——这些端点与 `/api/*` 一致要求会话，且实测 first-run 窗口期返回 401 属预期（前端 fetch 静默回落） |
| F5(P3) | 轨上滚轮被记为「离开消息区」意图，短暂抑制 follow-bottom | **已修**：`_recordNonMessageScrollIntent` 对 `#turnNavigator` 早退，契约测试锁定 |
| F6(P3) | 「更早」按钮缺 `data-i18n`，运行时切语言不刷新 | **已修**：补 `setAttribute('data-i18n','turn_nav_earlier')`，契约测试锁定 |
| F7(P3) | ask-hint 缓存键只用转录长度，同长不同内容会碰撞 | **已修**：改用转录内容的 SHA1 前 16 位 |
| F8(P3) | `test_ask_hint_api` 原地修改模块级 `HISTORY_OK` | **已修**：改为私有拷贝 |
| F9(P3) | `suggestions_cache.json` 权限 0644 | **已修**：写入后 `chmod 0600`，测试断言权限位 |

**验证**：受影响 112 项测试全绿（含新增契约/节流/作用域/权限/端点用例）；JS 语法检查通过；钉住 `messages-inner` 宽度的 `test_sprint35` 通过；`test_issue1013_handoff_dock` 的 4 项失败经 stash 对照确认为 HEAD 既有（handoff 域，与本方案无关）。

---

## 浏览器 QA 记录（2026-10-04，§4.7 人工手测由 Chrome 自动化完成）

环境：9119 端口运行实例（members 多用户、owner 身份、zh-CN locale，Playwright headless Chromium 1600×1000）；LLM happy path 在一次性实例（9222 + mock OpenAI 端点）上验证。截图存 `/tmp/qa-*.png`。

| §4.7 项 | 结果 |
|---|---|
| 1. ≥3 提问：轨出现/点击跳转+高亮/流式不拽底 | ✅ 3 刻度渲染（含中文 title+reply 摘要）；点击 rawIdx 2 → scrollTop 4059→1274 + 1.8s 高亮 + aria-current 跟随；流式中跳转后 10 个采样点（6 个 streaming=true）scroll 恒定，`yankDetected: false` |
| 2. 窄窗藏轨 + Alt 键 | ✅ 900px 视口 `gutterHidden=true`；Alt+↓ 在窄窗生效（raw 32→34）；Alt+↓/↑ 往返验证（到末端 94，↑ 回 92 并高亮）；首刻度上 Alt+↑ 按设计不动 |
| 3. 截断长会话 | ✅ 轨顶「更早」按钮；翻页 msgCount 30→60→90→120，rawIdx 每页 +30 正确重映射、视口保持、「更早」保留（本会话旧页恰好无新提问，刻度数不变属内容因素） |
| 4. 短会话隐藏 + 设置开关 | ✅ 1 问会话轨隐藏（<3）；开关关→轨隐藏+DOM 保留+快捷键关闭；开→全部恢复（默认值已翻 true） |
| 5. 流式不重绘 + reply 摘要 | ✅ 流式期间刻度零重建（expando 标记全程保留）；流结束后末刻度 reply 摘要填充（数数全文） |
| P1 LLM 建议 | ✅ happy path（mock LLM）：3 张 LLM 卡替换硬编码卡 +「Suggest something else」刷新按钮 + 点击填入输入框；降级路径（9119 无网关 key）：静默回落硬编码三条 |
| P2 Ask Hint | ✅ happy path：空态输入框浮层显示 mock hint → Tab 填入 → 浮层消失；输入即隐藏；降级路径：无 LLM 时浮层不出现 |

**QA 揪出并当场修复的 4 个 bug**：

1. **`loadSession` 崩溃（既有，严重）**：`sessions.js` 引用不存在的 `forceReload`（参数名为 `force`）——存有 composer 草稿的会话一加载即 ReferenceError、整个会话打不开。已修 + 契约测试锁定（`test_load_session_references_no_undefined_force_reload`）。
2. **「回到问题」按钮无视设置开关（既有）**：无 `session-nav-enabled` 门禁，关闭「显示会话导航」后按钮仍显示。已修（CSS `:not(.session-nav-enabled)` 规则）+ 契约测试。
3. **`LlmServiceBridge.chat` 对 dict 消息必崩（既有）**：`intellect_llm.client` 要求 `ChatMessage` 对象，bridge 却透传 dict——`api/llm_bridge.py` 的 chat/chat_stream 路径从未可用。已修（bridge 内 `_coerce_messages` dict→ChatMessage 适配，覆盖 streaming/suggestions/ask-hint 全部调用方）。
4. **`_regenerate` 永远产出空（本方案 P1）**：把 bridge 的 OpenAI 响应 dict 直接传给 `sanitize_suggestions`（只收字符串）→ 恒为空 → 永远「保留旧缓存」。已修（`_reply_text` 提取补全文本）+ 单测（`test_regenerate_handles_openai_response_dict`）。

**运维注意**：9119 实例的静态修复（sessions.js/style.css）刷新页面即生效；**Python 修复（llm_bridge/suggestions/config 默认值）需要重启 9119 进程才会加载**。另外该实例若要启用 P1/P2 的 LLM 链路，需给服务器进程配置 `INTELLECT_LLM_API_KEY`（当前进程未配置，网关 9091 对无 key 请求返回 401，功能按设计静默降级）。
