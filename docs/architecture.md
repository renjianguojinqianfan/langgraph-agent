# 系统架构：基于 LangGraph 的自主任务 Agent 平台

> **状态：现役架构文档**（2026-10-23 全量刷新；其后随各片增量更新，最近 2026-11-26 门厅 / 使用手册拆分对账）。旧的 v0.1 原始设计档（2025-08-24）原文保留在 git 历史：`git log --follow docs/architecture.md`。
>
> 本文讲「是什么、怎么连」；**决策理由**在 [`docs/adr/`](adr/)（现役：0001、0002（部分退役）、0008、0009、0010、0011、0012、0013），**能力清单**在 [`README.md`](../README.md)「能力」，**日常操作**在 [`docs/usage.md`](usage.md)，**跨任务硬规则**在 [`AGENTS.md`](../AGENTS.md)「跨任务安全边界」，**发布前验收**在 [`docs/manual-verification.md`](manual-verification.md)，**安全边界与暴露面**在 [`docs/security.md`](security.md)。
>
> **契约面有三处机械守卫，改之前先读**：
> - **§3.4 事件表**被 `npm run check:sse`（`frontend/scripts/check-sse-event-registry.mjs`）与 `backend/tests/test_sse_publish_ast.py` 双向解析；`docs/architecture.md` 是 CI `paths` 白名单的**唯一 docs 例外**：改它触发全套 CI（见 [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)）。
> - **§3.3 REST** 以 [`backend/api/routes.py`](../backend/api/routes.py) + 运行时 Swagger 为准；本节是人的可读契约。
> - **拓扑**以 [`backend/core/agent/graph.py`](../backend/core/agent/graph.py) 为准；**数据模型**以 [`backend/api/schemas.py`](../backend/api/schemas.py) 为准；**配置键**以 [`backend/config.py`](../backend/config.py) + [`.env.example`](../.env.example) 为准。
>
> 证据锚：`master` = `e57ab80`（2026-11-10）。文中 `file:line` 为撰写时快照；代码演进后以符号名 / 文件为准，行号仅供参考。

---

## 1. 定位与技术栈

自然语言任务 → **一条 loop、计划 / 执行两模式** → 工具调用 → 停下时人看工作区里的文件。重点在运行时（多轮续说、checkpoint、模式切换、危险动作拦截、工具生态、可观测性），不是一个 demo 界面。产品形态由 ADR 0010 补充：**启动目录即工作区、一台机器共用一个后台、多套模型配置**。

| 层 | 选型 | 说明 |
|---|---|---|
| 编排 | **LangGraph 1.2.x（StateGraph）** | 唯一一张图：`agent` / `tool` / `finish`；checkpointer 落 sqlite；1.x 迁移实测见 [`migration-langgraph-1x.md`](migration-langgraph-1x.md) |
| 后端 | Python 3.14 · FastAPI · pydantic-settings | 离线测试零网络零 Key（MockLLM）；类型/质量门禁见 `pyproject.toml` |
| 前端 | React 18 · Vite 8 · TypeScript · Tailwind 4 · zustand | 单页应用，`frontend/dist` 由后端同源托管（`qianfan` 命令） |
| 存储 | sqlite（checkpoint）+ JSON（任务/模型档案）+ JSONL（trace） | `data/` 为运行态、不入库；Key 在仓库外（`~/.qianfan/credentials.json` 或环境变量） |
| 通信 | REST + **SSE**（单向事件流） | SSE 事件词汇表是本仓最强的机械契约（§3.4） |

**运行形态**：本机单用户、**一个共享后台进程**。默认只绑定回环地址；后台由 `qianfan` 以 detach 子进程启动并通过 `data/server.json` 持单实例锁（`qianfan serve` 是同一代码路径的前台入口，供内部 / 调试）；日常入口 `qianfan` 确保服务后打开浏览器，开发入口 `python start.py` 仍用 Vite / `--reload`，**终端入口** `qianfan repl` 只是同一后台的薄客户端（[`backend/repl.py`](../backend/repl.py) + [`backend/api_client.py`](../backend/api_client.py)：只走 REST/SSE，不建运行时、不持锁，退出只断连）。启动期三道守卫（#259）：**单后台**（`server.json` + `QIANFAN_INSTANCE` 认自己；`--reload` 下锁保持 supervisor pid；pid 活但 `/health` 未就绪视为「启动中」而非空闲；**无实例标识的手动 uvicorn 一律拒绝**）、**回环 host**（非 `127.0.0.1` / `localhost` / `::1` 直接拒绝；`::1` 的健康探针与 `TrustedHost` 用方括号形态）、**Key 姿态**（仅当默认模型与全部条目都没有可用 Key 时告警一次，指向设置页 / 环境变量）。

---

## 2. 目录结构与运行时组件

```text
backend/
├── config.py            Settings（pydantic-settings；.env / 环境变量）
├── main.py              FastAPI app：/health、/api 路由挂载、静态前端（StaticFiles）、Host 检查、CORS
├── runtime.py           进程运行时组装（EventBus / Persistence / TaskManager；web lifespan / serve 共用）
├── cli.py               qianfan 入口：确保共享后台（detach）、自动开浏览器、status / stop / serve / repl
├── serve.py             uvicorn 前台 / detached 服务入口（同一代码路径；安装停止端点）
├── api_client.py        REST/SSE 薄客户端（统一信封 / 状态码 / SSE 帧；终端唯一传输面）
├── repl.py              qianfan repl：共享后台的终端会话（事件入队→主线程渲染；不持锁）
├── server_lock.py       单实例锁与启动守卫（一台机器只允许一个后台；claim / update_lock_pid / probe）
├── api/
│   ├── routes.py        REST 路由（§3.3）；统一 {code,data,message} 信封
│   ├── schemas.py       Pydantic 模型：API 与持久化的单一来源（§3.1）
│   ├── sse.py           SSE 流组装（15s heartbeat）
├── core/
│   ├── agent/           graph.py 拓扑 · nodes.py 三节点 · state.py AgentState
│   │                    prompts.py 两套 system · context.py 压缩/驱逐 · inject.py 两层注入
│   │                    policy.py 危险动作钩子 · subagent.py 子任务运行时
│   ├── llm/             client.py（LLMClient 抽象 + MockLLMClient）· protocols.py 协议词汇
│   │                    factory.py 单一分派 · openai_compat.py · anthropic_native.py
│   ├── tools/           base.py 契约 · registry.py @register · file_io.py（read/write/edit/ls/glob/grep）
│   │                    shell.py · web_search.py · skill_tool.py · subagent_tool.py · mcp_tool.py
│   ├── mcp/             MCP 客户端（stdio 现役；http 预留）
│   ├── workspace_files.py  工作区文件可见性过滤与有界枚举（W3 / #336）
│   └── capability_packages.py 能力包 / 预设静态声明与真关装配清单（#67 P4；ADR 0012）
├── services/            task_manager.py 生命周期/worker/续说/续跑/事件 · event_bus.py
│                        persistence.py tasks.json · plan_file.py 计划文件 · trace.py JSONL trace
│                        model_store.py Provider/模型目录与凭据 · auth.py token 签发/校验
│                        plugins_store.py data/plugins.json 读/写（atomic）与生效解析
│                        runtime_settings.py data/runtime.json 读/写（atomic）与 max_steps / 上下文预算生效解析（#364b / #362b）
│                        server_control.py 共享后台优雅停止（拒新运行→停任务→等 worker→释放锁）
└── utils/               logging.py · sandbox.py（shell 进程组/超时）· winjob.py（Windows Job Object）

frontend/src/
├── pages/               TaskView · LoginPage
├── components/          TaskPanel · AuthGuard · ReauthAction · TraceTab
│   ├── center/          TaskHeader · Composer · Conversation · TurnProcess · UserBubble
│   │                    DisclosureHead · CompressMarker · StepRow · ToolRow · AnswerSheet
│   │                    FailureBlock · PlanAnchor · SubagentStrip · SubagentPlate
│   ├── rail/            TaskRail · RailSearch · TaskRow · RailFooter · WorkspaceDialog · group.ts
│   ├── dash/            DashTabs · FilePane · FilePreviewTab · FileDownloadLink · PlanPane · EventPane · TraceFace
│   │                    fileGroup.ts · planToc.ts
│   ├── settings/        SettingsDialog · ProviderCard · ProviderDialog · ModelParamsForm · CapabilitiesSection · RuntimeSection · FormField
│   └── ui/              Button · Icon · Status · Segmented · Tabs
├── store/               taskStore · reduceTask · modelStore · pluginsStore · runtimeSettingsStore · authStore
├── hooks/               useSSE.ts EventSource 订阅表 EVENT_TYPES（§3.4 的四处之一）· useMediaQuery.ts 断点
│                        useComposerSend · useComposerControls · useDrawerFocus
├── lib/                 format · taskState · rounds · markers · markdown · keys · cx · eventLabels · dashTabs
│                        breakpoints · drawer · focus · inertLedger · longContent · toolInput · composerState · copy
│                        failureStates · eventLedger · modelCatalog · modelParams · planVersion · plugins · reasoning
│                        requestGate · requestPlan · stepSummary · workspaces
├── api/client.ts        后端调用
└── types/index.ts       与 schemas.py 字段对齐；SSEventType 联合

docs/                    adr/ · specs/（冻结归档）· agents/（agent 规则）· archive/（历史）· 本文件
scripts/                 check_doc_links.py 等
data/（运行态，不入库）   tasks.json · models.json · runtime.json · traces/<task_id>.jsonl · checkpoints/checkpoints.sqlite · changes/<task_id>/<round>/ · logs/
```

