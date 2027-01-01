# 前端历史手测清单归档

> 2026-10 至 2026-12 各票历史手测清单，自 `frontend-design.md` §6 移出。
> 这些清单不再代表现役组件判据；现役规则见 `frontend-design.md`，证据见 `docs/assets/verification/`。

### 窄屏抽屉手测清单（P1-1 / #257，D-27）

断点：`width < 860` 左栏成抽屉、`width < 1180` 右栏成抽屉；860 / 1180 本身仍是宽屏。

- [ ] 860 / 1180 恰好宽屏：无抽屉开关、无遮罩，两栏为静态布局。
- [ ] 窄于 860 打开左抽屉：开关出现，打开后焦点落在抽屉内首个可聚焦元素（关闭按钮）；右抽屉窄于 1180 同理。
- [ ] 抽屉内 Tab / Shift+Tab 循环（含首尾回绕），焦点不逃出抽屉。
- [ ] Esc 关闭抽屉，焦点回到触发它的开关。
- [ ] 抽屉打开时背景（对话列、另一侧栏、跳转链接）Tab 不可达（inert）。
- [ ] 关闭抽屉后背景恢复可交互：对话列 / 另一侧栏可点击、可 Tab、读屏可见（`inert` / `aria-hidden` 已撤销）。
- [ ] 窗口从窄变宽：遮罩与抽屉一起消失，无孤儿遮罩。
- [ ] 打开右抽屉后点「打开完整 Trace」：抽屉收起，遮罩不盖 Trace 面。
- [ ] Trace 打开时不显示左右抽屉开关，关闭 Trace 后恢复。
- [ ] 读屏播报抽屉为 dialog：名称「任务列表」/「工作区与文件」，`aria-modal=true`。
- [ ] 仅用 Tab / Shift+Tab / Esc 完成「开 → 用 → 关」全流程，焦点不丢。

### P1-2 手测清单（#258）

- [ ] 400 字符 token / 2000 字单词 / 长 URL / CJK+emoji：对话与计划页均按字符断行，无整页横向滚动。
- [ ] 工具调用展开后，超长入参出现「展开全部 / 收起」，展开后不再受 `max-h` 限制（仍可横向滚动）。
- [ ] 事件页无 heartbeat 条目；Trace 回放（打开完整 Trace）仍能看到原始流。
- [ ] DevTools Network：选中已停下任务只发一次快照 GET（无并列第二次 `getTask`）；长任务运行期间无 list GET 风暴。
- [ ] 流式回答期间 Markdown 持续更新，结束后不再无谓重渲染（React DevTools Profiler 抽查）。
- [ ] 发送失败（断开后台）显示「无法连接后台；确认服务在运行后再试」，读屏有播报（`role=status`）。
- [ ] 文件面板失败显示原因 + 下一步，「重试」可用；加载 / 空 / 失败状态读屏可感知（`role=status`）。
- [ ] 运行中任务单次 poll 失败（列表已有文件）→ 仍显示原因与「重试」，读屏播报原因。
- [ ] 对比度：`text-state-danger` / `text-tertiary` 在 `bg-surface-page` / `bg-surface-well` 上仍达 §1 标准（本片未改 token）。

注（已知窄竞态，接受）：缓存任务为 RUNNING 且 SSE 回放先于快照返回时，Network 可能出现 2 次 GET；改动前同存，不作为回归门槛。

### P2-1 Composer 拆分手测清单（#232，D-32）

拆分为 `lib/composerState.ts`（`composerView` / `clearedDraft`）+ `hooks/useComposerSend` + `hooks/useComposerControls`；行为、逐字文案、aria 与禁用规则均不变，下列为 hooks 接线的走查项。

- [ ] 新建任务：输入后 Enter / 发送 → 创建成功进入该任务；发送中按钮禁用；只有「已发出」的草稿被清空（发送中继续输入的文字保留）。
- [ ] 已停下任务续说：消息进入同一对话（同 thread_id / checkpoint）；失败时草稿不丢且显示服务端原因。
- [ ] 状态矩阵：未选任务 / 加载中 / 加载失败（401 与非 401）/ PENDING / RUNNING / INTERRUPTED / FAILED 的禁用原因与 placeholder 与拆分前逐字一致（`composerState.test.ts` 钉文案，走查确认渲染）。
- [ ] 模式切换：未选任务只改草稿；已有任务走 `PUT` 并刷新快照；运行中显示「下一轮生效」；断网显示「切换失败：无法连接后台；确认服务在运行后再试。」。
- [ ] 模型切换：同上；选择当前模型时不发请求。
- [ ] 切换任务：上一条任务的 sendError / switchNote 不带到新任务（reset effect）。
- [ ] Enter 发送 / Shift+Enter 换行 / 输入法组合中（isComposing）Enter 不发送。
- [ ] 读屏：底部原因行 `role=status` 可播报；`textarea` / `select` 的 `aria-label` 与 `aria-describedby` 与拆分前一致。

### P2-3 Provider 设置与 Composer 模型切换手测清单（#243，D-37）

机械面由 `lib/modelCatalog.ts` 的纯函数断言覆盖（分组 / 默认动作 / 表单校验 / 发现预览 / 失败文案）；下列为组件接线与真实网络走查项。

