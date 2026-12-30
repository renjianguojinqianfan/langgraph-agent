# Workspace 文件树、预览与变更 UI（#341–#346）执行 spec

> 状态：**已交付（2026-11-20 执行 spec；#341–#346 已关闭，PR #347 已合并，#348 收口）**。覆盖 #341、#342、#343、#344、#345、#346。
> 交付对账（2026-12-21）：代码面见 `backend/services/changes.py`、`backend/services/changes_diff.py`、`frontend/src/components/dash/` 与 `frontend/src/lib/changes.ts`；浏览器手测证据见 PR #347 评论（2026-11-21 部分覆盖，证据未入库），未覆盖项按未运行记。
> 各票 AC 是执行合同；本文件补**跨票术语、布局目标与 #343 的数据/API/安全契约**，不重复每张票的验收清单。
> 预览增强（#396 A2a，2026-12-21）：Markdown 渲染预览与图片预览见 §4.1；PDF / Office 预览仍不做。
> 研究依据：DeepSeek Harness `2e39e70`（`ui-sidebar-files`、`ui-deliverables`、`workspace-changes`、`ui-input-trigger`）、
> VS Code `1.147.0`、Codex / Cline / OpenHands / opencode；详细证据见公开仓库与上述 commit。
> 〔2026-12-06 措辞修订：弯引号改直引号，契约语义不变。〕

## 1. 三面模型

| 面 | 票 | 职责 |
|---|---|---|
| **Files** | #341 树、#344 预览、#346 浮动树 | 浏览任务工作区的全部文件；只读；树 + 代码 / Markdown / 图片预览 |
| **Changes** | #343（+ #400 shell） | 审阅**每个 round** 由 `write`/`edit`/`shell` 捕获产生的净变更；本轮尾部卡 + review tab |
| **Input** | #342 命令、#345 技能 | `/` 命令菜单与技能唤起；不做 `@file` |

420px 右栏：Files 先做 A（树 tab + 预览 tab），目标 C 是 #346 的浮动树；Changes 卡在**本轮对话尾部**，review tab 在右栏。**任何一面都不做硬分栏。**

## 2. 术语

- **round**：1-based 对话轮次，沿用 `round_no` / `StepRecord.round`。本仓库**不使用 dsh 的 turn 作为领域词**；票面/API/UI 统一写 round。
- **change**：某个 task 在某个 round 内，由捕获范围内的 `write`/`edit`/`shell` 调用触达的文件的净变更。不是 git diff，也不是工作区全局 diff。
- **reviewed**：前端会话内的"已看过"标记，不持久化、不上传、不改变文件。
- **Files / Changes**：两个独立面；Files 是浏览，Changes 是审阅，不能合成一个树。

## 3. 票面地图与 blocking

| 票 | 交付 | Blocked by |
|---|---|---|
| #341 | Files 树（A：树 tab） | None |
| #344 | 代码预览（只读、Shiki） | None（可与 #341 并行） |
| #346 | Files 浮动树（C：400–560px 树浮在预览上） | #341、#344 |
| #343 | Changes 卡 + review tab + capture/API | None |
| #342 | `/` 菜单 + 内置命令 | None |
| #345 | 技能目录 + `/` 唤起（Phase 1） | #342 |

## 4. Files 面

- **#341 树**：根展开、其余折叠；自动展开当前文件祖先；2s 轮询保留展开/选中/滚动；过滤按名称/路径；空目录不显示；2000 条截断；第一片不做单子目录链压缩。A 片不做硬分栏。
- **#344 预览**：点文件开预览 tab；面包屑、行号、Shiki 按需高亮、长行横向滚动、200KB/2000 行上限、binary/415/404/500 回退；只读。代码/纯文本优先；Markdown 渲染预览与图片预览由 #396 补齐（见 §4.1），PDF / Office 仍另开票。
- **#346 浮动树**：420px 落在 dsh 的 400–560px 带：树默认 260px、最小 180px、浮在预览上，预览保持整宽；<400px 填满面板；≥560px 侧栏并排；<768px 视口整栏。树状态按 task/pane 记忆，Escape 关闭，焦点回到 toggle。