| 运行时组件 | 职责 | 权威位置 |
|---|---|---|
| `TaskManager` | 任务生命周期：创建 / worker 执行 / 停止 / 续说 / 续跑 / 崩溃对账 / 事件发布；权威停止信号 `_stop_flags` | [`backend/services/task_manager.py`](../backend/services/task_manager.py) |
| `EventBus` | 进程内 SSE 事件广播；前端按 task 订阅 | [`backend/services/event_bus.py`](../backend/services/event_bus.py) |
| `Persistence` | `tasks.json` 原子落盘 + 损坏备份；API 与磁盘的唯一桥；启动对账与终态收尾共用候选批（一次 dump，失败不落地，#337） | [`backend/services/persistence.py`](../backend/services/persistence.py) |
| checkpointer | `SqliteSaver`，`thread_id == task_id`；`durability="sync"`；格式戳 v2，v1 旧库启动时拒绝挂载 | [`backend/services/task_manager.py`](../backend/services/task_manager.py) |
| `plan_file` | 计划文件唯一来源在任务目录 `.qianfan/plans/<task_id>.md`；版本与 hash | [`backend/services/plan_file.py`](../backend/services/plan_file.py) |
| `TraceRecorder` | 订阅事件直写 JSONL（含唯一只进文件的 `trace_end`）；前端回放/导出 | [`backend/services/trace.py`](../backend/services/trace.py) |
| `ModelStore` | `data/models.json` v2：Provider（地址 / 协议 / Key 环境变量名）+ 模型目录（不含 Key）；v1 文件首次加载迁移并备份 `models.json.bak-v1`。粘贴的 Key 在 `~/.qianfan/credentials.json`（按 Provider id 取） | [`backend/services/model_store.py`](../backend/services/model_store.py) |
| `DangerPolicy` | 设置里的 `policy_rules` 规则表 + `agent` 里一个钩子；命中当场拒 | [`backend/core/agent/policy.py`](../backend/core/agent/policy.py) |

---

## 3. 数据结构与接口契约

### 3.1 数据模型（API / 持久化的单一来源）

全部定义在 [`backend/api/schemas.py`](../backend/api/schemas.py)；前端 [`frontend/src/types/index.ts`](../frontend/src/types/index.ts) 字段同名对齐。

| 模型 | 字段要点 |
|---|---|
| `TaskStatus` | **四值**：`PENDING`（创建到 worker 抢到之间的瞬间）/ `RUNNING` / `INTERRUPTED`（停下，等你说话）/ `FAILED`。**没有 `COMPLETED`**（ADR 0008 决策 5）；带 `COMPLETED` 的旧记录不做状态映射，按旧格式拒绝加载（ADR 0013 决策 1） |
| `TaskMode` | `plan` \| `build`（黏性任务开关，默认 `build`） |
| `ToolCallRecord` | `id` / `tool_name` / `input`（**只存对象**：Provider 适配器在写面把非对象 JSON 折成 `{}`；读面不再包 `{"value": ...}`，非对象输入属旧格式、拒绝加载，ADR 0013 决策 1）/ `output` / `status`（`pending \| success \| failed \| skipped`）/ `error` |
| `StepRecord` | `index` / `round`（**必填**，1 起的对话轮次；缺省或 `0` 属 #265 前的旧记录，拒绝加载）/ `thought` / `reasoning`（D-38：脱敏 + 单步 ≤8000 字符后落库；原始 trace 只留在 checkpoint 的 `messages` 里供下一轮协议回传）/ `tool_calls[]` / `status`（`pending \| running \| done \| failed`） |
| `SubTask` | `subtask_id` / `name` / `status`（`pending \| running \| completed \| failed`）/ `summary` / `artifacts[]` / `error`。`artifacts` 是**现役字段**（子任务回传用，父任务无产物账本） |
| `ChatTurn` | `role`（user \| assistant）/ `content` / `skills`（#404：该轮显式选择的技能名，默认 `[]`，不存注入正文）/ `stop_reason`（#395 逐轮停因：`round_end` / `user_stop` / `step_budget`，空串 = 旧记录 / FAILED / 非收尾轮 / 续跑认领清空后本轮尚未收尾写入（含被 `stop()` 抢先早退或被启动对账收尾的孤儿轮）；轮首 user turn 锚定轮级值，收尾 assistant turn 写入时同值）；只存人读的对话，工具流量在 `Task.steps` |
| `Task` | `id` / `title` / `user_input` / `workspace`（**必填**，绝对路径，规范化后比较；旧记录不回填 `data/artifacts`）/ `model`（档案 id，空 = 全局默认）/ `status` / `mode` / `steps[]` / `plan_version` / `plan_hash` / `conversation[]`（**必填**，从用户第一轮开始；旧记录的"读取时重建"删除）/ `final_answer` / `stop_reason`（最近一次停下原因：`round_end` / `user_stop` / `step_budget`；空串 = 旧记录或未知）/ `error` / `created_at` / `updated_at` / `subtasks[]` |
| `McpServerInfo` | `name` / `transport` / `status` / `tools_count` / `error` |
| `ApiResponse` | 统一信封 `{code, data, message}`（例外见 §3.5） |

请求体模型同文件：`CreateTaskRequest`（`title?` / `input` / `mode?` / `workspace?` / `model?`）、`SendMessageRequest`、`UpdateModeRequest`、`UpdatePlanRequest`、`TaskModelRequest`、`ModelCreate/Update/KeyRequest`、`AuthTokenRequest`。

### 3.2 AgentState 与图拓扑

**拓扑**（来源：`backend/core/agent/graph.py`；主任务与子任务同一张图）：

```text
START → agent ──有 tool call──→ tool ──→ agent
          └── 停下/出错/本轮最后一次调用没有 tool call ──→ finish → END
```

- 只有**一个 LLM 节点** `agent`；模式不是第二个节点，只决定该节点用哪套 system prompt 与哪个工具面（ADR 0008 决策 2）。
- 路由是带 `Literal` 注解的具名函数（LangGraph 1.x 用注解声明静态拓扑）：`_after_agent` 走 `finish | tool`；`_after_tool` 走 `finish | agent`，并在 `round_steps >= max_steps` 时收口。
- **步数预算按轮计**：`round_steps` 只数本轮 `agent` 调用，不封顶任务总寿命（`max_steps` 默认 15）。
- 子任务复用同一拓扑，在独立 `thread_id` 上跑，工作区继承父任务。

**AgentState**（`backend/core/agent/state.py`，TypedDict）分两层：公开/持久化字段（`task_id` / `mode` / `messages` / `plan_text` / `plan_version` / `plan_hash` / `steps` / `status` / `stop_requested`）与循环簿记（`round_no` / `step_index` / `round_steps` / `final_answer` / `stop_reason` / `skill_injections`（#404 轮首技能审计）/ `error` / `compressed` / `context_tokens` / `_last_action` / `_current_tool_calls`）以及子任务字段（`subtasks`）。

**D-39（reasoning 跨模型兼容）**：`state.messages` 里的 assistant 消息可带内部标记 `_reasoning_from = "<provider_id>:<protocol>"`（原始 `reasoning_content` 仍原样保留供下一轮协议回传）。请求构建时 `_build_messages` 在**副本**上删掉该标记，并在「来源 scope ≠ 当前模型 scope」时一并删 `reasoning_content`；同 provider 且同 protocol 保留。该标记永不出现在出站请求 / SSE / trace / `tasks.json`。升级前无标记的旧 checkpoint 消息按原样保留（已知边界，不做一次性迁移）。

**conversation 账本**：`Task.conversation` 是逐轮只增的用户 / 助手文本账本。收尾（`_finalize_terminal` → `_merge_round_turns` → `_stamp_round_stop_reason`）只追加本轮新增的两样东西，即该轮的计划提示与末次回答，不拿 `final["messages"]` 重建：压缩可能已丢掉早期回合，而消息面只保留最新一条计划提示。旧计划提示留在原位（它就是那一轮的回答）；轮次编号按账本里的用户回合数计，压缩因此不会让编号回退。收尾同时写入本轮 `ChatTurn.stop_reason`（#395：轮首 user turn 锚定轮级值，收尾 assistant turn 同值；`FAILED` / 未知为空并清除该轮旧值；更早的轮不改）。续跑认领（`_claim_restored_round`）和 `_execute_round` 异常落 `FAILED` 分支同样清空本轮旧 `stop_reason`，早退（被 `stop()` 抢先）或崩溃不沿用上一轮的 `step_budget`。旧记录缺该字段加载为默认空串、不迁移不改写。REST 快照是逐轮字段的唯一权威，SSE `task_interrupted` 只更新 `Task.stop_reason`（latest-only），不反写会话轮。

