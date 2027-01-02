# Retro 记录：langgraph-agent 测试行为改造 PR #412（Issue #411）实施至合并（2027-01-03）

> 会话范围：测试行为改造实施 + 步 3 自评审 + 步 7 独立评审 + F1 返工复核与合并全程（跨 #411 → PR #412）。
> 输入：PR #412 与合并提交 `28093d9`、返工提交 `c073f27`、评审/自评报告、本地变异与最小复现记录。
> 结果：28 个测试文件改为公开行为断言，`docs/agents/workflow.md` 新增测试 seam 规则；F1 经独立评审抓出并闭环，
> PR #412 以 merge commit 合入 master（Issue #411 自动 CLOSED）。
> 本文件只记新候选（编号接续 C44 起）与证据，不记现役测试总数。**观察日志；落地状态按 2027-01-03 实际修改标注。**

## 先记功（本次做对、值得保持的）

1. **评审误报先用最小复现拦截**：只读评审判 `== 27` 为 CRITICAL 时，实施侧没有直接照改，先跑最小复现证明 27 是对的（见 C44）。
2. **变异验证抓到伪锚点与假串行**：初版测试看着绿，靠放大并发池的反向变异和自评规范轴才发现事件置位过早、计数器伪锚点（见 C45）。
3. **单会话授权下靠上下文隔离守住评审独立性**：实施与步 7 评审分属主会话与新开子代理，F1 由独立评审抓出，续用原评审 sessionID 做 delta 复核后干净合并（见 C47）。
4. **`--body-file` 全程零故障**：`gh issue create` / `gh pr create` / `gh pr edit` / `gh pr review` 多行正文全部走 `--body-file`，避开 heredoc 与内联转义（见 C48）。

## 新候选与处置记录

### C44. 只读评审不得把未实跑的手算数值定为 CRITICAL 硬违规 · 判断规则 · 已落文档

- **事实与证据**：PR #412 步 3 自评审的规范轴 `code-reviewer`（只读、无执行权限）判
  `test_context.py::test_estimate_tokens_counts_tool_calls` 的 `== 27` 为 CRITICAL，声称 `json.dumps` 长度
  103 故结果应为 26。实施侧未直接改测试，先跑最小复现：`len(json.dumps(tc, ensure_ascii=False))` 实测为
  **104**，`(104+4)//4 = 27`；单测实跑 `1 passed`。评审属误报，若直接照改会把正确测试改坏。
- **影响**：只读评审上下文干净但缺执行通道，对运行期数值容易算错；实施侧盲信评审会造成「按评审意见制造 bug」的返工往返。
- **分类与落点**：判断规则（非机械门）。已写入 `docs/agents/workflow.md`「评审动作清单」
  「运行期断言需实证」：未实跑的运行期数值断言标「待实测假设」并附复现命令，不定 CRITICAL；实施侧先跑最小复现。

### C45. 测试改写的变异验证必须打「不变量对立面」，锚点不能是伪锚点 · 判断规则 · 已落文档

- **事实与证据**（实施期真实发生的三起）：
  1. 并发串行测试初版用 `second_call_started` 事件，但它在调用 `ex.run_subtask` **之前**就置位，
     主线程随即 `release.set()` 放行第一个 LLM，第二个尚未进入 `complete` 就已串行结束——把池从
     `max_workers=1` 改成 `4`（打对立面）时旧版串行测试仍绿（反向变异实测 `exit=0`）。改成在第一个 LLM
     阻塞期间断言 `not mock.second_entered.wait(timeout=0.5)` 后，强制 `max_workers=4` 立即变红、
     强制 `max_workers=1` 使并行测试变红。
  2. 崩溃测试把子任务 LLM 抛错当成「worker 崩溃」，且断言继承自 `_SpawnOnceMock` 的 `subtask_turns == 0`
     作「未开跑」证据——但子类在 `super().complete`（递增计数处）**之前**就 raise，计数恒为 0，属伪锚点
     （规范轴自评审 HIGH 抓到）。
  3. 迁移 schema 断言时，测试内自造 `tool_schemas` 传给 `AgentRuntime` 再断言 LLM 收到同样 schema（同源自证）；
     清理 `_schema_names` 时删掉了 off 场景的 schema 守卫（独立评审 F1 HIGH 抓到）；另外 `test_eventbus`
     初版期望值用 `DEFAULT_BUFFER_SIZE` 常量计算，常量被改时期望跟着变。
- **F1 修复变异实测**（commit `c073f27`）：设置路径未过滤 schema 变异 **2 红**；包路径
  `build_tools(settings)` 未过滤 schema 变异 **3 红**；还原后相关测试 **61 passed**。
- **分类与落点**：判断规则（变异脚本操作配方不进 CI 机械门）。已并入 `docs/agents/workflow.md`
  「证据与重复返工」新增「变异反例口径」一条（打对立面、计数器/Event 正向锚点真实性、禁同源 schema 自证、
  `try/finally` 还原并核对生产目录 `git diff` 为空）。

### C46. `python -c "..."` 与 Markdown 反引号的 bash 命令替换事故 · 规则修正 · 已落用户级