- [ ] 设置页按 Provider 成卡：名称 / ID / 地址 / 协议 / Key 状态（已设（粘贴|环境变量）/ 未设）可见（ID 为小号等宽文本，同时进入卡片操作按钮的可访问名称）；首次打开加载失败时显示原因与「重试」按钮（后台恢复后点击继续）；DevTools Network 看 `GET /providers` 与 `GET /providers/{id}/models`，响应只有 `key_set` / `key_source`，任何响应与页面都不出现 Key 明文。
- [ ] 新建（自定义模型 API）：填 ID / 名称 / 地址 / 协议 / 环境变量名 / Key；ID 大写或数字开头、地址非 http(s)、环境变量名非法时字段错误可读（原因 + 下一步）；HTTP 400 服务端原因原样显示不吞。
- [ ] 新建协议选 Anthropic 并保存：创建 / 编辑成功（非流式适配器已可用，卡片协议显示「Anthropic 原生（非流式）」）；提示文案明示两项剩余限制「模型目录发现暂不支持；thinking / reasoning_effort 对 Anthropic 暂不支持」。已有 anthropic 卡可改名称 / 地址 / 环境变量 / Key；服务端对不支持的参数组合给出可读 400 时原样显示原因。
- [ ] 新建（第三方模型供应商）：后端有 `preset` 卡片时列出（如「默认配置」），选中自动带地址 / 协议 / 环境变量；没有预设时给出「改用自定义」下一步；未选预设时创建按钮禁用并说明原因。
- [ ] 新建（OpenCode Go 内置模板）：预设页签出现 OpenCode Go；选中后切到自定义表单并填好 Provider ID / 名称 / 地址 / 协议 / 环境变量名（均可改）；已有同 id Provider 时入口隐藏并说明原因。填 Key 后「获取可用模型」给出可搜索 / 可勾选候选（默认全选），全选 / 取消全选 / 手动添加可用；保存前关闭或切页签不产生 Provider、模型或凭据；保存后 Provider 与勾选模型一次出现；发现失败仍可手动添加并保存。
- [ ] 编辑 Provider：ID 只读；改名称 / 地址 / 协议生效；写 Key 只写不读（保存后状态变已设）；粘贴 Key 的「清除已保存的 Key」二次确认后回退到环境变量 / 未设。
- [ ] 删除 Provider：卡上「删除」需二次确认，确认态明文说明「会级联删除该 Provider 下全部模型条目与 Key；引用它的任务下一轮会失败」；最后一模型的 Provider 删除被 409 拒绝并显示原因与下一步，不破坏其余卡。
- [ ] 设为默认：点某 Provider 卡的「设为默认」→ 该卡出现「默认」标记、其首条目在目录行标「默认」，原 Provider 的标记消失；刷新 / 重开设置后标记保持。该 Provider 已是默认时按钮禁用并说明原因；目录为空时按钮禁用并提示先添加模型。
- [ ] 模型目录：手动添加模型 ID / 显示名；空 ID、重复 ID 错误可读；Enter 连按只发一次请求；逐条「测试」能给出连接结果；逐条删除需二次确认（确认态说明引用它的任务下一轮会失败），目录最后一条被 409 拒绝并提示。
- [ ] 获取可用模型：Key 错 → 「认证失败（HTTP 401）…」；地址错 → HTTP / 超时原因；两者都带「也可以手动添加模型 ID」；预览勾选后点「加入目录」才落库。**关闭/重开残留**：获取预览后不加入 → 关闭设置 → 编辑该 Provider 的地址 / Key → 重开 → 旧预览、删除确认、添加表单与错误提示均不出现（临时状态随会话清空）。Anthropic 卡的「获取可用模型」禁用并给出手动添加提示（服务端对 anthropic 的发现请求仍返回「协议暂不支持发现」，页面显示原因与下一步）。
- [ ] Composer：`<select>` 按 Provider `<optgroup>` 分组；切换模型后任务持久化（刷新仍在）；运行中切换显示「下一轮生效」，停止 / 失败态切换成功显示「已切换」；切换任务后 switchNote 不串。
- [ ] Composer 旧任务：`Task.model` 为条目 id 时显示条目名称；条目已被删 / 目录外时回退显示原始 id 且仍可发送（不静默改投默认模型）。
- [ ] Composer 目录外模型：现有任务选「目录外模型…」，填 Provider + 裸模型 ID → 切换成功、自动进目录、Composer 出现该条目；新建任务同路径先加入目录再创建；切换失败显示原因 + 下一步（Provider 地址 / Key / 协议）；断网显示「无法连接后台」。
- [ ] 读屏 / 键盘：模型 select、目录外 Provider / 模型输入、发现与加入目录复选框均有 `aria-label`；卡片按钮名称在 Provider 间唯一（含模型行的测试 / 删除）；模型切换结果（含「下一轮生效」与失败原因）与设置页加载态走 `role=status`，Provider 卡片目录操作错误走 `role=alert`；Tab 顺序不跳出对话框，Esc 只关最上层对话框。

### P2-4 思考展示与参数入口手测清单（#267，D-38 / D-40）

机械面由 `lib/roundProcess.test.ts`（#363 轮级 headline / 字符数 / 工具聚合 / park 矩阵）、`lib/reasoning.ts`（空 / 缺省不渲染）、`lib/stepSummary.ts`（保留的 StepRow 面：最终回答摘要不重复回答正文）、`lib/modelParams.ts`（tri-state 映射、区间校验、只提交改动字段、继承提示）的纯函数断言与 `store/reduceTask` 的 `final_answer.reasoning` 断言覆盖；下列为组件接线与真实模型走查项（本片只做条目级参数，Provider 级默认以继承提示展示、不提供编辑；**Provider 级默认编辑留后续片（#267 后续 / 参数入口二期）**）。

> **前置条件（已满足）**：两条依赖后端持久化的走查项（「刷新页面 / 重新选中任务后思考仍在」「思考随停下后的快照出现」）依赖 **P2-4a（PR #301，master 1505f49 已合入）**；合入前停靠快照没有 `reasoning` 字段时这两条会显示「无思考块」，不代表前端回归。

- [ ] 思考展示：用思考型模型跑完一轮 → 展开该轮过程 → 展开轮级「思考」块；块默认折叠、按钮显示字符数；点开显示本轮全部思考正文；轮头折叠摘要显示思考首行。
- [ ] 非思考模型 / 旧任务（无 `reasoning` 字段）：轮级过程展开区不出现「思考」块，也没有空块或占位。
- [ ] 刷新页面 / 重新选中任务后思考仍在（来自持久化快照）；运行中不显示半截思考（思考随停下后的快照出现，事件里的脱敏 reasoning 只做即时补充）。
- [ ] 长思考：超长文本按字符断行、块内限高滚动，不把对话列撑出横向滚动；`prefers-reduced-motion` 下折叠动画不位移。
- [ ] 回答面（`AnswerSheet`）不显示思考；轮头只放首行摘要，完整思考只在轮级折叠块。
- [ ] 最终回答由 `AnswerSheet` 平铺承担；轮级过程块不再产生「最终回答」步骤行，也不引用 `step.thought`（历史任务同样）。
- [ ] 参数编辑：设置 → 模型目录行「参数」→ 表单初值来自条目原始覆盖值；未设置字段显示「继承 Provider 默认 / 内置默认」；Anthropic 卡给出 thinking / reasoning_effort 限制提示。
- [ ] 只改一个字段保存：DevTools Network 的 `PUT /providers/{id}/models/{model_id}` 请求体只含该字段；保存后刷新设置 / 刷新页面值仍在。
- [ ] 清空数值（如 temperature）保存：请求体该字段为 `null`（回到继承）；表单提示重新显示继承值，而不是把 Provider 默认误当条目覆盖。
- [ ] 非法值：temperature 非数字 / 超范围（OpenAI 兼容 0–2、Anthropic 0–1）、max_tokens 非正整数 → 字段错误可读且不发请求。
- [ ] 协议限制：Anthropic 卡把 thinking 设为「开」或 reasoning_effort 设为 low/medium/high 保存 → 服务端 400 原因（含下一步）原样显示；thinking 设为「关」/ 清空 reasoning_effort 可正常保存（后端只拒「开 + 非空」组合）。前端不静默拦截、不留下半套配置。
- [ ] 读屏 / 键盘：轮级「思考」折叠按钮有 `aria-expanded` / `aria-controls`，展开与收起时名称分别读作「展开 / 收起本轮思考」；参数表单控件有 `aria-label`，字段错误经 `aria-describedby` 关联，保存中字段禁用，保存成功 / 失败走 `role=status` / `role=alert`；Tab 顺序不跳出参数表单。

### 362a 上下文窗口数据面手测清单（#376）

机械面由 `lib/modelParams.test.ts`（draft / 只提交改动字段 / 空值转 null / 正整数校验）覆盖；下列为组件接线与真实后端走查项。

- [ ] 设置 → 模型目录 →「参数」：可见「上下文窗口（tokens）」输入，未设置时留空并提示「留空 = 未知」；说明写明窗口用于自动预算推导（362c 起）。
- [ ] 填 `200000` 保存 → 刷新设置 / 重新选中任务后仍在；DevTools 的 PUT body 含 `context_window: 200000`。
- [ ] 清空保存 → PUT body 该字段为 `null`，刷新后显示未知。
- [ ] 填 `0` / 负数 / `1.5` / 非数字 → 字段错误可读且不发请求；绕过前端直接请求时服务端 400（非整数类型 422），旧值不被改。
- [ ] 只改其他参数（如 temperature）→ PUT body 不含 `context_window`，窗口保持不变。
- [ ] 跑一个普通任务 → 压缩行为与改造前一致（本版不读窗口推导预算）。

