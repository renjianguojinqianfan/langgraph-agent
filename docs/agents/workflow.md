# Implementation Workflow（新票实施分工）

> 单人 + 多工具的**实施/评审分离**制：实施侧写、评审侧审；工具只是承载，不构成分工规则。
> 触发：任何带 `ready-for-agent` 的实施票。规则冲突时以 `AGENTS.md`「跨任务安全边界」优先。

## 角色

- **实施侧**：切分支、实施、自评审、代码简化、文档收尾、提 PR；不合并自己的 PR。
- **评审侧**：独立评 PR、核对门禁、给返工要求；默认不改代码，不合并自己参与实施的 PR。
- **工具不是角色**：同一宿主 / 模型可以在不同 PR 扮演不同角色；独立性按「同一 PR 的实施上下文」算，不按产品名算。
- **单会话授权跑完整 workflow**：实施留在主会话；步 7 评审与步 8 合并委托给新开的独立评审上下文（不与实施侧并行跑本地全量测试，明令只读远端三点 diff 与 `gh`、禁止 `git switch`）。返工由实施侧在同一分支修复推送后，续用原评审会话 sessionID 做 delta 复核；CI 全绿且 PR body 与最终 head 对账后由评审侧执行 merge commit 合并。

## 开工门（实施前）

票面打 `ready-for-agent` / 认领之前，实施侧先核这张门；缺项就停下问，不带着未决项开工：

- **未决项三态**：契约面（接口 / 配置键 / SSE 事件等）的每个未决项必须落在**用户拍板 / 授权默认 / 明确延期**之一。票面 / 任务卡标注「建议 / recommended」不等于拍板；授权默认要写默认值与失效条件，延期要留跟进票或触发条件。
- **AC 可机械判定**：每条验收都能用命令、断言或可复现步骤判真假；「更好用」这类先改写成可观察判据。
- **涉歧义的机制 / 契约面变更先调研**：只有**语义 / 设计歧义**的机制或契约面变更，才按 `AGENTS.md`「任务路由」的语义歧义行做外部调研（开源实码为证），结论落 `docs/`，票面只留结论 + 链接；无歧义的常规契约变更（新增字段、沿用既有模式等）不触发外部调研。
- **brief 清单**：任务卡必列 TDD seam、兄弟组件 / 同形测试（同包或同目录里沿用同一模式的实现与测试）、受影响的专项守卫（如 Windows 冒烟清单、SSE 词汇表、设计 token 镜像）。
- 四项齐了才打 `ready-for-agent` 或认领；缺信息的按 [`triage-labels.md`](triage-labels.md) 分诊，不自行补默认。

## 流程