### 4.1 文件预览增强（#396 A2a，2026-12-21）

- **Markdown（`.md` / `.markdown`）**：默认渲染预览，可切「源码」；切换文件 / 离开页签后回到默认渲染，同一文件内重渲染（轮询等）保留当前选择。源码视图沿用行号 + Shiki markdown 高亮。渲染复用 `lib/markdown`（`skipHtml`、无 `rehype-raw`，不执行原始 HTML / 内联脚本）；链接显式口径：仅 `http(s)` / `mailto` 渲染为外链（新标签页 + `noopener noreferrer`），相对路径、锚点、协议相对与其它 scheme 保持纯文本；Markdown 图片只允许 `http(s)`。两份视图共用 200KB 后端截断与 2000 行上限及提示。
- **图片**：支持后端 `mimetypes` 能给出 `image/*` 且浏览器可解码的常见格式：`png / jpg / jpeg / gif / webp / svg / bmp / ico / avif`。图片为二进制，不走文本预览（否则 415），改用现有认证下载端点 `GET /files/download` 读 blob，本地 object URL 展示并在切换 / 卸载时 revoke；不改后端 API。客户端上限 10MB，读取时分块累计计数（无 `Content-Length` 也在超过上限时中止）；超限、解码失败、空文件给可读回退 + 下载入口。`svg` 只经 `<img>` 渲染（不内联、不执行脚本、不加载外部资源）；`tif / tiff / heic / heif / psd` 给「不支持预览」回退 + 下载。
- **其余类型**：保持既有行号 + 高亮代码 / 纯文本、200KB / 2000 行上限、空文件与按 HTTP 状态分行的失败态。
- **不做**：PDF / Office 预览；编辑 / 保存；Monaco；`@file`。（shell 写入进 Changes 已由 #400 纳入 §5.1，不再是预览增强票的不做项。）

## 5. Changes 契约（#343）

### 5.1 捕获

- **捕获来源**：
  - `write` / `edit`：只捕获**成功执行**的工具调用；blocked / failed 不记录。
  - `shell`（#400，2026-12-24 拍板）：捕获**实际进入工具执行**的 shell 调用——包括 exit code 非零、超时、被停止，以及进入 `tool.run` 后抛未包装 Python 异常，一律按调用前后磁盘快照的实际净变更记录（shell 中途失败常已改一半文件，不记会让工作区被改了却在 Changes 里不可见）。只有**未进入工具执行**的调用（危险动作钩子 block、计划模式档外 / 能力包未挂载拒绝、未知工具、`begin` 前即未走到 `tool.run`）不记录。
