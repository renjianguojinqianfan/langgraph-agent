# 系统架构：基于 LangGraph 的自主任务 Agent 平台

> 现役架构文档。本文讲「是什么、怎么连」；决策理由在 [`docs/adr/`](adr/)，能力在 [`README.md`](../README.md)，日常操作在 [`docs/usage.md`](usage.md)，硬规则在 [`AGENTS.md`](../AGENTS.md)，安全边界在 [`docs/security.md`](security.md)。
>
> **契约面先读**：§3.4 事件表由 `npm run check:sse` 与 `backend/tests/test_sse_publish_ast.py` 双向解析；改本文件会触发全套 CI。REST 以 `backend/api/routes.py` 与运行时 `/docs` 为准；拓扑以 `backend/core/agent/graph.py` 为准；数据模型以 `backend/api/schemas.py` 与 `backend/core/agent/state.py` 为准；配置以 `backend/config.py` 与 [`.env.example`](../.env.example) 为准。

## 1. 定位与技术栈

自然语言任务 → **一条 loop、计划 / 执行两模式** → 工具调用 → 停下时人看工作区文件。重点在运行时：多轮续说、checkpoint、模式切换、危险动作拦截、工具生态与可观测性。

- 编排：LangGraph 1.2.x `StateGraph`；后端：Python 3.14 / FastAPI / pydantic-settings。
- 前端：React / Vite / TypeScript / zustand；`frontend/dist` 由后端同源托管。
- 存储：sqlite checkpoint + JSON 任务 / 模型 / 运行设置 + JSONL trace；`data/` 是本地运行态，Key 在仓库外。
- 通信：REST + SSE。SSE 事件词汇表是机械契约，见 §3.4。

**运行形态**：本机单用户、一个共享后台。默认只绑定回环；`qianfan` detach 拉起并通过 `data/server.json` 持单实例锁。日常入口 `qianfan` 确保服务后打开浏览器；开发入口 `python start.py` 用 Vite / `--reload`；`qianfan repl` 是只走 REST / SSE 的薄客户端。无实例标识的手工 uvicorn、非回环 host 都在启动期拒绝；开启认证（`auth_enabled=true`）时空 / 占位认证 token 同样拒绝启动。

## 2. 目录结构与运行时组件

实时组件清单用 `git ls-files` 查看；入口与职责见 [`README.md`](../README.md)。核心权威位置：

| 组件 | 职责 | 权威位置 |
|---|---|---|
| `TaskManager` | 生命周期、worker、停止、续说、续跑、对账与事件发布 | `backend/services/task_manager.py` |
| `EventBus` / SSE | 进程内广播与浏览器事件流 | `backend/services/event_bus.py`、`backend/api/sse.py` |
| `Persistence` | `tasks.json` 原子落盘、损坏备份、启动对账与终态收尾 | `backend/services/persistence.py` |
| checkpointer | `SqliteSaver`，`thread_id == task_id`，`durability="sync"`，格式 v2 | `backend/services/task_manager.py` |
| `plan_file` | 任务目录 `.qianfan/plans/<task_id>.md` 唯一来源与版本 | `backend/services/plan_file.py` |
| `TraceRecorder` | 事件 JSONL，含只进文件的 `trace_end` | `backend/services/trace.py` |
| `ModelStore` | Provider + 模型目录；v1 拒绝加载，原文件不变且不备份 | `backend/services/model_store.py` |
| `DangerPolicy` | 设置规则表与 `agent` 中一个拦截钩子 | `backend/core/agent/policy.py` |

## 3. 数据结构与接口契约

### 3.1 数据模型（API / 持久化的单一来源）

字段声明以 [`backend/api/schemas.py`](../backend/api/schemas.py) 与 [`backend/core/agent/state.py`](../backend/core/agent/state.py) 为准；前端 [`frontend/src/types/index.ts`](../frontend/src/types/index.ts) 同名对齐。`schemas.py` 是请求 / 响应模型声明，不在文档复制字段表。