**checkpoint 语义**：挂载后每个 superstep 都是一份 state 副本并持久化；`thread_id == task_id`，因此停止/崩溃可续跑，停下后也能沿同一 thread 续说。`stop_requested` 在带 checkpointer 时不可靠（每步是副本），所以 `agent` 节点额外轮询 manager 级的 `_stop_flags`（`task_manager.py`）。

### 3.3 REST 接口定义

**基础路径**：`/api`（`backend/main.py` 用 `include_router(..., prefix="/api")` 挂载）；`/health` 不在前缀下。**内容类型**：`application/json`（例外：`/events` 为 `text/event-stream`，`/trace` 默认 `application/x-ndjson`，`/files/download` 为文件流）。

所有端点除 `POST /api/auth/token` 与 `GET /health`（就绪探针公开）外都挂 `Depends(verify_token)`；`auth_enabled=false` 时它是 no-op。开启时 **REST 只认 `Authorization: Bearer`**；`?token=` 只允许两个浏览器原生 GET：`GET /api/tasks/{id}/events`（EventSource 不能设 header）与 `GET /api/tasks/{id}/files/download`（`<a href>` 导航不能设 header），其余端点带 `?token=` 也 401（#271 D-46）。`TokenIssuer` 构造 fail-closed（空 / 占位即抛），`main` 仅在 `auth_enabled=true` 时构造、关闭置 None，`cli` 入口复用同一启动守卫（D-45）；`backend.main` import 时给 `uvicorn.access` 装幂等 filter，query 的 `token=...` 输出为 `token=***`（D-47）。

| 方法 | 路径 | 说明 | 请求体 / 参数 | 响应 `data` |
|---|---|---|---|---|
| GET | `/health` | 健康检查（无 `/api` 前缀） | — | 服务状态 |
| POST | `/api/server/stop` | 优雅停止共享后台：只接受锁文件登记的 instance；拒绝新运行 → 停止任务 → 等 worker → 落盘 → 请求 uvicorn 退出；锁由 `serve.run` 在 uvicorn 返回后释放（旧进程未放端口前不允许新启动器接管） | `{instance}`（必填） | `{ok, stopped_tasks, workers_joined, shutdown_complete, exit_requested}`；instance 不匹配 / 未登记 / start.py 起的开发后台（无退出钩子）→ 409（不杀进程、不改状态）；worker 未退出 → 504（记录保留、进程继续） |
| POST | `/api/tasks` | 下发新任务（默认 build 模式） | `{title?, input, mode?, workspace?, model?, skills?: string[]}` | `{task_id}`；空 `input` / 未知或已删除技能（选中名无任何可读层）→ 400；单层不可读按缺省跳过，与 `load_skill` 一致 / 落盘失败 → 500（`{detail}`） |
| GET | `/api/tasks` | 历史任务列表 | `?limit=50&dir=current\|<path>\|all` | `{tasks: Task[]}` |
| GET | `/api/workspaces/validate` | 校验并归一化一个工作区目录（#242；只读，不列目录） | `?path=<路径>` | `{path}`；空 / 不存在 / 非目录 / 非本地路径 → 400 |
| GET | `/api/skills` | 技能目录（#345；只读，复用 home / workspace 两层发现，不返回文件系统路径；同名技能两层各一行，由前端按 name 合并） | `?task_id=<id>` 或 `?workspace=<路径>`（都缺省 = 后台启动目录；同时给出时 `task_id` 优先） | `{enabled, skills:[{name,description,layer}]}`；`skills` 能力包关闭 → `enabled:false` 且 `skills:[]`；空技能目录 → `enabled:true, skills:[]`；未知任务 → 404 / 非法或不存在工作区 → 400 / 未认证 → 401 |
| DELETE | `/api/tasks` | 删除某目录下全部任务历史（#241；`dir` 必填，不提供「全部」） | `?dir=<路径>` | `{deleted}`；400 / 任一运行中 → 409（不删）/ 落盘失败 → 500（整批回滚） |
| DELETE | `/api/tasks/{id}` | 删除任务历史：记录 + checkpoint + trace + 本轮变更 sidecar（不改磁盘文件；任务名下后台进程一并终止，#241） | — | `{ok, cleanup:{checkpoint,trace,changes}}`；404 / 运行中 → 409 / 落盘失败 → 500（不清理） |
| GET | `/api/tasks/{id}` | 任务完整状态 | — | `Task`；不存在 → 404 |
| POST | `/api/tasks/{id}/stop` | 停止任务 | — | `{ok, status}`；落盘失败 → 500（`{detail}`） |
| POST | `/api/tasks/{id}/resume` | 从最近 checkpoint 续跑（无新消息路径） | — | `TaskManager.resume` 结果；不能续 → 409 / 落盘失败 → 500（`{detail}`） |
| PUT | `/api/tasks/{id}/model` | 换任务模型（下一条消息生效） | `{model}`（模型条目 id）或 `{provider, model}`（目录外模型自动建 `source: manual` 条目） | `{ok, model, task}`；未知条目 → 409 / 未知 Provider → 404 / 缺·空 `model` → 422（请求体校验）/ 落盘失败 → 500（`{detail}`） |
| PUT | `/api/tasks/{id}/mode` | 切计划/执行模式（黏性，下一轮生效） | `{mode}` | `TaskManager.set_mode` 结果；不能切 → 409 / 落盘失败 → 500（`{detail}`） |
| POST | `/api/tasks/{id}/messages` | 停下 / 失败后续说（同一 thread，多轮对话入口；需 checkpoint） | `{input, skills?: string[]}` | `TaskManager.send_message` 结果；未知或已删除技能（选中名无任何可读层）→ 400；单层不可读按缺省跳过，与 `load_skill` 一致 / 不能续 → 409 / 落盘失败 → 500（`{detail}`） |
| GET | `/api/tasks/{id}/plan` | 计划文件原文与版本 | — | `{text, version}`；任务不存在 → 404；计划文件读失败 → 409（detail 通用文案，全因只进服务端日志）。IO / 锁（`PlanIOError`，瞬时）在 worker 种子与轮内刷新处**容忍**：保住本轮计划 + warn，请求路径预检仍 409 可重试；内容损坏（`PlanError`，非 UTF-8）**严格**：轮判 FAILED |
| PUT | `/api/tasks/{id}/plan` | 写回计划文件（仅停下 / 失败时） | `{text}` | `{ok, version}`；其他状态 → 409 / 落盘失败 → 500（`{detail}`） |
| GET | `/api/tasks/{id}/events` | **SSE 流式事件**（§3.4）；auth 开启时可用 `?token=`（浏览器例外端点） | — | `text/event-stream` |
| GET | `/api/tasks/{id}/trace` | 持久化 trace | `?format=ndjson\|json`；可选 `type=<逗号分隔>` / `call_id` / `offset` / `limit`（#333 S7 读取参数，#334 S8 Web 模型调用列表/详情使用；任一过滤参数切换到有界解析并按匹配记录分页，默认行为不变，完整导出仍走无参默认） | **默认 raw 分支**（无过滤参数）：**stat 时前缀快照**流式返回（`StreamingResponse`，64KiB 分块、chunked 不声明长度）：任务跑着时 trace 仍在增长，流只发响应开始 `stat` 看到的那个 size 的字节，**无大小上限**、服务端零缓冲；文件被替换 / 截断则提前收尾，增长与缩短两个方向都不违约（语义 = 「raw = 请求时刻的前缀快照」，不是「当前整个文件」）；畸形行原样带出（回放面按设计跳过、导出身份依赖字节）；**`format=json` 与过滤参数分支**：`?format=json` 走信封 `{data:[Event...]}` 并**逐行校验**（每行须为 JSON 对象且含 string `type` / object `data` / numeric `ts`；按 `\n` 切分）；**任一过滤参数**也走同一有界解析分支（cap+1 字节，按匹配记录分页），只是表示形式仍为 NDJSON；**错误码**（413 / 422 属于有界解析分支，即 `format=json` 或带过滤参数）：超 `TRACE_MAX_BYTES`（8 MiB）→ 413（`detail` 明示去掉查询参数的无过滤 raw NDJSON 无上限）；畸形行 → 422（`detail` 带行号）；非 UTF-8 → 422（文件级解码失败，无行号可给）；**探测时**读取失败（锁 / 权限）→ 500 通用 detail，全因只进服务端日志；非法 `task_id` → 400（触碰文件系统之前），trace 关闭（`trace_enabled=false`）/ 任务不存在 / 无 trace → 404；**探测竞态与过滤参数计法**：raw 在探测**之后**失败（文件于探测与出流之间被删 / 被锁）= 响应中断、客户端拿到坏 body（服务端有日志），**不是**干净的 500：探测只缩窄窗口、不消除竞态；过滤参数 `offset` / `limit` 按**匹配记录**计，非法类型 token、空 token、负 offset / limit → 422 |
| GET | `/api/tasks/{id}/files` | 工作区文件列表（可见性过滤，最多 2000 条；有界枚举，限额不改变排序） | — | `{files:[{path,size}], truncated}`；工作区不存在 → 409 |
| GET | `/api/tasks/{id}/files/preview` | 预览工作区文本文件（最多返回前 200 KB，`truncated` 标记） | `?path=<相对路径>` | `{path,content,size,truncated}`；二进制 → 415；越界 → 400；文件不存在 → 404；工作区不存在 → 409。404 的 `detail` 是 `task not found` 或 `file not found`，前端据此区分任务与文件消失（`frontend/src/lib/preview.ts`） |
| GET | `/api/tasks/{id}/files/download` | 流式下载工作区文件；auth 开启时可用 `?token=`（`<a href>` 例外端点） | `?path=<相对路径>` | 文件流（media_type 按扩展名推断，回退 `application/octet-stream`） |
| GET | `/api/tasks/{id}/changes` | 某轮 `write`/`edit`/`shell` 捕获净变更列表（只读；sidecar 在 `CHANGES_DIR`，不返回绝对路径；不是完整工作区 diff，捕获规则见 spec §5.1） | `?round=N`（1-based） | `{round,total,truncated,added,deleted,files:[{index,path,display,status,added,deleted,binary,oversized}]}`；无变更 → 200 空；round 缺失 / 非整数 / <1 → 400；任务不存在 → 404。`deleted` 由 shell 删除或轮末已捕获路径缺失产生；当前文件工具本身不删除 |
| GET | `/api/tasks/{id}/changes/{round}/{index}` | 单个变更文件的 unified diff（只读）；`binary`/`oversized` 带标记且 `hunks:[]`，`coarse` 表示 diff 超时后的整段替换 | — | `{path,status,added,deleted,binary,oversized,coarse,truncated,hunks:[{oldStart,oldLines,newStart,newLines,lines}]}`；index 不存在 → 404；round/index 非整数或 round<1 → 400；任务不存在 → 404 |
| POST | `/api/models/{id}/default` | 设为全局默认模型条目 | — | `{ok, default}`；404 |
| POST | `/api/models/{id}/test` | 测试该条目所属 Provider + 模型连通性 | — | 测试结果；404 |
| GET | `/api/providers` | Provider 卡片列表 + 全局默认模型条目 id | — | `{providers: [...], default}`；只回 `key_set` / `key_source` |
| POST | `/api/providers/discover` | 未保存 Provider 的草稿发现（**不落库**；anthropic → 400；表单 Key 优先，留空回退环境变量） | `{protocol?, base_url, api_key_env?, key?}` | `{models: [{model, name}]}`；400（校验、超时、大小上限、认证、重定向、格式；错误文本不含 Key） |
| POST | `/api/providers` | 新建 Provider（**id 必填**且须匹配 `^[a-z][a-z0-9_-]*$`；`key` 只写；可选 `models` 与 Provider 原子创建） | `{id, name?, protocol?, base_url, api_key_env?, key?, temperature?, max_tokens?, thinking?, reasoning_effort?, models?: [{model, name?, temperature?, max_tokens?, thinking?, reasoning_effort?, context_window?}]}` | public provider（含 D-36 默认值；`models` 任一条失败整体回滚）；重复 id / 非法协议或参数 → 400 |
| PUT | `/api/providers/{id}` | 编辑 Provider（id 不可改；`key` 只写，传 `""` 清空） | `{name?, protocol?, base_url?, api_key_env?, key?, temperature?, max_tokens?, thinking?, reasoning_effort?}` | public provider；404/400（含未知协议 / 不可运行组合）；写 Key 失败 → 409。**null 语义**：`protocol` / `key` 传 null = 忽略；D-36 参数传 null = 清空（省略 = 不改） |
| DELETE | `/api/providers/{id}` | 删除 Provider 及其模型条目（撤销 Key；最后一个模型拒绝） | — | `{ok}`；404 / 409 |
| GET | `/api/providers/{id}/models` | 该 Provider 的模型目录（条目含可选 `context_window`） | — | `{models: [...], default}`；404 |
| POST | `/api/providers/{id}/models` | 手动添加模型条目（`source: manual`） | `{model, name?, temperature?, max_tokens?, thinking?, reasoning_effort?, context_window?}` | 条目；重名 / 空 model / 非法参数 → 400；404 |
| PUT | `/api/providers/{id}/models/{model_id}` | 编辑模型条目（D-36 参数覆盖 + 可选窗口） | `{model?, name?, temperature?, max_tokens?, thinking?, reasoning_effort?, context_window?}` | 条目；404 / 400。**null 语义**：D-36 参数传 null = 清空回落到 Provider；`context_window` 传 null = 未知；`model` / `name` 传 null = 不改 |
| DELETE | `/api/providers/{id}/models/{model_id}` | 删除模型条目（默认自动改指活条目） | — | `{ok}`；404 / 最后一个模型 → 409 |
| POST | `/api/providers/{id}/models/discover` | 预览上游 `/models` 清单（**不落库**；anthropic → 400） | — | `{models: [{model, name, added}]}`；404 / 400（超时、大小上限、认证、重定向、格式；错误文本不含 Key） |
| POST | `/api/auth/token` | 登录签发（`auth_enabled` 关闭时回 `{ok, note}`） | `{token}` | 关闭：`{ok, note}`；开启：`{token, expires_at, ok}`；错误口令 → 401 |
| GET | `/api/mcp/servers` | MCP 服务器连接状态 | — | `{servers: McpServerInfo[]}`（未启用 → `[]`） |
| GET | `/api/plugins` | 能力包 / 预设：目录 + 已保存文件 + 运行期生效面 | — | `{presets, packages, saved, active, restart_required}`（信封 `data`）；运行中被外部改坏的文件 → 500（detail 含路径与修法） |
| PUT | `/api/plugins` | 保存 preset + overrides 到 `data/plugins.json`（atomic，重启生效） | `{preset, overrides}` | 同 GET 的 `data` 形状；未知 preset / 包 id → 400（不写）；非布尔 override → 422（不写） |
| GET | `/api/runtime-settings` | 全局运行时设置：`max_steps` + 生效上下文预算 / file override / 来源 + 压缩策略 / 来源（#364b / #362b / #362c / #394）；文件缺失 = env / 模型窗口 / 默认，不创建空文件 | — | `{max_steps, source, context_token_budget, context_token_budget_override, context_token_budget_source, context_window?, context_compress_strategy, context_compress_strategy_source}`；`source` ∈ `file` / `env` / `default`，`context_token_budget_source` 为统一枚举 `file` / `env` / `model` / `default`，`context_compress_strategy_source` ∈ `file` / `env` / `default`；`context_window` 仅在默认模型窗口已知时返回（#362c 起生效来源可为 `model`） |
| PUT | `/api/runtime-settings` | 部分更新 `max_steps` / `context_token_budget_override` / `context_compress_strategy` 到 `data/runtime.json`（v3，atomic）；下一轮生效，运行中的轮不变（#364b / #362b / #394） | `{max_steps?, context_token_budget_override?, context_compress_strategy?}`：省略 = 不改；`max_steps` 不可为 null；override 显式 null = 清除；strategy 只能省略、不可为 null，取值 `truncate` / `summarize` | 同 GET；字段类型错 / 全字段都省略 / `max_steps:null` / `max_steps<1` / strategy 非法或 null → 422；override<1 由 store 校验 → 400；写盘失败 → 500（旧文件不变，`detail` 含修法） |

