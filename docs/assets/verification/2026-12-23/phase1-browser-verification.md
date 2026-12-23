# Phase 1 三票浏览器手测补验记录（2026-12-23，内置浏览器 + Mock LLM）

- 被验代码：本地 `master` 合并后提交 `5a25fdb`（含 PR #397 合并提交 `7667589`，以及 PR #398 `5a25fdb` 中新增的两条 #395 手测项；PR #393 只改前端构建工具 vite 版本）。对应功能票：#394、#395、#396。
- 结构化结果：[`phase1-results.json`](phase1-results.json)。本文件与 JSON 均不记录本机绝对路径，临时目录以 `<verify_tmp>` / 夹具工作区以 `<verify_ws>` 代称。
- **模型口径**：后端以 `USE_MOCK_LLM=true` 与 `MOCK_LLM_SCRIPT_PATH` JSON 脚本驱动 `MockLLMClient` 跑真实 agent loop、真实 shell 工具与真实收尾/持久化；**mock 不冒充真实模型，本轮真实模型验证未运行**。
- **环境隔离**：用 `start.py --backend-only --mock --port <隔离端口>` 启动（后端同源托管已构建的 `frontend/dist`），`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` / `CHANGES_DIR` 全部指向独立临时目录 `<verify_tmp>`。验证结束后主仓 `data/tasks.json` 修改时间仍为 2026-11-21，主仓 `data/` 下未生成 `runtime.json` 或 `server.json`；结束后已停后端（释放实例锁）、停代理（确认两端口关闭）、用不跟随链接的 Python `unlink`/`rmdir` 删除 `<verify_tmp>`，并关闭全部测试浏览器标签（结束后 `tabs` 为空、`panelVisible=false`）。
- **浏览器与证据方式**：使用 Kimi Code 内置浏览器**后台标签**（全程 `visible=false`、`panelVisible=false`，不呼出面板、不切换用户当前视图，未使用 Computer Use，不占用户鼠标键盘窗口）。因隐藏后台标签不做页面帧合成，截图接口超时，**按「不占用用户窗口」要求未呼出面板截图，本批无截图附件**；证据改用 DOM 文本块 / 元素 role 与名称快照，以及一个透明 HTTP 转发代理记录的**真实请求方法、路径、JSON 请求体、响应状态码与流式中断字节数**（SSE 原样流式转发；代理不改被测代码与载荷）。该工具不提供 JS 执行、任意 HTML 属性 dump 或 console 日志读取接口；凡清单子句依赖这些能力的，**整条保持未勾选**，只在本文件与 JSON 如实记录已验子项。
- **勾选口径**：只有清单一条的全部子句都有直接观测证据（或属性值明确到源码行 + 原生关联结果双重核对）才勾 `[x]`；`pass` = 已勾，`partial` = 部分子项通过但整条保持 `[ ]`，`not_run` = 未运行保持 `[ ]`。合计：#396 **4 勾 / 7 未勾**（7 条中 5 条 partial、2 条未运行），#395 **7 勾 / 0 未勾**，#394 **3 勾 / 1 未勾**（1 条 partial）。

## #396 文件预览增强手测清单（4 勾 / 7 未勾）