用户可见状态三值为 `RUNNING` / `INTERRUPTED` / `FAILED`；`PENDING` 只是创建瞬间。旧 `COMPLETED` 已退役，带该状态的记录按旧格式拒绝加载（ADR 0013）。

### 3.2 AgentState 与图拓扑

唯一图：`START → agent → tool → agent → … → finish → END`。只有一个 LLM 节点 `agent`；模式只换 prompt 与工具面。拓扑见 [`backend/core/agent/graph.py`](../backend/core/agent/graph.py)，预算 / 停止 / 收尾见 `nodes.py`，checkpoint 状态见 `state.py` 与 §4.2。

### 3.3 REST 接口定义

**基础路径** `/api`，`/health` 在前缀外；内容类型通常为 JSON，SSE / NDJSON / 文件流例外。端点权威是 [`backend/api/routes.py`](../backend/api/routes.py) 与运行时 `/docs`（OpenAPI），不在文档维护路由副本。

- 任务入口：创建 / 列表 / 详情 / 删除 / 停止 / 续说 / 续跑 / 模式 / 模型 / 计划。
- 运行入口：模型 Provider 与条目、能力包、运行时设置、认证、MCP 状态。
- 工作区入口：skills、files、changes、trace、events；路由分组与错误语义直接读 `routes.py`。
- 除 `POST /api/auth/token` 与 `GET /health` 外挂 `verify_token`；开启时 REST 只认 Bearer，`?token=` 仅允许 `events` 与 `files/download` 两个浏览器原生 GET。
- `schemas.py` 是请求 / 响应模型声明；成功信封、SSE / NDJSON / 文件流例外与失败形状见 §3.5。

**运行时设置 v3**：`data/runtime.json` 保存 `max_steps`、可选预算 override 与压缩策略；v1 / v2 可读不改写，首次保存写 v3。轮首冻结后下一轮才生效。预算优先级为文件 override > env > 模型窗口 `max(1, window * 4 // 5)` > 默认 32000；步数与策略为文件 > env > 默认。校验、原子写与坏文件 fail-fast 见 `backend/services/runtime_settings.py`。

**模型配置 v2**：`data/models.json` 保存 Provider + 模型条目；粘贴 Key 在仓库外 `~/.qianfan/credentials.json`，接口只回 `key_set` / `key_source`。v1 明确拒绝、原文件字节不变、不生成备份。协议、采样参数、上下文窗口与发现规则见 `backend/services/model_store.py` 和 ADR 0011 / 0013。

### 3.4 SSE 事件协议（步骤事件 schema）