### P4-2 能力包与预设手测清单（#67，P4-2）

机械面由 `lib/plugins.ts`（三态 ↔ PUT body：跟随 = overrides 省略该键；预设切换保留显式覆盖；dirty 判定；active 面摘要）与 `store/pluginsStore.ts`（加载 / 保存 / 失败保留旧快照 / in-flight 守卫）的纯函数与 store 断言覆盖；下列为组件接线、真实后端与重启语义的走查项。

- [ ] 设置页 →「能力」区加载：预设三选一（最小 / 研究 / 完整）可见；每包一行显示 id、工具数、MCP / 子代理面标记、三态选择（跟随预设 / 强制开 / 强制关）；「当前生效（后台已加载）」显示能力包与工具名清单（来自 GET 的 active，前端不自行推导）；已保存与生效面不同时显示「重启后台后生效」提示。
- [ ] **保存 → 重启后台 → 生效面变化**：某包「强制关」→ 保存（按钮短暂「保存中…」并禁用）→ 页面提示重启；**不重启**时 active 面与工具清单不变；重启后台并重新打开设置 → 该包从 active 面消失、工具清单少对应工具；反向「强制开」在 minimal 预设下重启后出现该包工具。
- [ ] **三态 override 实际工具面差异**：对同一包分别尝试「跟随预设 / 强制开 / 强制关」→ 保存并重启后，active.packages 与 active.tools 逐项符合三态语义；切回「跟随预设」保存后 PUT body 的 overrides 中不再含该包 id（Network 检查）。
- [ ] 预设切换后显式覆盖保留：先把某包设为强制关 → 切到另一预设 → 保存 → PUT body 同时含新 preset 与该包 override；重开设置后三态仍是强制关。
- [ ] 错误 / 禁用态：断开后台时保存 → 错误文案可读且 role=alert，旧快照仍在、保存按钮可重试；非法响应 / 4xx 服务端原因原样显示；保存中预设与三态不可再改（避免未提交输入被当成已保存）。**保存中：错误横幅的「重试」按钮禁用并显示「保存中…」（含 title 说明）。**
- [ ] 窄屏 / 长工具名：窄窗下工具清单与三态行换行、不撑破设置对话框；超长工具名不产生横向滚动（可断行）；`prefers-reduced-motion` 下无动画位移。
- [ ] 读屏 / 键盘：能力区为 `fieldset + legend`；每个能力包 select 有绑定 label，预设组有 aria-label；重启提示与保存结果走 `role=status`，错误走 `role=alert`；仅用 Tab / 方向键即可完成「切预设 → 改三态 → 保存」。

### 续跑轮次头手测清单（#287 返工 / PR #317 F2）

机械面由 `lib/rounds.ts` 的 `turnVerdict` 纯函数断言覆盖（轮次结论取末步；`live` 时运行中优先，末步已失败仍显示失败；`some(running)` 仅作启动收尾前旧数据的兜底）；下列为组件接线与真机走查项。

- [ ] 硬杀后续跑：第一轮的断点步骤在数据面收为「失败」；首个新步骤落盘后轮次头显示「执行中」，续跑产出回答后显示「已完成」，不再一直停在「处理失败」（首个新步骤前仍会短暂显示「处理失败」）。
- [ ] 正常未中断轮次标签不变：实时运行显示「执行中」；报错 / 停止且末步失败显示「处理失败」。

### 回放不翻倍工具调用手测清单（#287 retro / 2026-11-09）

机械面由 `store/reduceTask.test.ts` 的「tool_call 回放归属与幂等」断言覆盖（回放已知调用留在原步骤、不把收尾步骤翻回 `running`；同一事件缓冲区回放两遍快照逐字段不变）；下列为组件接线与真机走查项。

- [ ] 重开已停下任务：在一个有多轮、多工具调用的任务上刷新页面，轮次头保持「已完成」而非「执行中」，本轮工具调用条数不翻倍；重新选中同一任务后仍一致。
- [ ] 运行中打开任务：新工具调用照常进入当前轮并显示「进行中」；旧调用的 `tool_call` / `tool_result` 回放不改变已收尾步骤的状态。

### S2 当前合同手测清单（#329）

机械面由 `store/reduceTask.test.ts` 的「缺 round 的 step_start 是坏帧」「无步骤 tool_call 不造桩」断言覆盖；下列为真机走查项。

- [ ] 把任务记录改成旧格式（缺 `workspace` / `round=0`）→ 后台明确拒绝，网页显示失败而不是渲染伪造轮次或旧目录。
- [ ] 运行中收到无对应步骤的 `tool_call` 回放 → 页面不凭空生成步骤或轮次头，随后的 REST 快照能正常显示真实步骤。

### S8 Trace 模型调用与合并策略手测清单（#334）

机械面由 `lib/modelCalls.test.ts`（占位/最终记录按 attempt 去重、重放不翻倍、`truncated`、失败记录、畸形帧）与 `store/reduceTask.test.ts` 的「S8 显式修订」组（快照/事件/续说按 `(round, step, plan_version)` 判新旧、旧轮 park 不停止新轮、相同文本多轮、迟到状态响应）覆盖；下列为真机走查项。

- [ ] 跑一个含工具往返的任务，打开「完整 Trace」→ 模型调用区列出每次调用的用途、模型、状态、`call_id` 与记录完整性；「模型」筛选计数与列表一致。
- [ ] 展开一条调用 → Network 出现一次 `GET /tasks/{id}/trace?type=llm_call&call_id=...`，面板显示请求/响应/错误/usage；收起再展开不重复堆记录。
- [ ] 请求超过 128 KiB 的调用显示「请求预览已截断」；记录仍可读，导出 `.jsonl` 仍是无参完整 trace。
- [ ] 任务停下后刷新页面、重启后台再打开 → 模型调用仍可读；删除任务后 Trace 显示「暂无 Trace 回放」且网络请求为 404。
- [ ] 运行中触发一次 SSE 重连（DevTools 离线/恢复）→ 不出现旧轮「停下」把新轮翻停、状态与步骤不倒退；控制台无报错。
- [ ] 模型返回的文本/请求体按纯文本展示（含 `<script>` 字样时不执行），长内容可滚动。

### S9 文件轮询手测清单（#335）

机械面由 `lib/filePolling.test.ts` 覆盖（慢响应期间不安排下一次、请求结束后才排下一次、stop 清定时器并丢弃在途结果、失败也算结束并重排、重启后代次隔离）；下列为真机走查项。

- [ ] 运行中任务打开文件面板，用 DevTools 把网络调慢：同一时刻最多一条 `/tasks/{id}/files` 在途，后一条只在上一条结束后约 2 秒出现，不按固定定时器堆积。
- [ ] 慢响应期间切到另一个任务：旧任务的迟到响应不覆盖新任务的列表；隐藏 / 关闭面板后不再新增 `/files` 请求。
- [ ] 让 `/files` 返回 500：面板显示原因与「重试」；点击重试立即发起一次请求，错误消失后列表恢复。任务停下后触发一次终态刷新，随后不再轮询。
- [ ] 正常列表、空目录与「超过 2000 个」截断提示与改动前一致。

