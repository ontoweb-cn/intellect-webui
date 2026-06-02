# Prompt 缓存波动修复 — 实施计划

## Context

Anthropic prompt cache 在三种场景下命中率下降：

1. **`ephemeral_system_prompt`** 每次 API 调用时拼接到 system 消息尾部，导致 system 消息字节每次都变化 → `cache_control` 标记浪费 1 个断点
2. **压缩后系统提示词整体重建** — "stable"（~80% 字节）和 "context" 层在压缩前后完全相同，但整段重建导致 Anthropic 前缀缓存全部失效
3. 没有机制在 system 消息不稳定时跳过 `cache_control` 标记（belt-and-suspenders）

## 实施步骤

### Phase 1: Ephemeral prompt 改为独立 user 消息

**文件 1: `agent/conversation_loop.py`** (~770-774 行)

将 ephemeral 从拼接 system 消息改为在 system 消息之后插入独立 `role: "user"` 消息，保持 system 消息字节跨轮次稳定。

```python
# 现行:
effective_system = active_system_prompt or ""
if agent.ephemeral_system_prompt:
    effective_system = (effective_system + "\n\n" + agent.ephemeral_system_prompt).strip()
if effective_system:
    api_messages = [{"role": "system", "content": effective_system}] + api_messages

# 改为:
effective_system = active_system_prompt or ""
sys_offset = 1 if effective_system else 0
if effective_system:
    api_messages = [{"role": "system", "content": effective_system}] + api_messages
# prefill_messages 插入 (现有逻辑不变)
# 然后插入 ephemeral 为独立 user 消息:
if agent.ephemeral_system_prompt:
    insert_at = sys_offset + len(agent.prefill_messages or [])
    api_messages.insert(insert_at, {"role": "user", "content": agent.ephemeral_system_prompt})
```

**文件 2: `agent/chat_completion_helpers.py`** (~906-914 行)

同样的修改模式（`handle_max_iterations` 路径）。

### Phase 2: `skip_system_cache` 参数

**文件 3: `agent/prompt_caching.py`**

`apply_anthropic_cache_control()` 新增 `skip_system_cache: bool = False` 参数。为 True 时跳过 system 消息的 `cache_control` 标记，将第 4 个断点用于额外一条非 system 消息。

**文件 4: `agent/conversation_loop.py`** (~789 行)

传入 `skip_system_cache=bool(agent.ephemeral_system_prompt)` — belt-and-suspenders: 即使 Phase 1 已分离 ephemeral，保守做法仍跳过 system 标记。

### Phase 3: 稳定前缀增量重建

**文件 5: `agent/agent_init.py`** (~902 行)

新增字段初始化：
```python
agent._cached_system_prompt_stable_prefix: Optional[str] = None
```

**文件 6: `agent/system_prompt.py`**

a) 从 `build_system_prompt_parts()` 中提取 `_build_volatile_tier(agent) -> str` 辅助函数（原 254-291 行逻辑）
b) `build_system_prompt_parts()` 调用 `_build_volatile_tier()` 替代内联代码
c) 新增 `rebuild_volatile_only(agent) -> str`：检查 `_cached_system_prompt_stable_prefix`，若存在则只重建 volatile 并拼接，否则回退到完整重建
d) `build_system_prompt()` 首次构建时同时填充 `_cached_system_prompt_stable_prefix`（stable + context 层拼接）
e) `invalidate_system_prompt()` 不清理 `_cached_system_prompt_stable_prefix`（仅在 session 销毁或模型切换时清理）

**文件 7: `agent/conversation_compression.py`** (~322-324 行)

```python
# 改为增量重建:
agent._invalidate_system_prompt()
if getattr(agent, "_cached_system_prompt_stable_prefix", None):
    new_system_prompt = agent._rebuild_volatile_only()
else:
    new_system_prompt = agent._build_system_prompt(system_message)
agent._cached_system_prompt = new_system_prompt
```

**文件 8: `run_agent.py`**

- 新增 `_rebuild_volatile_only()` 转发方法
- `_cleanup_session()` 清理 `_cached_system_prompt_stable_prefix`

**文件 9: `agent/agent_runtime_helpers.py`** (~1393 行)

模型切换时清理 stable prefix（tool set 和模型指导变化影响 stable 层）。

**文件 10: `tui_gateway/server.py`** (~5681 行)

Personality/prompt 变更时清理 stable prefix。

**文件 11: `agent/background_review.py`** (~419 行)

Review fork 继承 `_cached_system_prompt_stable_prefix`。

## 向后兼容性

- `_cached_system_prompt` 仍然是权威的完整 system prompt 存储 — 所有 ~15 个外部消费者不变
- `_cached_system_prompt_stable_prefix` 是可选优化 — 为 None 时回退到完整重建
- `build_system_prompt()` 输出字节完全不变，仅构建方式改变

## 验证

1. 运行现有测试套件确认无回归
2. 手动验证 ephemeral 场景：设置 `ephemeral_system_prompt`，确认 system 消息不再包含 ephemeral 内容，ephemeral 作为独立 user 消息出现在正确位置
3. 压缩场景：触发压缩后检查 `_cached_system_prompt_stable_prefix` 不为 None，`_cached_system_prompt` 开头字节与压缩前一致
4. 模型切换场景：确认 stable prefix 被正确清理