| 步 | 执行者 | 动作 |
|---|---|---|
| 1 | **实施侧** | 先核「开工门」；从 `master` 切 feature 分支（`feat/<slug>` 或 `fix/<slug>`，票号写进 PR）；读票面 + AGENTS.md 任务路由指定的权威文档 |
| 2 | **实施侧** | 实施：用户显式 `/implement`（该 skill 带 `disable-model-invocation: true`，agent 不能自动加载；见「技能调用语义」）；TDD：约定的 seam 上先写红测试，常跑类型检查与单测 |
| 3 | **实施侧** | 复核 `implement` 末尾的 `code-review` **自评审**结论（双轴：规范轴 + 需求轴）；若执行端未自动跑，显式调 `code-review`；返工发现后才进下一步 |
| 4 | **实施侧** | 调用 `code-simplifier` skill 做**代码简化**（步 3 返工完成后、步 5 文档收尾前）：只碰本分支三点 diff（`origin/master...HEAD`）内的文件；只改写法不改行为——契约面（接口 / 配置键 / SSE 事件名 / 工具名 / 状态字段）与测试断言 / 期望值 / skip / 覆盖不动（只允许跟随改名的机械修改），需要改断言才能过就回退；不顺手重构 diff 外代码、不新增公共抽象 / 开关（全局 §7「外科手术式改动」优先于 skill 的 proactive 表述）；保留记录不变量 / 取舍的 why 注释。每处改动能一句话解释「为什么行为不变」，说不清就不改；一轮为限。独立 commit（如 `refactor(simplify): ...`），便于单独 revert；跑受影响面测试 + `ruff` / `mypy`（前端 `typecheck` / `test` / `build`，判据不因「简化」豁免，见 [`docs/frontend-design.md`](../frontend-design.md) §10.1）。步 6 的 PR body 记：简化点、验证命令与结果、跳过原因（纯 docs / 配置可跳过并写明） |
| 5 | **实施侧** | 调用 `neat-freak` skill 做**知识与文档收尾**（在步 6 提 PR 之前，按步 4 定稿后的符号对账）：能力面 / 接口 / 配置语义变了，必须同步 `README.md`（「能力」节逐条对账）、`docs/usage.md`（日常操作与配置口径）、`.env.example` 与对应架构文档；顺带清掉**本次自造的孤儿**（引导性 prompt、失同步的注释、失去消费者的配置键与形参）。历史交付快照（`docs/archive/incremental-prd-*.md`、mermaid 交付图、`lessons/`、`reference/`）不改，改在权威段声明「以本节为准」；**暴露面清理例外**：本机路径 / 用户目录的占位符替换优先于快照冻结，见 [`docs/security.md`](../security.md) §3 |
| 6 | **实施侧** | 提交 PR：分阶段 commit **不 squash**；标题带票号，body 写 `Closes #N`（未自动关闭则合并后 `gh issue close`）；body 调 `pr` skill 写（Summary 最小可视化 / Before-After Evidence / Merge Danger）；验证状态四态如实写（通过/跳过/未运行/产物验收）；**返工 commit 后必须刷新 PR body**——Summary 的符号名、Evidence 的命令与数字与最终 head 对账（#274 实证：返工后 body 仍是 commit 1 快照，评审为三个数字往返一条评论） |
| 7 | **评审侧** | 以评审者身份独立评 PR：调 `code-review` skill 双轴评审 + 门禁核对（ruff/mypy/pytest）+ **简化 commit 抽查** + 危险动作钩子检查〔2026-10-14 起取代「冻结区检查」，冻结区随 ADR 0008 解除〕 + 真模型视票面需要（细则见「评审动作清单」）；**只提意见与返工要求，不直接替改**；结论与返工项落 PR 评论（handoff 只作会话交接，不作为唯一凭证） |
| 8 | 评审侧/用户 | 合并：按 `AGENTS.md`「验证入口与完成证据」+ [`docs/agents/issue-tracker.md`](issue-tracker.md)「Release conventions」走收尾门（机械验证 + 端到端验收）→ CI 全绿 + 评审通过 → merge commit（不 squash）；**合并前对账 PR body 与最终 head**（Summary / Evidence 至少含最后一个 fix commit 与验证四态，缺失先补 body 再合） |
| 9 | 评审侧/用户（或实施侧按授权） | 合并后补票面声明的浏览器手测 / 真模型验证：PR 评论至少写任务 id、模型、通过 / 未覆盖项，证据落 PR 评论或 `docs/assets/verification/<日期>/`（本机临时目录不算共享证据）；PR body 的 Known limitations 随验证结果更新，不把「未运行」挂账到发布前 |

步 9 只关闭「已声明缺口」，不替代发布前的 10 场景验收；组件判据以 [`docs/frontend-design.md`](../frontend-design.md) 为准，历史逐票清单见 [`docs/archive/frontend-manual-checklists.md`](../archive/frontend-manual-checklists.md)。

## 技能调用语义

- **可自动加载**：`code-review`、`tdd`、`code-simplifier`、`neat-freak`、`pr`、`security-review`、`diagnosing-bugs` 等不带 `disable-model-invocation` 的 skill，模型可直接调用。
- **只能用户显式调用**：`/implement`、`/retro`、`/implement-spec` 带 `disable-model-invocation: true`。agent 不应假设自己「调用了」这些 skill；用户没显式调用时，按本文列出的最小步骤执行，或停下来请用户调用。
- **流程外的显式 skill（例）**：`/to-spec`、`/to-tickets`、`/triage`、`/handoff`、`/setup-matt-pocock-skills` 同样带 `disable-model-invocation: true`，但不属于本工作流；需要时请用户显式调用。
- **`implement` 与步 3 的边界**：`implement` 的正文已经要求在实施完成后调 `code-review`；步 3 只复核自评审结论，不重复跑第二遍。
- **`code-simplifier` 与步 4**：只在步 3 返工完成后调用；步 2 / 步 3 期间不提前简化，否则返工后还要再清一遍。
- **`retro`**：合并后（或返工超一轮）建议用户显式 `/retro`；agent 可先提出复盘候选，不要假装调用了 skill。
- **`implement-spec`**：只在用户显式 `/implement-spec` 且接受「单集成分支 + 单 PR」时使用；默认仍是一票一分支、一 PR。对明确要求「一个切片一个 PR」的 spec，不要用它。