### Changes 卡与 review 页签手测清单（#343）

> 证据状态（2026-12-21，覆盖下方 #341–#346 各清单）：仓库 `docs/assets/verification/` 未见这些手测清单的入库证据；PR #347 评论记录了 2026-11-21 合并后的部分浏览器手测（#343 / #345 与 #341 / #344 / #346 冒烟，证据未提交入库）。下列未勾项无逐项入库证据，按「未运行 / 未入库」记，不虚勾。

纯函数 / store 面由 `lib/changes.test.ts`、`lib/dashTabs.test.ts`、`store/changesReviewStore.test.ts` 覆盖；下列为真机走查项。

- [ ] 含 `write`/`edit` 或已捕获 `shell` 变更的 round 停下后，对话尾部出现卡：单文件显示文件名，多文件显示 `已编辑 N 个文件`；无变更的 round（含 shell 只改 `node_modules` 等忽略目录）不出卡。
- [ ] 纯 shell round 手测（#400）：shell 新建/覆盖文件后卡与 review 页签出现对应行与 diff；shell 删除已存在文件显示 `deleted`；shell 先写文件再非零退出仍列出该文件；review 页签顶部说明含 `write/edit/shell` 与「不是完整工作区 diff」。
- [ ] 超过 4 个文件默认折叠，展开 / 收起计数正确；header 与每行的增删计数、状态词与后端一致。
- [ ] hover 或键盘聚焦文件行 500ms 后出现 unified 预览，高度不超过 420px；快速移开不闪出迟到预览。
- [ ] 点 header / 行打开右栏 review 页签并选中正确文件；同一 `(task, round)` 再点只复用 / 切换，不重复开页签；关闭页签回到相邻页签或文件列表。
- [ ] review 页签：文件列表、每文件 reviewed checkbox 与 `N/M reviewed` 生效；切换 round 后标记从 0 开始；切换任务后全部清空。
- [ ] reviewed checkbox 的命中区至少 24×24（label 包裹），点勾选不误触文件选择按钮。
- [ ] 合并 / 并排可切；新增 / 删除文件只能合并；换行开关改变长行呈现；diff 区内部滚动，420px 下页面不横向溢出。
- [ ] 「打开文件」复用已有文件预览页签；下载走现有 `/files/download`；binary / oversized 行显示状态、无 diff、仍可下载。
- [ ] 页签顶部能看到「不是完整工作区 diff」说明；界面没有 apply / reject。
- [ ] 读接口失败（404 / 400 / 500 / 断网）给出原因与下一步，不伪造空变更集。

### 文件代码预览手测清单（#344）

机械面由 `lib/codePreview.test.ts` 覆盖（扩展名 → 语言、CRLF/末尾换行、2000 行上限、截断提示、行号模型、空文件文案、深路径面包屑折叠）；下列为组件接线与真实浏览器走查项（D3/D6/D8：Shiki 按需高亮，未退 highlight.js、未引 Monaco）。

- [ ] 每种语言各开一个文件：`ts/tsx/js/jsx/json/md/py/sh/css/html/yaml/toml` 均出现语法着色；未知扩展名（如 `.txt`）显示纯文本且无高亮请求。
- [ ] 首次预览才加载高亮 chunk（DevTools Network 在预览前无 Shiki chunk）；把某个语言 chunk 请求置为失败后重开预览，正文仍以纯文本显示，不白屏、控制台无未捕获异常。
- [ ] 头部：面包屑目录段 + 文件名、大小、下载；深路径显示为 `…/最近目录/文件名`，`title` 仍是完整路径；420px 下头部与整列无横向滚动。
- [ ] 行号从 1 开始、与代码行逐行对齐；行号列 `aria-hidden`，选中正文复制只得到代码、不含行号（可复制一段粘贴到编辑器验证）。
- [ ] 长行只在正文内横向滚动；横向滚动时行号 gutter 固定在左侧；`tab-size: 2`（含 tab 缩进的文件不撑成 8 列）。
- [ ] 空文件显示「空文件」空态；CRLF 文件不出现 `^M` 或多余空行；末尾换行不额外多一行。
- [ ] 超过 200KB 的文件：提示「文件超过 200KB，内容已截断；完整内容请下载。」；超过 2000 行显示「仅显示前 2000 行，完整内容请下载。」，两者同时命中合成一句；正文最多 2000 行。
- [ ] 二进制（415）、404 文件不存在、404 任务不存在、409 工作区不存在、500、网络断开各有可区分的原因 + 下一步；每种状态下载入口都在，不白屏。
- [ ] 同一文件不重复开页签；关闭/切换页签与焦点行为不变；页签标题带文件图标；预览全程只读。
- [ ] 键盘 / 读屏：Tab 可到页签、下载与正文滚动区；正文滚动区为 `role=region` + `aria-label`，聚焦有 2px 信号环，方向键可横向滚动；加载 / 截断提示可被读屏播报。

### 文件预览增强手测清单（#396 A2a）

机械面由 `lib/preview.test.ts` 覆盖（路径分类：Markdown / 支持图片 / 不支持图片 / 文本回退；支持格式 mime 映射；10MB 边界与回退文案；严格链接 / 图片 URL 策略）；下列为组件接线与真实浏览器走查项（D-24：不引 jsdom）。证据状态：2026-12-23 在合并后 `5a25fdb` 用内置浏览器后台标签 + Mock LLM 走查，第 1、4、6、8 条全子句通过勾选（4/11）；其余 7 条中 5 条为部分子项通过但未勾、2 条未运行，逐条证据与未勾原因见 [`phase1-browser-verification.md`](../assets/verification/2026-12-23/phase1-browser-verification.md)。真实模型未运行。

- [x] 打开 `.md` / `.markdown` 文件默认显示渲染视图（标题从 h2 起，GFM 表格 / 列表 / 代码块正常）；点「源码」切到行号 + Shiki markdown 高亮，再点「预览」切回；按钮有 `aria-pressed`，键盘 Tab / Enter / Space 可操作；切到其他文件再回来默认回到渲染视图；同一文件内轮询 / 重渲染不重置当前视图。
- [ ] Markdown 原文写 `<script>alert(1)</script>`、`<img src=x onerror=alert(1)>`、`[x](javascript:alert(1))`、`[x](data:text/html,...)`：渲染视图不执行脚本、不生成可点击的 `javascript:` / `data:` 链接，原文 HTML 不出现为 DOM；无控制台报错。（部分通过未勾：DOM/危险链接/脚本不执行已验，控制台报错未读）
- [ ] Markdown 链接口径：`https://...` / `http://...` / `mailto:` 渲染为链接，点开在新标签页且 `rel` 含 `noopener noreferrer`；`./other.md`、`#anchor`、`//evil.example`、`file://...` 渲染为纯文本；`![alt](https://...)` 显示图片且 `referrerpolicy="no-referrer"`，`![alt](data:...)` / 相对 src 只显示 alt 文本。（部分通过未勾：链接与图片节点口径已验；内置宿主接管 target=_blank 为当前页打开，属性值未从实时 DOM 读出）
- [x] 超过 200KB / 2000 行的 Markdown：截断提示出现，渲染与源码视图都只展示前 2000 行 / 前 200KB，提示「完整内容请下载」；空 `.md` 文件显示「空文件」且不出现视图切换。
- [ ] 打开 `png / jpg / jpeg / gif / webp / svg / bmp / ico / avif`：图片在预览区居中显示，头部显示大小与下载；切换页签 / 关闭页签 / 切换任务后无残留 object URL、控制台无报错；SVG 内含 `<script>` 时不执行脚本。（部分通过未勾：8 种含 .jpg 等图片区与下载、SVG 脚本不执行已验；.jpeg 扩展名未单独点、object URL 内部回收与居中视觉/console 未观测）
- [x] 图片大小上限：放一个 >10MB 的图片，显示「图片过大，未预览」且下载可用；无 `Content-Length` 时分块读取累计计数，超过 10MB 即中止并回退；不加载成破图。
- [ ] 损坏的 `.png`（非图片字节）或 0 字节图片：显示「图片无法显示」+ 下载，不白屏、控制台无未捕获异常。（部分通过未勾：回退文案/下载/不白屏已验，控制台未读）
- [x] 打开 `tif / tiff / heic / heif / psd`：显示「该图片格式暂不支持预览」+ 下载，不发文本预览请求（Network 无 `/files/preview`）。
- [ ] 图片接口失败（401 / 404 文件 / 404 任务 / 409 工作区 / 500 / 断网）：各显示对应原因 + 下载；图片页签在隐藏或窄屏抽屉关闭时不发 `/files/download` 请求。
- [ ] 其余类型保持现状：`.ts` 高亮行号、纯文本无高亮、415 二进制回退；420px 下面包屑 / 切换按钮 / 图片 / 表格无整页横向滚动。
- [ ] 键盘 / 读屏：Markdown 渲染区与图片区为 `role=region` + `aria-label`，可 Tab 聚焦；切换按钮组有名称；加载 / 回退提示可被读屏感知。

