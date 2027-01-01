# GLOSSARY.md

> 本文件是**词汇表入口**，不是第二份词汇表。定义型权威在 `backend/core/agent/state.py`，图拓扑见 `backend/core/agent/graph.py`，硬规则见 [`AGENTS.md`](AGENTS.md)「跨任务安全边界」。ADR 状态以 [`docs/agents/domain.md`](docs/agents/domain.md) 文首状态总表为准。

## 指针

| 想知道什么 | 去哪 |
|---|---|
| 节点 / 状态字段术语的定义 | `backend/core/agent/state.py`；节点名见 `backend/core/agent/graph.py` |
| 硬规则与边界不变量 | [`AGENTS.md`](AGENTS.md)「跨任务安全边界」 |
| 已定居的决策与理由 | [`docs/agents/domain.md`](docs/agents/domain.md) 文首状态总表 → 对应 ADR |
| 计划 / 执行两模式、停下、交付 | [ADR 0008](docs/adr/0008-single-loop-plan-build-modes.md) |
| 能力包 / 预设 | [ADR 0012](docs/adr/0012-plugin-packages-and-presets.md) 与 `backend/core/capability_packages.py` |
| 模型配置 | [ADR 0011](docs/adr/0011-model-config-two-protocols.md) 与 `backend/services/model_store.py` |

## 速查术语（权威定义以上方指针为准）

- **图节点** — `agent`（唯一 LLM 节点，两种模式共用）/ `tool` / `finish`；见 `graph.py`。
- **模式** — `plan`（只读 `explore` 档 + 计划 prompt）/ `build`（全部已挂载工具）；任务上的黏性开关，默认 `build`。
- **状态** — `RUNNING`（跑着）/ `INTERRUPTED`（停下）/ `FAILED`（出错）；`PENDING` 只是创建瞬间，没有完成终态。
- **一轮 / 一步** — 一轮 = 一次 `invoke`（一条续说）；一步 = 一轮内一次 `agent` 调用。`StepRecord.round` 必填；见 `state.py` 与 ADR 0008。
- **续说** — 停下后带新消息沿同一 `thread_id` / checkpoint 继续；见 `task_manager.py`。
- **交付** — 停下时人查看工作区文件，不是新状态。
- **运行时** — checkpoint / resume / workspace（任务目录）/ 运行上下文 / 两层注入；见 `task_manager.py`、`runtime_context.py`、`inject.py`。
- **能力包 / 预设** — 静态工具面声明 / 全局组合；默认 `full`，保存态重启生效。见 `capability_packages.py`、`plugins_store.py` 与 ADR 0012。
- **模型配置** — `data/models.json` v2 的 Provider + 模型条目；v1 拒绝加载且原文件不变，不迁移、不备份。见 `model_store.py` 与 ADR 0013。
- **工作区** — `Task.workspace` 规范化后的任务目录；文件工具与注入从运行上下文取它。见 `runtime_context.py` 与 ADR 0010。
- **工具调用状态** — `pending | success | failed | skipped`，后三者为终态；见 `nodes.py::TERMINAL_TOOL_CALL_STATUSES`。
- **危险动作** — `policy_rules` + `agent` 中一个钩子；命中即拒，默认空表不拦。见 `policy.py` 与 [`docs/security.md`](docs/security.md) §5。
- **trace / transcript** — trace 是系统侧 JSONL 轨迹，不进 LLM 上下文；transcript 是喂给模型的会话正文，勿混。

## 术语澄清（domain-modeling 定居）

**`plan` 有两个意思，禁用裸词「计划」**：

- **任务的计划文件**（运行时对象）：`<任务目录>/.qianfan/plans/<task_id>.md`，唯一来源。计划模式产出它；停下时可整份编辑，执行时以一条消息进入对话，版本记在 `Task.plan_version`。
- **票面计划**（工作级）：issue / spec 层的拆解与 AC。指它时写「票面 / spec」。

## 禁用词（`_Avoid_`，domain-modeling 定居；原 `CONTEXT.md` 收编而来）

| 想说 | 别用 | 为什么 |
|---|---|---|
| `step`（一次 `agent` 调用） | 裸用「步骤」 | 与计划文件里的编号步骤混淆；前者写 `step` / 一次 `agent` 调用，后者写「计划里的步骤」 |
| `plan mode` / `build mode` | 「planner 节点」「executor 节点」 | 两节点已合并成一个 `agent`；再说节点名会把模式误当拓扑 |
| 一轮结束 / 停下 | 「完成」「COMPLETED」 | 没有完成终态；`COMPLETED` 已退役，带旧 `COMPLETED` 状态的记录按旧格式拒绝加载（ADR 0013） |
| 一次工具动作 | 「动作」 | 与已退役的「动作类步骤」撞词 |
| `deliverable task` | 「动作类任务 / 动作类步骤」 | 该分类由模型自报，已退役 |

## 外来术语对照（对标 pi 等外部 agent 时用；不是本仓词）

| 外来词 | 外部含义 | 本仓对应 |
|---|---|---|
| `transcript` | 喂给模型的会话正文（pi：session 的 active branch，compaction 之后仍是它） | `AgentState.messages`（经 eviction / compression 之后） |
| `session` | 持久化的会话文件 / 树（pi 可 fork / tree 分支） | 无直接对应；最接近 `thread_id` 寻址的 checkpoint 状态链 |
| `compaction` | 压缩旧历史、保近期，原条目不删 | `context.py` 的 `evict_tool_results` + `compress_messages` |

> 新术语由 `/domain-modeling` 定居时按上方格式加一项；不要把定义抄进本文件。
