# 使用手册

> 面向日常使用。架构与 REST / SSE 契约见 [architecture.md](architecture.md)，安全边界见 [security.md](security.md)，UI 细节见 [frontend-design.md](frontend-design.md)，工程门禁见 [AGENTS.md](../AGENTS.md)。

## 1. 启动、工作区与工具

- **启动目录即工作区**：在哪个目录敲 `qianfan`，新任务就在那里读写、执行命令、加载 `AGENTS.md` 与 `.agents/skills`；页面 `?dir=` 优先。左栏切换工作区只换历史与新建落点，不重启后台。MCP 服务仍由整个后台共用。
- **历史与删除**：默认当前目录，可切「全部」；续说回任务自己的目录，目录被删后返回 409。删除只清任务记录、checkpoint、trace 与 changes sidecar，**不动工作区文件**；运行中任务拒绝删除，其名下后台进程会终止。
- **文件工具**：`read` / `write` / `edit` / `ls` / `glob` / `grep` 限定任务工作区。
- **`shell`**：Windows 默认 PowerShell 7，POSIX 默认 bash；Windows 显式 `shell="bash"` 走 Git Bash。以工作区为 cwd、白名单环境、默认 30s 超时（1–600s）；停止 / 超时回收本次调用进程组或 Job Object，自行脱离的进程不受管。输出只留尾部 30KB，无 CPU / 内存 / 磁盘 / 进程数上限。
- **变更（Changes）**：每轮停下后展示 `write` / `edit` 成功与 `shell` 实际磁盘净变更；同一文件一轮只算一条。不是完整工作区 diff；sidecar 在 `data/changes/<task_id>/`，可能含原文。限额常量见 `backend/services/changes.py`，设计契约见 `docs/specs/workspace-files-changes-ui.md`。
- **`web_search`**：支持 duckduckgo / serpapi / exa；duckduckgo 不可达时设 `search_provider=exa` 并配 `EXA_API_KEY`。
- **MCP**：stdio 只继承白名单环境；额外变量写 `mcp_servers[].env`，文件仍可读。只在 `mcp` 能力包启用时连接。
- **子代理**：`spawn_subagent` 两档，只能收窄父任务工具面；见 [architecture §4.6](architecture.md#46-子任务)。
- **失败回传**：工具只执行一次，不自动重试 / 熔断；失败或规则拒绝的原因回给模型。

## 2. 共享后台

- **一台机器一个后台**：独立进程持 `data/server.json` 单实例锁。日常 `qianfan` 复用健康实例，否则 detach 拉起，等 `/health` 就绪后开浏览器并退出启动器；关闭启动终端不停后台。第二次在别目录启动只定位到当前目录。
- **停止与状态**：`qianfan stop` 只请求锁登记的实例，服务端校验后优雅收尾；instance 不匹配被拒且不杀进程。`qianfan status` 输出 pid / port / mode / instance / started_at / healthy，无服务非 0。
- **开发后台**：`python start.py` 起的前台开发后台没有可编程退出钩子，`qianfan stop` 返回 409，回开发终端 Ctrl-C；它与 `qianfan` 互斥。手工 uvicorn 一律被拒，请用 `qianfan` / `qianfan serve` / `python start.py`。
- **host**：只允许 `127.0.0.1` / `localhost` / `::1`；`0.0.0.0` 等非回环启动即拒。开发 Vite 代理固定 IPv4 回环。
- **前端产物**：`frontend/dist` 由后端同源托管；缺失或过期时 `qianfan` 提示先构建。

## 3. 终端（qianfan repl）

```bash
qianfan repl
```

终端是共享后台的薄客户端：不另起运行时、不持任务锁，只走 REST / SSE。首条输入创建任务，之后沿同一 `task_id` 续说；关闭终端只断连，任务继续跑。

- **命令**：输入 `/help` 查看实时命令列表（实现见 `backend/repl.py`）。常用：`/new`、`/tasks`、`/use <id>`、`/stop`、`/resume`、`/mode plan|build`、`/model <id>`；`exit` / `quit` 退出。
- **Ctrl-C**：提示符处退出；等待任务时先停当前任务、回提示符。
- **连接**：先校验 auth / host / 插件预设，再确保后台；已有健康后台直接复用。目录 B 新建任务归 B，`/use` 接回的任务仍回自己的目录。
- **认证**：Bearer 只进 `Authorization` 头；本地 secret 登录只进 `POST /api/auth/token` 请求体；不进 URL 或日志。
- **断线不重放**：401 / 409 / 不可达都打印原因；恢复后先同步权威快照，不自动重发可能已成功的修改请求。
- **输出**：任务 / 步骤 / 工具 / 模型调用摘要与 final answer；思考块只在网页显示。危险动作仍当场拒绝，不弹 y/n。

## 4. 计划、续说与续跑

- **两模式**：一条 loop、一个 `agent` 节点；`plan` 用只读 `explore` 档，`build` 用全部已挂载工具；默认 `build`，开关黏性。
- **停下**：正常轮末、用户停止、步数耗尽都进 `INTERRUPTED`，分别记 `round_end` / `user_stop` / `step_budget`；LLM 错误进 `FAILED`。没有「完成」终态，`PENDING` 只是创建瞬间。
- **续说 / 续跑**：`POST /api/tasks/{id}/messages` 带新消息沿同一 checkpoint 继续；`POST /api/tasks/{id}/resume` 不带新消息，只接受 `INTERRUPTED` + checkpoint，否则 409。
- **步数上限的继续**：当前 / 最近 `step_budget` 轮的「继续」复用 resume，不自动重跑；历史轮只保留已写入文本。
- **计划文件**：唯一来源 `<任务目录>/.qianfan/plans/<task_id>.md`；停下时可整份编辑，外部编辑器同样生效，下一条消息按当前文件跑。
- **批准交接**：计划正常停下后的「按计划执行」= 切 `build` + 发「按计划开始执行」；失败 / 执行模式停下 / 无计划不显示，编辑中先保存。半成功可只补发消息。
- **checkpoint**：`SqliteSaver` + `durability="sync"`；格式 v2，v1 拒绝挂载，见 [迁移文档](migration-langgraph-1x.md) §2.4。
- **步数上限**：`max_steps` 按轮计，设置页「运行」区可设为任意 `>=1` 整数，无额外硬顶 / 无限模式；文件 > env > 默认，保存后下一轮生效。
- **上下文预算**：运行区只写 file override；留空按当前模型窗口自动，清空保存即清除。优先级为文件 override > env > 模型窗口 `max(1, window * 4 // 5)` > 默认 32000。统一公式即 `floor(window * 0.8)`，没有 200000 特判；例如窗口 200000 时预算为 160000。env 生效时输入框保持为空并显示来源。保存后下一轮生效，同轮主任务与子代理保持轮首预算；高 override 不静默截断，只提示风险。
- **压缩策略**：`truncate`（默认，零额外模型调用）或 `summarize`（摘要失败 / 空返回用占位说明，不重试 truncate）；文件 > env > 默认，下一轮生效。
- **估算口径**：ASCII / 代码按 4 字符/token，CJK 等非 ASCII 不少于 1 token/字，并保留 tool_calls 与角色开销。这是估算单位，不承诺 provider 真实 token 安全线。
- **坏运行时文件**：`data/runtime.json` 解析失败 / 字段非法时启动拒绝并给路径与修法，不自动重置。可删除文件回退 env / 模型 / 默认；v1 / v2 可读不改写，首次保存写 v3。

## 5. 模型与 Provider

- **v2 配置**：Provider（地址 / 协议 / Key）+ 模型目录；旧扁平 `/api/models` CRUD 已移除，设置页读 `/api/providers` 与 `/api/providers/{id}/models`。
- **预置与模板**：种子 Provider 是 DeepSeek；OpenCode Go 模板只预填字段、不写存储，见 [opencode-go.md](opencode-go.md)。
- **协议**：OpenAI 兼容与 Anthropic 原生（非流式）；Anthropic 不支持目录发现，只接受 thinking 关闭 / reasoning_effort 为空。写面会 400，手改文件则运行时报错。
- **Key 来源**：粘贴（仓库外 `~/.qianfan/credentials.json`，明文）优先，其次环境变量；接口只回已设状态与来源。
- **选择与切换**：新建用全局默认或创建前选择；任务可中途换模型，下一条消息生效；子代理与摘要跟随父任务。
- **采样参数**：模型条目可覆盖 Provider 默认；支持 temperature / max_tokens / thinking / reasoning_effort，显式清空回落到继承。
- **上下文窗口**：模型条目上的正整数，留空 = 未知；已知时参与 `floor(window * 0.8)` 自动预算，不自动发现、不是 Provider 默认。设置页全局值看默认模型，任务事件看当轮模型。
- **坏文件与旧格式**：v1 明确拒绝且原文件字节不变，不迁移 / 不备份；JSON 坏文件、未来版本、非 UTF-8 会 quarantine 后 seed，原文件保留。v2 单条非法 provider / 条目只丢弃该条。
- **明文与条款**：同账号 `shell` 可读粘贴 Key；Coding Plan 条款通常不允许自建客户端，用「自定义」后果自担。

## 6. 能力包与预设

- **六个包**：`files` / `shell` / `skills` / `web-search` / `subagent` / `mcp`；工具面与注入按包声明。
- **三档预设**：`minimal` / `research` / `full`（默认）；overrides 可强制开 / 关。
- **保存与生效**：`data/plugins.json` 存 `{preset, overrides}`，设置页「能力」或 `PUT /api/plugins` 写入，**重启生效**。优先级 CLI > 文件 > `PLUGINS_PRESET` > full；CLI 不豁免坏文件。
- **真关**：禁用包不实例化、不进 schema / dispatch / 注入、不连 MCP；子代理面只能收窄。
- **读取生效面**：`GET /api/plugins` 的 `saved` 是文件内容，`active` 是实际装配面；文件存在且两者不同才提示重启。

## 7. 技能与命令菜单

- **技能发现**：home `~/.agents/skills` + 任务目录 `.agents/skills` 两层，同名合并；选中插入 `使用技能「name」：` 与可移除标签。
- **显式注入**：选中技能正文放在该轮用户原话前，home / workspace 两层都注入，单份最多前 8192 UTF-8 字节。成功只清已发送项，失败保留；下一轮不带 `skills` 不注入，关闭 `skills` 包则忽略。
- **API**：创建 / 续说请求可带 `skills: ["name"]`；未知名称 400，单层不可读按缺省跳过。Trace 的 `skills_injected` 与模型请求可查。
- **输入框**：`/` 唤起命令与技能菜单，↑ / ↓ 移动，Enter / Tab 执行；实时列表以 `frontend/src/lib/slashCommands.ts` 与 `backend/repl.py` 为准。

## 8. 观测与排障

- **SSE + trace**：事件流 + JSONL trace；模型调用按尝试写入脱敏请求、完整响应 / 错误与实际 usage，SSE 只带摘要。
- **Trace 区**：网页展开模型调用或回放 / 导出；终端只打一行摘要与读取指针。

**常见排障**：

- **缺 `frontend/dist` / 产物过期**：在 `frontend/` 跑 `npm ci && npm run build`。
- **Key 写失败**：Key 在仓库外 `~/.qianfan/`；用普通终端启动，或改用配置的环境变量。
- **401**：空 / 占位 token 会拒启；REST 只认 Bearer，`?token=` 仅 SSE 与文件下载。
- **409**：resume 需 `INTERRUPTED` + checkpoint；运行中删除、工作区已删、停止开发后台都会 409，按原因先停 / 恢复目录 / 回开发终端。
- **Shell 选择**：缺 pwsh / Git Bash 时给可读错误；配置 `pwsh_path` / `bash_path`。
- **搜索源**：duckduckgo 不可达时切 exa / serpapi 并配 Key。
- **运行时设置坏**：启动拒绝且不静默重置；优先级与修法见 §4，优先用设置页保存。
- **文件预览失败**：0 连不上后台、400 越界、401 登录失效、404 任务 / 文件不存在、409 工作区不存在、415 二进制、200 解析失败，其余显示 HTTP 码与后端原因。