### Files 浮动树手测清单（#346，布局 C）

机械面由 `lib/navigatorLayout.test.ts`（行宽 399/400/420/559/560 与视口 767/768 的模式、默认/最小/最大宽度、clamp、键盘步进）与 `lib/navigatorState.test.ts`（按 task 隔离）覆盖；下列为组件接线与真实浏览器走查项（D-23/D-24：不引 jsdom）。

- [ ] 预览 header 出现树 toggle；打开/关闭不切换预览 tab，也不重置树的展开、筛选与滚动位置。
- [ ] 420 行宽（桌面视口）：树为浮动面板，默认 260；拖拽 / ←→ 可到 180–300，Home/End 到最小/最大；预览仍按整宽排版，不被永久挤窄。
- [ ] 400 / 559 行宽仍是浮动（最大 280 / 300），560 起为贴边 raised，预览 body ≥320；399 或视口 767 铺满，视口 768 回到浮动；各档无横向溢出。
- [ ] 浮动面板不盖住 header 的面包屑、大小、下载与 toggle；打开文件后这些操作仍可直接使用。
- [ ] 贴边模式：树与预览并排（非硬分栏），拖动分隔条时 body 仍 ≥320；树与正文都可 Tab 到达。
- [ ] 铺满模式：树在 header 下方铺满；点文件后树自动收起并显示预览；再点 toggle 回到树；`row < 400` 与视口 `< 768` 两条件命中同一行为。
- [ ] 拖拽 + 方向键调整宽度后，切换预览 tab 再回来、切换任务再回来，宽度与开合保持（按 task 记忆）；展开/筛选/滚动沿用 #341，切任务时列表态按 #341 重置。
- [ ] 打开树：焦点落在树内首个可见行（列表未加载时落容器）；↑/↓/Home/End/Enter 与 #341 一致；Esc 关闭并回 toggle；Tab 不被困在树里。
- [ ] float/fill 打开时，被覆盖的预览正文 Tab 不可达（`inert` / `aria-hidden`），关闭后恢复；贴边模式正文不 inert。
- [ ] 420px 截图/录屏留证（`.agents/temp/`，不入库）；无全屏、无硬分栏、无第二棵树/第二套预览。

### Files 文件树手测清单（#341）

机械面由 `lib/fileTree.test.ts` 覆盖（树构建 / 自然排序 / 展开折叠 / 过滤与祖先展开 / 清空恢复 / 键盘转移）；下列为真机走查项。

- [ ] 根目录文件可见；展开多层目录后缩进逐级正确，折叠后子树消失；目录排在文件前、名称自然排序（`file2` 在 `file10` 前）。
- [ ] 用键盘走完「Tab 进树 → 上下移动 → 右展开 → 左折叠/回父级 → Enter 打开 → Home/End」；焦点环可见，Tab 能离开树，无键盘陷阱。
- [ ] 过滤命中名称与路径两种；命中分支自动展开、无关分支消失；无结果显示文案；清空后回到过滤前的展开状态。
- [ ] 运行中任务连续观察 3 次轮询：展开状态、滚动位置与当前预览文件都不丢；切到另一任务后树、过滤、滚动和预览都重置。
- [ ] 420px 右栏（含深路径与超长文件名）：不出现横向滚动，文件名截断且 `title` 可看全路径；下载入口仍可点。
- [ ] 窄屏抽屉关闭时不发 `/tasks/{id}/files` 请求，重新打开立即加载一次。

### 输入框 / 命令菜单手测清单（#342）

机械面由 `lib/slashCommands.test.ts` 覆盖（触发边界、URL/路径/词中不触发、前缀过滤、8 命令可用性、↑/↓ 回绕、删 token）；下列为真机走查项。

- [ ] 在空输入、空格后、换行后、中文标点后输入 `/` → 菜单弹出；在 `https://example.com`、`src/main.ts`、`foo/bar`、`/usr/bin` 中输入或把光标放到 `/` 后 → 不弹出；光标离开 token（如 `/new ` 后）→ 菜单关闭。
- [ ] 输入 `/` 显示 8 条内置命令与分组「命令」；技能组按 #345 清单单独走查（`skills` 包关闭时显示空态）。输入 `n` / `mo` / `zzz` 分别只剩 `new` / `model` / 「没有匹配的命令或技能」（`zzz` 时技能组不占位）。
- [ ] ↑/↓ 循环高亮；Enter 与 Tab 执行高亮项；Esc 关闭并保留草稿；鼠标点击可执行且焦点仍在输入框；`aria-activedescendant` 随高亮变化。
- [ ] 无匹配时按 Enter：文本作为普通消息发出（不吞输入）；Esc 后草稿原样保留。
- [ ] 8 条命令逐个执行：`/new` 回新任务并清空草稿；`/stop` 只对启动中/运行中任务可用；`/plan` `/build` 走现有模式切换；`/model` 聚焦模型下拉；`/resume` 聚焦输入框并提示「输入下一条消息即可继续」且不发消息；`/tasks` 在窄屏打开左抽屉；`/help` 打开命令说明。
- [ ] 运行中可输入 `/stop`，发送仍禁用：RUNNING 任务输入框可编辑、文字保留；发送按钮禁用且 Enter 不发消息；执行 `/stop` 后 `/token` 被删除、状态随后变为已停下。启动中（PENDING）输入框仍禁用。
- [ ] 不可用项灰显且带原因（已在计划模式 / 已在执行模式 / 没有运行中的任务 / 没有可继续的任务 / 没有可选模型）；执行任一命令后 `/token` 被删除，对话不新增消息。
- [ ] 420px 宽：菜单不超出输入区，长命令/原因截断不撑破布局；帮助对话框可用。

### 技能目录 / 技能菜单手测清单（#345）