> ⚠️ **本表是现役事件清单的唯一权威，不写计数。**
> v0.1 时只有 12 种；此后新增/退役都在下表行内标了来源。
> **改本表的 PR 会触发全套 CI**（`ci.yml` 的 `paths` 白名单用末尾正模式把本文件单独收回）。
> **守卫链**：`npm run check:sse`（前端 job）逐条比对「后端发布点 == 本表 == `EVENT_TYPES`」，并校验 `SSEventType` 联合 = `EVENT_TYPES ∪ trace 文件独有类型`、事件页中文标签表（`frontend/src/lib/eventLabels.ts`）的键集 = `EVENT_TYPES`；`backend/tests/test_sse_publish_ast.py`（backend job）用 AST 枚举发布调用，与上表第一列比对。两条路径都只认**字符串字面量**类型：经变量名传入的发布调用是共同盲区，必须手工同步四处。
> **唯一不对称**：`trace_end` 只写 trace JSONL、不经 EventBus：进 `SSEventType` 联合、不进 `EVENT_TYPES` 订阅表。
> 子智能体快照仍以 REST 的 `Task.subtasks` 为准；F7 起前端 reducer 同时消费父频道的 `subtask_*` 三条事件做实时态（`SubagentStrip`），两者只影响子智能体条，不进对话/步骤语义。`subtask_*` 三条只发在**父频道**，子任务自己的频道不带。
> **投递语义**（#260 起为「有界窗口 + 丢最旧 + 丢件必留日志」）**缓冲**：单个发布者内的事件按发布顺序推送；跨发布者（worker 线程与 `stop()` 的 HTTP 线程）不保证顺序。每任务回放缓冲（`deque(maxlen=DEFAULT_BUFFER_SIZE)`）与每连接出站队列（`asyncio.Queue(maxsize=SSE_QUEUE_MAX)`，派生自同一常量故两闸不可能漂移）都有界。订阅即快照的原子性未变：`EventBus.subscribe` 在同一把锁里登记订阅并取回放快照，晚订阅者先收到缓冲区回放、再继续实时流（`backend/api/sse.py` 把 worker 线程的发布经 `call_soon_threadsafe` 投回事件循环），这个**回放→实时交接**仍不丢不重；改变的是积压超过窗口之后的语义。15s 心跳不变。
> **丢弃**：积压超窗时丢**最旧**的已入队事件、流保持近实时；丢件不静默：首丢 WARNING（`sse outbox for task X overflowed (cap N); dropping oldest queued events`），流关闭时若有丢弃再 WARNING 汇总（`sse stream for task X closed after dropping N event(s)`）。
> **恢复边界**：重连最多补回 bus 缓冲里最近的 ≤1000 条；已从出站队列与缓冲同时逐出的事件按设计不可恢复；替代方案（无界增长）正是该边界要消除的东西。

**模型调用记录（#333 S7）**：完整记录只进同任务 trace，不广播。`LLMClient.complete` 在调用点声明的不可变作用域（owner / `main`｜`subagent`｜`compaction` / round / step）下建立一个 `call_id`；两个适配器在真实 httpx request/response hook 上按 SDK 实际尝试记 `attempt=1..N`（不发请求的 Mock 明确标 `protocol=mock`）。每个 attempt 先追加一条 `pending=true` 的 `aborted` 占位（请求已离开进程、尚无响应），结束再追加同 `(call_id, attempt)` 的最终记录；读取方以最后一条为准，因此进程被杀时占位即「未完成/中断」证据，不补造响应。字段：`call_id`、`attempt`、`owner_task_id`、`source`、`round`、`step`、`model`、`protocol`、`started_at`、`ended_at`、`status`、`request`、`response`、`error`、`truncated`、`usage`、`pending`。请求副本脱敏且超过 128KiB 时截断并标 `truncated`；响应/错误完整保留；`usage` 只取实际返回，未知即 `null`。SSE 的 `llm_call` 仅含摘要与 `(task_id, call_id)` 指针。写入复用 `TraceRecorder` 的同一打开文件句柄（`log_event`），任务关闭/删除后的晚到写入返回失败且不重建文件。

`GET /api/tasks/{id}/events` 推送 `event: <type>\ndata: <json>\n\n`：