> 契约细节（状态码、字段形状）以 [`backend/api/routes.py`](../backend/api/routes.py) 与运行时 Swagger `/docs` 为准；本表与路由的「方法+路径」由人工维护，无自动守卫：新增/删除端点时**必须**同步本表。

**运行时设置 v3（#364b / #362b / #394）**

- 文件：`data/runtime.json` = `{"schema_version": 3, "max_steps": N, "context_token_budget_override": M | null, "context_compress_strategy": "truncate" | "summarize"}`。`max_steps` 与 `context_compress_strategy` 必填；`context_token_budget_override` 可省略或为 `null`（= 未设置 file override）。新 build **接受 v1、v2 与 v3**：v1（只有 `max_steps`）与 v2（另有 override）加载为无 stored strategy，**读取不写文件**；首次显式保存才写 v3 并保留所有字段。旧 build 遇更高版本按既有严格版本检查 fail-fast，不会读取后写回并剥掉新字段；不承诺旧 build 写入兼容。
- 生效优先级：`max_steps` 为运行时文件 > `Settings.max_steps`（`.env` 显式设置）> 代码默认 15；上下文预算为**文件 override > `.env` 的 `context_token_budget`（显式设置）> 模型窗口 `floor(window × 0.8)` > 默认 32000**（#362c；纯函数 `derive_context_budget`）；压缩策略为**文件 > `.env` 的 `context_compress_strategy`（显式设置且取值合法）> 默认 `truncate`**（#394；`summarize` 模型调用失败或返回空时用占位说明替代摘要，不阻塞本轮、不重试 `truncate`；仅无 LLM 可用时才走 `truncate`）。来源枚举统一为 `file` / `env` / `model` / `default`；策略来源为 `file` / `env` / `default`。GET 的 `context_window` 使用**默认模型**窗口，任务轮使用该任务当轮模型窗口；文件缺失时使用 env / 模型 / 默认，不创建空文件；env 生效时 GET 的 `context_token_budget_override` 仍是 `null`，不把 env 值写成 file override。与 override 不同，`context_compress_strategy` 是 v3 必填字段：无文件或 v1/v2 文件时首次保存任一字段（如只 PUT `max_steps`）会把当前生效策略（含 env / default 取值）写入 v3 文件，策略来源随之由 `env` / `default` 变为 `file`（与 `max_steps` 的必填固化一致）。`context_token_budget` 是校准估算器单位，不是 provider 真实 token 计数。
- 校验：`max_steps` 只接受 `>= 1` 的整数（用户 2026-12-03 拍板**不设额外业务硬顶**、**无无限模式**；**不做任务级 override**）；`context_compress_strategy` 只接受 `truncate` / `summarize`，PUT 可省略但不可为 `null`。PUT 全字段都省略 / 类型错 / `max_steps:null` / `max_steps<1` / strategy 非法或 `null` → 422；override `<1` 由 store 校验 → 400。文件里的坏内容（解析失败 / 版本 > 3 / 字段非法）在启动时可读 fail-fast（带路径与修法），不静默重置或改写；写盘失败 → 500，旧文件不变。
- 原子写：`mkstemp` + `os.replace`（Windows 短暂占用时有限重试）；写失败旧文件不变，缓存只在 replace 成功后更新。保存支持部分更新：省略字段不改，override 显式 `null` 清除，保存一个字段不得丢另一个。
- 生效时间：保存或模型窗口编辑只影响**下一轮**；运行中的轮不改变。轮首 `_build_runtime` 按该任务模型窗口解析一次 effective `max_steps`、`context_budget` 与 `context_compress_strategy`（含来源），并把窗口与策略一起记入该任务的轮首快照；同一轮的主任务 runtime、该轮派发的子代理、确定性收尾文本、`task_interrupted.limit` 与本次 invoke 的 `recursion_limit` 都按这个轮首值工作。`_build_messages` 读 runtime 的 `context_budget`，`nodes` 使用冻结的 `context_compress_strategy`，不再直接读 live `Settings`；`context_compressed` 事件带 `budget`、`budget_source`（与 GET 共用枚举）和窗口已知时的 `context_window`。下一轮 `_build_runtime` 才读取新值；子代理读父任务的轮首快照（预算、窗口与策略），不读 live 值。显式 override 高于 `floor(window × 0.8)` 时**不静默 clamp**：原值生效、source=`file`，设置页与压缩标记提示「可能超过安全预算」。