机械面由 `lib/skillCatalog.test.ts` 覆盖（同名合并 / 层标签 / 名称与描述过滤 / 包关闭空态 / 目录失败原因 / 引用插入）；下列为真机走查项。

- [ ] 在工作区 `.agents/skills/<dir>/SKILL.md` 与 home `~/.agents/skills/<dir>/SKILL.md` 各放一个技能；输入 `/` 出现「技能」组，行内显示名称、描述与来源层（home / workspace）。
- [ ] 按名称片段与描述片段过滤技能（如 `pdf`、`SPLIT`）；无匹配技能时命令仍可过滤/执行，`zzz` 仍显示「没有匹配的命令或技能」。
- [ ] 同名技能在 home 与 workspace 各有一份：菜单只出现一行，来源标「home + workspace」；选中后草稿只插入 `使用技能「name」：`（不带层名）并出现一个 chip；#404 起发送后 Trace 的 `skills_injected` 直接含 home 与 workspace 两份正文，无需模型再调 `load_skill`（Phase 1 的 load_skill 路径仍保留）。
- [ ] 技能插在 `/token` 的位置：前后文字保留，光标落在 `：` 之后；`Enter` 发送的是普通用户消息，不新增命令副作用；Esc / ↑↓ / Tab / 点击行为与 #342 一致。
- [ ] 在设置 → 能力关闭 `skills` 包并重启后台：输入 `/` 时技能组显示「技能能力包已关闭；可在 设置 → 能力 打开」空态，8 条内置命令照常可用。
- [ ] 目录读取失败（如停后台、过期 401、工作区被删）：原因只出现在技能组内，带「重试」行；↑/↓ 可高亮重试并 Enter，恢复后技能列表回填；内置命令全程可用。
- [ ] 420px 宽：技能名称 / 描述 / 层标签截断且 `title` 可看全；技能组不把输入区撑破。

### 显式技能轮首注入手测清单（#404，2026-12-30；2026-12-31 走查 8/8）

机械面由 `lib/skillCatalog.test.ts`（选择保序去重 / 稳定 id 只清已发送项 / 同名重选存活 / 新建自动切换判定 / 空字段省略）与 `api/client.test.ts`（新建、续说请求体接线）覆盖；组件渲染与真实浏览器行为留给本清单。2026-12-31 在隔离后端 + Mock LLM 下用临时配置 Edge（第一轮 dsh-cua 窗口，第二轮 headless 窗口 + CDP 真实键盘 / 断网 / 420px 视口）走查，8 条全部通过（证据见 [`docs/assets/verification/2026-12-31/404-browser-verification.md`](../assets/verification/2026-12-31/404-browser-verification.md)）；真实模型未运行。

- [x] 从 `/` 菜单选择两个技能：保留两处可见引用，上方 chips 按选择顺序出现；重复选择同名不新增 chip。
- [x] 仅用 Tab / Enter 移除 chip，焦点可见且按钮有可读名称；删掉引用文字后 chip 仍在，发送仍带该技能。
- [x] 新建与续说各发送一次：请求体 `skills` 保序去重；成功后只清已发送项（新建自动切任务时，发送后在途新选的 chip 保留）；主动切任务与 `/new` 清空；移除后重选的同名技能不被成功回调误清；下一轮不带 `skills` 不再注入。
- [x] 后端返回未知技能 400 或网络失败：chips 与草稿保留，错误可读；重试成功后只清已发送项。
- [x] 历史任务 user 气泡只显示原话与技能标签，不显示 `<skill>` 正文；Trace 可查看 `skills_injected` 与模型请求中的注入块。
- [x] 420px 宽：长技能名截断、`title` 可看全，chips 换行且不撑破输入区。
- [x] 同名 home / workspace 技能：Trace 注入顺序为 home 先、workspace 后；正文超 8KB 时出现截断标记且无乱码。
- [x] 关闭 `skills` 能力包并重启：显式 `skills` 字段被忽略，不报错、不注入。

### 计划批准交接手测清单（2026-11-30）

机械面由 `lib/approvePlan.test.ts` 覆盖（显示矩阵 / 两次请求顺序 / 半成功 / 重试只补发）；下列为真机走查项。

- [ ] 计划正常停下、计划模式、计划非空：计划页出现「按计划执行」；点它后任务进入运行中，对话出现「按计划开始执行」，计划变只读。
- [ ] 编辑中按钮禁用并提示「先保存或取消编辑」；保存后才可点。
- [ ] 编辑一份尚无计划的任务时按钮显示禁用（先保存）；保存空计划后按钮消失，保存非空计划后可点。
- [ ] 审批在飞时编辑按钮收起；两次请求完成后按结果恢复（成功进入运行中，半成功回到可编辑的重试态）。
- [ ] FAILED / 执行模式停下 / 无计划 / 加载中 / 计划读取失败 / 登录过期：不显示按钮，走各自已有面孔。
- [ ] 模拟第二次请求失败：按钮变「重试发送」，错误条说明已切到执行但未发消息；重试只补发消息，不重复切模式。
- [ ] 手动把模式切到执行：按钮消失，仍可用输入框发「按计划开始执行」；不出现双入口。
- [ ] 401 / 断线：错误有原因与下一步；断线不自动重发。

### 步数上限截停手测清单（#364a，2026-12-03 已执行）

机械面由 `lib/stopReason.test.ts`、`lib/resumeStepBudget.test.ts`、`store/reduceTask.test.ts` 覆盖；下列为浏览器 / 真机走查项。2026-12-03 在合并后 `7f1eb0f` 执行，8/8 通过；证据 [`364a-verification.md`](../assets/verification/2026-12-03/364a-verification.md)。限制：真实模型 `user_stop` 未运行；resume 409 仅覆盖 no-checkpoint，工作区失效分支未覆盖。

- [x] 当前轮：任务在 `step_budget` 停下 → 轮头显示「未完成」而不是「已完成」；`IncompleteNotice` 展示系统收尾（含上限）与「继续」；系统收尾在对话里不重复。
- [x] 刷新 / 重新选中仍停着的任务 → 当前/最近轮的「未完成」与「继续」仍在（来自 `Task.stop_reason` 快照）。
- [x] 点「继续」→ 只发一次 resume，开新一轮；不自动重跑；续跑后旧轮不再显示结构化"未完成"块，只保留 assistant 文本（latest-only）。
- [x] 用户主动停止 → 不显示 `IncompleteNotice`；轮头按既有停止面孔，不出现"未完成"。
- [x] 正常轮末 → 仍是「已完成」，模型回答原样显示；不生成系统收尾。
- [x] 旧任务（无 `stop_reason`、无 `final_answer`）→ 轮头显示「已停下」，不显示「已完成」或专用「继续」；最后一步失败时仍显示「处理失败」。
- [x] resume 409（无 checkpoint / 状态不符 / 工作区失效）→ `IncompleteNotice` / 按钮附近显示可读原因；不自动重试；任务仍为 `INTERRUPTED`，`stop_reason` 不清空（已验 no-checkpoint；工作区失效分支未覆盖）。
- [x] 键盘 / 读屏：「继续」可达、有名称；失败原因 `role=alert`；`IncompleteNotice` 不抢焦点。

### 轮级过程手测清单（#363，2026-12-04）