## 边界

- **实施侧不合并自己的 PR**——合并动作在评审侧或用户手里。
- **评审侧默认不改代码**——返工回实施侧的同一条分支（保持评审上下文干净，等价于「新人视角复审」）。**用户显式授权的返工例外**：用户明确要求评审侧直接改（如纯重构 / 简化；简化默认走实施侧步 4）时，改动只限评审发现项，返工后由用户或另一侧复核；不把这条例外变成默认路径。
- 挂起票 / 决策票（无代码）不走此流程；docs 小修走 AGENTS.md 的直推惯例。
- ~~评审发现冻结区触碰 → 直接打回（无需商量）。~~ **2026-10-14 起作废**：冻结区（`resilience.py` /
  `registry.py` 的 CI 守卫）随 [ADR 0008](../adr/0008-single-loop-plan-build-modes.md) 解除，不再有「冻结区」这一说。
  取而代之：涉及**危险动作钩子面**的改动按「评审动作清单」的安全评审口径走。
- **评审形态**：实施侧与评审侧当前共用同一个 GitHub 账号，GitHub 不允许在自己的 PR 上正式 request changes，所以步 7 的评审以**评论型**提交——评审 body 就是结论载体（含「返工要求：仅 Fx」这类明确裁定），PR 的「评审通过」不靠 GitHub review 状态，靠评审 body + CI + 会话分工追踪；账号分开后可改用正式 review。

## 评审动作清单（步 7 细则）

> 2026-09-26 由 PR #69 评审→返工→复核→合并的首个完整循环补入：以下路由此前只活在临时交接文档（handoff）里，现在落进本体——handoff 是会话态，规则必须有持久家。

- **双轴评审**：调 `code-review` skill（规范轴 + 需求轴**并行子代理**）。固定点 = `origin/master`，diff 走 `git diff origin/master...HEAD`（三点）或 `gh pr diff <n>`。规范源 = `AGENTS.md` + `pyproject.toml` 注释 + 全局 `~/.agents/AGENTS.md` §7；需求源 = 票面 AC 逐条对照。规范轴另必带 **Fowler 坏味道基线**（`code-review` 技能内置）：repo 文档规范优先于基线；ruff/mypy 已机械覆盖的跳过；基线命中**一律是判断题**——不当硬违规打回，也不当 scope creep 放过。
- **行号引用**：评审子代理每条发现引用 worktree 实际 `file:line`，并给可复现的读取命令；物化 diff 的 hunk 行号不作证据（行号来自 diff 位置，与文件实际行数不符时按 worktree 回读复核）。
- **运行期断言需实证**：评审对运行期数值、序列化长度或「测试必失败/必通过」的断言，未经实跑一律标「待实测假设」并附复现命令，不得直接定 CRITICAL 硬违规；实施侧收到此类返工先跑最小复现再改代码（#411 实证手算 104 字符误算为 103 险改错绿测试）。
- **简化 commit 抽查**：有纯简化 commit 时单独看——测试断言 / 期望值 / skip / 覆盖与契约面（接口 / 配置键 / SSE 事件 / 工具名 / 状态字段）未动，每处改动可一句话解释「行为不变」，可单独 revert；改动大到像重写就要求回退或拆票。没有简化 commit 时，核对 PR body 的跳过理由（纯 docs / 配置）是否成立。架构性重复不在这一步解决。
- **安全评审**：涉及**危险动作钩子 / 工具面 / 子代理权限**的 PR 必用 `security-review` skill〔2026-10-14 起：原「闸门」一项随 ADR 0008 退役，改为钩子面〕；纯观测面（trace / SSE 事件词汇表这类）可跳过。
- **能力面裁判**：能力面 / 工具面 PR 要能核对「这次子代理能干什么」——口径落在离线测试（`test_subagent.py` 的 `tier_face_names` / `resolve_tool_face` / `check_face` 断言 + `test_qa_p1_subagent.py` 的档位面断言）。
- **真模型视票面**：口径见 `AGENTS.md`「真实模型验证」——启服务、在网页端手动跑一遍；CI 不再跑真模型。
- **评审交付物**：评审 body（结论 + 四态 + 逐条裁定 + 简化 commit 抽查结论）+ 必要时开跟进票、补标签（按 `docs/agents/triage-labels.md` 三类分诊）。