- **首触 before 与合并**：每个 `(task_id, round, path)` 在本轮第一次被捕获前保存 `before`（若之前不存在则 `had_before=false`），每次捕获更新 `after`；同一文件在本轮被 `write` / `edit` / `shell` 以任意顺序多次触碰，合并成一张净变更；round 结束（停下/出错/完成）时 `finalize_round` 重读当前磁盘内容结算。被捕获过的路径，round 末的 `after` 可能包含捕获窗口之外的改动——UI/文档要说明「变更集不是完整工作区 diff」。
- **shell 快照契约（#400）**：
  1. **归因窗口**：按**单次 shell 调用前后**快照比对，只记录两次快照之间签名 `(size, mtime_ns)` 或存在性发生变化的文件，不做整轮首尾快照。两次 shell 之间外部写入（如用户 IDE 手改）不归因进 shell 捕获。shell 返回后才写入的后台驻留子进程、以及 shell 进程退出后才落盘的写入，不在该次窗口内持续追踪。
  2. **非 git 工作区与忽略集**：不依赖 `git diff` / `git ls-files`，非 git 目录与 git 仓库走同一套目录遍历。遍历时按目录名剪枝：精确名 `.git`、`venv`、`node_modules`、`dist`、`__pycache__`，以及前缀 `.venv`（覆盖 `.venv`、`.venv314`、`.venv-custom` 等）。普通文件只排除 `.git`（worktree gitfile）本身，名为 `dist` / `.venv-notes.txt` 的普通文件仍捕获；此外按**解析后的相对路径父目录组件**再过滤一遍忽略目录名，防符号链接别名（如 `nm -> node_modules`）绕过剪枝。本忽略集只作用于 Changes 的 shell 快照，**不改** Files 树 / `glob` / `grep` 的枚举与 `.gitignore` 语义（`workspace_files.py` 不动）。目录链接 / Windows junction 只有解析后仍在 workspace 根内且真实目录未访问过才进入（防越界、防环）；文件解析后也必须落在根内。**快照不完整对称豁免**：post 遍历不完整（目录 `OSError` / 非 `FileNotFoundError` 的 `stat` 失败）时不产出基于「缺失」的删除记录；对称地，pre 遍历或 pre `stat` 不完整时跳过本次 `pre_sigs` 中不存在的路径（不把漏扫的既有文件误报为 `added`），已在 `pre_sigs` 中的路径修改仍照常记录。工作区根目录在 shell 后缺失时本次 shell 捕获整体跳过（与 `finalize_round` 工作区缺失守卫一致，不批量误记 deleted）。API 只回 task 相对 POSIX 路径，过 `_is_safe_rel_path` 与 `resolve_in_workspace`。
  3. **before 字节与预算**：shell 前记录候选文件的 `(size, mtime_ns)`；只对 `size <= maxFileBytes`（2 MiB）且本轮快照累计已读字节不超过预读预算（默认 = `maxRoundBytes`，64 MiB）的文件暂存 `before` 字节（读后复核 `stat` 签名未变才入缓存）。调用后签名未变的文件跳过，不重读也不记录。发生变更但缺可用 `before` 字节的文件以 `oversized: true` 降级记录，不存内容 sidecar、不计算 diff（「缺有效 `before`」按 `ChangesStore` **合并后的首触 `before`** 判定：若本路径在本轮早前已成功落盘首触 `before` sidecar，`record` 已从 sidecar 恢复字节，则不因本次 shell 预读预算耗尽或瞬时读失败而降级）；`after` 超 `maxFileBytes` 同样 `oversized`；**`after` 存在但读取/stat 失败（含 finalize 阶段）不当作删除**：状态保持 `added`/`modified` 并标 `oversized: true` 降级，后续可读时仍由 `finalize_round` 结算（若已标 `oversized` 则保持降级标记）；只有确认文件已不在（`FileNotFoundError` 或非普通文件）才走删除。binary、单轮已存字节超 `maxRoundBytes` 沿用 §5.2 既有规则。**不新增 API 字段**，超限/读取降级统一复用 `oversized`。
  4. **shell 失败与删除**：见上「捕获来源」——shell 失败仍按磁盘结果记。shell 删除的、调用前已存在的文件按 `deleted` 保留并计 `before` 删除行数；本轮创建后又在后续 shell 删除记 `deleted` 0/0；**单次 shell 内新建又删除**净变更为零，不产出记录。
- `write` / `edit` 文件工具本身仍没有 delete/rename；`deleted` 状态由 shell 删除或 `finalize_round` 发现已捕获路径在 round 末缺失产生。
- **不产生 `missing`**：工作区整体缺失 / 改名不当作删除证据（见 `finalize_round` 守卫），保留最后一次 round 末记录；不允许静默丢记录。
- **归属**：记在触发该工具调用的 Task 上；带 `fixed_round` 的 recorder（子代理）其 `write` / `edit` / `shell` 捕获都归到父任务与触发它的父轮（当前子代理 `TOOL_TIERS` 不含 `shell`，此规则由 `ChangesRecorder(fixed_round=...)` seam 对 shell 快照断言）；两个独立任务共享工作区时，各自记录自己的 before/after，不承诺全局一致。

### 5.2 存储与生命周期