| event 类型 | data 字段 | 含义 |
|------------|-----------|------|
| `task_created` | `{task_id, title, status}` | 任务已创建 |
| `step_start` | `{index, round, thought, model, model_profile}` | 一次 `agent` 调用（步）开始；一轮可含多步（工具往返），两种模式同形。`round` 是该步所属的 1 起对话轮次（#265，与 `StepRecord.round` 同源）；`model` / `model_profile` 是本次调用用的模型名与配置 id（M1 / ADR 0010） |
| `tool_call` | `ToolCallRecord` | 即将/正在调用工具 |
| `tool_result` | `ToolCallRecord`（含 `output/status`） | 工具返回 |
| `final_answer` | `{answer:str, reasoning?:str}` | 本轮的文字回复（不是终态；下一轮会覆盖）。`reasoning` 为 D-38 可选字段：仅思考模型有，已脱敏 + ≤8000 字符；无 reasoning 时字段省略，前端不出空块；**不新增事件类型**（`check:sse` 词汇表不变） |
| `task_failed` | `{task_id, error}` | 失败 |
| `task_interrupted` | `{task_id, status, stop_reason?: "round_end" \| "user_stop" \| "step_budget", limit?: int}` | 停下：状态仍是 `INTERRUPTED`；`stop_reason` 区分正常轮末 / 用户停止 / 步数耗尽，`limit` 仅 `step_budget` 出现。旧事件没有这两个字段，按"原因未知"兼容；SSE 只更新任务级 `Task.stop_reason`，不反写 `Task.conversation` 的逐轮 `ChatTurn.stop_reason`（逐轮字段以 REST 快照为准，#395）。界面历史轮按逐轮字段；最新轮在 `FAILED` 时为空，`INTERRUPTED` 时优先取非空 `Task.stop_reason`、任务级为空才回落逐轮字段（其余状态按逐轮字段）（ADR 0008 决策 5 2026-12-03 补记；#395） |
| `task_resumed` | `{task_id, status}` | 从检查点续跑 / 新消息续跑启动（P3；#139 起多轮对话共用） |
| `tool_result_evicted` | `{tool_call_id, tool_name, original_chars, step_index}` | 旧的大段 tool 结果被换成占位（T1.4，全文留 trace） |
| `context_compressed` | `{step_index, dropped, band_evicted, converged, context_tokens, strategy, budget, budget_source, context_window?, model, model_profile}` | 上下文压缩发生。#49 起含带内挤压：`band_evicted` = 保护带里被挤成便签的条数；`converged` = 结果是否已进预算，`false` = 角色闸门下够不到、已如实停手不空转；`strategy=summarize` 时同样可非 0，`dropped=0` 时也可非 0（#85：摘要与截断共享带内挤压）。#362b 起 `budget` = 本轮生效预算整数，`budget_source` 与 GET 共用 `file/env/model/default` 枚举；#362c 起自动推导可发 `model`，窗口已知时附 `context_window`（用于「可能超过安全预算」提示）。旧事件缺 `budget` / `budget_source` / `context_window` 时界面只显示压缩后估算并正常回退。 |
| `subtask_start` | `{subtask_id, name, status, parent_task_id}` | 子任务已派生（#70 裁定 A 恢复；只发在父频道） |
| `subtask_result` | `{subtask_id, name, status, summary, artifacts}` | 子任务 `completed` 的折叠回传（#70 裁定 A；父频道）。`artifacts` 是现役字段 |
| `subtask_failed` | `{subtask_id, name, error}` | 子任务超时 / worker 崩溃 / 折回 `failed`（#70 裁定 A；父频道，与一条失败的 `tool_result` 并存、父任务不死） |
| `llm_call` | `{call_id, status, summary, task_id, attempts, round, step, plan_version}` | 模型调用的**轻量摘要**（#333 S7）：只用于时间线关联；完整脱敏请求/响应/错误按 attempt 写在同任务 trace 的 `llm_call` 记录里，不经此频道。`status` = `ok` / `error` / `aborted`。修订字段随全部事件统一发布（见下段）。 |
| `heartbeat` | `{}` | 保活（每 15s） |

**事件修订元数据（#334 S8）**：运行期事件带显式修订，Web 合并据此判新旧，**不再用步骤数组长度当版本号**。`task_created` / `task_resumed` / `task_interrupted` / `task_failed` 带 `round` 与 `plan_version`；发布时知道步号的任务级事件（如运行中 `stop()`、终态收尾）也带 `step`。`task_interrupted` 的 `stop_reason` / `limit` 是**载荷**而不是修订字段：旧事件缺省按"原因未知 / 无 limit"处理，不会因缺省被判旧。`step_start` / `tool_call` / `tool_result` / `context_compressed` / `tool_result_evicted` / `final_answer` / `llm_call` 都带 `step`（累计步号）。`round` 与 `StepRecord.round` 同源（#265）；`plan_version` 是该事件产生时的计划版本。缺失这些字段的旧 trace 行 / 旧事件按 S8 之前的规则处理（同轮终态守卫、调用归属），不会因缺省被判旧。`subtask_*` 只动子任务条，不带修订。