**模型配置 v2（D-33 / D-34 / D-35 / D-36）**

- 文件：`data/models.json` = `{schema_version: 2, default: <模型条目 id>, providers: [{id, name, protocol, base_url, api_key_env, preset, temperature?, max_tokens?, thinking?, reasoning_effort?}], models: [{id, provider_id, model, name, source, temperature?, max_tokens?, thinking?, reasoning_effort?, context_window?}]}`（`?` = 可选参数，缺省不写；旧文件缺这些键 = None）。Key 不在这里：粘贴的 Key 在 `~/.qianfan/credentials.json`（按 **Provider id** 取），接口只回 `key_set` / `key_source`（pasted / env / none）。
- 旧格式：v1（无 `schema_version` 的扁平 `models` 列表）不再迁移；加载时明确拒绝且原文件字节不变，不生成 `models.json.bak-v1`。坏文件 / 未来 schema 版本仍 quarantine + seed。
- 协议（D-35）：Provider 可存 `openai-compatible` / `anthropic`，两种都可创建 / 编辑 / 被任务使用；未知协议 → 400「不支持的协议」。Anthropic 适配器为 **httpx 非流式 `complete()`**（`backend/core/llm/anthropic_native.py`，经统一工厂 `core/llm/factory.py` 分派）；无 `stream()` 预留接口（#330 已删除，SSE 不受影响）。**Anthropic 路径暂不支持 `thinking` / `reasoning_effort`**（需要保留 thinking 签名，见 ADR 0011）。**写面在 protocol=anthropic 且有效值为开启 / 非空时直接 400**（不可运行组合不落卡），运行期构造客户端再守一层；显式传 `null` 清空后可切换。发现接口对 anthropic 仍返回 400「协议暂不支持发现」（Anthropic 无标准目录端点）。
- 上下文窗口（#376 / 362a → #378 / 362c）：模型条目上的可选 `context_window`（真实窗口 tokens）：留空 / null = 未知，显式值须为正整数（store 校验失败 → 400），更新时省略 = 不改、显式 null = 清除；不支持 Provider 默认 / 自动发现 / 任务级 override。窗口已知且没有文件 override / env 显式值时，362c 按 `floor(window × 0.8)` 推导压缩预算（source=`model`）；窗口很小可能得到低于 32000 的预算（下限 1），不会反向抬高；窗口未知回退 env / 32000。
- 采样参数（D-36）：`temperature` / `max_tokens` / `thinking` / `reasoning_effort` 可挂在 Provider（默认值）与模型条目（覆盖）；`temperature` 缺省 0.2（不再硬编码在调用点），合法范围按协议（openai-compatible 0–2 / anthropic 0–1）；Anthropic 的 `max_tokens` 必填、缺省 4096，OpenAI 兼容路径不设缺省 `max_tokens`；`thinking` / `reasoning_effort` 在 OpenAI 兼容路径经 `extra_body` 透传**已校验值**（`reasoning_effort` 限 low / medium / high）。参数更新支持显式 `null` 清空（省略 = 不改），清空后回落 Provider 默认 / 客户端缺省。
- 发现接口（D-34 / #352）的出站面：两条路径共用同一探测实现：已保存 Provider 的 `POST /api/providers/{id}/models/discover` 用该 Provider 的 `base_url` 与 Key；未保存草稿的 `POST /api/providers/discover` 用请求体里的地址与表单 Key（留空回退环境变量，两者都没有时不发 `Authorization`）。两者都只发一次 `GET <base_url>/models`、拒绝重定向、超时 + 1 MB 响应上限、错误文本脱敏、响应不落库；本机单用户 / 回环部署下不视为新增 SSRF 面（威胁模型见 [`docs/security.md`](security.md) §2）。
- 客户端身份与会话头（#351）：所有模型请求（两种协议 + 模型发现）都发 `User-Agent: qianfan/0.1.0`；base URL host 为 `opencode.ai` / `www.opencode.ai` 且本次调用有 `session_id` 时，再发 `x-opencode-session`（主任务 = task id；子代理 / 压缩摘要 = 父 task id；测试模型 = 临时 id；无 session 或非 OpenCode host 不发）。发现只带 UA、不带会话头。代理 / 自定义网关不会被本应用补这个头，转发时必须保留 UA 与会话头；HTTP 400 `MissingSessionID` 的排查见 [`docs/opencode-go.md`](opencode-go.md)。
- 旧扁平 `/api/models` 投影与 CRUD 已移除（ADR 0013）：设置页 / Composer 只读 `GET /api/providers` + `GET /api/providers/{id}/models`；写路径走 `/api/providers` 系列。仅保留 `POST /api/models/{id}/default` 与 `POST /api/models/{id}/test` 两个条目动作。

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

- **统一信封**：除 `/events`（SSE）、`/trace` 默认 NDJSON、`/files/download`（文件流）三条路径外，成功响应都是 `{code:int, data:any, message:str}`；HTTP 层错误用 FastAPI 的 `detail`（400/401/404/409/413/415/422/500；413 / 422 由 `/trace` 的 `?format=json` 分支引入（大小上限与逐行校验）；409 含 `/plan` 读失败、500 含 `/trace` 读取失败，两者都是通用 detail、全因只进服务端日志，#260）。
- **工具失败两个面各说一次**（#95）：事件面 `tool_result.error`（人可见），对话面 `role:"tool"` 消息 `{"ok": false, "error": ...}`（模型可见），两者取同一个 `rec["error"]`。
- **被规则当场拒的调用**走第三形状（ADR 0008 决策 6）：对话面 `{"block": true, "reason": ...}`，记录面 `status:"skipped"` + 理由在 `error`（「不许做」与「做失败了」分得开）。
- **死进程收尾的调用**也记 `status:"skipped"`（启动对账 / 终态写入把遗留 `pending` 收口），`error` 写中断说明；收尾本身不写对话面。续跑时 `agent` 入口的悬空清扫会给它补一条 `role:"tool"` 回答（#317）。
- **只执行一次**：工具调用无自动重试、无熔断（ADR 0003 已退役）；失败原因原样回给模型。
- **任务级异常**：节点级异常被 `TaskManager` 捕获并发布 `task_failed`（`status=FAILED`）。`_finalize_terminal` 与 worker 崩溃兜底两处收尾统一**先发布终态事件、后落盘终态状态**，轮询这两处路径的 `get_task()` 不会先于事件看到终态（#402；`stop()` 与启动对账走各自既有顺序）。

---

## 4. 运行时流程

### 4.1 一轮