- 新增 `CHANGES_DIR`（Settings，默认 `<DATA_DIR>/changes`）；测试隔离必须重定向，会话守卫覆盖 `changes`。
- 结构：`<CHANGES_DIR>/<task_id>/<round>/<index>/{meta.json,before,after}`；`index` 按 `display` 排序后的稳定位置；`meta.json` 存 path/display/status/added/deleted/binary/oversized/coarse/sizes/tool_call_id。
- 文本内容存 sidecar；**不进 `tasks.json`、trace、SSE、日志**。任务删除时删除该 task 的目录；启动对账清理不属于任何任务的孤儿目录。
- 重启后仍可读；round 结束前中断也保留已捕获部分；resume 开启新 round，不覆盖旧 round。
- 上限：`maxFiles=500`、`maxFileBytes=2 MiB`、`maxRoundBytes=64 MiB`、`maxRenderedLines=2000`、`diffTimeout=100ms`。超过 maxFiles：`total` 报完整数、`files` 前 500、`truncated=true`；超过单文件/整轮字节：该文件标 `oversized`，不存内容、不计算 diff；diff 超时：单 hunk 整段替换并标 `coarse`。
- binary：任一侧含 NUL 或不是合法 UTF-8 → `binary:true`，不存内容，不计算 diff。
- 安全：sidecar 可能含文件内容/密钥；默认在本地 `data/`，API 只对已认证本地客户端开放；不返回绝对路径；任务删除清理；按仓库规则做一次 `security-review`。

### 5.3 API（只读）

- `GET /api/tasks/{id}/changes?round=N`
  - 200：`{round, total, truncated, added, deleted, files:[{index,path,display,status,added,deleted,binary,oversized}]}`
  - 无变更：200 + `total:0, files:[]`；任务不存在 404；round 非法 400；认证同其他 task 路由。
- `GET /api/tasks/{id}/changes/{round}/{index}`
  - 200：`{path,status,added,deleted,binary,oversized,coarse,truncated,hunks:[{oldStart,oldLines,newStart,newLines,lines:[...]}]}`
  - binary/oversized：带 flags、`hunks:[]`；index 不存在 404。
- `path` 为 task 相对 POSIX 路径；不返回 `CHANGES_DIR` 或本机绝对路径。
- 不新增写端点、不新增下载端点；文件下载沿用现有 `/files/download`。

### 5.4 UI

- **卡**：每个 round 的本轮对话尾部一张（最终回答之后、下一个用户输入之前）；无变更不显示；header（`已编辑 N 个文件` 或单文件）+ 文件行；默认 4 行后折叠；hover 500ms 出 unified 预览（最大 420px）；行/头点击打开 review tab。
- **review tab**：按 `(task_id, round)` 一个；已存在则复用/切换，不重复开；文件选择器、unified 默认 + split 切换（单侧变更自动 unified）、wrap、打开文件（复用 #344 预览 tab）/下载；`reviewed` 每文件一个 checkbox + `N/M reviewed`；不做 apply/reject。
- **reviewed**：前端内存态，按 round/task 重置；不持久化、不上传。
- 420px 单列；binary/oversized 行有状态 + 下载；不把完整 diff 硬塞进卡。
- 视觉沿用应用 token；不做全屏 review（全屏/加宽另开票）。

### 5.5 测试

- 后端：write/edit 捕获、shell 新建/覆盖/删除捕获、shell 非零退出仍按磁盘记录、blocked/未执行 shell 不记录、write/edit failed/blocked 不记录、单次调用归因窗口（窗口外 IDE 改动不归因）、shell 忽略集排除、before 字节超预算降级 oversized、first-touch before、round 末 after、added/modified/deleted、binary/oversized/coarse、maxFiles/maxFileBytes/maxRoundBytes、任务删除清理、孤儿清理、重启可读、并发任务、API auth/404/400/空、路径不泄漏。
- 前端：卡分组/折叠/计数、review tab 生命周期、reviewed 重置、unified/split、大文件/二进制、任务切换；纯函数/store 断言 + 手测清单，不引 jsdom。
- 门禁：后端 ruff/mypy/离线套件；前端 typecheck/test/build；文档链接/机器路径/设计 token 按触发面。

## 6. Input 面