- **事实与证据**：用户级 OpenCode AGENTS 的「子代理进程卫生」原建议避开 heredoc/stdin 后「改用 `python -c "..."`，
  或先用 write 工具落临时文件再执行」。实施会话用 `python -c "..."` 更新 PR body 时，Python 字符串里的 Markdown
  反引号（如 `` `facf2ac` ``）被 git-bash 当作命令替换执行（stderr 大量 `...: command not found`），甚至意外执行了
  反引号里包着的 pytest 命令，随后 Python 报 `SyntaxError`，`gh pr edit` 未执行。改用 write 工具写临时 `.py`
  再执行后立刻成功。
- **后续佐证（2027-01-03 整理批再证）**：本会话内联 `powershell -NoProfile -Command "..."` 双引号串时，
  `$p` / `$sz` 变量又被外层 bash 提前展开导致 PowerShell 语法错误；改用 bash 原生命令与落盘 `.py` 后通过。
  说明风险不限于反引号，bash 双引号内的 `$` 变量展开同样会改坏脚本。
- **分类与落点**：用户级规则（工作区外，2027-01-03 经用户拍板修改）。已把用户级 OpenCode AGENTS「子代理进程卫生」
  末句改为：单行无反引号的短片段可用 `python -c "..."`；凡含多行、Markdown 反引号或嵌套引号的脚本，一律先用
  write 工具落临时 `.py` 文件再执行。仓库内只记相对描述，不写本机绝对路径。

### C47. 单会话获授权跑全 workflow 时，评审侧隔离与 delta 复核配方（关联 C18） · 判断规则 / 流程配方 · 已落文档与 skill

- **事实与证据**：用户要求「先开 issue，然后按照 workflow 把后续所有都做了」。仓库原规则只写「实施侧不合并自己的 PR、
  审查不复用实施上下文」，没写单会话操作法。本次做法：
  1. 主会话作为实施侧完成编码、自评、简化、文档并提交推送；
  2. 另起全新上下文 `general` 子代理作为独立评审侧，brief 明令只读远端三点 diff 与 `gh`、禁止本地跑 pytest、
     禁止 `git switch`（当时本地正在跑全量测试）；
  3. 首轮评审抓出 F1，实施侧同分支推 `c073f27` 后，续用同一评审 sessionID 复核 delta、等 `gh pr checks --watch`
     全绿、刷新 PR body CI 行并提交评论型 review；
  4. 由评审侧执行 `gh pr merge 412 --merge`（merge commit、非 squash）合并，闭环干净。
- **分类与落点**：
  - 已写入 `docs/agents/workflow.md`「角色」节「单会话授权跑完整 workflow」。
  - C18 同源机制已同步落用户级 `code-review` skill（2027-01-03 经用户拍板，在 Aggregate 后补 post-review delta
    说明：返工后续用原评审 sessionID 只看 delta 与受影响调用方，核实旧问题关闭、CI 绿、PR body 对最终 head 后再收口）。

### C48. `issue-tracker.md` 的 heredoc 推荐与 git-bash / 全局规则冲突（并入 C21） · 文档一致性 · 已落文档

- **事实与证据**：`docs/agents/issue-tracker.md` 原第 33 行写 `Use a heredoc for multi-line bodies.`，但同文件后文
  已声明 OpenCode harness shell 是 git-bash 并推荐 `--body-file`；全局 AGENTS 明确警告 heredoc 在 `bash -c` 包装下
  会永久阻塞 stdin。本次 `gh issue create` / `gh pr create` / `gh pr review` 全部用 `--body-file` 零故障。
  另核：账本 C21 旧备注所说的「`The dev shell is Windows PowerShell 5.1` 残留行」当前已不存在（第 45 行已写明
  OpenCode harness shell 是 git-bash）。
- **分类与落点**：文档一致性小修，直接并入账本 C21。第 33 行已改为 `--body-file <path>`（多行正文先写临时文件，
  不用 heredoc）。

### C49. 工具经济：全量 pytest 别关缓存反复跑，长跑显式后台 · 配方 / 工具经济 · 已落文档

- **事实与证据**：实施会话本地全量 pytest 跑了 5 次（每次约 4 分钟，共约 20 分钟），且多次加 `-p no:cacheprovider`
  关闭缓存；多次前台命令卡到超时（120s / 60s）被系统自动转后台，执行节奏被打断。主检出串行跑测试与独立 worktree
  并行跑不同：主检出无并行 cache 冲突，无需关 cache。
- **分类与落点**：配方。已写入 `docs/agents/verification-notes.md` §5 末尾：主检出串行迭代保留缓存，返工用单文件
  或 `--lf` 快循环，全量确认跑一次并以 CI 终裁；后台跑全量用 `background: true` 显式发起，后台期间不编辑本工作树正在测的文件。

## 本批明确未做的旧候选

- C20（`_full_state` 字段集合机械断言，唯一机械门欠账）：涉及 `.py` 测试改动与主 CI，不混入本批纯文档整理；仍待用户拍板单开代码 PR。
- C2 / C3 / C5 / C7–C9 / C11–C15 / C19 / C21（其余取证小抄部分）/ C22 / C38–C43：保持原待决状态，见账本 `README.md` 第五节。
