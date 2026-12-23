# 轮次步数上限截停契约（#364）

> 状态：**#364a 已交付（PR #366 合并 `7f1eb0f`；独立评审 clean、CI 全绿；浏览器 8/8 与真实模型两场景验收，证据 PR #367 合并 `2c9a575`）；#364b 已交付（代码 PR #369 合并 `26036cb`；独立评审 clean、CI 全绿；手测与真实模型验收完成，证据见 [`364b-verification.md`](../assets/verification/2026-12-03/364b-verification.md)）**（2026-12-03 交付对账）。
> 票：[#364](https://github.com/renjianguojinqianfan/langgraph-agent/issues/364)。
> 关系：本文件只服务 #364；**#364a 行为正确性**、**#364b 可配置上限**两个切片。与 #362 / #363 的边界见 §6。
> 基线：`master` `14e47cd`（2026-12-01）；#364a 实施分支 `fix/364-step-budget-interrupt`。
> 实施基线：用户已授权按本文 §3 的推荐方案启动 #364a；#364a 的字段 / 事件 / UI 以最终代码与本文件对账后的 §3–§5 为准。#364b 的运行时设置已按用户 2026-12-03 拍板实施并随 PR #369 合并（`26036cb`）；最终代码见 §3.6 与 §4.2。
> 不变式：不改变 [ADR 0008](../adr/0008-single-loop-plan-build-modes.md) 的"没有完成终态"；不新增任务状态；不自动续跑。
> 〔2026-12-06 措辞修订：弯引号改直引号，契约语义不变。〕
> 〔2026-12-21 取代注（#395）：本文中「历史轮逐轮原因 / 来源不在范围」「续跑后旧轮不保留结构化原因」「不引入 `ChatTurn` 来源字段」等 latest-only 表述（§2.2、§3.2、§3.4、§3.5、§4.1、§4.3、§5、§6、§7 AC13、§8、§10 R10 / §10.2 第 2–3 项）由 #395 取代：`ChatTurn.stop_reason` 现为逐轮结构化字段（`round_end` / `user_stop` / `step_budget`；旧记录 / FAILED / 非收尾轮为空串）。本轮开头的 user turn 锚定轮级停因（无回答的 `user_stop` 也有载体），收尾 assistant turn 在写入时复写同一值；新写入的轮随 `Task.conversation` 落盘，旧记录缺字段仍合法且加载时不改写。前端历史轮从该结构化字段解释停因（不解析文本前缀）：历史 `step_budget` 轮显示「未完成」+ 该轮持久化收尾文本但不提供「继续」，「继续」仍只属于当前/最近停下的 `step_budget` 轮；最新轮在字段缺失时仍回退 `Task.stop_reason`（旧快照兼容）。`Task.stop_reason` 仍是最近一次停下的 latest-only 字段；REST 快照权威，SSE `task_interrupted` 不反写会话轮；续跑准入（仍 `INTERRUPTED` + checkpoint）、不新增 `stop_limit`、不重写旧记录均不变。〕

## 1. 背景与证据

### 1.1 触发

PR [#365](https://github.com/renjianguojinqianfan/langgraph-agent/pull/365) 的同次真机测试里，一条 build 任务在两轮都停在 15 步：状态 `INTERRUPTED`，`final_answer` 为空，对话最后没有 assistant 回复。PR body 明确记录"真实 build 轮跑到既有 `max_steps=15` 上限被截停（#364）"，并把上下文压缩观察另记在 #362、转录展示另记在 #363。

### 1.2 当前代码路径（静态核验）

| 观测 | 证据 |
|---|---|
| 步数预算按轮计，默认 15 | [`backend/config.py`](../../backend/config.py) 的 `max_steps`（约 52 行）；[`backend/core/agent/graph.py`](../../backend/core/agent/graph.py) 的 `_after_tool`（约 65–71 行） |
| 预算在工具调用之后检查 | 第 15 次 agent 调用产生工具调用后，`tool_node` 执行工具，然后 `_after_tool` 看到 `round_steps >= max_steps` 直接进 `finish`；不会再有一次"无工具调用"的模型总结 |
| 最后一步可能已经是 `done` | [`backend/core/agent/nodes.py`](../../backend/core/agent/nodes.py) 的 `tool_node` 在工具批次结束时写 `step["status"] = "done"`（约 875–877 行） |
| `finish` 不补齐回答 | 同文件 `finish` 只改状态；仅当最后一步仍是 `running` 时才改写为 `done/failed`（约 929–955 行）。已经是 `done` 的工具步骤不会被改写（#255 的不重写原则） |
| 没有 assistant 收尾 | [`backend/services/task_manager.py`](../../backend/services/task_manager.py) 的 `_finalize_terminal` 直接接收 `final.get("final_answer", "")`（约 1787 行）；`_merge_round_turns` 只在 `final_answer` 与最后一条 assistant 消息匹配时入账（约 1840–1879 行），空值不会产生收尾 |
| 事件没有原因 | 同文件发布的 `task_interrupted` 只有 `task_id` / `status` 与既有修订字段（约 1817–1827 行）；前端 reducer 也只消费 `status`（[`frontend/src/store/reduceTask.ts`](../../frontend/src/store/reduceTask.ts)，约 308–312 行） |
| UI 可能误报"已完成" | [`frontend/src/lib/rounds.ts`](../../frontend/src/lib/rounds.ts) 的 `turnVerdict` 只看最后一步状态（约 44–49 行）；最后一步是 `done` 时 [`frontend/src/components/center/TurnProcess.tsx`](../../frontend/src/components/center/TurnProcess.tsx) 显示"已完成"（约 50–55 行），即使没有任何回答 |
| 开工前文档明确"不区分"（已修订） | 当时 [`docs/architecture.md`](../architecture.md) §3.4 的 `task_interrupted` 行写"人按停、正常轮末、或步数用尽——界面上不加区分（ADR 0008 决策 5）"；[`docs/usage.md`](../usage.md) §4 也把三种停下落点写在一起。本轮文档收尾已改为停因可解释 + 当前轮 reason 边界 |
| 续跑基础设施已存在 | [`backend/api/routes.py`](../../backend/api/routes.py) 的 `POST /api/tasks/{id}/resume`（约 288–305 行）；[`backend/services/task_manager.py`](../../backend/services/task_manager.py) 的 `_prepare_restored_round` 会把 `round_steps` 重置为 0（约 1559–1563 行）；前端已有 `/resume` 命令（[`frontend/src/lib/slashCommands.ts`](../../frontend/src/lib/slashCommands.ts)，约 97–101 行） |
| 现有测试只钉住"步数" | [`backend/tests/test_graph.py`](../../backend/tests/test_graph.py) 的预算路由测试（约 98–103 行）；[`backend/tests/test_s5_agent_modes.py`](../../backend/tests/test_s5_agent_modes.py) 的 `_LoopingLLM` 用例只断言两轮各两步（约 709–721 行），不断言 `final_answer`、原因或事件 |

### 1.3 根因

1. **步数耗尽不是一个一等的"停因"**。它和正常轮末、用户按停一起落进 `INTERRUPTED`，事件与任务快照都没有 `stop_reason`，所以 UI 无法解释"为什么没有回答"。
2. **UI 的轮结论错误地只看最后一步**。预算在工具调用后耗尽时，最后一步已经被 `tool_node` 标成 `done`，`turnVerdict` 于是显示"已完成"；这比 issue 描述的"没有原因提示"更严重。
3. **没有确定性收尾**。预算路径不产生 assistant 消息，`final_answer` 保持空；`_merge_round_turns` 也不会凭空补一条。
4. **文档把旧行为写成了契约**。`architecture.md` §3.4 与 `usage.md` §4 明确"界面不区分"，所以本票必须同时修订文档/契约，不能只修代码。

上下文压缩可能让研究型任务更容易耗尽步数，但它是 #362 的独立问题；本票不改变压缩策略，也不把"预算耗尽"归因于压缩。

## 2. 目标与非目标

### 2.1 目标

- **G1**：在保持 `INTERRUPTED` 不变的前提下，为每次停下记录可解释的原因：`round_end` / `user_stop` / `step_budget`。
- **G2**：`step_budget` 路径必须产生确定性的 assistant 收尾；`final_answer` 不为空，且 UI 能在**当前/最近停下轮**把它与模型回答区分开。
- **G3**：`task_interrupted` 事件与 `Task` 快照携带原因；UI 在**当前/最近停下轮**显示"未完成 + 上限 + 下一步"，并提供"继续"入口。
- **G4**：`max_steps` 可在产品内查看/修改（#364b），不要求改 `.env` 或重启；修改后下一轮生效，运行中的轮不改变。
- **G5**：补齐回归测试与文档，不回归现有 stop / resume / 正常轮末语义。

### 2.2 非目标

- **不新增任务状态值**（不引入 `COMPLETED` / `INCOMPLETE` 终态）；`INTERRUPTED` 仍是唯一"停下"状态（ADR 0008 决策 5）。
- **不自动续跑**；"继续"必须由用户显式点击或发消息触发。
- **不改变 `resume` 的准入**：仍只接受 `INTERRUPTED` + 有 checkpoint；不扩大到 `FAILED`，也不改变 409 语义。
- **不改变模型正常回答的 `final_answer` 语义**；`round_end` 仍保存模型原文。
- **不处理模型空回复的既有 `(no content)` 行为**（`nodes.py` 约 534 行）；那是另一条路径，另票评估。
- **不保证续跑 / 续说后的历史轮结构化原因**：#364a 只保证当前/最近停下轮；续跑后旧轮不保留可消费的逐轮原因，逐轮原因/来源留给 #363 或后续契约（§3.2、§5、§7 AC13）。
- **不实现 #362**：不引入 `context_window`、不推导上下文预算、不改 `estimate_tokens` / `context_token_budget`。
- **不做 #363 的整页转录重排**：本票只加最小"未完成"面孔；轮级思考/工具聚合留给 #363。
- **不新增无限自动循环**；`max_steps` 仍是显式正整数预算（`>=1`）。用户 2026-12-03 拍板不设额外业务硬顶，也没有"无限"模式；配置规则见 §3.6。

## 3. 契约（#364a 已交付并冻结；#364b 已交付并冻结）

> #364a 的字段名、字符串值、事件形状和 UI 已按本节落地，并随 PR #366 合并（`7f1eb0f`）；#364b 的 store / 路由 / 设置页已随 PR #369 合并（`26036cb`）。本 spec 作为交付后的实现记录冻结，不做额外设计改写。

### 3.1 `stop_reason` 取值

#364a 已在任务级增加字符串字段 `stop_reason`，只描述**最近一次停下**的原因。取值：

| 值 | 何时写入 | 语义 | `final_answer` |
|---|---|---|---|
| `round_end` | 本轮最后一次 `agent` 调用没有工具调用，且产生了模型回答 | 正常轮末；任务停下等人说话 | 模型回答原文 |
| `user_stop` | `stop_requested` 为真（用户按停 / stop API） | 用户主动停下 | 可以为空；不合成回答 |
| `step_budget` | 没有模型回答，且 `round_steps >= max_steps` | 本轮步数预算耗尽 | 确定性系统收尾文本（§3.4） |
| `""`（空串） | 旧记录、未知原因、启动对账产生的孤儿 `INTERRUPTED` | 原因未记录 | 维持旧值；UI 走兼容回退（§5） |

判定优先级（在 `finish` / 终态收尾的单一 seam 内）：

1. 有 `error` → 任务 `FAILED`，`stop_reason` 不写入（错误由 `error` 表达）。
2. `stop_requested` → `user_stop`。
3. 有 `final_answer` → `round_end`。
4. `round_steps >= max_steps` → `step_budget`。
5. 其余 → `""`（不猜原因）。

**待评审**：`round_end` 是否应覆盖"模型返回空内容但无工具调用"的 `(no content)` 路径；本 spec 建议先保持现状，不纳入本票。

### 3.2 `Task` 快照字段

#364a 已实现：

```text
Task.stop_reason: str = ""
```

- 放在 `Task` 上，而不是 `StepRecord` 上。原因：预算耗尽时最后一步可能已经是 `done`（`tool_node` 已结算），把它改写成 `failed` 会违反 #255"不重写已结算步骤"的约束；任务级原因才是正确层级。
- 只描述**最近一次**停下；新一轮开始（新任务 / `resume` / `send_message`）先清空，停下时再写。**#364a 的结构化原因只保证当前/最近停下轮**：任务仍停着时刷新可见；续跑 / 续说后旧轮的结构化原因不再保留。
- 旧轮只保留已经写入的 assistant 收尾文本（固定"未完成："前缀）；#364a **不从该文本反推**原因，也不为历史轮渲染结构化"未完成"块。
- 历史轮的逐轮原因 / 来源（如每轮 `stop_reason` 或 `ChatTurn` 来源）**不在 #364a 范围**；如果 #363 需要，在 #363 自己的契约中定义，本票不预埋未使用字段。若评审要求本票覆盖历史轮，必须显式增加轮 / turn 级元数据并扩大 §4.1 范围，不能靠文本前缀推断。
- 旧 `tasks.json` 记录没有该字段 → 默认空串；不做迁移、不重写文件、不拒绝加载。
- 后端 `Task` schema、`frontend/src/types/index.ts` 的 `Task` 同步加字段；API 响应自然带出。
- **不新增 `stop_limit`**：预算上限由事件 `limit` 与确定性收尾文本携带；如果评审认为历史快照必须独立保存"当时的 limit"，再单独讨论，避免现在过度设计。

### 3.3 `task_interrupted` 事件

**扩展现有事件，不新增事件类型**：

```text
task_interrupted data = {
  task_id: str,
  status: "INTERRUPTED",
  stop_reason?: "round_end" | "user_stop" | "step_budget",
  limit?: int,                 # 仅 step_budget；本次生效的 max_steps
  round?: int,                 # 既有修订字段
  step?: int,                  # 既有修订字段
  plan_version?: int           # 既有修订字段
}
```

- 新事件应带 `stop_reason`（空串只用于旧记录/未知原因）；`limit` 仅 `step_budget` 出现。旧事件缺字段是合法形态。
- 不新增 `SSEventType`，不改 `EVENT_TYPES` 词汇表；已更新 [`docs/architecture.md`](../architecture.md) §3.4 的 `task_interrupted` 行，说明新增字段与旧事件兼容。
- `stop()` 与 `_finalize_terminal` 两个发布点必须产出一致原因：`stop()` 请求侧固定 `user_stop`，`_finalize_terminal` 以 final state 为准并保留已持久化的 `user_stop`；现有 `_claim_interrupt` 的"一次停下只发一条"语义保留。实现不额外抽共享 resolver，避免把 status / prior reason / fallback 混成一个更宽接口。
- 前端 reducer 在事件带 `stop_reason` 时写入；旧事件不带该字段时**不要清空**已有值（避免 SSE 回放把新原因抹掉）。REST 快照仍是权威。
- trace 复用同一事件 JSONL，不新增 trace 类型；`limit` 随事件留痕。

### 3.4 确定性系统收尾

当判定为 `step_budget` 时，在 `finish` / 终态收尾的单一 seam 中：

1. 生成固定文本（模板，不调用 LLM）：

   ```text
   未完成：本轮已达到 {limit} 步上限，尚未产出最终回答。回复「继续」可从当前进度再开一轮；如需更长任务，请调大单轮步数上限。
   ```

2. 写入 `state["final_answer"]`，并追加一条无 `tool_calls` 的 assistant 消息，使 `_conversation_from` / `_merge_round_turns` 能正常入账。
3. 写入 `stop_reason = "step_budget"`。
4. **幂等**：如果该轮已经写过系统收尾（例如 checkpoint 重放 `finish`），不得重复追加 assistant 消息。
5. **不重写**已经 `done` 的最后一步；步骤状态保留工具执行的既有事实（#255）。
6. 文本以"未完成："开头只是**人类可读标记**，不是结构化来源；#364a 不解析它。当前/最近停下轮用 `stop_reason` 做结构化区分；续跑后的历史轮不重建结构化原因（§5、AC13）。

边界：

- `round_end`：不生成系统收尾，保存模型原文。
- `user_stop`：不生成系统收尾；用户主动停下不需要伪造回答。
- `FAILED`：不生成系统收尾；由 `error` 与失败块表达。
- `step_budget` 但模型已经在第 15 次调用返回无工具调用的回答：属于 `round_end`，不覆盖模型回答。

### 3.5 继续入口

- 后端复用现有 `POST /api/tasks/{id}/resume`（[`backend/api/routes.py`](../../backend/api/routes.py) 约 288–305 行），不新增路由。
- `stop_reason` 只作解释，不参与 resume 准入；能否续跑仍由 `INTERRUPTED` + checkpoint 决定，不因 `step_budget` 放宽或收紧。
- 继续时沿用现有 `_prepare_restored_round`：保留 checkpoint / 历史，清空 `round_steps`，开新一轮；**不自动重跑**。
- 前端在**当前/最近停下轮**的"未完成"块提供"继续"按钮；点击调用现有 resume。若返回 409（无 checkpoint / 状态不符 / 工作区失效），原样展示原因，不自动重试。
- 任务仍停着时，刷新/重新选中由 `Task.stop_reason` 恢复当前轮的结构化"未完成"块；点击继续 / 发消息后 `stop_reason` 清空，**旧轮不再显示基于该值的结构化块**，只保留已经写入的 assistant 文本（不解析）。
- 现有 composer"接着说一句"与 `/resume` 命令保留；按钮只是同一能力的显式入口，不改变语义。
- `user_stop` / `round_end` 不显示这个专用"继续"块；它们继续走现有 composer / `/resume` 行为。

### 3.6 #364b：`max_steps` 的运行时设置（已交付并冻结）

> **2026-12-04 评审后取代（仅本节 API/校验句）**：为支持 #362 在同一 `PUT /api/runtime-settings` 上做部分更新，`max_steps` 改为**可选**；省略 = 不改，`max_steps: null` 非法；body 所有字段都省略 → 422。`max_steps` 的生效时间、轮首冻结、子代理继承、优先级与 recursion limit 语义**不变**。请求 schema 非法 = 422；进入 store 后的校验失败 = 400；写盘失败 = 500（旧文件不变）。本节下方"schema version 1 / PUT body `{max_steps}` / 请求体非法 → 422"等句按此取代；完整契约见 [`context-window-budget.md`](context-window-budget.md) §5.2。

> 本节是最终代码事实；#364b 已随 PR #369 合并（`26036cb`），本 spec 作为交付后的实现记录冻结，不做额外设计改写。实现见 [`backend/services/runtime_settings.py`](../../backend/services/runtime_settings.py)、[`backend/api/routes.py`](../../backend/api/routes.py) 与 [`frontend/src/components/settings/RuntimeSection.tsx`](../../frontend/src/components/settings/RuntimeSection.tsx)。

- **存储**：`data/runtime.json`，schema version 1，首版只放 `max_steps`：`{"schema_version": 1, "max_steps": N}`；**不把** `context_*` 放进 #364b。文件缺失 = 使用 `Settings.max_steps`（`.env` / 默认），不创建空文件；保存时 tmp + `os.replace` 原子写，失败时旧文件不变。
- **API**：`GET /api/runtime-settings` 返回 `{max_steps, source}`；`PUT /api/runtime-settings` body `{max_steps}`，成功返回同形。沿用现有认证；不返回密钥（本设置不涉及密钥）。请求体非法 → 422；store 校验失败 → 400；写盘失败 → 500（旧文件不变，`detail` 含修法）。
- **优先级与来源**：运行时文件 > `Settings.max_steps`（`.env` 显式设置）> 代码默认 15；`source` 三值 `file` / `env` / `default`。
- **校验**：只接受 `>= 1` 的整数；用户 2026-12-03 拍板**不设额外业务硬顶**、**无无限模式**；**不做任务级 override**。文件里的坏内容必须可读报错（启动 fail-fast），不静默重置或改写；PUT 的非法值走 422 / 400，不触碰旧文件。
- **生效时间**：保存只影响**下一轮**；运行中的轮不改变。轮首 `_build_runtime` 捕获一次 effective `max_steps` 并记入该任务的轮首快照；同一轮的主任务 runtime、该轮派发的子代理、确定性收尾文本、`task_interrupted.limit` 与本次 invoke 的 `recursion_limit` 都按这个轮首值工作。下一轮 `_build_runtime` 才读取新值；子代理读父任务的轮首快照，不读 live 值。
- **派生**：主任务 `recursion_limit = max_steps * 8 + 20`（[`backend/services/task_manager.py`](../../backend/services/task_manager.py)）与子代理的 `max_steps * 4 + 10`（[`backend/core/agent/subagent.py`](../../backend/core/agent/subagent.py)）都跟随 effective `max_steps`，否则调大后仍会被 LangGraph 默认上限截断。
- **UI**：设置对话框新增"运行"区，显示当前 effective 值与来源（文件 / 环境变量 / 默认），保存后提示"下一轮生效"；不显示密钥类信息。坏文件在启动阶段就被拒绝（fail-fast），不会进入设置页；运行期 GET 失败时该区显示错误与重试，不伪造值。
- **与 #362 的边界**：#362 可以复用同一 store 增加 `context_token_budget`，但 #364b **不实现**上下文估算、模型窗口或压缩策略；#362 也不得把 `context_window` 塞进这个全局 store（窗口属于模型条目，见 #362）。两票共享 store 接口时，以 #364b 先落地的形状为准；若 #362 先做，需先在 #362 评论中确认接口，不在本票偷偷扩字段。

## 4. 切片

### 4.1 #364a：行为正确性（已交付；PR #366 合并 `7f1eb0f`；中间切片）

**范围**：

- §3.1–§3.5 的后端原因判定、`Task.stop_reason`、`task_interrupted` 字段、确定性收尾、幂等与兼容。
- 前端最小"未完成"面孔与"继续"按钮；轮结论不再只依赖最后一步。
- **只保证当前/最近停下轮**：任务仍停着时刷新可见；续跑后旧轮不显示基于 `Task.stop_reason` 的结构化块，历史轮逐轮原因/来源留给 #363/后续。
- 已同步 `architecture.md` §3.4、`usage.md` §4、ADR 0008 补记与 `frontend-design.md` §5/§6；浏览器手测 2026-12-03 执行 8/8 通过，证据见 [`364a-verification.md`](../assets/verification/2026-12-03/364a-verification.md)。
- 回归测试与 mock LLM 上限路径已补；真实模型 `step_budget`+继续、正常轮末两场景已验收；真实模型 `user_stop` 未运行，resume 409 仅覆盖 no-checkpoint，工作区失效分支未覆盖。

**不做**：§3.6 的运行时设置 store、API、设置页；`max_steps` 仍读现有 `Settings`；历史轮逐轮原因的持久化 / 反推。

**退出判据**：预算耗尽的**当前停下轮**在 UI 显示"未完成 + 上限 + 继续"，不再显示"已完成"；`final_answer` 非空；事件/trace 有 `stop_reason`；续跑后旧轮不出现基于旧 `stop_reason` 的结构化块；现有 stop/resume 不回归。

### 4.2 #364b：可配置上限（已交付；PR #369 合并 `26036cb`；最终 PR）

**状态**：已交付。代码 PR [#369](https://github.com/renjianguojinqianfan/langgraph-agent/pull/369) 已合并 `26036cb`，独立评审 clean、CI 全绿；浏览器手测 10 组与真实模型 `step_budget`+继续已完成，证据见 [`364b-verification.md`](../assets/verification/2026-12-03/364b-verification.md)。用户 2026-12-03 拍板：仅正整数、无额外硬顶、坏文件 fail-fast、无任务级 override、轮首快照。

**范围（已交付）**：

- §3.6 的运行时设置 store、`GET/PUT`、设置页"运行"区、优先级、校验、重启持久化。
- effective `max_steps` 接入主任务 / 子代理 / recursion limit；父轮、子代理、收尾文本与 event limit 共享轮首快照。
- `.env.example`、`usage.md`、`architecture.md` §3.3 / §6.3、`frontend-design.md`、`README.md` 已按最终代码同步；浏览器手测清单已执行，证据见 [`364b-verification.md`](../assets/verification/2026-12-03/364b-verification.md)。
- 单元/集成测试已覆盖 store / API / 运行中保存 / 下一轮生效 / 子代理冻结；不写现役测试计数。

**不做**：#362 的上下文窗口/预算；#363 的转录；任务级 override（已拍板不做）。

**退出判据（2026-12-03 已满足）**：不改 `.env`、不重启即可修改 `max_steps`；UI 显示当前值与来源；下一轮生效；运行中轮不变；重启后仍保留；子代理与 recursion limit 跟随；坏文件启动可读报错且不改写。

**已知限制（非阻塞）**：运行中任务硬中断对账未在本轮单独触发；recursion limit 未单独抓日志（以子代理实际 3 步与父/下一轮 `task_interrupted.limit` 为可观察证据）；真实模型 `user_stop` 未运行；保存失败文案重复"保存失败："前缀记录为 follow-up，未在验收分支修改。

PR 关闭语义按切片区分：**#364a 是中间 PR，body 用 `Part of #364`，不关闭票**；**#364b 完成全部 AC 后才用 `Closes #364`**。若 #364b 再拆片，只有最后一片用 `Closes #364`，其余用 `Part of #364`。#364a 已先行合并；#364b 的"设置 UI"以停因可解释为前提，该前提现已具备。

### 4.3 实施对账（2026-12-03）

- **#364a 已实施**：`Task.stop_reason`（`round_end` / `user_stop` / `step_budget` / 空串）、`task_interrupted` 的 `stop_reason` + `limit`、`step_budget` 确定性 assistant 收尾、幂等、旧任务回退、当前轮 `IncompleteNotice` + resume 继续入口均已落地；错误与 stop 同时存在时按 error 优先进 `FAILED`。
- **与本文的差异均已按代码事实收口**：不新增 `stop_limit` 字段；不引入 `ChatTurn.source`；历史轮只保留 assistant 文本、不反推结构化原因；旧任务无原因无回答时显示"已停下"。这些都属于 #364a 的 latest-only 边界。
- **#364b 已交付**：运行时设置 store / `GET/PUT /api/runtime-settings` / 设置页 / `max_steps` 生效语义已按 §3.6 落地并随 PR #369 合并（`26036cb`）；浏览器手测 10 组与真实模型 `step_budget`+继续已验收，证据见 [`364b-verification.md`](../assets/verification/2026-12-03/364b-verification.md)；限制见 §4.2。
- **交付状态**：代码 PR [#366](https://github.com/renjianguojinqianfan/langgraph-agent/pull/366) 已合并 `7f1eb0f`，独立评审 clean、CI 全绿；浏览器手测 8/8 与真实模型两场景（`step_budget`+继续、正常轮末）已验收，证据 PR [#367](https://github.com/renjianguojinqianfan/langgraph-agent/pull/367) 合并 `2c9a575`（[报告](../assets/verification/2026-12-03/364a-verification.md)）。真实模型 `user_stop` 未运行；409 仅覆盖 no-checkpoint，工作区失效分支未覆盖。

## 5. 兼容与旧任务回退

- **旧 `tasks.json`**：`stop_reason` 缺省为空串；不迁移、不重写、不拒绝加载。旧任务的状态、步骤、对话保持原样。
- **旧 SSE 事件 / trace**：`task_interrupted` 不带 `stop_reason`；前端 reducer 遇到缺字段不清空已有原因；旧 trace 回放不显示"未完成"块。
- **历史轮边界（#364a；逐轮结构化原因自 #395 起由 `ChatTurn.stop_reason` 提供）**：续跑 / 续说后 `Task.stop_reason` 清空；#395 起新写入的轮在 `ChatTurn.stop_reason` 保留逐轮停因（`round_end` / `user_stop` / `step_budget`），历史轮按该字段显示对应轮头与 `step_budget` 收尾文本，**不解析**"未完成："文本；旧记录缺字段时仍合法且不重写，最新轮回退 `Task.stop_reason`，历史旧轮沿用无原因回退（有回答 = 已完成 / 无回答 = 已停下）。历史 `step_budget` 轮不提供「继续」按钮（resume 只作用于当前/最近停下轮）；trace 若开启会保留每轮 `task_interrupted` 事件，但历史 UI 只认 REST 快照里的逐轮字段，不从事件重建。
- **旧预算截停任务**：没有历史原因，无法可靠回填；不伪造 `step_budget`。**已实施的 UI 回退**：
  - `stop_reason == ""` 且 `status == INTERRUPTED` 且 `final_answer == ""`：轮头显示中性的"已停下"，不显示"已完成"；不显示专用"继续"块，用户仍可用 composer / `/resume`。
  - `stop_reason == ""` 且最后一步 `failed`：保持现有"处理失败"，不新增原因。
  - 评审若否决该回退，可回退为旧展示；这是评审变更选项，不是当前代码事实默认。
- **启动对账**：孤儿 `RUNNING` / `PENDING` 转 `INTERRUPTED` 时不知道原因，任务级 `stop_reason` 留空，当前轮（最后一个 user turn 起）残留的旧逐轮 `stop_reason` 也一并清空（更早历史轮不改）；不得根据步数猜测 `step_budget`。已是 `INTERRUPTED` 的旧记录只收尾在途步骤，不改逐轮停因。
- **多标签页 / SSE 回放**：旧 `task_interrupted` 不带原因时不能覆盖新轮已写入的原因；带原因的旧修订帧按现有 `isOlderRevision` 规则处理。
- **运行时设置文件（#364b，已交付）**：文件缺失 = 使用 `.env` / 默认；坏文件必须可读报错；不静默写回、不丢用户配置。
- **API 客户端**：新字段是增量的；不识别它的客户端可忽略。`Task.stop_reason` 为空串时语义等同"未知"。

## 6. 与 #362 / #363 的边界

| 票 | 本票负责 | 本票不负责 |
|---|---|---|
| #362 | 只预留"运行时设置 store 可被复用"的接口边界；#364b 只落 `max_steps` | `context_window`、预算推导、`estimate_tokens`、压缩文案、`context_compressed` 的 `budget` |
| #363 | 只提供当前/最近停下轮的 `stop_reason` 与"未完成"最小面孔，供 #363 复用 | 轮级思维链、工具聚合、去掉 StepRow 的 `Step N`、整页转录布局；**历史轮逐轮原因/来源若需要，由 #363 自己的契约定义，不在本票预埋** |
| #364 | 停因契约、确定性收尾、继续入口、`max_steps` 设置 | 上下文压缩、转录重排、自动续跑、完成终态 |

#363 不应在 #364a 之前实现"未完成"状态，否则会自己发明字段；#362 不应在 #364b 之前把全局预算塞进另一个平行 store，否则会与 #364b 的优先级/持久化冲突。

## 7. 验收标准（逐条）

| ID | AC | 判据 | 切片 |
|---|---|---|---|
| AC1 | 三种停因可区分 | `round_end` / `user_stop` / `step_budget` 在任务快照与 `task_interrupted` 中按 §3.1 写入；`FAILED` 不写 `stop_reason` | 364a |
| AC2 | 正常轮末不回归 | 模型无工具调用的回答仍保存原文，`stop_reason=round_end`，不生成系统收尾 | 364a |
| AC3 | 用户按停不回归 | `stop_requested` 的任务停下为 `user_stop`，不生成系统收尾，仍可续说 / 续跑 | 364a |
| AC4 | 预算耗尽不再"空白完成" | 无模型回答且 `round_steps >= max_steps` 时，`final_answer` 为 §3.4 的确定性文本，assistant 收尾恰好一条，最后一步不被重写 | 364a |
| AC5 | 事件可解释 | `task_interrupted` 携带 `stop_reason`；`step_budget` 另带 `limit`；不新增事件类型；`docs/architecture.md` §3.4 同步 | 364a |
| AC6 | UI 显示原因与下一步 | **当前/最近停下轮**显示"未完成"、上限、继续提示；不再显示"已完成"；任务仍停着时刷新可见；旧任务按 §5 回退 | 364a |
| AC7 | 一键继续 | "继续"调用现有 resume；保留 checkpoint；开新一轮；不自动重跑；409 原样显示 | 364a |
| AC8 | `max_steps` 可配置 | 不修改 `.env`、不重启即可读取/保存；下一轮生效；运行中不变；重启保留 | 364b |
| AC9 | 主任务 / 子代理一致 | effective `max_steps` 同时作用于 `_build_runtime`、`_thread_config`、子代理 invoke；recursion limit 随动 | 364b |
| AC10 | 旧数据兼容 | 旧 `tasks.json`（无字段）、旧事件、旧 trace 可加载 / 回放；不迁移、不重写、不伪造原因 | 364a |
| AC11 | 测试覆盖 | mock LLM 只发工具调用的上限路径、三停因、幂等、继续、旧数据；前端纯函数 / store 断言 + 手测清单 | 364a/364b |
| AC12 | 文档与门禁 | `architecture.md` / `usage.md` / ADR 0008 / `frontend-design.md` / `.env.example`（364b）同步；ruff/mypy/pytest、前端 typecheck/test/build、文档门禁通过 | 两者 |
| AC13 | 历史轮边界 | 续跑 / 续说后旧轮**不显示**基于 `Task.stop_reason` 的结构化"未完成"块；不解析"未完成："文本；逐轮原因 / 来源留给 #363/后续 | 364a |

**AC 边界说明**：AC6/AC13 一起定义本票的结构化原因只覆盖当前/最近停下轮。评审若要求续跑后的历史轮原因，必须显式扩大 #364a（增加轮 / turn 级元数据）或转到 #363；不能从 `final_answer` 文本前缀反推。PR 关闭语义：AC1–AC13 全部完成由最终 PR 用 `Closes #364`；中间 PR 只用 `Part of #364`。

## 8. 测试与真机验证

### 8.1 后端

- **路由层**：`max_steps` 用尽仍 `finish`；`stop_requested` 优先于预算；正常回答仍 `finish`（现有 `test_graph.py` 的预算测试保留）。
- **优先级**：`error` 与 `stop_requested` 同时存在时按 §3.1 进 `FAILED`，不生成系统收尾；已有回归测试。
- **任务层（mock）**：沿用 `_LoopingLLM`（只发工具调用）：
  - `max_steps=2` 时状态 `INTERRUPTED`、`stop_reason=="step_budget"`、`final_answer` 含"未完成"和"2 步"、对话末尾恰好一条 assistant 收尾、步骤数仍为 2；
  - 第二次 `send_message` 后 `round_steps` 从 0 开始，旧系统收尾不重复（resume 复用同一 `_claim_restored_round` 清空路径）；
  - `task_interrupted` payload 含 `stop_reason` 与 `limit`；trace 同 payload；
  - 用户 stop 路径 `stop_reason=="user_stop"`，不生成系统收尾；
  - 正常回答路径 `stop_reason=="round_end"`，原文不被覆盖。
- **幂等**：重复调用 `finish` / checkpoint 重放不重复追加 assistant。
- **兼容**：手写旧 `tasks.json`（无 `stop_reason`）加载后字段为空；旧事件回放不报错、不清空新原因；续跑后 `stop_reason` 清空，旧轮不显示结构化"未完成"块（只保留 assistant 文本）。
- **#364b**：运行时 store 缺省 / 保存 / 非法值 / 原子写；API 200/400/422；effective 值在主任务与子代理都生效；重启后保留；`recursion_limit` 断言（不写现役测试计数）。
- **不回归**：现有 stop / resume / continue / FAILED 路径全量跑。

### 8.2 前端

- 纯函数：`isStepBudgetParked` / `answersWithoutSystemClosing` / `isLegacyParked` + `resumeStepBudget`；覆盖 `step_budget` 当前轮、旧任务回退、`round_end` / `user_stop` 不显示、旧事件缺字段不清空，以及 resume 409 的单次调用 / 可读原因 / 不动停因。
- store：`task_interrupted` 带/不带 `stop_reason` 的 reducer 断言；REST 快照合并；续跑后 `stop_reason` 清空且旧轮不产生结构化"未完成"块。
- 组件接线：`TurnProcess` / `IncompleteNotice` 只消费派生结果；只对当前/最近 `Task.stop_reason === "step_budget"` 渲染，不解析"未完成："文本；键盘/`aria` 与现有折叠一致。
- 手测清单（已写进 [`docs/frontend-design.md`](../frontend-design.md) §6；2026-12-03 已执行，8/8 通过，证据见 [`364a-verification.md`](../assets/verification/2026-12-03/364a-verification.md)）：
  - 预算耗尽 → 当前轮"未完成"+上限+继续；不出现"已完成"；展开工具明细仍可见；
  - 点"继续" → 新一轮运行；不自动重发；**续跑后旧轮不再出现基于旧 `stop_reason` 的结构化块**，只保留 assistant 文本；
  - 任务仍停着时刷新 / 重新选中 → 当前轮"未完成"仍在（来自 `Task.stop_reason`）；
  - 用户按停 → 不显示"未完成"专用块；正常轮末 → 仍"已完成"；
  - 旧任务（无 `stop_reason`）→ 按 §5 回退；
  - 409（无 checkpoint / 工作区失效）→ 原因可读，不自动重试。
- 按 `docs/frontend-design.md` §10.1：状态面孔 / 组件接线必须有一条纯函数或 store 断言 + 一条手测清单项；不引 jsdom。

### 8.3 真机 / 手工

- **mock 优先**：预算路径必须可重复；不要依赖真实模型恰好循环 15 次。
- **真实模型**（发布前 / 换供应商时按 [`docs/manual-verification.md`](../manual-verification.md) 的网页端流程）：跑一个研究型任务，记录任务 id、模型、实际 `limit`、是否出现"未完成"、继续后是否保留 checkpoint；不把模型名/时间写进 README。
- **10 场景**：至少覆盖场景 3（停止 → 续说）、7（重启后续跑）、9（中途换模型，若 #364b 已合）；#362 的 200k 场景与 #363 的转录走查分别由各自票负责。
- **证据**：截图/结果 JSON 落 `docs/assets/verification/<日期>/`；本机临时目录不算共享证据。

### 8.4 门禁

```bash
# 后端
.\.venv314\Scripts\python.exe -m pytest backend/tests/ -q
.\.venv314\Scripts\python.exe -m ruff check backend scripts start.py
.\.venv314\Scripts\python.exe -m mypy

# 前端（cd frontend）
npm run typecheck
npm test
npm run build

# 文档（改 docs/ 或根级 Markdown）
.\.venv314\Scripts\python.exe scripts\check_doc_links.py
.\.venv314\Scripts\python.exe scripts\check_no_machine_paths.py
```

- 本票**不新增 SSE 事件类型**，因此不强制 `npm run check:sse`；但改了 `docs/architecture.md` §3.4 表，仍要人工核对该表与 `EVENT_TYPES` / 发布点没有漂移。若实施时决定新增事件类型，则必须跑 `check:sse` 并同步四处。
- #364b 的 store 复用同一 `os.replace` 原子写与 Windows 短暂占用重试；没有新增 `os.name` / `sys.platform` 分支或 Windows-only 测试文件，故未扩 Windows 冒烟清单。

## 9. 需要同步的文档

| 文档 | 变更 | 归属 |
|---|---|---|
| [`docs/architecture.md`](../architecture.md) §3.4 | `task_interrupted` 行补 `stop_reason` / `limit`，说明"状态仍同、原因可区分"；旧事件缺字段兼容 | 364a |
| [`docs/architecture.md`](../architecture.md) §3.3 | #364b 已补 `GET/PUT /api/runtime-settings` 行、v1 语义与错误口径（已交付，PR #369） | 364b |
| [`docs/usage.md`](../usage.md) §4 | 把"三种停下落点"改成"状态仍是 INTERRUPTED，但 `stop_reason` 区分正常轮末 / 用户停止 / 步数耗尽"；补继续入口 | 364a |
| [`docs/adr/0008-single-loop-plan-build-modes.md`](../adr/0008-single-loop-plan-build-modes.md) | 决策 5 加一条补记：不新增状态，只增加停因元数据；类似 #365 的修订方式 | 364a |
| [`docs/frontend-design.md`](../frontend-design.md) §5 / §6 | 增加"未完成"轮面孔与"继续"入口；补手测清单；不改变 #363 的轮级重排归属 | 364a |
| [`.env.example`](../../.env.example) | #364b 已说明 `max_steps` 的运行时文件覆盖与优先级；保留环境变量作为 fallback | 364b |
| [`README.md`](../../README.md) | #364b 已补一条「运行上限」能力说明；未重写能力节 | 364b |

历史 spec（如 [`docs/specs/t1-4-tool-result-eviction.md`](t1-4-tool-result-eviction.md)）里的上下文预算理由不因本票改写；#362 若要改默认值/估算器，由 #362 自己加"以新节为准"的取代说明。本票不触碰 `context_*` 配置语义。

## 10. 风险与待评审项

### 10.1 风险

- **R1：`final_answer` 语义扩张**。把系统收尾写进 `final_answer` 会让导出/证据工具把它当模型回答。缓解：固定"未完成："前缀 + 当前/最近停下轮用 `stop_reason=step_budget` 做 UI 结构化区分；历史轮只保留文本、不解析、不承诺结构化区分；不要把它写成普通 AnswerSheet 来冒充模型回答。
- **R2：最后一步 `done`**。预算在工具后耗尽时最后一步已结算；不要为了 UI 把它改成 `failed`（#255）。必须让 `TurnProcess` 消费任务级原因，而不是只看最后一步。
- **R3：checkpoint 重放 / 重复收尾**。`finish` 可能重入；必须幂等，避免重复 assistant 消息。
- **R4：旧任务误报**。旧记录无原因；不伪造 `step_budget`；§5 的"已停下"回退已实现，评审若否决可回退为旧展示。
- **R5：`stop()` 与 `_finalize_terminal` 双发布点漂移**。两处必须产出一致原因；`stop()` 固定 `user_stop`，finalize 归一化并保留 stop race；`_claim_interrupt` 的"一条停下"语义不能破坏。
- **R6：`max_steps` 调大后仍被 recursion limit 截断**。`_thread_config` 与子代理 invoke 已接入 effective 值并测（待独立评审 / PR）。
- **R7：#362 耦合**。共享 store 已按只放 `max_steps` 的最小接口实现（待独立评审 / PR）；后续扩字段仍由 #362 自己确认接口。
- **R8：文档契约**。`architecture.md` §3.4 / `usage.md` §4 / ADR 0008 / `frontend-design.md` 已按本票修订；后续若改契约需同步这四处。
- **R9：前端旧回放**。旧 `task_interrupted` 不带 `stop_reason` 时不能清空新值；多标签页/回放要测。
- **R10：历史轮结构化原因丢失**。本票只保证当前/最近停下轮；续跑后旧轮没有可消费的逐轮原因，"未完成："文本不是可依赖来源。若产品要求历史轮原因，必须显式增加轮 / turn 级元数据（或转 #363），不能靠文本反推；本 spec 选择不为此在 #364a 预埋字段。

### 10.2 评审可变更项与未拍板项

> 2026-12-03 实施对账：第 1–6 项是 #364a 已按推荐基线落地并随交付冻结的选择，后续变更需另开票；第 7–9 项已由用户 2026-12-03 拍板、实施并随 #364b 交付冻结；第 10 项属于 #362，仍是提议。

1. `stop_reason` 字段名与取值已按 `stop_reason` / `round_end` / `user_stop` / `step_budget` 实施；评审若改字段名或取值，需同步 API / 前端 / 测试。
2. **#364a 已按 latest-only 实施**：只保证当前/最近停下轮；历史轮的结构化原因留给 #363/后续。若要求本票覆盖历史轮，需增加每轮 `stop_reason` 元数据或 `ChatTurn` 来源字段（评审变更）。
3. 已按 `final_answer` + assistant 收尾实施；`ChatTurn.source` 未引入，留待 #363/后续（评审可变更）。
4. 已实施 `task_interrupted` 的 `stop_reason` + `limit`；`used` / `max_steps_source` 未加，是否补充待评审。
5. 已实现当前/最近 `step_budget` 的 `IncompleteNotice`「继续」（复用 resume）；位置与样式可按评审调整，不改变 resume 准入。
6. 旧任务回退已按 §5 实施为"已停下"；评审若要求保持旧的"已完成"，回退该 UI 分支即可，不改数据。
7. **#364b（已交付并冻结）**：采用 `data/runtime.json`、`GET/PUT /api/runtime-settings`、优先级"文件 > env > 默认"；`max_steps` 仅正整数、无额外硬顶、无无限模式、无任务级 override。
8. **#364b（已交付并冻结）**：设置对话框新增"运行"区，不复用任务/模型设置面。
9. **#364b（已交付并冻结）**：坏运行时文件启动可读报错并拒绝启动（fail-fast），不静默回退或改写；与 `plugins_store` 的失败口径一致。
10. **#362（不在本票）**：复用 store 的最小接口——只暴露 `get_effective_max_steps()`，还是同时预留 `context_token_budget` 的通用 KV？本 spec 倾向只做 `max_steps`，避免为 #362 提前抽象。

## 11. 评审者检查清单

- [ ] 是否同意"保持 `INTERRUPTED`、只加停因元数据"，没有偷偷引入完成终态？
- [ ] 是否同意"扩展现有 `task_interrupted`"而不是新增事件类型？是否接受 §3.4 的字段？
- [ ] 是否接受 `final_answer` 承载确定性系统收尾？如果不接受，替代方案是什么？
- [ ] 是否同意"不重写已 `done` 的最后一步"，由任务级原因驱动 UI？
- [ ] 是否同意 #364a / #364b 的切分与先后？中间 PR 是否使用 `Part of #364`、最终 PR 才用 `Closes #364`？
- [ ] 是否接受 #364a 只保证当前/最近停下轮；历史轮逐轮原因/来源留给 #363/后续？若要求本票覆盖，是否同意增加轮 / turn 级元数据并扩大范围？
- [ ] 是否同意 #364b 只做 `max_steps`、把上下文预算留给 #362？
- [ ] 旧任务回退是否只需要覆盖当前/最近停下轮？`ChatTurn` 来源问题是否留到 #363？