- **#342**：`/` 在开头/空白后/标点后触发；URL/路径不触发；命令集 `/new`、`/stop`、`/plan`、`/build`、`/model`、`/resume`、`/tasks`、`/help`；无匹配按普通文本发送；执行命令清 token 不发消息；不做后端。
- **#345**：`GET /api/skills`（task_id/workspace、尊重 `skills` 包、只回 name/description/layer、不回路径）；技能组；选中插入可见引用；Phase 1 靠现有 `load_skill`，真机 Trace 必须证明调用。
- **#404（Phase 2）**：新建与续说请求可选 `skills: string[]`，是唯一权威，按选择顺序注入、同名去重、不限数量；省略 / 空数组保持旧行为。只生效一轮，下一条不带就不再注入。技能块位于用户原话前，形态 `<skill name="..." layer="home|workspace">正文</skill>`；同名两层都注入（home 先、workspace 后），去 frontmatter；单份正文超 8192 UTF-8 字节安全截断并标 `[truncated: 仅保留前 8192 字节]`。注入进入 LangGraph messages / checkpoint，续跑与崩溃恢复保留；`Task.conversation` 只存原话与技能名，界面不显示正文。未知 / 已删除名称（选中名无任何可读层）在发送时 400（不回路径）；单层不可读按缺省跳过，与 `load_skill` 一致。`skills` 包关闭时忽略字段、不校验、不注入。Trace 写一条仅日志的 `skills_injected`（正文 + 审计），checkpoint 轮首状态 `skill_injections` 存 name / layer / bytes / truncated / content_hash，不重复正文；不新增 SSE 事件。前端保留可见引用与已选 chips，删文字不取消选择，成功发送后只清已发送项、失败保留；新建成功后保留在途新选，主动切任务与 `/new` 清空。
- **同名技能**：`load_skill` 会把 home 与 workspace 两层的同名 `SKILL.md` 都返回；菜单按 name 去重并标注「home + workspace」，选择后的可见引用只写 name（加载两层），不要暗示只选了一层。

## 7. 验收矩阵（跨票）

| 行为 | 票 | 证据 |
|---|---|---|
| 嵌套树展开/过滤/轮询保状态 | #341 | 树纯函数/状态测试 + 手测 |
| 代码预览行号/高亮/截断/回退 | #344 | 预览纯函数测试 + 手测 |
| Markdown 渲染 / 图片预览 / 链接安全回退 | #396 | `lib/preview.test.ts` 纯函数测试 + 手测 |
| 420px 浮动树 | #346 | 手测（400/420/560/<400/<768） |
| write/edit/shell 后卡与 review tab | #343、#400 | 后端捕获/API 测试 + 前端 store 断言 + 手测 |
| `/` 命令 | #342 | 触发/命令纯函数测试 + 手测 |
| 技能目录与真机 load_skill | #345 | API 测试 + 真机 Trace |
| 显式技能轮首注入 | #404 | API / 两层顺序 / 截断 / 一次性 / checkpoint / Trace 测试 + 前端纯函数 + 手测 |
| 文档/安全/门禁 | 全部 | 各票 AC |

## 8. 不做

- 编辑/保存/重命名/删除/上传；git Changes/diff；apply/reject；@file（本轮）；PDF/Office 预览（Markdown 渲染与图片预览已由 #396 补齐）；Monaco；硬分栏；全屏 review；服务端枚举/忽略语义改动；shell 返回后后台驻留进程延迟写入的持续追踪（shell 快照契约见 §5.1）。

## 9. 研究依据（公开）

- DeepSeek Harness `2e39e70`：`packages/client/ui-sidebar-files`、`ui-sidebar-documentpreview`、`ui-deliverables`、`ui-input-trigger`、`packages/deliverables/workspace-changes`。
- VS Code `1.147.0`：Explorer 压缩树、preview/pinned tab、diff ≤900px inline、SCM 默认 list、agent 编辑三层 Keep/Undo。
- Codex / Cline / OpenHands / opencode：changed-files 列表、unified 窄栏、全量逃生口、只读审阅、状态持久化。
- 详细 `path:line` 与 permalink 见公开仓库与上述 commit；会话调研记录不随仓库发布。