1. `TaskManager` 为任务创建 `AgentRuntime`（LLM client + 工具实例 + 工具 schema）并 `invoke` 图，`thread_id = task_id`。
2. `agent` 节点：取当前模式 → 组装 system（两套 prompt 之一 + 注入块）与对话 → 读计划文件（build 模式、轮开始处）→ 调模型 → 记录一步与 `step_index/round_steps` → 有 tool call 则路由到 `tool`，否则本轮结束。
3. `tool` 节点：逐条执行工具（危险规则命中则当场拒），回填 `ToolCallRecord` 与对话消息，然后按预算/停止信号路由回 `agent` 或 `finish`。
4. `finish`：正常轮末发 `final_answer`；用户停止 / 步数耗尽也进入 `INTERRUPTED`，其中 `step_budget` 追加一条确定性系统收尾并让 `final_answer` 非空；错误进入 `FAILED`。`Task.stop_reason` 记录本次停因。

**「一轮」= 一次 `invoke`（START→END，一条续说）；「步」= 一轮内的一次 `agent` 调用**（`round_steps` 按步计预算）。用户每发一句话开一轮，`StepRecord.round` 记这一步属于哪一轮（1 起，0 = #265 前的旧记录）。一轮的最后一次 `agent` 调用没有工具调用，这一轮就结束（ADR 0008 决策 4）。

### 4.2 停下 / 续说 / 续跑

| 路径 | 触发 | 机制 |
|---|---|---|
| 停止 | 用户按停 | `TaskManager.stop()` 翻 `_stop_flags` 与 state、发布带 `stop_reason=user_stop` 的 `task_interrupted`；worker 在节点入口检测后收口，状态 `INTERRUPTED` |
| 续说 | 停下后发消息 | `POST /api/tasks/{id}/messages`：同一 `thread_id` / checkpoint 继续同一段对话（多轮入口） |
| 续跑 | 停止 / 崩溃后 | `POST /api/tasks/{id}/resume`：从最近 durable checkpoint 重建并继续；发布 `task_resumed` |
| 崩溃对账 | 进程重启 | 启动时（`TaskManager` 构造期，无 worker 线程）把 `tasks.json` 里 `RUNNING` / `PENDING` 记录翻成 `INTERRUPTED`（可恢复），并收尾死进程留下的在途状态：`running` 步骤 → `failed`、`pending` 调用 → `skipped`（含旧启动逻辑只翻状态、不动步骤的 INTERRUPTED / FAILED 记录；任务状态不重写），逐条隔离（候选准备失败只跳过该条）；N 条待收尾候选整批一次 dump，零变更不写，写失败时内存与会话文件都停在旧状态（#337）。消息面悬空 tool call 的清扫仍在 `agent` 节点循环入口（#46），不在启动对账里。`_finalize_terminal` 写记录前也走同一收尾与同一批量提交路径（resume 会原样恢复 checkpoint 的 steps） |

checkpoint 采用 `SqliteSaver` + `durability="sync"`（`task_manager.py` 的 `_DURABILITY`），格式戳 v2；v1 旧库启动时拒绝挂载并按迁移文档 §2.4 处置。`data/` 可弃，不做跨大版本快照兼容。

### 4.3 模式与计划文件

- 模式是**任务上的黏性开关**，默认 `build`，用户显式切才走 `plan`（ADR 0008 决策 3）；切换在下一轮生效。
- `plan` 模式：`PLANNER_SYSTEM` + `explore` 只读档；一轮没有工具调用时把回复里的计划写进计划文件。
- `build` 模式：`EXECUTOR_SYSTEM` + 全部已挂载工具；计划以**一条对话消息**进入上下文，不是 system 块。
- **计划文件是唯一来源**：`<任务目录>/.qianfan/plans/<task_id>.md`；版本与内容 hash 记在 `Task.plan_version` / `plan_hash`。计划只在**一轮开始**与**每次压缩后**核对；版本变动时在对话里留**恰好一条**灰字 `计划已更新到第 N 版。`。
- 停下时可整份编辑：页面的计划区走 `PUT /api/tasks/{id}/plan` 写回文件，外部编辑器改同一文件同样生效；下一条消息按文件当前内容跑。
- 计划正常停下时，前端计划页提供「按计划执行」：`PUT /api/tasks/{id}/mode {build}` + `POST /api/tasks/{id}/messages {input:"按计划开始执行"}`，不新增后端路由。第二步失败时刷新任务快照：已 RUNNING / PENDING 视为成功，否则按钮变「重试发送」。
- `.qianfan/.gitignore` 内容为 `*`，工作区文件列表会跳过它，不污染用户的 `git status`。

### 4.4 上下文供给链

1. **注入块**（`context_inject_enabled`，默认开）：home 层 `~/.agents/AGENTS.md` → 任务目录 `AGENTS.md` 两层合并 + skills 清单（字符预算，超额从尾部整卡丢弃）+ 环境事实；每任务计算一次，**不计入压缩预算**，永不淘汰。skills 清单片段归 `skills` 能力包（关闭则该片段不注入；AGENTS.md / 环境事实不受影响）。实现 [`backend/core/agent/inject.py`](../backend/core/agent/inject.py)。
2. **工具结果驱逐**（`context_evict_enabled`，默认开）：单条 tool 消息超过阈值（默认 4000 字符）时替换为「标记 + 工具名 + 原文字数 + trace 指针 + 首尾预览」；最近 N 条永不驱逐；纯机械、零额外 LLM 调用。发 `tool_result_evicted`。
3. **压缩**（`context_*`）：估算 token 超预算或条数超限时触发。估算器无第三方依赖（#362c）：ASCII / 代码 4 字符/token，非 ASCII 字符 ≥1 token/字，`tool_calls` 与角色开销保留。预算来自轮首冻结的 runtime `context_budget`（file override > env > 模型窗口 × 0.8 > 默认 32000，见 §3.3 运行时设置），不在调用中重读全局值。默认 `truncate`（零额外调用），可选 `summarize`（用当前模型写摘要）。先驱逐、后压缩（顺序固定）。发 `context_compressed`（含 `budget` / `budget_source` / 已知窗口时的 `context_window`）。显式 override 高于安全值不 clamp，界面提示风险。
4. 计划的版本核对插在第 1、3 步之间/之后（见 §4.3）。

**显式技能（#404）**独立于 system 注入块与 `context_inject_enabled`：发送 / 创建时按请求的 `skills` 顺序去重解析（省略 / 空 = 旧行为，`skills` 包关闭 = 完全忽略），每个选中名称读取 home + workspace 两层，去除 frontmatter 后将 `<skill name layer>` 块拼到该轮用户原话前；单份正文 UTF-8 安全截断到 8192 字节并附标记。进入 `AgentState.messages` 后由 checkpoint 持久化，续跑 / 恢复不再读文件；下一条无 `skills` 的消息只带原话，已注入的历史仍保留；`/resume` 保留 checkpoint 中的轮首审计且不重复写 Trace，开始新消息轮才重置该轮审计。`Task.conversation` 的 user `ChatTurn.skills` 只存技能名，默认空列表兼容旧记录。轮首 `skill_injections` 状态与仅日志的 `skills_injected` Trace 事件记录 name / layer / bytes（保留正文的 UTF-8 字节数）/ truncated / content_hash（保留正文的 SHA-256）；Trace 事件另含注入块正文，不新增 SSE 事件。解析入口见 [`backend/core/agent/skill_injection.py`](../backend/core/agent/skill_injection.py)。

### 4.5 工具执行与危险动作

- **能力包 / 预设**（#67，ADR 0012）：`backend/core/capability_packages.py` 静态声明六个包
  （`files` / `shell` / `skills` / `web-search` / `subagent` / `mcp`：工具名集合 + 注入片段 +
  是否连 MCP + 是否影响子代理面）与三预设（`minimal` / `research` / `full`，默认 `full` =
  #67 前行为；`research` 当前与 `full` 同一面）。`TaskManager` 启动期解析包清单后按名单装配
  工具面与注入片段。**真关**：禁用包不实例化、不进 schema / dispatch、不加注入片段、不连 MCP。
- **配置与生效**（#67 P4-2/P4-3）：保存态是 `data/plugins.json` = `{preset, overrides}`（atomic 写；
  `backend/services/plugins_store.py`）；设置页「能力」区 / `PUT /api/plugins` 写入，**重启后台
  生效**（不做热重载）。优先级：**CLI `--preset`（本次运行，不写文件）> `data/plugins.json`
  （文件存在即权威）> `PLUGINS_PRESET` env（仅文件缺失时回退）> `full`**。`overrides` 叠在
  preset 之上。**CLI `--preset` 不豁免坏文件**：`data/plugins.json` 非法时即使带 `--preset`
  也启动即错（文件是权威配置，不允许静默绕过）。非法文件 / preset / 包 id 在 `create_app` /
  `build_runtime` / CLI / REPL / `start.py` 启动期可读报错（指出文件路径与修法）。
  `GET /api/plugins` 的 `active` 是**实际装配面**：`active.packages` 是启用的能力包，
  `active.tools` 与 `TaskManager` 真实挂载一致（叠加 legacy `subagent_enabled` / `mcp_enabled`
  等门；MCP 动态工具在服务器连接成功后一并列入，未连接时只有静态工具名）。`saved` 是文件内容
  （含 `exists` 标记）：仅当**文件存在**且 preset/overrides 与 active 不同才
  `restart_required=true`；无文件时 false（否则「有 env 值、无文件」会永远提示重启）。
  写入失败（IO / 权限 / 磁盘）与校验失败分开：校验 4xx 不落盘，写入 500 且旧文件保持；
  atomic 临时文件名唯一，并发 PUT 不互踩。
