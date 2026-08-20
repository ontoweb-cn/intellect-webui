# RAG/MEM 并行注入方案（Plan B）

> 目标：让 Chat 的“首 token”不再等待 RAG/MEM 检索；LLM 启动后，检索结果根据
> 生成进度通过“流中注入”或“二次精炼”进入最终回答。

## 1. 背景

当前 WebUI 已实现：

- `/api/chat/start` 立即返回 `stream_id`；
- RAG 与 MEM 在 worker 线程内并行检索；
- 共享 4 秒 deadline，超时降级；
- 发送 `retrieval.start / done / error` SSE 事件。

但 worker 仍会先等待检索完成，再启动 LLM，因此首 token 最多仍会延迟约 4 秒。

## 2. 当前时序（现状）

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as WebUI API
    participant W as Worker
    participant R as RAG
    participant M as MEM
    participant L as LLM

    U->>A: POST /api/chat/start
    A-->>U: stream_id（立即返回）
    A->>W: 启动 worker
    W->>W: retrieval.start
    par 并行检索
        W->>R: RAG retrieval
        W->>M: MEM search
    end
    R-->>W: chunks
    M-->>W: memory items
    W->>W: 组装 extra_context
    W->>W: retrieval.done
    W->>L: 携带上下文调用 LLM
    L-->>U: 首 token（等待检索完成）
    L-->>U: 持续 token 流
```

## 3. 目标时序（Plan B）

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as WebUI API
    participant W as Worker
    participant R as RAG
    participant M as MEM
    participant L as LLM

    U->>A: POST /api/chat/start
    A-->>U: stream_id（立即返回）
    A->>W: 启动 worker
    W->>W: retrieval.start
    W->>L: 先启动 LLM（无检索上下文）
    L-->>U: 首 token（不等待检索）

    par 并行执行
        W->>R: RAG retrieval
        W->>M: MEM search
        L-->>U: 持续 token 流
    end

    R-->>W: chunks
    M-->>W: memory items
    W->>W: retrieval.done(context_ref)

    alt LLM 仍在运行
        W->>L: context_inject(context_ref)
        L-->>U: 继续输出（含知识库上下文）
        W-->>U: retrieval.injected
    else LLM 已结束
        W->>L: 精炼调用（问题 + draft + context）
        L-->>U: 精炼后的最终答案
        W-->>U: retrieval.refined
    end
```

## 4. 设计要点

### 4.1 检索结果不直接拼接进流

检索结果先写入流状态 / run journal，只向前端和 agent 传递 `context_ref`：

```jsonc
{
  "type": "retrieval.done",
  "context_ref": "ragmem:session:123:run:abc",
  "rag_chunks": 5,
  "mem_items": 3
}
```

避免把大段知识库文本直接插入已输出文本，造成“前半段无依据、后半段突然贴资料”的割裂。

### 4.2 注入 vs 精炼

| 场景 | 策略 |
| --- | --- |
| 检索完成时 LLM 仍在生成 | `context_inject`，把上下文作为内部消息插入当前回合 |
| 检索完成时 LLM 已输出最终答案 | 二次精炼，用“问题 + draft + context”生成最终答案并替换 draft |
| 检索失败/超时 | 保留第一版答案，标记“未使用知识库” |

### 4.3 一致性

- 同一轮只允许一次注入/精炼；
- `context_ref` 幂等，重复事件不重复注入；
- 精炼结果必须替换 draft，不允许同时保留两份最终答案；
- 若注入时模型已接近完成，优先走精炼。

## 5. 接口变更清单

### 5.1 WebUI 内部

| 位置 | 变更 |
| --- | --- |
| `api/streaming.py` | `_prepare_chat_context_async()` 从“阻塞返回 context”改为“返回 future / 注册完成回调” |
| `api/streaming.py` | LLM 启动不再等待检索 future |
| `api/streaming.py` | 根据 agent 状态选择 `context_inject` 或 refinement |
| `api/routes.py` | `retrieval.done` 事件增加 `context_ref` |
| `api/run_journal.py` | 记录 `retrieval.injected / refining / refined` |

### 5.2 Python AIAgent

| 接口 | 说明 |
| --- | --- |
| `AIAgent.inject_context(context_ref)` | 向运行中的回合插入知识库上下文并提示模型继续 |
| `on_context_available` 回调 | WebUI worker 通过该回调通知 agent 上下文已就绪 |

### 5.3 Rust / Gateway

| 接口 | 说明 |
| --- | --- |
| `session.inject_context` RPC | 向指定运行中会话注入 `context_ref` |
| `run_turn` 可选参数 `context_ref` | 预先声明本轮可能收到上下文 |
| agent loop `context_inject` 事件 | 运行中插入上下文消息 |

### 5.4 SSE 事件

| 事件 | 说明 |
| --- | --- |
| `retrieval.start` | 已有，保留 |
| `retrieval.done` | 已有，新增 `context_ref` |
| `retrieval.error` | 已有，保留 |
| `retrieval.cache_hit` | 新增：M1 发送时命中 prefetch 缓存 |
| `retrieval.injected` | 新增：上下文已注入运行中的回合 |
| `retrieval.refining` | 新增：进入精炼阶段 |
| `retrieval.refined` | 新增：精炼完成 |

### 5.5 前端

| 位置 | 变更 |
| --- | --- |
| `static/messages.js` | 监听 `retrieval.injected / refining / refined` |
| `static/messages.js` | 精炼时显示状态，最终替换 draft |
| `static/panels.js` | 选择知识库后触发空闲 prefetch（M1） |

