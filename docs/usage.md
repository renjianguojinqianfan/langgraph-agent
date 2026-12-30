# 使用手册

> 面向日常使用。架构与 REST / SSE 契约见 [architecture.md](architecture.md)，安全边界见
> [security.md](security.md)，UI 细节见 [frontend-design.md](frontend-design.md)，工程门禁与
> 任务路由见 [AGENTS.md](../AGENTS.md)。

## 1. 启动、工作区与工具

- **启动目录即工作区**：在哪个目录敲 `qianfan`，新任务就在哪个目录读写、执行命令、加载那里的
  `AGENTS.md` 与 `.agents/skills`；页面地址带 `?dir=` 时以它为准（[ADR 0010](adr/0010-launch-dir-workspace-and-model-profiles.md)）。
  左栏底部可切换工作区：只换历史与新建任务的落点，不重启后台，`?dir=` 深链保持。MCP 服务仍是
  整个后台共用一份，工作目录是后台的启动目录，不随任务切换。
- **历史与删除**：默认只显示当前目录，可切「全部」；任务头标出目录，续说回到任务自己的目录，
  目录被删后只剩记录、续说返回 409。历史可逐条或按目录删除：只删 `tasks.json` 记录、checkpoint、
  trace 与 `data/changes/<task_id>/` 变更 sidecar，**不动工作区文件**；运行中的任务会被拒绝（409），
  这些任务名下的后台进程会一并终止。
- **文件工具**：`read` / `write` / `edit` / `ls` / `glob` / `grep`，路径限定在任务工作区内，
  读出根、写出根与不存在的文件都会被拒绝；写成功返回绝对路径，工作区文件列表能看到。
- **`shell`**：Windows 默认 PowerShell 7（`pwsh`），POSIX 默认 `bash`；Windows 上显式传
  `shell="bash"` 走 Git Bash。缺指定 Shell 时给可读错误，不会换另一种 Shell 重试。命令以工作区根为
  cwd、拿白名单环境变量、默认 30s 超时（可传 1–600s）；停止 / 超时回收本次调用建立的进程组或
  Windows Job Object，包括调用返回后仍在跑的后台子进程（自行 `setsid` 脱离的进程不受管）。每流只保留
  输出尾部 30KB，没有 CPU / 内存 / 磁盘 / 进程数上限。实际执行的 shell 文件改动也会进本轮
  Changes（含非零退出 / 超时 / 停止；被规则拦截未执行的不记），按单次调用前后快照比对，跳过
  `.git` / `venv` / `.venv*` / `node_modules` / `dist` / `__pycache__`；详情见下条。
- **变更（Changes）**：每轮停下后尾部卡 + 右栏 review 页签展示本轮 `write`/`edit`（仅成功）与
  `shell`（按实际磁盘净变更，含 `deleted`）的合并净变更；同一文件本轮多次触碰只算一条。缺
  `before` 字节或超 2 MiB 单文件上限 / 64 MiB 轮字节预算 / 读取失败的条目以 `oversized` 降级
  显示、不存内容 diff。变更集不是完整工作区 diff（两次 shell 之间的外部手改不单独归因，但已捕获
  文件在轮末的后续改动会并入 `after`）。sidecar 存于 `data/changes/<task_id>/`，可能含文件原文。
- **`web_search`**：搜索源 `duckduckgo` / `serpapi` / `exa`；国内网络下 duckduckgo 可能不可达，
  设 `search_provider=exa` 并导出 `EXA_API_KEY`。
- **MCP**：stdio 子进程只继承白名单环境变量。**环境变量里的** LLM / 云 Key 不会被继承，文件仍可读；
  额外变量用 `mcp_servers[].env` 显式声明。MCP 工具只在 `mcp` 能力包启用时连接。