- 工具注册与挂载：`BaseTool` 子类 + `@register` 只登记类；`registry.build_tools` 按能力包装配出的工具名集合只实例化已启用包的工具（ADR 0012）。新增工具需要 `@register` 并在 `backend/core/capability_packages.py` 的包清单声明。
- **MCP 动态工具例外**：不经 `@register`，由 `task_manager` 在 `mcp` 包启用、MCP 连接成功后显式追加；每次 `call_tool` 只执行一次。
- 危险动作：`policy_rules`（JSON 数组，`{tool, pattern?, reason?}`）在 `agent` 节点里由**一个钩子**匹配入参；命中即不执行，把 `{block, reason}` 当该次调用结果回给模型，记录 `status="skipped"`。**不弹框、不进图重入、不改参数、不 terminate**（与 pi 的有意分歧，ADR 0008 决策 6）。空表 = 不拦，它不是安全边界（见 §7）。
- 失败回传：见 §3.5；无自动重试 / 熔断。

### 4.6 子任务

- 单入口工具 `spawn_subagent`（由 `subagent` 能力包派生；`subagent_enabled` 保留为附加门，默认开）；两档工具面 `explore`（只读）/ `execute`，只能比父任务**收窄**。实际面 = 固定档 ∩ 已启用包 ∩ 父任务已挂载工具；`subagent` 包关闭时工具自然缺席、执行器不构造。
- 子任务在独立 `thread_id` 上跑同一张图，工作区继承父任务；父频道只收 `subtask_start / subtask_result / subtask_failed`，子任务自己的频道不带这三条。
- `SubTask` 记录折进父任务 `Task.subtasks`；超时（`subagent_timeout_sec`）或崩溃折回 `failed`，与一条失败的 `tool_result` 并存，父任务不死。
- 并发由 `subagent_max_concurrency` 控制（1 = 串行）。

### 4.7 事件与可观测

- `EventBus` → SSE → 前端 `taskStore.applyEvent` 进时间线；EventSource 只派发已注册类型（§3.4 守卫的原因）。
- `TraceRecorder` 订阅同一事件流写 `data/traces/<task_id>.jsonl`，含只进文件的 `trace_end`；前端可回放 / 导出，`GET /trace` 供外部读取。
- 停止/续跑/压缩/驱逐/子任务都是同一条事件流上的可观测对象。

### 4.8 工作区与文件接口

- 任务拥有一个目录：`Task.workspace`（绝对路径；创建时规范化 `~` / 相对路径 / `..` / 符号链接，比较用 `workspace_key`）。日常入口 `qianfan` 的启动目录就是新任务的工作区（ADR 0010 决策 1/2）。
- 文件工具与工作区文件接口的路径**限定在任务目录**；`shell` 不受围栏，工作目录只是起点（见 §7）。
- 文件列表按 `.gitignore` 类规则做**可见性过滤**，不是安全边界：点名 `preview` / `download` 仍可达工作区内的任意文件。
- 列表限额只约束**返回条数**，不是扫描限额：有界枚举返回全量排序的前缀（第 2000 名之后不会再被任意截停）；`glob` / `grep` 仍是全量搜索。普通文件复用已解析目录、只在条目本身是链接时解析目标；含链接的树回退全量解析以保住排序（#336 S10）。
- `artifacts_path`（`data/artifacts`）只作**无任务时的 fallback**（注入块发现、子任务无父工作区等场景），不是现役产物账本。

---

## 5. 跨文件共享约定

> 与 [`AGENTS.md`](../AGENTS.md)「跨任务安全边界」同源；冲突时以 AGENTS.md 的硬规则为准。

1. **配置管理**：所有配置经 [`backend/config.py`](../backend/config.py) 的 `Settings`（pydantic-settings）从 `.env` / 环境变量读取；业务代码用 `get_settings()` 单例，**禁止**硬编码 Key/路径。例外：`ModelStore` 自带 `data/models.json`（Provider + 模型目录）与仓库外 `~/.qianfan/credentials.json`（Key 只在那里，按 Provider id 取）。
2. **LLM 接入**：业务只依赖 `LLMClient` 抽象；`LLMResponse{content, tool_calls, raw, reasoning_content}`。现役真实实现 = `OpenAICompatibleClient`（OpenAI 兼容）+ `AnthropicClient`（Anthropic Messages API，httpx 非流式 `complete()`），另有离线 `MockLLMClient`；协议分派收敛在 `core/llm/factory.py` 一处（Settings 种子路径与任务路径共用）。**选哪套模型不再是硬编码分支**：由 `ModelStore` 的 Provider + 模型条目（`data/models.json` v2）+ 任务 `Task.model` / 全局默认决定；后端预置的 Provider 种子仍是 DeepSeek；创建对话框另有内置 OpenCode Go 模板（不预置模型、不写存储，见 [`docs/opencode-go.md`](opencode-go.md)），其余用自定义 `base_url`；协议与 D-36 参数随 Provider / 条目持久化（ADR 0011）。
3. **工具接口**：`name / description / args_schema(JSON Schema) / registers_artifact / run(**kwargs) -> ToolResult`。`run` 不得抛未捕获异常（内核兜底）；新工具 `@register` 即被自动发现。**现状**：确认闸门退役后遗留的 `requires_confirm` 字段与 MCP `danger_signal` 分类已随 #331 删除（调用只由 `policy_rules` 判定）；`registers_artifact` 只剩子任务产物收集在用；MCP 工具不经 `@register`，由 `task_manager` 追加。
4. **事件/消息协议**：后端 → 前端只经 SSE（§3.4）；`data` 字段名与后端模型一致；`frontend/src/types/index.ts` 与 `schemas.py` 字段对齐（单一来源 `schemas.py`）。字段级无机械守卫，只有事件**类型名**有。
5. **错误口径**：见 §3.5（失败两个面 + 规则拒绝第三形状 + 只执行一次）。
6. **停止信号**：权威信号是 `TaskManager` 级的 `_stop_flags`（带 checkpointer 时 state 是每 superstep 副本，不可靠）；`stop()` 同时翻 state 与 flag，**`task_interrupted` 由 `TaskManager` 发布**（节点从不发布它）。
7. **危险动作拦截**：设置里的 `policy_rules` 规则表 + `agent` 里一个钩子；命中当场拒、不弹框、不进图重入（ADR 0008 决策 6）。
8. **路径安全**：`read/write/edit/ls/glob/grep` 与工作区文件接口限定在当前任务目录；`shell` 不受此围栏；文件列表是可见性过滤，不是安全边界（`shell` 拿运行账号权限）。
9. **停下判定**：一轮的最后一次 `agent` 调用没有工具调用 → `finish` 停成 `INTERRUPTED`；错误 → `FAILED`；**没有 `COMPLETED` 终态**。
10. **日志**：统一经 [`backend/utils/logging.py`](../backend/utils/logging.py)，结构化输出到控制台 + `data_dir/logs/`；不打印明文 Key。

---

## 6. 依赖与运行形态

### 6.1 依赖

| 面 | 现役钉版（详见源文件） |
|---|---|
| 存储/编排三包 | `langgraph>=1.2,<1.3` · `langgraph-checkpoint==4.3.0` · `langgraph-checkpoint-sqlite==3.1.2`（三包同钉，抬版须人工评估；理由见 [`requirements.txt`](../requirements.txt) 注释） |
| Web | `fastapi>=0.162,<0.163` · `starlette>=1.3.1,<2` · `uvicorn[standard]>=0.54.0,<0.55` · `pydantic>=2.7,<3` · `pydantic-settings>=2.3,<3` |
| 其他 | `openai>=1.30,<2` · `httpx>=0.27,<0.29` · `duckduckgo-search>=4,<5` · `pyyaml>=6,<7` · `mcp>=1.2,<2`（正常安装，传递依赖由 resolver 装齐） |
| 前端 | React 18 · Vite 8 · TS 5 · Tailwind 4 · zustand 4（`npm ci` 口径） |
| 质量门禁工具链 | `requirements-dev.txt` 钉 ruff / mypy / pre-commit；配置在 `pyproject.toml` |

`requirements.txt` / `requirements-dev.txt` 的注释**保持纯 ASCII**：Windows 上 pip 按平台 locale 解码依赖文件（中文 Windows = cp936），非 ASCII 注释会在解析前抛 `UnicodeDecodeError`（#259，已实测复现）。

### 6.2 启动形态