### 3.5 错误口径与响应信封

- 成功响应统一 `{code, data, message}`；`/events`、`/trace` 默认 NDJSON、`/files/download` 例外。HTTP 错误使用 FastAPI `detail`，敏感细节只进服务端日志。
- 工具失败在事件面 `tool_result.error` 与模型面 `role:"tool"` 各回一次；规则拒绝走 `{block, reason}` + `skipped`；死进程收尾也记 `skipped`，续跑时补对话回答。
- 工具只执行一次，无自动重试 / 熔断；任务级异常由 `TaskManager` 收为 `FAILED`。终态发布与落盘顺序见 `task_manager.py`。

## 4. 运行时流程

### 4.1 一轮

`TaskManager` 用 `thread_id = task_id` invoke 图；`agent` 组装 prompt / 工具 / 计划并调模型，`tool` 执行后回到 `agent`，无工具调用或停止 / 预算耗尽则 `finish`。一轮 = 一次 invoke，一步 = 一次 `agent` 调用；`round_steps` 按轮计预算。权威：`task_manager.py`、`nodes.py`、`graph.py`。

### 4.2 停下 / 续说 / 续跑

停止信号以 `TaskManager._stop_flags` 为权威；停下后带新消息沿同一 checkpoint 续说，无新消息则 resume。启动对账把 `RUNNING` / `PENDING` 孤儿转为 `INTERRUPTED`，并统一收尾在途步骤 / 工具调用；旧记录只收尾步骤，不重写任务状态。

checkpoint 用 `SqliteSaver` + `durability="sync"`，格式戳 v2；v1 旧库拒绝挂载，见 `docs/migration-langgraph-1x.md` §2.4。测试：`backend/tests/test_resume.py`、`test_orphan_reconcile.py`、`conftest.py::assert_no_in_flight`。

### 4.3 模式与计划文件

模式是任务上的黏性开关，默认 `build`；`plan` 用只读 `explore` 档与计划 prompt，`build` 用全部已挂载工具并以一条对话消息供给计划。

计划唯一来源是 `<任务目录>/.qianfan/plans/<task_id>.md`；停下时可整份编辑，下一条消息按当前文件执行。版本 / hash 与轮首、压缩后的核对见 `plan_file.py`、`nodes.py`；前端「按计划执行」只是切模式 + 发固定消息。

### 4.4 上下文供给链

**两层 AGENTS.md 注入只读 home 层与任务目录**，不读盘根 / 中间层 / 子目录；实现 `backend/core/agent/inject.py`。技能目录见 `backend/core/agent/inject.py`，显式技能注入见 `backend/core/agent/skill_injection.py`。

上下文处理顺序固定为**先驱逐、后压缩**：大工具结果先换占位，再按轮首冻结预算截断或摘要。预算来源与冻结见 `runtime_settings.py`，事件与估算见 `nodes.py` / `context.py`；显式 override 不静默 clamp。

### 4.5 工具执行与危险动作

工具面由 `capability_packages.py` 声明，`task_manager.py` 按预设 / overrides 装配；`data/plugins.json` 重启生效，MCP 动态工具显式追加。

危险动作由设置规则表 + `agent` 中一个钩子处理：命中即不执行，回 `{block, reason}`，记录 `skipped`；**不弹框、不进图重入、不改参数、不 terminate，默认空表不拦**。见 `policy.py`、`nodes.py::_handle_tool_calls` 与 [`docs/security.md`](security.md) §5。

### 4.6 子任务

单入口 `spawn_subagent`，`explore` / `execute` 两档只能收窄父任务；独立 `thread_id`、继承工作区，父频道只收 `subtask_*`。实际面 = 固定档 ∩ 已启用包 ∩ 父任务工具。见 `backend/core/agent/subagent.py` 与 `test_subagent.py`。