| 序 | 状态 | 已观测证据 | 未勾原因 / 未运行说明 |
|---|---|---|---|
| 1 | **通过 [x]** | `.md` 默认渲染含 `一级标题（正文应从 h2 起）` / `二级标题` / `列表项 A` / 表格行 `名称 值` / 代码块；「源码」视图出现行号 1–19 与 Markdown 原文。点击「源码」进源码、键盘 Enter 在「预览」上切回渲染、Space 切源码；行为链「聚焦预览 → Tab → Space」把焦点移到「源码」并激活切到源码视图；按钮组为 `group` 名称 `Markdown 视图`，`aria-pressed` 属性在 `FilePreviewTab.tsx:453,461` 按 `markdownView` 绑定、切换后视图结果同步变化。切到 `other.md`（同为默认渲染）再点回 `guide.md` 页签恢复默认渲染；在源码视图下触发外部真实重渲染（开关浮动树 + 新建一个 mock 任务向全局 store 推送 SSE 事件并等待 3s），视图仍停在源码（行号 1–19 与原文 `# 一级标题` 保持，不重置为渲染） | — |
| 2 | 部分通过 [ ] | `xss.md` 含 `<script>window.__xss=1;alert(1)</script>`、`<img src=x onerror=...>`、`javascript:` 与 `data:text/html` 链接：渲染后文本仅保留标题 `安全测试`、`bad 和 data`、`安全段正常显示。`；DOM 文本中无脚本源码或 `onerror` 属性；全文链接只剩「跳到对话记录」与「下载 xss.md」，`javascript:` / `data:` **0 个链接元素**；页面始终无 `alert` 弹窗（脚本未执行） | 「无控制台报错」子句：后台标签工具无 console 日志读取接口，未直接读取控制台，故整条不勾 |
| 3 | 部分通过 [ ] | `guide.md` 中 `https://` / `http://` / `mailto:` 三个目标渲染为 3 个链接元素（名称 `外链 https` / `外链 http` / `邮件`）；`./other.md`、`#anchor`、`//evil.example`、`file://...` 均只出现在段落文本中、**无对应链接元素**；图片方面，`https://` 图片走图片节点，`data:` 与 `./pic.png` 只显示 `data图` / `相对图` alt 文本；链接 strict 策略源码 `markdown.tsx:76-80` 含 `target="_blank"` 与 `rel="noopener noreferrer"`，图片 `:136-140` 含 `referrerPolicy="no-referrer"` | 点击外链时内置浏览器宿主把 `target="_blank"` 新窗口请求接管到**当前标签页**导航（`tabs` 数未增加），无法用该宿主实测新标签页打开；`rel` / `referrerpolicy` 具体属性值只做了源码行与已有单测（`markdown.memo.test.ts:30`）核对，未从实时 DOM 读出 |
| 4 | **通过 [x]** | `big-lines.md`（2105 行、52.4KB）：渲染视图出现提示 `仅显示前 2000 行，完整内容请下载。`，`第 2000 行内容文字` 存在（count 1）而 `第 2001 行内容文字` count 0；切到源码视图同样出现该截断提示并显示连续行号。`big-bytes.md`（293.8KB）显示 `仅显示前 2000 行（文件超过 200KB），完整内容请下载。`（渲染与源码同用 `model.lines`，`FilePreviewTab.tsx:505,542-549`，2000 行上限由 `codePreview.test.ts:82-88` 钉死）。`empty.md`（0B）显示 `空文件`，活动预览无可见的 `Markdown 视图` 切换组 | — |
| 5 | 部分通过 [ ] | 实测 8 种真实图片文件 `png / jpg / gif / webp / bmp / ico / avif / svg`：每种均成功挂载图片预览区（`role=region`、名称 `<文件> 文件内容`，内部仅在该图片成功就绪时渲染 `<img>`）且头部显示大小与 `下载 <文件名>` 链接。`pic.svg` 内含 `<script>window.__svgxss=1;</script>`：仅以图片方式渲染，DOM 文本中 `__svgxss` 为 0，无内联脚本执行弹窗 | 清单还列了 `.jpeg` 扩展名（本轮实测的是 `.jpg`，未单独造 `.jpeg`）；object URL 无残留无法从工具读内部引用、居中视觉因后台不截图未目视、`控制台无报错` 未读 console |
| 6 | **通过 [x]** | 17.39MiB（18,232,846 字节）有效 `huge.png`：代理对该响应**故意省略 `Content-Length`** 并按 64KB 分块发送。浏览器约 1.9s 显示「图片过大，未预览」+ `下载 huge.png` 链接，且未挂载图片预览区（`huge.png 文件内容` region count 0，无破图）。代理端记录：客户端在累计收到 **10,616,832 字节**（约 10.12MiB，刚过 10MiB）时主动断开流（`client_aborted_early: ConnectionAbortedError`，`stream_completed_bytes=10616832` 小于总量 `18232846`）——直接证明前端在无 Content-Length 时按流分块计数并在超 10MB 后主动中止下载 | — |
| 7 | 部分通过 [ ] | 41B 非图片字节 `broken.png` 与 0 字节 `zero.png`：两者均显示「图片无法显示」标题与对应 `下载` 链接；图片预览区未挂载，页面后续继续响应点击与快照（不白屏、未卡死） | 「控制台无未捕获异常」子句未读 console，整条不勾 |
| 8 | **通过 [x]** | 5 个后缀 `sample.tif` / `sample.tiff` / `sample.psd` / `sample.heic` / `sample.heif` 逐个在 UI 点开：全部显示「该图片格式暂不支持预览」+ 对应 `下载` 链接。清空后重新打开该类文件期间，代理记录到指向这 5 个文件的 HTTP 请求数为 **0**（客户端直接按扩展名短路，连 `/files/download` 都未发，自然没有任何 `/files/preview` 文本预览请求） | — |
| 9 | 未运行 [ ] | 未执行 401 / 404 / 409 / 500 / 断网失败矩阵与隐藏页签不发请求子句 | 本轮时间花在已可精确验证的 1/4/6/8 与停因上，未跑该矩阵 |
| 10 | 未运行 [ ] | 未对 `.ts` 高亮、纯文本、二进制 415 与 420px 横向滚动做整条走查 | 含 420px 视觉溢出子项需截图或布局度量，本轮未单独跑 |
| 11 | 部分通过 [ ] | DOM 元素快照确认 Markdown 渲染区与图片区均为 `role=region` 且名称分别为 `<path> 文件内容`；切换按钮组存在 `group` 角色名称 `Markdown 视图`；回退标题在普通流程中被文本快照读到 | region 的 Tab 可聚焦未用行为链逐一断言（`FilePreviewTab.tsx:502,513,532` 源码有 `tabIndex={0}`），读屏软件朗读未运行 |