## 返工回环（步 7 → 8 之间）

- 评审侧提出返工 → 实施侧在**同一分支**修 → push → CI 复绿。
- 复核口径分两档：**纯注释 / docs 返工** → 评审读返工 diff + 新 head CI 全绿 + `mergeable` 即可收口合并；**含代码的返工** → 回到步 7 完整口径（受影响面的门禁 + 相关测试至少重跑一轮）。
- **契约变更改既有断言的口径**：契约性变更（如 `TokenIssuer` fail-closed 这类收紧）**允许**改既有断言，但 PR 必须逐条列出「旧断言 → 新断言 → 为什么是契约变化而非放宽」，评审侧对照「既有测试只增不减」红线核账；没有这份清单的断言修改一律按放宽打回。
- **复盘**：合并后（或返工超一轮时）建议用户显式 `/retro`（该 skill 带 `disable-model-invocation: true`，agent 不能自动加载）；agent 可先提出复盘候选——机械错误变确定性检查、判断变编码规范，落点回写 `AGENTS.md` / `pyproject.toml` / 门禁（对应全局 AGENTS.md §5「反熵」一节，即让工作区比来时整洁、文档与事实同步；上游主流程把 retro 放在 code-review 之后）。`diagnosing-bugs` 修完硬 bug 同样跑一次，问「什么检查本可以防住它」。账本与候选总表（C1–C49 的现状与「机械 / 文档」分类）见 [`.agents/retros/README.md`](../../.agents/retros/README.md)。

## 证据与重复返工

- **测试声明**：把结论对到实际输入、模式/分支、断言关系与旧实现反例；单向包含不写成集合相等，输出正确不等于走过预期路径。「会被门禁拦住」须有该门禁的失败证据，不能由相邻测试通过推导。
- **测试 seam 与强弱断言**：测试在公开接口驱动并从公开观测面（返回值、`get_task` / `load_task` 读回、事件流、发给 LLM / HTTP / 子进程等外部边界的输入）验证，不断言私有属性、私有 helper 调用次数/顺序或内部对象身份；期望值用独立字面量/规格，不引用 SUT 常量或同一 helper 自算。负向断言（无密钥泄漏 / 未调用 / 不含计划）必须配同测内正向锚点证明路径确实走过（工具成功回传含 `[redacted]`、模型调用次数严格增长、transport handler 恰好收到 1 次请求），异常断言钉调用方分支依赖的类型而非 `pytest.raises(Exception)`。收紧这类弱断言属于增强而非放宽，仍按上文清单给「旧断言 → 新断言 → 理由」并附临时改坏行为后测试变红的变异证据；mock 只打外部系统边界。
- **变异反例口径**：变异要打被测不变量的对立面（要求串行就放大池 `max_workers` 验证重叠被抓，不只测更小并发；上限契约直接改上限值）。正向锚点必须真实反映路径走过：计数器在 `raise` / 提前返回之前自增（子类在 `super()` 前抛错时继承计数恒为 0 是伪锚点）；同步 `Event` 在被测动作内部置位，不在外层调用前包装置位（否则主线程提前放行、假串行照样绿）；禁止拿测试自传给 `AgentRuntime` 的 `tool_schemas` 再断言 LLM 收到同名列表充当 manager 装配证据（同源自证）。临时变异脚本用 `try/finally` 还原，收尾核对生产目录 `git diff` 为空。
- **证据字段逐项核对**：spec / 票面点名的证据字段（如中位 + 范围 + 结构计数）逐项对账；缺一项就标「部分 / 未运行」，不标「通过」，PR body 的完成声明同步该状态。
- **返工收口**：每轮按最终 head 的三点 diff 重列文件面，再对账 PR body、测试说明与验证记录；传播自父片的提交和本片自身返工分开记。已明确非阻塞的可选打磨另列，不自动启动下一轮修改。
- **守卫接线**：跨文件不变量同时验「错误输入会失败」与「相关文件变更会触发检查」；核对 pre-commit 的 `files` 和 CI 的 `paths`，文档类例外也要覆盖。已有检查优先补接线，不另造平行规则。
- **历史机制退役**：核对引入决策、最后一个运行期消费者、存储/接口兼容和替代机制；只剩测试引用是退役线索，不是删测试授权。契约断言按上文「旧断言 → 新断言 → 理由」核账，旧数据与窗口外消费者未知时保留。
- **性能与复盘取证**：PR 周转、CI 排队/执行、应用运行延迟分账；堆叠提交按 SHA 去重，取消和重跑分开。耗时结论注明环境、数据规模及重复样本；合成基准不冒充用户卡顿，缺 before/after 不称性能回退。

