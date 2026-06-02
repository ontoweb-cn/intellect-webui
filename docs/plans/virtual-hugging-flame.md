# "↑ Question" Jump Button — Implementation Plan

## What it does

In webui, each assistant response turn has a small "↑ Question" pill button in the foot of the **last** assistant segment. Clicking it scrolls the user's original question into view and applies a brief highlight animation. This helps users quickly jump back to see what question prompted a given response — especially useful in long conversations.

## How webui implements it

### 1. Mapping (ui.js:5493-5498)
During message rendering, build a `Map<assistantRawIdx, questionRawIdx>`:
```
For each message in order:
  if role === 'user'     → remember this index as lastQuestionRawIdx
  if role === 'assistant' → map[assistantIdx] = lastQuestionRawIdx
```

### 2. Button rendering (ui.js:5592-5595)
Only on the **last assistant segment of each turn** (`isTurnFinalAssistant`), and only if it's not a live/streaming message:
```js
const questionJumpBtn = (!isUser && !m._live && isTurnFinalAssistant)
    ? _questionJumpButtonHtml(questionRawIdxByAssistantRawIdx.get(rawIdx))
    : '';
```
Placed in the foot, after `msg-actions`.

### 3. Button HTML (ui.js:357-362)
```html
<button class="msg-question-jump-btn" onclick="jumpToTurnQuestion(questionRawIdx)">
  <span aria-hidden="true">↑</span>
  <span>Question</span>
</button>
```

### 4. Scroll + highlight (ui.js:372-388)
- Find target user row by DOM id: `msg-user-{rawIdx}`
- `scrollIntoView({ block: 'center', behavior: 'smooth' })`
- Add `.msg-question-highlight` class → CSS animation pulses a box-shadow for 1.8s

### 5. CSS (style.css:3211-3243)
- Pill-shaped button: `border-radius: 999px`, subtle border/background
- Hover: stronger colors
- Highlight animation: `question-highlight-pulse` keyframes
- Hidden on mobile: `@media (max-width: 600px) { display: none }`

## Design for Studio

### Data: computing question indexes

In `MessageList.tsx`, `computeTurnGroups()` already groups messages into turns. For each assistant turn, the question index is the largest user message index that is **less than** the turn's `startIndex`.

```ts
// After computing turn groups:
const questionIndexByTurnStart = new Map<number, number>();
let lastUserIndex = -1;
for (const group of turnGroups) {
  if (group.role === 'user') {
    lastUserIndex = group.startIndex;
  } else {
    questionIndexByTurnStart.set(group.startIndex, lastUserIndex);
  }
}
```

### Component: adding the button

The button goes in `MessageRow`'s foot, gated by two new optional props:

```ts
// Add to MessageRowProps:
questionJumpTarget?: number;  // index of the user question to jump to
onQuestionJump?: (targetIndex: number) => void;
```

When `questionJumpTarget >= 0`, render the button after `msg-actions` in the foot.

### Scroll behavior

`MessageList` already has `scrollRef` on the scroll container. Each `MessageRow` (user) needs a DOM id for targeting. Add `id={`msg-user-${index}`}` to user message rows.

The `onQuestionJump` handler:
1. Find the target element: `document.getElementById('msg-user-${targetIndex}')`
2. `el.scrollIntoView({ block: 'center', behavior: 'smooth' })`
3. Add highlight class, remove after 1.8s

### Wiring in AssistantTurn

`AssistantTurn` already iterates its messages. It needs to know which is the last one, and what the question index is. Pass `questionJumpTarget` and `onQuestionJump` only to the last `MessageRow` in the turn.

### Files to modify

1. **`src/features/chat/MessageList.tsx`**
   - Compute `questionIndexByTurnStart` map
   - Add `id="msg-user-${index}"` to user `MessageRow` wrapper div
   - Add `questionJumpTarget` and `onQuestionJump` to `MessageRowProps`
   - Render `msg-question-jump-btn` in foot when `questionJumpTarget >= 0`
   - In `MessageList`: pass `onQuestionJump` handler that scrolls + highlights
   - In `AssistantTurn`: determine last message, pass `questionJumpTarget` to it

2. **`src/features/chat/chat.css`**
   - Add `.msg-question-jump-btn` styles (pill shape, hover)
   - Add `.msg-question-highlight` animation
   - Add `@media (max-width: 600px)` hide rule

3. **`src/i18n/locales/en.json`** and **`zh-CN.json`**
   - Add `jump_to_question`: "Question" / "回到问题"
   - Add `jump_to_question_label`: "Jump to the question for this response" / "跳转到此回答对应的问题"

## Verification

```bash
cd frontend && npm run build
```

Manual test:
1. Send a question, get a multi-segment assistant response
2. Last assistant segment should show "↑ Question" pill button in the foot (on hover)
3. Click it — page scrolls to the user's question, brief highlight pulse
4. Middle assistant segments (not last in turn) should NOT have the button
5. Live/streaming messages should NOT have the button
6. Mobile viewport (< 600px) should hide the button