### 4.7 事件与可观测

`EventBus` → SSE → 前端 reducer；`TraceRecorder` 订阅同一事件流写 JSONL。`trace_end` 只进文件；模型调用完整记录进 trace，SSE 只发摘要。事件契约见 §3.4，回放 / 导出与清理见 `trace.py`、`persistence.py`。

### 4.8 工作区与文件接口

`Task.workspace` 是规范化后的任务目录；文件工具与文件 API 限定其中，`shell` 不受围栏。文件列表按 `.gitignore` 类规则做可见性过滤，不是安全边界；有界枚举只限制返回条数，不改变全量排序。见 `backend/core/workspace_files.py` 与 `api/routes.py`。

## 5. 跨文件共享约定

与 [`AGENTS.md`](../AGENTS.md)「跨任务安全边界」同源；这里只留架构指针：配置读 `backend/config.py` / `.env.example`，模型读 `model_store.py`，工具面读 `capability_packages.py`，事件读 §3.4，失败读 §3.5，路径边界读 `workspace_files.py` / `sandbox.py`。冲突时以 AGENTS.md 硬规则为准。

## 6. 依赖与运行形态

### 6.1 依赖

依赖版本区间以 [`requirements.txt`](../requirements.txt) 与 [`requirements-dev.txt`](../requirements-dev.txt) 为准；`requirements*.txt` 注释保持 ASCII-only，避免 Windows cp936 解码失败。抬版政策见 AGENTS.md。

### 6.2 启动形态

`qianfan` 确保共享后台并打开浏览器；`qianfan status` / `stop` 操作锁登记的实例；`qianfan serve` 是前台入口；`qianfan repl` 复用后台；`python start.py` 是互斥的开发后台。启动守卫、优雅停止、host 校验与 `NO_PROXY` 规范化见 `backend/cli.py`、`serve.py`、`server_lock.py`。

### 6.3 运行态数据布局

- `data/tasks.json`、`data/server.json`、`data/logs/`：任务记录、共享后台锁与日志。
- `data/models.json`、`data/runtime.json`：模型目录与运行时设置；不含 Key。
- `~/.qianfan/credentials.json`：仓库外粘贴 Key。
- `data/traces/`、`data/checkpoints/`、`data/changes/`：trace、checkpoint 与可能含原文的变更 sidecar，均只留本地。
- `<任务目录>/.qianfan/plans/<task_id>.md`：计划唯一来源。

### 6.4 CI 与验证入口

CI job 与本地权威命令见 [`AGENTS.md`](../AGENTS.md)；SSE 守卫为 `npm run check:sse`，文档脚本由 pre-commit / docs workflow 兜底。发布前按 [`docs/manual-verification.md`](manual-verification.md) 跑真模型网页验收。

## 7. 安全边界（这不是安全边界）

完整口径见 [`docs/security.md`](security.md)。保留以下判断：

- 回环、TrustedHost 与 CORS 只减少暴露面，不挡同机进程 / 浏览器请求；默认无登录。
- `shell` 拿运行账号权限，工作目录只是起点；trace 不是防篡改审计日志。
- 子进程环境白名单挡继承、不挡读文件；停止 / 超时不管自行脱离的进程。
- 只有超时与输出截断，没有 CPU / 内存 / 磁盘 / 进程数上限。
- `policy_rules` 空表不拦；它判断工具入参，不理解 shell 内部行为。
- 真隔离需容器 / 虚拟机或专用低权账户。

## 8. 文档与验证入口

日常操作见 [`docs/usage.md`](usage.md)，设计见 [`docs/frontend-design.md`](frontend-design.md)，ADR 状态见 [`docs/agents/domain.md`](agents/domain.md)，验证配方见 [`docs/agents/verification-notes.md`](agents/verification-notes.md)，迁移实测见 [`docs/migration-langgraph-1x.md`](migration-langgraph-1x.md)。