机械面由 `lib/roundProcess.test.ts` 覆盖（headline 不读 `step.thought`、reasoning 字符数求和、全量工具聚合顺序、live / `step_budget` / `user_stop` / 历史无回答 / failed 矩阵；`mountedControls` 的收起省略 / 展开指向；`thinkingFoldKey` 只看任务与轮次；主转录源码守卫只匹配 `step.thought` / `StepRow` / `stepSummary`）；下列为组件接线与真机走查项（D-24：不引 jsdom）。2026-12-04 实施侧在隔离数据目录（临时 `tasks.json` + 临时工作区，不触碰用户任务；页面来自本分支构建产物，无真实模型调用）执行 8/8 通过；活轮更新项用临时 Vite harness 驱动同一 `TurnProcess`（不引 jsdom，harness 不入库）；证据记录在 PR，不在仓库提交截图（本票文件面限 `frontend/src/**` 与本文）。

- [x] 38 步长轮：展开轮级过程，看到「N 次工具调用」和「思考 N 字」；折叠摘要显示思考首行；任何位置都不出现 `Step N: acting.`。
- [x] 非思考模型 / 旧任务无 `reasoning`：不出现空思考块；轮头仍显示状态与工具摘要。
- [x] 当前/最近 `step_budget`：轮头「未完成」+ `IncompleteNotice`「继续」；`user_stop` 或无回答历史轮显示中性「已停下」，不显示「未完成」。
- [x] 工具展开：跨多个 step 的全部工具都在（数量/顺序与轮内步骤一致），每条名称、参数、状态、错误可见。
- [x] 最终回答：`AnswerSheet` 平铺正文在过程块之后；已完成 / 未完成 / 已停下三种轮头与正文 / notice 的组合可一眼区分，回答正文不重复进过程块。
- [x] 键盘 / 读屏：轮级「思考」按钮 `aria-expanded`，收起时不输出 `aria-controls`、展开时指向已挂载正文；Tab / Enter / Space 可展开收起且焦点不丢；`prefers-reduced-motion` 下无位移；长思考断行且块内滚动，不撑出对话列。
- [x] 刷新 / 重选任务：历史轮仍按快照渲染，不反推结构化停因；切任务后思考块回到折叠。
- [x] 活轮 reasoning 更新：同一任务 / 轮次内思考落盘不折叠用户已展开的思考；只有切任务或切轮次才重置折叠（临时 Vite harness 走查）。

### 逐轮停因手测清单（#395）

机械面由 `lib/stopReason.test.ts`（`turnStopReason` / `roundTurnStopReason` / `resolveRoundStopReason` / 历史 `step_budget` 收尾文本与回退）、`store/reduceTask.test.ts`（`task_interrupted` 带/不带字段、`task_resumed` / `task_failed`、REST 快照权威与迟到快照不回退、会话逐轮字段不被 SSE 反写）与后端 `test_s5_agent_modes.py` / `test_persistence.py` / `test_resume.py`（三种 `stop_reason` 写入与还原、旧记录缺字段兼容且不改写）覆盖；下列为浏览器走查项（未执行时保持未勾选，D-24 不引 jsdom）。2026-12-23 在合并后 `5a25fdb` 用内置浏览器后台标签走查 7/7 通过（停因轮由 Mock LLM 真实 loop / 官方停止 API 产生，旧记录与脏快照场景用落盘兼容快照验证；真实模型未运行），证据见 [`phase1-browser-verification.md`](../assets/verification/2026-12-23/phase1-browser-verification.md)：

- [x] 历史 `step_budget` 轮：任务继续跑出后续轮后，旧轮仍显示「未完成」+ 该轮持久化收尾文本，不显示「继续」；当前/最近 `step_budget` 轮仍显示「继续」。
- [x] 历史 `user_stop` 轮（无回答）：旧轮显示「已停下」，不显示「未完成」或「继续」。
- [x] 历史 `round_end` 轮：旧轮显示「已完成」，回答正文正常；不解析「未完成：」文本前缀。
- [x] 旧任务（会话 turn 无 `stop_reason`）：当前/最近轮仍按 `Task.stop_reason` 回退，历史旧轮有回答 = 已完成 / 无回答 = 已停下，不清空或误判。
- [x] 续跑后停被抢先（`INTERRUPTED` + `Task.stop_reason="user_stop"`，当前轮逐轮字段为空或与任务级不一致）：最新轮显示「已停下」，不出现旧 `step_budget` 的「未完成」提示与 `IncompleteNotice`。
- [x] 最新轮 `FAILED` 但会话 turn 仍残留 `step_budget`（如旧快照或未走正常收尾）：最新轮不显示旧停因与「未完成」提示；更早的历史 `step_budget` 轮仍保留各自「未完成」与收尾文本。
- [x] 刷新 / 重选 / 多标签页：逐轮停因来自 REST 快照；`task_interrupted` / `task_resumed` 回放不反写会话轮元数据。

### 运行时设置手测清单（#364b，2026-12-03 已执行；历史记录于 v1 / v2 时期，现行 schema v3 见 §5「运行设置」与 #394）

机械面由 `lib/runtimeSettings.test.ts` 与 `store/runtimeSettingsStore.test.ts` 覆盖；下列为浏览器 / 真机走查项。2026-12-03 在合并后 `26036cb` 执行 10 组通过；证据 [`364b-verification.md`](../assets/verification/2026-12-03/364b-verification.md)。限制：子代理下一轮派发未再单独触发、运行中任务硬中断对账未单独触发、recursion limit 未单独抓日志、真实模型 `user_stop` 未运行；保存失败重复前缀已由 #371 修复（前端 store 幂等去重，服务端 detail 不变）。

- [x] 来源（默认）：没有 `data/runtime.json`、未设置 `MAX_STEPS` 时，设置 →「运行」显示当前生效值 15、来源「默认值」，且不创建空文件。
- [x] 来源（环境变量）：只设置 `MAX_STEPS=<N>` 并重启，显示 N、来源「环境变量 / Settings」；保存前不写文件。
- [x] 来源（文件）：保存后显示新值、来源「文件（data/runtime.json）」；文件内容为 `{"schema_version": 1, "max_steps": N}`，只有该字段；重启后仍是该值与来源。
- [x] 非法值：空 / 0 / 负数 / 小数 / 非数字时保存禁用或就地报错，不发 PUT；大正整数（如 100000）可保存（没有额外业务硬顶），也没有「无限」选项。
- [x] 保存：只发一次 PUT；成功提示「运行设置已保存；下一轮生效。」；失败保留旧快照并显示原因，保存按钮可再次提交。
- [x] 编辑中刷新 / 迟到 GET：输入框里的新值不被服务端旧快照覆盖；保存成功后 draft 与生效值同步。
- [x] 下一轮：保存后新开一轮 / 下一条消息使用新上限；当前已停下轮的收尾文本与 `task_interrupted.limit` 仍是旧上限。
- [x] 运行中不变：运行中的轮保存更小 / 更大值，当前轮的收尾文本、`task_interrupted.limit` 与之后派发的子代理仍用轮首旧值；下一轮才用新值。
- [ ] 子代理：同一父轮内先保存新值再派子代理，子代理仍受父轮旧上限约束；下一轮派发才用新值（同轮冻结已验：子代理摘要"3 步"；下一轮子代理未再派发，下一轮父轮新值已验）。
- [ ] 重启：保存后重启后台，页面仍显示文件值与来源「文件」；重启对运行中任务的既有中断 / 对账语义不变（重启持久化已验：9/file；运行中任务硬中断对账未单独触发）。
- [x] 坏文件：手写坏 JSON / 缺 `schema_version` / `max_steps=0` 后重启 → 启动有带路径与修法的可读错误，文件不被改写；删掉或改成合法 v1 后可启动，回到 env / 默认或文件值。
- [x] 键盘 / 读屏：Tab 可达输入框与保存；输入框有 label；非法值 `aria-invalid` + `role=alert`；保存成功 `role=status`；错误不抢焦点；焦点环可见；命中目标 ≥24×24；来源不只靠颜色区分。