## 6. 实施阶段

### M1：发送前 prefetch + 缓存（低风险）

- 选择知识库后或会话空闲时提前检索；
- 发送时若缓存命中，LLM 立即带上下文启动；
- 不要求 agent loop 支持流中注入。

### M2：Refinement-only Plan B（中风险）

- 发送时立即启动 LLM；
- 检索完成后，若 LLM 已结束则精炼；
- 若 LLM 仍在运行，等待当前轮结束后精炼；
- 先获得“首 token 不等检索”的体验，不实现真流中注入。

### M3：真流中注入（高风险）

- Python AIAgent `inject_context()`；
- Rust / Gateway `session.inject_context`；
- 运行中插入上下文并继续生成。

## 7. 方案评审

### 7.1 优点

- 首 token 延迟接近“无 RAG”水平；
- LLM 与检索时间重叠，总耗时从“串行”变为“取最大值”；
- 检索失败不影响已有输出；
- 为多轮对话缓存和后台任务提供基础。

### 7.2 风险

| 风险 | 等级 | 缓解 |
| --- | --- | --- |
| 模型在上下文到达前给出不完整答案 | 高 | M2 用精炼兜底 |
| 流中注入导致消息顺序混乱 | 高 | 仅在 agent loop 支持时启用，否则走精炼 |
| 精炼增加 token 成本 | 中 | 仅检索完成晚于最终答案时触发 |
| 注入/精炼重复执行 | 中 | `context_ref` 幂等 + 每轮单次标记 |
| 断线重连状态恢复复杂 | 中 | 新事件写入 run journal |

### 7.3 结论

评审通过，确定首个交付范围为 **M1 + M2**：

1. M1 先落地“发送前 prefetch + 缓存”，覆盖多数首 token 不等检索场景；
2. M2 在 M1 之上落地“Refinement-only”，即使缓存未命中也能保证首 token 不等待；
3. M3 真流中注入暂不纳入当前交付，作为独立架构演进项，需要 Python/Rust/Gateway 三端协议变更后再单独评审。

### 7.5 当前实现状态（2026-08-20 评审修复后）

- **M1 已落地**：只有显式选择了至少一个知识库才触发检索；检索在 daemon 线程中运行，
  LLM 立即启动，首 token 不再等待；检索结果按
  `session + workspace + kb_ids` 缓存 30 秒，后续同选择消息可命中缓存直接带上下文启动。
- **M2 尚未实现**：缓存未命中时，本轮 LLM 启动后检索结果不会注入当前轮，也不会触发精炼；
  检索完成只发出 `retrieval.done/error` 事件并写缓存，供下一轮使用。
- 检索失败（网关��可达、超时、上游非零 code）会发出 `retrieval.error`，不再伪装成 0/0 成功。

### 7.4 已定决策

| 待确认问题 | 决策 |
| --- | --- |
| `context_ref` 生命周期 | 随 run 存内存 + run journal；TTL 5 分钟；stream 结束后清理 |
| 精炼模型与预算 | 默认使用主模型；支持配置 `agent.retrieval_refine_model`；单轮精炼 `max_tokens` 上限 2000；每轮最多一次精炼 |
| 流中注入兼容性 | M3 默认关闭；仅当后端声明支持 `context_inject` 且 provider 在能力白名单内才启用，否则自动回退精炼 |
| M1 prefetch 缓存失效 | 缓存键为 `session + profile + kb_ids + workspace`；选择变更、知识库目录刷新、会话切换、TTL 30 秒均失效 |
| 多设备并发 | `context_ref` 绑定 `stream_id/run_id`，只作用于当前运行；不写全局 session 状态，最终消息仍由正常持久化路径落盘 |

## 8. 落地清单

### 8.1 M1：发送前 prefetch + 缓存

- 触发点：选择知识库、切换会话、进入 Chat 面板后的空闲期；
- 缓存内容：归一化后的 RAG chunks + MEM items + `retrieval.done` 元数据；
- 缓存键：`session_id + profile + kb_ids + workspace`；
- 失效条件：知识库选择变化、目录刷新、TTL 30 秒、会话切换；
- 发送时命中缓存：LLM 直接带 `extra_context` 启动，不发 `retrieval.start`，或发送 `retrieval.cache_hit` 事件。

### 8.2 M2：Refinement-only

- 发送时立即启动 LLM，不等待检索；
- 检索完成：
  - LLM 已结束 → 精炼；
  - LLM 仍在运行 → 等待当前轮结束后精炼；
- 精炼输入：原始问题 + draft + `context_ref`；
- 精炼输出：替换 draft，前端显示 `retrieval.refining / refined`；
- 检索失败：保留 draft，标记“未使用知识库”。

### 8.3 M3 门控（后续）

- 后端能力声明：`capabilities.context_inject`；
- provider 白名单：仅允许已验证支持流中追加消息的 provider；
- 事件：`retrieval.injected`；
- 不满足条件时自动回退 M2 精炼。

## 9. 验收标准

- RAG/MEM 耗时 4 秒的模拟条件下，首 token 延迟接近无 RAG 水平；
- 检索完成前 LLM 已开始输出；
- 检索失败不影响回答生成；
- 最终回答包含知识库上下文，且不出现重复最终答案；
- 精炼最多执行一次；
- 断线重连后检索/精炼状态可恢复；
- 多设备并发时不同 run 的 `context_ref` 互不覆盖。