## #395 逐轮停因手测清单（7 勾 / 0 未勾，全部通过）

来源分两类并分开说明：**真实 mock 运行**（任务 A、任务 U、第三轮实时消息，走真实 loop / 工具 / 收尾）与**落盘兼容旧快照预写**（4 条构造在 `tasks.json` 里的已收尾任务，经重启由后端正常加载并通过 REST 提供给前端，用来覆盖「旧记录缺字段」「历史脏快照残留旧停因」这两类无法在当前代码正常收尾里自然产出的输入）。预写记录全部使用已收尾的 `done` / `failed` 步骤（无 `running`/`pending`），启动对账不会改写它们；预写前已在磁盘断言 `legacy` 两条记录的 turn 键只有 `role`/`content`，后端启动并读取后再次断言磁盘这些 turn **仍无 `stop_reason` 字段**（加载不改写成立）。`user_stop` 的产生方式是对运行中慢命令调用官方停止 API（与 UI「停止」按钮同一后端路由 `stop()`）。

| 序 | 状态 | 浏览器 DOM 直接证据 |
|---|---|---|
| 1 | **通过 [x]** | 任务 A 真实首轮被步数预算停在 `step_budget`（API 验证任务级 `stop_reason=step_budget`、两个 turn 均 `step_budget`）时，最新轮显示 `未完成 本轮未完成 2 次工具调用`、系统收尾 `未完成：本轮已达到 2 步上限…` 以及 `继续` 按钮（`button` 名 `继续`，count 1）。经 UI composer 发送第二条消息后第二轮正常停下（turn `stop_reason` 依次为 `step_budget, step_budget, round_end, round_end`），此时 DOM 顺序为：`未完成 本轮未完成 2 次工具调用` + 同一收尾文本 → `继续第二轮` → `已完成 已完成分析 1 次工具调用` + `第二轮正常回答正文`，且全文档按钮过滤 `继续` 的 `total = 0`（旧轮无「继续」，最新轮非 step_budget 也无「继续」） |
| 2 | **通过 [x]** | 任务 U 在 12s 慢 shell 期间被官方停止 API 停为 `user_stop`（round 1 仅 1 个 `user_stop` user turn、无 assistant 回答、`final_answer` 为空）。续跑出后续两轮后，DOM 第 1 轮为：`慢命令停止任务U` → `已停下 本轮已停下 1 次工具调用`（下一行直接是第二轮用户气泡），不出现「未完成」；全页 `继续` 按钮过滤 `total = 0` |
| 3 | **通过 [x]** | 任务 U 第 2 轮成为历史轮，其模型普通回答文本刻意设为以 `未完成：` 开头（`未完成：这是模型普通回答开头而非系统收尾`，落盘逐轮字段为 `round_end`）：DOM 显示 `已完成 已完成分析 1 次工具调用`，正文完整平铺显示该 `未完成：…` 文本，轮头不是「未完成」，也没有系统收尾提示 |
| 4 | **通过 [x]** | 预写记录 A（所有 turn 无 `stop_reason` 字段，任务级 `INTERRUPTED` + `stop_reason=user_stop`）：DOM 依次为 `已完成 已完成分析` + 回答一（历史有答）、`已停下 本轮已停下`（历史无答）、`已停下 本轮已停下` + 回答三（最新轮按任务级回退）。预写记录 B（turn 无字段，任务级 `INTERRUPTED` + `stop_reason=step_budget`）：历史有答轮仍为 `已完成`（不被任务级 step_budget 误判），最新轮显示 `未完成 本轮未完成` + `旧B系统收尾正文` + `继续` 按钮（`wait_for` 命中 `继续` count 1）。磁盘验证两条旧记录加载后 turn 键仍为 `role, content` 不含 `stop_reason`（不清空不改写） |
| 5 | **通过 [x]** | 预写两条 `INTERRUPTED` + 任务级 `user_stop` 快照（步骤均 `done`）：P1 当前轮逐轮字段全为 `""`（等同认领清空态）；P2 当前轮 turn 残留 `step_budget`（与任务级不一致）。两条在浏览器最新轮均显示 `已停下 本轮已停下`（P1 前一轮历史仍为 `已完成`），文本 `从当前进度开新一轮`（`IncompleteNotice` 内容）`wait_for` 断言 `count = 0`，即不出现旧 `step_budget` 的 IncompleteNotice。（补充观测：若人为把该轮最后一步也设成 `failed`，按既有 `roundState` 步骤裁决顺序轮头显示「处理失败」，但同样不会出现旧「未完成」提示与 IncompleteNotice。） |
| 6 | **通过 [x]** | 预写记录 F（`status=FAILED`、任务级 `stop_reason=""`，最新轮 user/assistant turn 均残留 `step_budget` 与旧收尾文本，更早一轮历史 turn 也是 `step_budget`）：DOM 历史轮显示 `未完成 本轮未完成` + `历史第一轮系统收尾文本`，最新轮显示 `处理失败 本轮处理失败`（失败详情 `任务失败：模拟异常落FAILED`），`IncompleteNotice` 文本 `从当前进度开新一轮` 断言 `count = 0`（最新轮不显示旧停因与「未完成」提示） |
| 7 | **通过 [x]** | ① 刷新 + 重选：任务 A 跑出第 1 轮 `step_budget` + 第 2 轮 `round_end` 后整页重新导航刷新，重选任务 A，DOM 仍恢复为第 1 轮 `未完成…` + 收尾、第 2 轮 `已完成` + 正文，`继续` 按钮 `total = 0`（来自 REST 快照）。② 多标签与回放：再开一个后台标签（`visible=false`）载入应用并通过初始 SSE 回放选中任务 A，第 1 轮 `未完成`、第 2 轮 `已完成` 正确（历史 `task_interrupted(step_budget)` 回放未把第 2 轮改成未完成）；随后用 API 发第三轮消息触发两个标签同时收实时 SSE（`task_resumed` / 新 `task_interrupted`），两个标签 DOM 快照均同步变为：第 1 轮 `未完成` + 收尾、第 2 轮 `已完成`、第 3 轮 `已完成`。测试后第二个标签已关闭 |