```bash
qianfan                       # 日常：确保共享后台（detach 子进程）+ 自动开浏览器
qianfan status                # pid / port / mode / instance / started_at / healthy；未运行非 0
qianfan stop                  # 请求锁文件登记的实例优雅关闭（instance 不匹配被拒）
qianfan serve                 # 前台服务入口（内部 / 手工调试；同一 serve 代码路径）
qianfan repl                  # 终端：确保 / 连接共享后台（无浏览器；只走 REST/SSE）
python start.py --install     # 开发：先按 CI 同口径装后端依赖（pip install -r requirements.txt）与前端依赖
python start.py               # 开发：改前端时用（后端 --reload + Vite 热重载）；与 qianfan 互斥
```

一台机器**只共用一个后台**，后台是独立进程并持 `data/server.json`：启动器 detach 拉起 `backend.serve`、等 `/health` 就绪后退出，**退出启动终端不停后台**。第二个 `qianfan` 只把浏览器开到已在跑的后台并退出；`qianfan repl` 复用同一后台（也接受 `start.py` 的开发后台，但不接管其锁或停止它），关闭终端只断连。`qianfan stop` 校验 instance 后按顺序收尾（拒绝新运行 → 停止任务并解除可取消阻塞 I/O → 等 worker → 落盘 → 请求 uvicorn 退出；锁在 uvicorn 返回后由 `serve.run` 释放），超时非 0 并报告未完成，不把「已收到请求」写成「已停止」；收尾期间 503 门仍放行 `/health`、`/api/server/stop` 与 `/api/auth/token`（认证开启时重试要重新登录）。`start.py` 起的开发后台没有可编程退出钩子，端点直接 409 拒绝（不触碰任务、不释放锁），请在开发终端 Ctrl-C。`start.py` 与 `qianfan` 互斥（启动前先抢 `server.json`，再起 uvicorn；`--reload` 时锁 pid 保持 supervisor，worker 不接管）。**手工 `uvicorn backend.main:app` 一律被拒**（无 `QIANFAN_INSTANCE` 会绕过守卫），请用 `qianfan` / `qianfan serve` / `python start.py`；`host` 非回环（如 `0.0.0.0`）在 `create_app` 组装期即拒；日常 `qianfan` 的探测与浏览器地址、`qianfan serve` / `start.py` / detached `backend.serve` 的绑定都按配置 host 构造（`::1` 用方括号）。开发态 Vite 代理读取 `PORT`（`start.py --port` 已注入，仅接受 1–65535 的正整数，非法回落 8000），同时代理 `/api` 与 `/health`，target 固定 `127.0.0.1`（只用 IPv4 回环）。

后台启动装配（`build_runtime`）与终端 HTTP 客户端构造（`ApiClient`）都会先改写进程 env 的 `NO_PROXY` / `no_proxy`：括号化 IPv6 条目改成裸主机，`[host]:port` 丢掉端口。httpx 把 `NO_PROXY` 拼成代理挂载键时只认裸主机，`[::1]` 会让客户端在构造时抛 `InvalidURL`；后台发生改写时打一条 WARNING 日志（#317），终端侧静默修正后继续连接。

`frontend/dist` 由后端同源托管；产物缺失或比 `frontend/src` 旧时 `qianfan` 会提示先构建。

### 6.3 运行态数据布局

| 路径 | 内容 | 备注 |
|---|---|---|
| `data/tasks.json` | 任务记录（原子写；启动对账/终态收尾按候选批量一次提交；字节损坏自动备份后重新开始；**旧格式记录整体拒绝加载且原文不变**，ADR 0013 决策 1） | 唯一任务记录源 |
| `data/server.json` | 共享后台单实例记录（pid / port / started_at / instance；原子写） | 启动器 / `status` / `stop` 的实例权威 |
| `data/logs/server.log` | 后台启动期 stdout/stderr 与异常 | 应用日志仍在 `data/logs/agent.log` |
| `data/models.json` | 模型配置 v2（Provider + 模型目录，**不含 Key**）；v1 明确拒绝、原文不变，不迁移不备份 | 全局默认 / 每任务模型条目 id |
| `data/runtime.json` | 全局运行时设置 v3（`max_steps` + 可选 `context_token_budget_override` + `context_compress_strategy`；预算文件 > env > 模型窗口 > 默认，`max_steps` / 策略文件 > env > 默认；原子写；v1 / v2 可读不改写、首次保存写 v3；坏文件启动可读报错且不改写，#364b / #362b / #362c / #394） | 可选；缺失 = env / 模型窗口 / 默认，不创建空文件 |
| `~/.qianfan/credentials.json` | 界面粘贴的 Key | 仓库外；接口只回 `key_set` / `key_source` |
| `data/traces/<task_id>.jsonl` | 事件 + trace 时间线 | `trace_end` 只在这里 |
| `data/checkpoints/checkpoints.sqlite` | LangGraph checkpoint | 格式戳 v2；v1 拒绝挂载 |
| `data/changes/<task_id>/<round>/<index>/{meta.json,before,after}` | 每轮 `write`/`edit`/`shell` 捕获净变更 sidecar（#343、#400；`binary`/`oversized` 不存内容 sidecar） | 可能含原始文件内容；仅本地 `data/`、不入库、不返回绝对路径；任务删除 / 启动对账清理 |
| `data/logs/` | 结构化日志 | |
| `<任务目录>/.qianfan/plans/<task_id>.md` | 计划文件 | 任务工作区内，唯一来源 |

### 6.4 CI 与验证入口

- CI 三个 job（[`.github/workflows/ci.yml`](../.github/workflows/ci.yml)）：`backend-test`（ruff + mypy + pytest 离线全量）、`backend-windows-smoke`（Windows 敏感面）、`frontend-build`（`npm ci` → typecheck → `npm test` → `check:sse` → build；job 显示名沿用「Frontend typecheck & build」：分支保护锁定了这个 required check 的字符串）。
- 本地权威命令：`.\.venv314\Scripts\python.exe -m pytest backend/tests/ -q`、`-m ruff check backend scripts start.py`、`-m mypy`；前端 `npm run typecheck` / `npm run check:sse` / `npm run build`。
- 文档链接门：`python scripts/check_doc_links.py`（只校验 tracked Markdown 的相对链接）。
- 发布前 / 换供应商：按 [`docs/manual-verification.md`](manual-verification.md) 的 10 个场景启服务、在网页端手动跑一遍（CI 不跑真模型）。

---

## 7. 安全边界（这不是安全边界）

`qianfan` 只监听回环、Host 只认 `127.0.0.1` / `localhost` / `::1`（挡 DNS 重绑定）、CORS 只放行自身来源，这些是**减少暴露面**，不是沙箱。完整口径与操作者 checklist 见 [`docs/security.md`](security.md) §1 / §4，审计证据见 [`security-audit-2026-10-19-bash.md`](archive/security-audit-2026-10-19-bash.md)。

- **默认没有登录**：同机其他进程/用户可直接驱动 API；`auth_enabled` 只挡无凭据访问，不是权限边界。远程访问不在本章范围。
- **`shell` 拿运行账号权限**：工作目录只是起点，`data/`、`.git`、`.env`、家目录与网络都可读写；trace 不是防篡改审计日志。撤销靠 git。
- **子进程只继承白名单环境变量**（挡「继承」，不挡读文件）；停止 / 超时回收本次调用建立的进程组 / Job Object，自行 `setsid` 脱离的进程不受管。
- **只限时**（默认 30s，1–600s）+ 截断输出尾部；**没有** CPU / 内存 / 磁盘 / 进程数上限。
- `policy_rules` 空表 = 不拦；它拦的是「工具调用入参」，不是 `shell` 内部行为。
- 需要真隔离就放进容器或虚拟机（本章不提供 Docker 启动方式；C4 已删 `Dockerfile` 与 `docker-compose.yml`）。
- 完整暴露面、密钥面与已知 CVE 缓解见 [`docs/security.md`](security.md) §1/§2/§6/§7；本节只保留架构视角，不复述细节。

---

## 8. 文档与验证入口

| 想知道 | 去这里 |
|---|---|
| 能力清单 / 门厅与快速开始 | [`README.md`](../README.md) |
| 日常操作：工作区、终端、计划 / 续说、模型、能力包、排障 | [`docs/usage.md`](usage.md) |
| 跨任务硬规则、任务路由、验证入口 | [`AGENTS.md`](../AGENTS.md) |
| 决策与理由（0001–0013；状态总表见 [`docs/agents/domain.md`](agents/domain.md)） | [`docs/adr/`](adr/) |
| 交付历史（五轮迭代 + 切片） | [`docs/archive/OVERVIEW.md`](archive/OVERVIEW.md)、[`docs/archive/pivot-plan-build.md`](archive/pivot-plan-build.md) |
| LangGraph 0.2 → 1.2.x 迁移实测 | [`docs/migration-langgraph-1x.md`](migration-langgraph-1x.md) |
| stop / resume / durability 说明 | [`docs/incremental-arch-p3-resume.md`](incremental-arch-p3-resume.md) |
| 已交付 / 已退役的 spec | [`docs/specs/`](specs/)（冻结归档，逐份带状态头） |
| 发布前真模型验收 | [`docs/manual-verification.md`](manual-verification.md) |
| 配置键与默认值 | [`.env.example`](../.env.example) + [`backend/config.py`](../backend/config.py) |
| 文档归属与归档规则 | [`docs/agents/domain.md`](agents/domain.md) |