## 并行实施（多 worktree，2026-09-28 #49 试水首证）

单票仍走上面流程；多票同时开工时叠加以下约定：

- **一票一 worktree**：实施侧用 `git worktree add` 或宿主等价机制（落普通盘符路径，见 [`verification-notes.md`](verification-notes.md) §3）。AGENTS.md 在子路径自动注入，规则层不用向子代理复述
- **claim 走 GitHub**：开工先 `gh issue edit <N> --add-assignee @me` 防并发会话撞车；子代理共享的父任务清单只认含本票号的条目
- **开票前先现查一次 open 清单**：claim 只防「两张会话实施同一张既有票」，**不防「同时新造一张同内容票」**——实施侧与评审侧共用同一个 GitHub 账号，连作者不同这个信号都没有。实证：2026-09-30 同一轮里实施侧开 #101、评审侧早 5 分钟为同一 bug 开了 #100。撞了就把自己那张独有的东西搬进对方票的评论，再 `close` + 打 `duplicate`，并在关闭评论里写清**对方为什么赢**（本次：对方根因钉到 `rec["status"]` 原地变更，所以 AC 全机械可裁，我判的 `needs-info` 是没核到那一步）
- **并行段只到步 4**：代码简化（步 4）只碰本 worktree 源文件、不写文档，可与实施同段并行；步 5 文档收尾、开 PR、评审、合并一律**串行**（由主会话逐张做）。撞车面从来不在源文件，在权威文档面
- **ADR 发号取历史最大编号 + 1**：两个并行分支同号不同 slug 时 git 自身不报冲突，合并后由 `test_doc_governance.py` 的编号唯一与保留空号检查报红；发号仍以合并前 `master` 最大编号为准。
- **master 在并行批中间前进，两点 diff 会多出一条假改动（hunk）**：各票分支都起于当时的 master，此后任何先落地的小改（docs-only 直推、先合的 PR）都会让**两点** diff（`git diff master <head>`）比出一条「本分支回退了那行」的假改动——分支是**没带**那个 commit，不是改了它。实证：#96 被要求「拿掉 p1.md 的 hunk」，而 `/pulls/96/files` 只有 2 个文件、`mergeable_state=clean`。**diff 一律走三点口径**（`git diff master...<head>` / `gh pr diff <n> --name-only`），报返工前先核 `gh api repos/<owner>/<repo>/pulls/<n>/files`
- **工具链共享**：worktree 是干净检出、没有 `.venv314`——门禁用仓库相对 `.venv314/Scripts/python.exe`；worktree 里需自备 `.venv314`（可 junction 主检出）或回主检出跑门禁。前端可 junction 主检出 `node_modules` 免 `npm ci`（CI 仍以 `npm ci` 口径终裁）。**摘除这类临时树是危险动作**，安全序列见 [`verification-notes.md`](verification-notes.md) §3
- **brief 纪律**：委托 prompt 要短，且显式授权「依据缺失就停下问，不许猜」——试水中两次源头截断都靠这条救回
- **禁改文档的子代理要另答一题「你的改动让哪句现有声明失效了」**：并行段把步 5 收归主会话，等于让子代理**只改代码**；而 push 前三断言拦得住「越界改文档」，拦不住「改了代码让文档过期」。实证（#119 / PR #128）：给 executor 的 system 尾部加计划块后，README 那句「`context_inject_enabled=false` 一键回到旧行为（零回归锚：system 与改造前逐字节相同）」当场失准，而子代理全绿交回、一字未提——因为既有零回归锚断的是 `_build_messages` 的**默认形态**而非真实调用点，**测试与文档可以同时「没坏」，漂移却在门禁照不到的地方发生**。做法：任务卡边界段之后加这条必答项（没有就答「无」），汇报里点名；主会话收到后判归属——改文档措辞 / 补一条钉真实调用点的测试 / 加开关，**别默认加开关**（本次按事实改写 README 并在 PR 里列为请裁项，因为「关掉 AGENTS.md 注入」与「关掉计划供给」不是一个概念）
- **派活前按 AC 跨层数估工作量**：一条 AC 动一层，五条 AC 动五层（判定→协议→配置→事件→测试）≈ 顶到一轮子代理预算上限——#57 就这么中断的（AC1-4 完成、AC5-7 半路）。超三层先拆再派，或按语义边界直接拆两张 PR
- **子代理中断的 WIP 靠 scratch 分支续，不靠 patch**：撞轮次上限时树里往往是几个文件的**未提交**改动。正确起手是 `git switch -c wip/<slug>`（脏改动跟着过去）→ `git add -A` → 单 commit，再切回特性分支做干净态评审；续做时**从新 master 切分支只 `git cherry-pick` 那个单 commit**。别只导 `.patch`——未跟踪文件容易漏、patch 不带身份也不能直接跑门禁；patch 至多当备份。⚠️ 若特性分支后来 rebase 过，scratch 分支的父提交是**旧链**，直接 checkout 续做会把已被替换的提交带回来，必须先 cherry-pick 重接
- **边界靠机械断言，不靠任务卡**：试水实证卡守不住文件面（禁了文档，agent 第二轮还是写了）；有效闸门是 push 前三断言——`git status` 空 / worktree 只有主树+本票 / 远端无此分支；冻结区那条已随 ADR 0008 作废
- **分离评审能抓到自评漏掉的 bug**：agent 自评全绿之后，步 7 独立评审仍抓到了人漏读的真 bug（无可再挤时仍自称压缩）——不因自评绿而免
- **多票大工程可整 spec 路由 `implement-spec`（仅用户显式 `/implement-spec`）**：该 skill 带 `disable-model-invocation: true`，且默认「整份 spec 单集成分支 + 单 PR」；只有用户明确接受这个发布模型时才用。默认仍是一票一分支、一 PR；本节手搓约定（claim 走 GitHub、ADR 发号统一、机械断言、brief 纪律）继续有效。