## #394 压缩策略运行设置手测清单（3 勾 / 1 未勾）

说明：UI 来源文案函数 `runtimeSourceLabel` 的实际字符串是 `文件（data/runtime.json）`、`环境变量 / Settings`、`默认值`（清单简写的「文件」「环境变量」在界面上以带括注全称显示，下表引用完整原文）。PUT 载荷字段通过转发代理记录的原始请求体 JSON 断言，不只看页面显示值。

| 序 | 状态 | 证据 |
|---|---|---|
| 1 | **通过 [x]** | 初始生效 `truncate` / 环境变量来源。下拉选 `summarize` 后未保存时，下拉值已是 `summarize` 而界面生效行仍是 `当前生效：truncate · 来源：环境变量 / Settings`；保存按钮由 `disabled` 变可用。点保存后界面出现 `当前生效：summarize · 来源：文件（data/runtime.json）` 与 `role=status` 成功提示 `运行设置已保存；下一轮生效。`。代理记录期间 `PUT /api/runtime-settings` **恰好 1 次、状态 200，请求体 JSON 严格等于 `{"context_compress_strategy": "summarize"}`**（不含 `max_steps` 或 override）；同时 `GET /api/runtime-settings` 返回策略 `summarize` / 来源 `file` / `max_steps=15`，磁盘 `runtime.json` 为 `{"schema_version": 3, "max_steps": 15, "context_token_budget_override": null, "context_compress_strategy": "summarize"}` |
| 2 | **通过 [x]** | 按实例锁文件 PID 核对命令行（确认为本隔离实例的 uvicorn 进程）杀掉后端进程树，`start.py` 正常释放实例锁退出。用相同环境变量（不另设策略 env）重启后端，锁文件更新，`GET` 返回 `summarize` / `file`；浏览器整页导航刷新（新 generation）并打开设置，界面显示 `当前生效：summarize · 来源：文件（data/runtime.json）`，策略 `<select>` 的值读取为 `summarize` |
| 3 | **通过 [x]** | 再次停后端、删除隔离目录里的 `runtime.json`，带进程环境变量 `CONTEXT_COMPRESS_STRATEGY=summarize` 启动：启动后未生成空文件，API 显示策略 `summarize` / 来源 `env`。浏览器整页刷新打开设置，界面显示 `当前生效：summarize · 来源：环境变量 / Settings`，下拉框值为 `summarize`。不改下拉，只在 `max_steps` 数字输入框把 `15` 改为 `19` 并保存：界面变为 `当前生效：19 · 来源：文件（data/runtime.json）` 与 `当前生效：summarize · 来源：文件（data/runtime.json）`。代理日志记录 `PUT` 恰好 1 次且**请求体严格等于 `{"max_steps": 19}`**（不含 `context_compress_strategy`，未误发策略）；磁盘 v3 文件写入 `context_compress_strategy: "summarize"`、`max_steps: 19`、`schema_version: 3`，API 策略来源变为 `file` |
| 4 | 部分通过 [ ] | Tab 可达下拉与保存按钮：对聚焦的策略下拉按 ArrowUp 切草稿后，接着按 **Tab 再按 Enter**（不点鼠标）即触发保存——代理记录到恰好一条 PUT，载荷 `{"context_compress_strategy": "truncate"}`，界面生效行变为 `当前生效：truncate · 来源：文件（data/runtime.json）`。label 与 hint 关联：`label htmlFor` 与 `select id` 同为 `${baseId}-strategy`、`aria-describedby` 指向存在的 `${baseId}-strategy-hint`（`RuntimeSection.tsx:228,233,236,246`），下拉框原生 accessible name 读取结果就是 label 全文 `上下文压缩策略（context_compress_strategy）`（原生 label 关联成立的直接证据） | 未满足项：① 没有直接鼠标点击 `<label>` 文本节点本身（工具元素列表不索引纯文本 label 节点；关联已由 accessible name 证明）；② 「焦点环可见」未做像素目视确认（后台标签不截图；全局 `index.css:106` 有 `:focus-visible` 规则） |

## 四态与边界汇总

- **通过**：上表标「通过 [x]」的 #396 4 条、#395 7 条、#394 3 条（共 **14 条**），均有本轮实时 DOM 与请求/磁盘记录。
- **未运行 / 未完整通过（保持未勾）**：#396 第 9、10 条整条未运行；#396 第 2、3、5、7、11 条与 #394 第 4 条为部分子项通过、整条未勾（原因见各表）。**没有虚勾。**
- **真实模型**：**未运行**。本轮全部走离线 `MockLLMClient` 脚本，不能用来证明真实模型压缩质量或真实模型停因行为。`context_compress_strategy` 选择 `summarize` 只验证了设置存储、来源与接口载荷，本轮未触发真实的 LLM 摘要压缩调用。