- **子代理**：`spawn_subagent` 单入口，`explore`（只读）/ `execute` 两档；实际工具面 =
  固定档 ∩ 已启用能力包 ∩ 父任务已挂载工具，只能收窄，不能扩权（[architecture §4.6](architecture.md#46-子任务)）。
- **失败回传**：工具调用只执行一次，不自动重试、不熔断；失败或被规则拒时，事件面与模型面各有一份
  可读原因。

## 2. 共享后台

- **一台机器一个后台**：后台是独立进程并持有 `data/server.json` 单实例锁。日常 `qianfan` 发现健康
  实例就复用、否则 detach 拉起，等 `/health` 就绪后打开浏览器并退出启动器。**关掉启动它的终端不会
  停后台**。第二次在别的目录敲 `qianfan`，它把浏览器开到已在跑的后台、定位到当前目录，然后退出，
  不另起进程（`--port` 只对第一次生效）。
- **停止与状态**：`qianfan stop` 请求锁文件里的 instance，服务端校验后优雅收尾（拒绝新运行 → 停任务 →
  等 worker → 落盘 → 请求退出）；instance 不匹配被拒且不杀进程。`qianfan status` 输出 pid / port /
  mode / instance / started_at / healthy，无服务时非 0。
- **开发后台**：`python start.py` 起的前台开发后台没有可编程退出钩子，`qianfan stop` 会明确拒绝（409），
  请回开发终端 Ctrl-C；开发后台仍随开发终端退出，且与 `qianfan` 互斥。手工
  `uvicorn backend.main:app` 一律被拒：没有 `QIANFAN_INSTANCE` 会绕过单后台 / 回环 host / Key 三道
  守卫，请用 `qianfan`、`qianfan serve` 或 `python start.py`。
- **host**：只允许回环（`127.0.0.1` / `localhost` / `::1`），`0.0.0.0` 等非回环值在启动期直接拒绝；
  开发态 Vite 代理固定 `127.0.0.1`（只用 IPv4 回环）。
- **前端产物**：`frontend/dist` 由后端同源托管；产物缺失或比 `frontend/src` 旧时 `qianfan` 会提示
  先构建。

## 3. 终端（qianfan repl）

```bash
qianfan repl
```

终端是**共享后台的薄客户端**：确保 / 连接已经在跑的后台，不打开浏览器、不另起运行时、不持任务锁，
只走现有 REST / SSE；首条输入创建任务，之后继续说话沿同一 `task_id` 续跑，和网页看到的是同一个任务。
**关闭终端只断连，运行中的任务继续**；停止任务用 `/stop` 或网页上的停止按钮。

- **命令**：`/new` 新任务（仅当当前任务已停下）、`/tasks` 任务列表、`/use <id>` 接入已有任务（前 8 位
  前缀即可）、`/stop` 停止当前任务、`/resume` 续跑已停下的任务、`/mode plan|build`、`/model <id>`、
  `exit` / `quit` 退出。**Ctrl-C 分两处**：提示符处直接退出；等待任务时先停当前任务、回提示符（不退出）。
- **启动与连接**：先做与网页入口同一套 auth / 回环 host / 插件预设校验，再确保后台可达；已有健康后台
  直接复用（`--preset` 只影响本次拉起，不改变已跑后台）。后台未启动时由本次运行 detach 拉起并等
  `/health` 就绪。`start.py` 起的开发后台也可直接连接，它的锁与退出仍由开发终端管理。目录 B 里敲
  `qianfan repl`，新建任务归 B；`/use` 接回的任务仍回到它自己的目录。
- **认证材料**：bearer token 只在 `Authorization` 头与内存里；本地 secret 登录时只放进
  `POST /api/auth/token` 的请求体。两者都不进 URL、命令行输出或日志。
- **断线不重放**：服务不可达、认证过期（401）、后台准入拒绝（409）都打印原因；断线或重连后先同步
  权威任务快照，**不自动重发**创建 / 续说等可能已成功的修改请求。
- **输出**：渲染任务 / 步骤 / 工具 / 模型调用摘要 / final answer 与「停下」「出错」两类终态，纯
  `print`、不引 Rich / TUI；模型调用只打一行摘要与读取指针
  `/api/tasks/<task_id>/trace?type=llm_call&call_id=<call_id>`。**思考块（reasoning）只在网页端显示**。
  入口把 stdout / stderr `reconfigure(encoding="utf-8", errors="replace")`，Windows GBK 控制台不会因
  emoji / CJK 崩溃。
- **不重开交互确认闸门**：危险动作仍由设置里的 `policy_rules` 规则表在钩子处**当场拒绝**（ADR 0008
  决策 6），终端也不弹 y/n。

## 4. 计划、续说与续跑

- **两模式**：一条 loop、一个 `agent` 节点；模式只换 system prompt 和工具面。`plan` = 只读
  `explore` 档（派发时也拒绝档外工具），`build` = 全部已挂载工具。默认 `build`，开关黏性。
- **停下的三种落点**：本轮最后一次 `agent` 调用没有工具调用（正常轮末）；收到停止请求；轮内步数到
  `max_steps`。三者都进 `finish`、状态仍是 `INTERRUPTED`，但 `Task.stop_reason` 区分原因：
  - 正常轮末：`round_end`，保留模型回答；
  - 用户按停：`user_stop`，不合成回答；
  - 步数耗尽：`step_budget`，`final_answer` 写确定性"未完成：…"文本，并追加一条 assistant 收尾；
    当前/最近停下轮显示"未完成"、上限与「继续」。
  LLM 错误进 `FAILED`，不写 `stop_reason`；空串表示旧记录或原因未知。用户可见状态三值仍是
  `RUNNING` / `INTERRUPTED` / `FAILED`（`PENDING` 只是创建到 worker 抢到之间的瞬间），没有「完成」。
  #364a 的行为已有代码与自动化/纯函数覆盖；浏览器手测 8/8 与真实模型两场景已于 2026-12-03 验收，
  证据见 [`364a-verification.md`](assets/verification/2026-12-03/364a-verification.md)；真实模型 `user_stop` 未运行。
  清单见 [frontend-design §6](frontend-design.md#6-可访问性基线每组件验收)。
- **续说**：`POST /api/tasks/{id}/messages` 带新消息，沿同一 `thread_id` / checkpoint 继续；正常轮末、
  停止、`FAILED` 都可以续说（前提是有 checkpoint）。
- **续跑**：`POST /api/tasks/{id}/resume` 不带新消息，只接受已停下（`INTERRUPTED`）且存在 checkpoint
  的任务；不满足这两个条件返回 409。
- **步数上限的继续**：当前/最近 `step_budget` 轮的「继续」复用 `resume`；不自动重跑，失败时只展示原因。
  续跑或续说开始后 `stop_reason` 清空；旧轮只保留已写入的 assistant 文本，不再显示结构化"未完成"块
  （latest-only；逐轮原因留给 #363/后续）。
- **计划文件**：计划模式下模型把计划写成 Markdown，系统存到任务目录的
  `.qianfan/plans/<task_id>.md`（唯一来源）。计划区显示原文、可整份编辑
  （`PUT /api/tasks/{id}/plan` 写回文件），用外部编辑器改同样生效；执行时计划以一条消息进入对话，
  下一条消息按文件当前内容跑。任务目录被删后续说 / 续跑返回 409。
- **批准交接**：计划正常停下后，计划页的「按计划执行」等价于切到执行模式并发送一条
  「按计划开始执行」的用户消息；失败 / 执行模式停下 / 无计划不显示，编辑中的草稿先保存。
  半成功（模式已切、消息未发）按钮变「重试发送」，只补发消息。
- **checkpoint**：`SqliteSaver` + `durability="sync"`；格式 v2，v1 旧库按
  [迁移文档](migration-langgraph-1x.md) §2.4 拒绝挂载。
- **步数上限**：`max_steps` 按**轮**计，不是整段对话累计。设置页「运行」区显示当前生效值与来源
  （文件 `data/runtime.json` / 环境变量 / 默认值），可直接改成 `>=1` 的整数并保存；只要求正整数，
  没有额外业务硬顶，也没有无限模式。保存后**下一轮生效**，运行中的轮（含该轮已派发的子代理、
  recursion limit、收尾文本与 `task_interrupted.limit`）保持原值；重启后文件仍在，所以设置保留。
  文件优先于 `.env` 的 `max_steps`，只有文件不存在时才用环境变量 / 默认。
- **上下文预算**：设置页「运行」区另有 `context_token_budget_override` 输入框，留空 = 按当前模型
  窗口自动，填正整数 = 写入 `data/runtime.json`，清空后保存 = 清除。生效优先级为**文件 override >
  `.env` 的 `context_token_budget` > 模型窗口 `floor(window × 0.8)` > 默认 32000**；环境变量生效时
  输入框保持为空，旁边显示「生效 N（环境变量）」，不会把 env 值预填成文件 override；模型窗口生效
  显示「生效 160000（模型窗口）」，窗口未知显示「生效 32000（默认）」并提示可去模型参数里填写。
  `.env.example` 默认注释掉 `context_token_budget`，所以新配置会走模型窗口；如果 `.env` 里显式写了
  这个键，它优先于模型窗口，想用自动推导就注释掉。保存后下一轮生效，同一轮的主任务与子代理都保持轮首预算；`context_compressed` 事件同时带
  `budget`（生效整数）、`budget_source`（`file` / `env` / `model` / `default`）和已知时的
  `context_window`，压缩标记显示「预算 X（来源） · 压缩后估算 Y」，不再写「剩余」。显式 override
  高于安全值时**不截断**，原值生效（source=`file`）并在设置页 / 压缩标记提示「可能超过安全预算」。
- **压缩策略**：设置页「运行」区可选择 `context_compress_strategy`：`truncate`（默认，零额外
  模型调用）或 `summarize`（由当前模型生成摘要；模型调用失败或返回空时用占位说明替代摘要，
  不阻塞本轮、不重试 `truncate`）。生效优先级为
  **文件 `data/runtime.json` > `.env` 的 `context_compress_strategy` > 默认 `truncate`**，
  旁边显示当前生效值与来源；保存只影响**下一轮**（轮首快照，运行中的轮及其子代理保持原值），
  重启后保留。`context_compress_strategy` 的环境变量默认值仍是 `truncate`，不会因为本设置改成
  `summarize`。
- **估算口径**：压缩估算器无第三方依赖。ASCII / 代码按 4 字符/token，CJK 等非 ASCII 字符按
  **不少于 1 token/字**计，tool_calls 与角色开销保留。`context_window >= 200000` 的模型自动预算
  160000（估算单位），不再在 32k 处 truncate；这不承诺「可安全使用 200k 真实 token」，严格计量
  仍延期。
- **坏运行时文件**：`data/runtime.json` 解析失败 / 字段非法时，启动会拒绝并在开发终端 / 后台启动
  日志（`data/logs/server.log`）里给出带路径与修法的可读错误；不会自动重置或改写。
  修法：删掉该文件回到 env / 模型窗口 / 默认，或写成
  `{"schema_version": 3, "max_steps": <正整数>, "context_token_budget_override": <正整数或 null>, "context_compress_strategy": "truncate" 或 "summarize"}`
  后重启；旧 v1 / v2 文件仍可读，读取不会改写，首次在设置页保存才写 v3（旧的 v2 build 遇 v3
  按既有严格版本检查 fail-fast，不会静默剥字段）。步数耗尽收尾里的「调大单轮步数上限」现在指
  设置页「运行」区，不需要改 `.env` 或重启（#364b / #362b / #394）。

## 5. 模型与 Provider

- **v2 配置**：Provider（地址 / 协议 / Key）+ 模型目录（一个 Provider 下挂多个模型条目），设置页按
  Provider 卡片 + 模型目录展示。旧扁平 `/api/models` 投影与 CRUD 已移除（ADR 0013），设置页只读
  `GET /api/providers` + `/api/providers/{id}/models`。
- **预置与模板**：后端预置的 Provider 种子是 **DeepSeek**；「添加模型提供商」对话框另有内置的
  **OpenCode Go** 模板（预填 Provider ID、名称、地址、协议与环境变量名，不预置模型、不写存储），
  配置与排障见 [opencode-go.md](opencode-go.md)。
- **协议**：支持 **OpenAI 兼容** 与 **Anthropic 原生**（非流式）；Anthropic 的「获取可用模型」
  暂不支持。`thinking` / `reasoning_effort` 可配置，OpenAI 兼容路径经 `extra_body` 透传；
  Anthropic 路径只接受 thinking 关闭 / reasoning_effort 为空。**写面**（设置页 / API）会 400；
  手改 `data/models.json` 不经过写面校验，运行时才抛 `ValueError`（见
  [ADR 0011](adr/0011-model-config-two-protocols.md)）。
- **Key 来源**：界面粘贴（存 `~/.qianfan/credentials.json`，仓库外，明文）优先；其次配置里写的
  环境变量名（如 `LLM_API_KEY` / `DASHSCOPE_API_KEY`）。接口只回「已设 / 未设」与来源（粘贴 /
  环境变量 / 无），不回 Key 本身。保存 Key 失败时界面显示后端返回的原因与下一步（#244）。
- **选择与切换**：新建任务默认用全局默认，创建前也可先选一套；任务里可中途换模型，下一条消息生效；
  子代理与压缩摘要跟随父任务的模型。
- **采样参数**：挂在模型条目上、Provider 可给默认值。`temperature`（缺省 0.2）、`max_tokens`、
  `thinking` / `reasoning_effort`（限 `low` / `medium` / `high`）；参数可显式清空回落到
  Provider / 缺省。
- **上下文窗口**：设置 → 模型目录 → 参数里的「上下文窗口（tokens）」可填模型真实窗口（正整数），
  留空 = 未知；清空后保存 = `null`。填了以后，没有文件 override / env 显式值时，当前轮预算按
  `floor(window × 0.8)` 自动推导（source=`model`）；窗口未知则回退 env / 32000。显式预算 override
  见 §4「上下文预算」；文件 override 高于安全值时不会被静默截断。该字段保存在 `data/models.json`
  的模型条目上，不是 Provider 默认，也不自动发现。设置页显示的是**默认模型**窗口推导的全局值；
  任务的 `context_compressed` 事件使用该任务当轮模型窗口。
- **坏文件与旧格式**：旧格式 `data/models.json`（无 `schema_version` 的扁平 profile）不再迁移：
  加载时明确拒绝且原文件字节不变，请在设置页重新添加 Provider 与模型。JSON 解析失败、结构不是对象或
  未来版本会 quarantine 后 seed；v2 里单条非法 provider / 条目只丢弃该条。**非 UTF-8 文件也按
  坏文件处理**（quarantine 后 seed，原文件字节保留）。
- **明文与条款**：粘贴的 Key 明文落盘，同账号的 `shell` 读得到；Coding Plan 条款通常不允许自建
  客户端调用，用「自定义」后果自担。

## 6. 能力包与预设

- **六个能力包**：`files` / `shell` / `skills` / `web-search` / `subagent` / `mcp`；工具面与注入面
  按包声明装配。
- **三档预设**：`minimal`（files + shell）、`research`（files + shell + skills + web-search +
  subagent + mcp，当前与 full 同一面）、`full`（全部，**默认 = 原行为**）。
- **保存与生效**：保存态在 `data/plugins.json`，格式 `{preset, overrides}`；overrides 叠在 preset 上
  （`true` 强制开 / `false` 强制关），由设置页「能力」区或 `PUT /api/plugins` 写入，**重启后台生效**。
- **一次性覆盖**：`qianfan --preset <id>`（网页后台）或 `qianfan repl --preset <id>`（终端），不写
  文件。优先级：**CLI（本次运行）> `data/plugins.json`（文件存在即权威）> `PLUGINS_PRESET` 环境变量
  （仅文件缺失时回退）> 默认 `full`**。
- **真关**：关掉的包不实例化、不进 schema / dispatch / 注入、不连 MCP（不承诺模块不被 import）；
  子代理实际面 = 固定档 ∩ 已启用包 ∩ 父任务已挂载工具。
- **错误口径**：未知 preset / 包 id 启动即错；`data/plugins.json` 的 JSON 语法 / 校验错误会指出路径
  与修法。**CLI 一次性覆盖不豁免坏文件**。文件非法时即使带 `--preset` 也启动即错（文件仍是权威配置，
  不允许静默绕过；先删除或修好文件）。**非 UTF-8 的 `plugins.json` 按同样的可读错误处理**
  （指出路径与修法）。
- **`GET /api/plugins`**：`saved` 是文件内容（含 `exists`），`active` 是实际装配面；文件存在且
  preset / overrides 与 active 不同时 `restart_required=true`。

## 7. 技能与命令菜单

- **技能发现**：按 home 层 `~/.agents/skills` + 任务目录 `.agents/skills` 两层发现，同名合并成一行；
  选中后插入 `使用技能「name」：` 引用，并加入可移除的已选技能标签。没有 `@file` 语法。
- **显式技能注入**：新建任务与续说都会把已选技能正文放在用户原话前注入模型，只生效这一轮；
  同名 home / workspace 两层都注入，单份正文最多保留前 8192 UTF-8 字节。删引用文字不会取消标签，
  发送成功只清已发送标签，失败保留。下一条消息不带 `skills` 就不注入；关闭 `skills` 能力包后忽略该字段。
  API 调用可在 `POST /api/tasks` 或 `POST /api/tasks/{id}/messages` 的 JSON 中传 `skills: ["name"]`；
  未知 / 已删除名称（选中名无任何可读层）返回 400；单层不可读按缺省跳过，与 `load_skill` 一致。
  注入正文随 checkpoint 保留，Trace 的 `skills_injected` 与模型请求可查。
- **输入框命令**：输入 `/` 唤起命令菜单（`/new` `/stop` `/plan` `/build` `/model` `/resume`
  `/tasks` `/help`），↑ / ↓ 移动、Enter / Tab 执行。
- **技能菜单**：`/` 菜单在命令之后列出两层技能（按 `/` 后的文字过滤）；选中插入引用并加入可移除标签，不直接执行。

## 8. 观测与排障

- **SSE + trace**：SSE 事件流 + JSONL trace；主任务 / 子代理 / 压缩的模型调用按 HTTP 尝试写入同一
  trace（脱敏请求、完整响应 / 错误、实际 usage，未返回则未知），SSE 只带轻量摘要与读取指针。
- **前端 Trace 区**：按模型调用展开读取请求 / 响应 / 错误并标记截断或未完成，也可回放 / 导出完整
  trace。终端只打印一行调用摘要与 `/api/tasks/<task_id>/trace?type=llm_call&call_id=<call_id>` 指针。
- **常见排障**：
  - **缺 `frontend/dist` / 产物过期**：`qianfan` 会提示；在 `frontend/` 下 `npm ci && npm run build`。
  - **Key 写失败**：Key 文件在仓库外的 `~/.qianfan/`；进程被沙箱 / 权限边界挡住写该目录时，界面
    显示后端返回的原因与下一步（#244）：用普通终端启动 `qianfan`，或改用该配置的环境变量。
  - **401**：`auth_enabled=true` 时 token 为空 / 占位会拒绝启动；REST 只认 `Authorization: Bearer`，
    `?token=` 只给 SSE 与文件下载两个浏览器原生入口。
  - **409**：续跑要求 `INTERRUPTED` + checkpoint；删除运行中任务、续说目录已被删的任务、
    停止 `start.py` 开发后台都会返回 409，按提示先停止 / 恢复目录 / 回开发终端。
  - **Shell 选择**：缺 `pwsh` 或 Git Bash 时给可读错误；可在配置里设 `pwsh_path` / `bash_path`。
  - **搜索源**：duckduckgo 不可达时切 `search_provider=exa` 或 `serpapi` 并配好 Key。
  - **运行时设置文件坏**：`data/runtime.json` 坏 / 版本不对会让启动拒绝；优先级与修法见 §4
    「坏运行时文件」。旧 v1 / v2 文件可直接读，不改写；设置页首次保存才写 v3。外部手改文件需重启后台
    才生效，优先用设置页「运行」区保存。
  - **文件预览失败**：按状态给原因：0 连不上后台、400 路径越界、401 登录失效、404 任务或文件不存在、
    409 任务工作区不存在、415 二进制不可预览、200 响应无法解析，其余状态显示 HTTP 码与后端原因。
