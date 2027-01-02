# 系统架构：基于 LangGraph 的自主任务 Agent 平台

> 现役架构文档。本文讲「是什么、怎么连」；决策理由在 [`docs/adr/`](adr/)，能力在 [`README.md`](../README.md)，日常操作在 [`docs/usage.md`](usage.md)，硬规则在 [`AGENTS.md`](../AGENTS.md)，安全边界在 [`docs/security.md`](security.md)。
>
> **契约面先读**：事件类型由后端发布点与前端注册表互查（`npm run check:sse` 与 `backend/tests/test_sse_publish_ast.py`），不解析本文档表格；纯文档改动走 `docs.yml`。REST 以 `backend/api/routes.py` 与运行时 `/docs` 为准；拓扑以 `backend/core/agent/graph.py` 为准；数据模型以 `backend/api/schemas.py` 与 `backend/core/agent/state.py` 为准；配置以 `backend/config.py` 与 [`.env.example`](../.env.example) 为准。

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

事件清单与字段以**代码**为权威，不在文档维护事件表副本：
- 事件类型集合由后端真实发布点（`self._publish("x", …)` / `publish(task_id, "x", …)` / `sse_format({"type": "x", …})` 的字符串字面量实参）与前端 `useSSE.ts` 的 `EVENT_TYPES` 直接互查；`SSEventType` 联合 = `EVENT_TYPES` ∪ trace 独有的 `trace_end`；`EVENT_LABELS` 键集 = `EVENT_TYPES`。
- 机械守卫：`npm run check:sse`（前端 job 与 pre-commit）与 `backend/tests/test_sse_publish_ast.py`（AST 枚举后端发布点、直接与前端三处注册表比对）。发布类型必须写**字符串字面量**，变量名传类型不在枚举面内。
- `trace_end` 只写 trace JSONL、不经 EventBus。`llm_call` 同名两类记录：SSE 只发轻量摘要与 `(task_id, call_id)` 指针；完整脱敏请求/响应按 attempt 写同任务 trace（字段见 `backend/core/llm/trace.py`），脱敏只改记录副本、不改真实请求，任务关闭后晚到写入不重建文件。
- 非类型可表达的载荷/合并规则：事件修订元组为 `(round, step, plan_version)`（`subtask_*` 不带修订，只发在父频道）；`task_interrupted.stop_reason/limit` 是可选载荷而非修订字段，SSE 只更新任务级 `Task.stop_reason`、不反写逐轮 `ChatTurn.stop_reason`（优先级规则见 `stopReason.ts` 测试与 `frontend-design.md`）。`GET /api/tasks/{id}/events` 帧格式为 `event: <type>\ndata: <json>\n\n`。

**投递语义**（实现：`backend/services/event_bus.py`、`backend/api/sse.py`）：单发布者内按发布顺序推送，跨发布者不保证顺序；每任务回放 deque 与每连接 `asyncio.Queue` 均有界且共享同一容量常量；订阅与取回放快照同锁保证回放→实时交接不丢不重；积压超窗丢最旧已入队事件并记 WARNING（首丢与关闭汇总各一次，15s 心跳保活），已从队列与缓冲同时逐出的事件按设计不可恢复。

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