## 同票多切片（2026-10-31 #254 实证补入）

一张票切多个 PR 时（#254 = 3 个串行 PR）叠加以下约定：

- **一 slice 一分支**：能开 worktree 就开；多切片串行切入同一 worktree 会反复撞编辑器的「file changed since it was read」，且评审侧在两个分支间找代码要靠 diff 纠正
- **会话边界**：同一片返工复用原实施会话（保留已有判据与踩坑）；下一片开**新**实施会话，避免继承上一片的范围假设。审查始终在独立上下文进行，不复用实施会话。新会话只带短交接：目标 / 基线 commit / 已拍板项 / 参考 / 范围 / 验收；回执只留结论 / 改动 / 验证 / 风险 / 下一步，长证据给链接（PR / commit / 文件）。状态由主会话维护。
- **状态不单独开 PR**：进度与状态随证据 PR 走；纯文本证据（评审结论、验证记录）可只留 PR 评论，不新开 PR。
- **预演合并 + 树等价证明**：实合前在临时 worktree 按序真合一遍，让冲突 / 解谱 / 门禁问题前置暴露；合并后 `git diff <预演树> master` 必须为空——证明「实合结果 = 已验证树」
- **同点追加类冲突解谱 = 都留 + 逐行核对**：两边各自追加的行全部保留，按核对清单逐行验；清单类冲突优先交给机械守卫
- **合并后 master 复跑门禁**：合完在 master 上复跑受影响面的门禁，再合下一张
- **分支清理**：合并后删本地已合并分支（默认动作）；删远端分支前先确认

## 备注

共享技能目录不等于同调用权限：带 `disable-model-invocation: true` 的 skill 只能用户显式 `/name` 调用，见「技能调用语义」。历史 retro / spec 里的旧步骤编号按当时版本理解，不追溯改写。