### 压缩策略运行设置手测清单（#394）

机械面由 `lib/runtimeSettings.test.ts`（`buildRuntimeSettingsPatch` 只发变化字段）、`store/runtimeSettingsStore.test.ts` 与后端 `backend/tests/test_runtime_settings.py`（v3 读写、来源与策略固化语义）覆盖；下列为浏览器走查项。2026-12-23 在内置浏览器后台标签 + 隔离数据目录 + 请求体记录代理下走查：前 3 条全子句通过勾选（3/4），第 4 条 Tab/Enter 保存与 label/hint 关联已验、但 label 点击与焦点环像素未目视而保持未勾；证据见 [`phase1-browser-verification.md`](../assets/verification/2026-12-23/phase1-browser-verification.md)。

- [x] 切换并保存：设置 →「运行」把压缩策略切到 `summarize` 保存 → 当前生效显示 `summarize`、来源「文件」；PUT 载荷只带 `context_compress_strategy`（不带未改动的 `max_steps` / override）；成功提示下一轮生效。
- [x] 重启保留：保存后重启后台并刷新页面 → 策略仍为 `summarize`，来源仍为「文件」。
- [x] env 来源与只改其他字段：无文件（或 v2 文件）且 env `CONTEXT_COMPRESS_STRATEGY=summarize` 生效时，下拉显示 `summarize`、来源「环境变量」；不改下拉、只改 `max_steps` 保存 → PUT 载荷只含 `max_steps`（不误发 `context_compress_strategy`）；按 v3 必填字段语义保存后策略写入文件、来源变为「文件」而数值仍为 `summarize`。
- [ ] 键盘与 label：Tab 可达策略下拉框与保存按钮；`label`（「上下文压缩策略」）点击聚焦对应下拉；焦点环可见、下拉提示与 label / hint 关联正确。（部分通过未勾：Tab→Enter 键盘保存与 label/hint 属性关联已验，label 节点未直接点击且焦点环未目视截图）

### 运行时设置保存失败前缀手测清单（#371，2026-12-04）

- [ ] 真实 500（或路由拦截）：错误提示只出现一层「保存失败：」前缀；失败后旧快照与草稿保留，保存按钮可重试，重试成功后生效值 / 来源同步。本次实施侧未运行浏览器手测；store 断言覆盖前缀组装，组件接线与草稿路径未改。

### 上下文预算 override 手测清单（#362b / #377，2026-12-05 已执行）

机械面由 `lib/runtimeSettings.test.ts`、`lib/markers.test.ts` 与 `store/runtimeSettingsStore.test.ts` 覆盖；浏览器证据见 [`377-verification.md`](../assets/verification/2026-12-05/377-verification.md)。

- [x] 默认：无 `data/runtime.json`、未设置 `CONTEXT_TOKEN_BUDGET` 时，预算输入框为空，显示「生效 32000（默认）」；保存 `max_steps` 后仍为空、source `default`。
- [x] 环境变量：只设置 `CONTEXT_TOKEN_BUDGET=64000` 并重启，输入框为空，显示「生效 64000（环境变量）」；保存 `max_steps` 后仍为空、source `env`，文件里 override 为 null。
- [x] 文件 override：输入 80000 保存 → 输入框显示 80000，显示「生效 80000（文件）」；刷新 / 重启后仍在；文件为 `{"schema_version": 2, "max_steps": N, "context_token_budget_override": 80000}`。
- [x] 清除：清空预算输入并保存 → 回到 env / 默认，输入框为空；文件 override 为 null。
- [x] 部分更新：只改 `max_steps` 不丢 override；只改 override 不丢 `max_steps`（浏览器 + pytest）。
- [x] 非法值：预算 0 / 负数 / 小数 / 非数字时保存禁用或报错；`max_steps` 0 仍是 422（浏览器验证预算 0；其余 pytest）。
- [ ] 旧文件：手写 v1 `{"schema_version": 1, "max_steps": 7}` 后重启，读取成功且文件字节 / mtime 不变；在设置页首次保存后写成 v2。本次只跑 pytest，未重启浏览器复核。
- [ ] 下一轮 / 子代理：运行中的轮保存新预算不改变该轮；下一轮生效；同一父轮派发的子代理压缩事件 `budget` 与父轮相同。本次只跑 pytest，未在浏览器观察运行中轮。
- [x] 压缩标记：新事件显示「预算 X · 压缩后估算 Y」，不出现「剩余」；旧 trace 事件无 `budget` 时只显示压缩后估算（新事件浏览器 + 旧事件 pytest）。
- [ ] 键盘 / 读屏：两个输入框都有 label；非法值 `aria-invalid` + `role=alert`；保存成功 `role=status`；错误不抢焦点；Tab 顺序可达。本次验证了 label / `aria-invalid` / `role=alert` / 保存禁用，未运行真实读屏器与完整 Tab 走查。

### 自动预算推导与 ≥200k 手测清单（#378 / 362c，2026-12-05）

机械面由 `test_context.py`（CJK / ASCII 估算）、`test_runtime_settings.py`（纯函数、GET/event、冻结、子代理、高 override）与 `lib/markers.test.ts` / `lib/runtimeSettings.test.ts` 覆盖；真机证据见 [`378-verification.md`](../assets/verification/2026-12-05/378-verification.md)。

- [x] 设置页：默认模型 `context_window=200000` 且无 override/env → 预算输入框留空，显示「生效 160000（模型窗口）」；模型参数表单显示 `200000`（真机：`378-settings-model-window.png`）。
- [x] 真机长任务：`context_window >= 200000` 的模型首次压缩在 step 3，事件 `budget=160000`、`budget_source=model`、`context_tokens=899`；压缩前 `read` 结果约 185,400 估算 tokens，provider usage 最大 `prompt_tokens=7705`（任务 `43baea8cb6ef42869e5d6a78b9ba2297`，见 `378-verification.md`）。
- [x] 压缩标记：显示「预算 160000（模型窗口） · 压缩后估算 899 tokens」（真机：`378-compress-marker.png`）；旧事件无 `budget` 时只显示压缩后估算（pytest）。
- [x] 高 override：file override 500000 高于安全预算 160000 时出现「可能超过安全预算」，值不被截断（真机：`378-high-override-warning.png`；pytest）。
- [ ] 窗口未知：留空时显示「生效 32000（默认）」与补填窗口提示；env 显式值时 env 继续优先。pytest 覆盖 env/default，浏览器未单独切到未知窗口。
- [ ] 轮首冻结 / 子代理：运行中改窗口或预算不改变该轮；子代理压缩事件与父轮 `budget` / `budget_source` / `context_window` 一致（pytest 覆盖；本次真机未在运行中改设置）。
- [ ] 键盘 / 读屏：设置页输入框 label、高 override `role=alert` 已真机可见；未运行真实读屏器与完整 Tab 走查。

