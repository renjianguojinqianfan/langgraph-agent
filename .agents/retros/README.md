# Retro 账本：候选总表与处置分类（2026-12-31 整理，2027-01-03 更新索引）

> 本目录是跨会话复盘的观察账本（规则起于 [`2026-10-11-langgraph-agent-76.md`](2026-10-11-langgraph-agent-76.md)）：
> 每条候选记事实、影响、修法与定级；同一候选在 ≥2 个独立会话复现即提请用户决断。
> 本文件是 11 份 retro（C1–C49）的**汇总索引与处置分类**，不替代原记录的细节与证据；
> 状态索引更新至 2027-01-03（`master` `28093d9`）；C1–C43 内未单独标注新日期的状态仍以原核对日（2026-12-31，`3437cbe`）为准，未逐条复核。**分类是建议，不是决断。**

## 一、文件索引

| 文件 | 日期 | 主题 | 新候选 |
|---|---|---|---|
| [`2026-10-11-langgraph-agent-76.md`](2026-10-11-langgraph-agent-76.md) | 2026-10-11 | #76 实施至 PR #120 合并 | C1–C3 |
| [`2026-10-11-langgraph-agent-121.md`](2026-10-11-langgraph-agent-121.md) | 2026-10-11 | #121 评审到合并 | C4–C9 |
| [`2026-10-13-langgraph-agent-wave2-review.md`](2026-10-13-langgraph-agent-wave2-review.md) | 2026-10-13 | #125–#128 波次评审 | C10–C11 |
| [`2026-10-14-langgraph-agent-pivot-s0.md`](2026-10-14-langgraph-agent-pivot-s0.md) | 2026-10-14 | 转向 S0 治理 | C12–C15 |
| [`2026-10-17-langgraph-agent-s5-review.md`](2026-10-17-langgraph-agent-s5-review.md) | 2026-10-17 | S5 实施与 PR #150 评审 | C16–C20 |
| [`2026-10-26-langgraph-agent-pr214-215-review.md`](2026-10-26-langgraph-agent-pr214-215-review.md) | 2026-10-26 | PR #214/#215 评审与合并 | C21–C22 |
| [`2026-10-26-langgraph-agent-pre-commit-two-gates.md`](2026-10-26-langgraph-agent-pre-commit-two-gates.md) | 2026-10-26 | 本机 pre-commit 两道闸（环境记录，无候选编号） | — |
| [`2026-10-31-langgraph-agent-254-delivery.md`](2026-10-31-langgraph-agent-254-delivery.md) | 2026-10-31 | #254 三切片交付与双轴评审 | C23–C31 |
| [`2026-11-20-langgraph-agent-326-delivery.md`](2026-11-20-langgraph-agent-326-delivery.md) | 2026-11-20 | #326 内核简化 PR #340 评审与收尾 | C32–C37 |
| [`2026-12-31-langgraph-agent-404-verify-phase2.md`](2026-12-31-langgraph-agent-404-verify-phase2.md) | 2026-12-31 | #404 手测补完、阶段 2 真机补跑、OpenCode Go §10 | C38–C43 |
| [`2027-01-03-langgraph-agent-411.md`](2027-01-03-langgraph-agent-411.md) | 2027-01-03 | 测试行为改造 PR #412（Issue #411）实施至合并复盘 | C44–C49 |

## 二、处置分类口径

- **机械门**（deterministic）：固定形态、可用 lint / 测试 / 脚本 / pre-commit / CI 判真假，错误输入必然红。
- **文档 · 判断规则**：跨文件一致性、完成声明口径、评审纪律等判断题——没有守卫能替代，落 `docs/agents/workflow.md` / `issue-tracker.md` / 全局 `~/.agents/AGENTS.md` / 用户级 skill。
- **文档 · 配方**：可复跑的操作步骤、坑与命令（落 `docs/agents/verification-notes.md` 等）。
- **文档 · 导航指针**：让下一次会话找得到权威源的一行触发词或链接（`AGENTS.md` / ADR）。
- **工具脚本（非门禁）**：帮人跑得更顺的辅助脚本；不进 lint 门禁。

## 三、全部候选总表（C1–C49）

| 编号 | 候选（一句话） | 类型 | 现状（未标新日期者按 2026-12-31 核对） | 落点 / 下一步 |
|---|---|---|---|---|
| C1 | PR 标题 / `Closes` 机械门 | 机械门 | **已决不做**（用户 2026-10-12；`Refs` 例外使门禁会逼误关） | 不再提；记录在原文 |
| C2 | 决策票终裁不回写票面 | 判断规则 | 待决 · 文档 | `docs/agents/issue-tracker.md` |
| C3 | frontier 查询没有可直跑命令 | 配方 / 命令 | 待决 · 文档（只有描述，无 copy-paste 命令） | `issue-tracker.md` 贴命令 |
| C4 | `_needs_confirm` 重算块无机械守卫 | 机械门 | **已失效**（确认闸门随 ADR 0008 退役；代码只剩 pyc 残影） | 关闭 |
| C5 | 在飞 PR 文件碰撞集靠人肉求交 | 配方 / 命令 | 待决 · 文档 | `workflow.md` / tracker 贴命令 |
| C6 | UI 验收没有 agent 可用的信息通道 | 信息通道 | **部分已落**：§6.1 纯 CDP 配方 + dsh-cua 给了浏览器通道；常驻截图 smoke 未建 | 配方已有；Playwright/CDP smoke 属可选脚本 |
| C7 | PR 开后补 commit 无点名机制 | 判断规则 | 待决 · 文档 | `workflow.md` 返工回环一句 |
| C8 | pwsh 下 gh / git 取证被编码与管道吃事 | 配方 / 命令 | 待决 · 文档（且实际 shell 已是 git-bash，见 C21） | 并入 C21 的取证小抄 |
| C9 | Dependabot group PR 的 body 摘要不可信 | 判断规则 | 待决 · 文档（配置「忍着」已决） | `AGENTS.md` 依赖面一句 |
| C10 | 子代理结论转写进 PR body 前未二次核 | 判断规则 | **已落 · 用户级**（2026-10-26，agent `Attribution and Counting` + skill） | — |
| C11 | `gh run watch` 收尾输出被截断 | 配方 / 命令 | 待决 · 文档 | 并入取证小抄 |
| C12 | 删 / 改名 CI job 在分支保护留死检查 | 判断规则 + 命令 | 待决 · 文档；机械门**不做**（需 admin PAT，成本大于收益） | `issue-tracker.md` Release conventions |
| C13 | merge 后 push 静默不触发 CI | 配方 / 命令 | 待决 · 文档（根因当时未定） | 合并后核 `gh run list --branch master` 一句 |
| C14 | 「验证」降级成语法 / 解析通过就报完成 | 判断规则 | **已落 · 仓库文档**（2027-01-03 `verification-notes.md` §2） | 已闭环（全局 AGENTS 已有「不只凭测试应该能过」原则，不重复加常驻行） |
| C15 | `gh api` 写请求 `-f` 全当字符串 / 数组形态 | 配方 / 命令 | **已落 · 文档**（2027-01-03 `issue-tracker.md` Windows/git-bash notes 补 `--input <file>` 行） | 已闭环 |
| C16 | 评审子代理拿不到 diff | 信息通道 | **已落 · 用户级**（2026-10-26，`code-reviewer` Diff Contract + skill 物化 diff） | — |
| C17 | 双轴评审没指定子代理类型，混用 `general` | 评审纪律 | **已落 · 用户级**（2026-10-26，两轴都派只读 `code-reviewer`） | — |
| C18 | 评审后的返工没有再评审就差点推送 | 评审纪律 | **已落 · 用户级 skill + 文档**（2027-01-03：`code-review` Aggregate 后补 post-review delta 段；`workflow.md` 角色节同步） | #412 实证：返工后续用原评审会话 sessionID 做 delta 复核并续交其合并已跑通；机制已按此落地 |
| C19 | 改图拓扑时没有 checkpoint 格式导航指针 | 导航指针 | 待决 · 文档 | ADR 0008 或切法文档加一行指 `docs/migration-langgraph-1x.md` §2 |
| C20 | `_full_state()` 自称每字段都有，实为手写清单 | **机械门** | **已机械化**（`aa28361`（2027-01-01）已在 `test_checkpointer.py` 加 `test_full_state_populates_every_agent_state_field` 双向差集断言并补齐夹具；原 2026-12-31 核对次日落地，账本漏回写） | 已闭环（2027-01-03 实跑 `test_checkpointer.py` 20 passed、ruff/mypy 绿） |
| C21 | 仓库取证命令文档全停在 pwsh，实际 shell 是 git-bash | 配方 / 命令 | **部分已落（bash 核心项已齐；历史 pwsh 小抄不再单列）**（2027-01-03：`--body-file` 与 `gh api --input` 已写进 `issue-tracker.md`；原有 git-bash `/tmp`、`@me`、内置 `--jq` 提示已在册） | #412 再证 `--body-file` 顺畅；`python -c` 反引号事故见 C46。pwsh 专属编码/管道坑因 OpenCode shell 实为 git-bash 不再展开 |
| C22 | 批量连合 PR 时中间 merge 的 CI 被 concurrency 取消 | 配方 / 命令 | 待决 · 文档 | `workflow.md` / tracker 贴模式 |
| C23 | 冒烟清单「双址」无机械守卫 | 机械门 | **已机械化**：`backend/tests/test_smoke_list_parity.py`（PR #278） | 已闭环 |
| C24 | 沙箱验证矩阵与临时树配方未文档化 | 配方 | **已落 · 文档**：`docs/agents/verification-notes.md` + AGENTS 触发词指针 | 已闭环 |
| C25 | 同票多切片的合并与工作区纪律没有家 | 判断规则 | **已落 · 文档**：`workflow.md`「同票多切片」 | 已闭环 |
| C26 | code-review 子代理供给不足 | 用户级 skill | **搁置**（用户 2026-11-03 决定二批不做；diff 物化部分已由 C16 覆盖） | 不再提 |
| C27 | PR body 在返工后失同步 | 判断规则 | **已落 · 文档**：`workflow.md` 步 6 / 步 8 | 已闭环（后 C36 复现） |
| C28 | 同一批 PR 的双评审方没有分工 | 流程 | **搁置**（三批不做） | 不再提 |
| C29 | 契约变更时既有测试的调整口径未定义 | 判断规则 | **已落 · 文档**：`workflow.md` 返工回环 | 已闭环 |
| C30 | Windows 平台操作小抄仍缺 | 配方 / 命令 | **已落 · 文档**：`issue-tracker.md`「2026-10-31 实证三小坑」 | 已闭环 |
| C31 | AGENTS.md skills 段 provenance 载荷可压缩 | no-op | **搁置**（三批不做） | 不再提 |
| C32 | worktree / junction 清理的触发词不在 AGENTS 指针里 | 导航指针 | **已落 · 文档**：`AGENTS.md` 触发词 + `verification-notes.md` §3 清理后核对句 | 已闭环 |
| C33 | 沙箱验证配方仍只活在 handoff | 配方 | **已落 · 文档**：`verification-notes.md` §3（TMP/TEMP、pre-commit、缓存目录） | 已闭环 |
| C34 | 性能基准复跑没有配方 | 配方 | **已落 · 文档**：`verification-notes.md` §8 | 已闭环 |
| C35 | spec 证据字段未齐就标 ✅ | 判断规则 | **已落 · 文档**：`workflow.md`「证据字段逐项核对」 | 已闭环 |
| C36 | 返工后 PR body 未刷新（C27 复现） | 判断规则 | **已落 · 文档**：`workflow.md` 步 8「合并前对账 PR body 与最终 head」 | 已闭环 |
| C37 | 评审子代理引用 diff 行号当文件行号 | 判断规则 | **已落 · 文档**：`workflow.md` 评审动作清单「行号引用」 | 已闭环 |
| C38 | 有头被遮挡窗口丢输入；网络仿真随 CDP 会话失效 | 配方 | 待决 · 文档 | `verification-notes.md` §6.1 三条 + 可选 `cdp.mjs` 收进仓库 |
| C39 | 清单条目「全部子句口径」没写进验证规则 | 判断规则 | **已落 · 文档**（2027-01-03 `verification-notes.md` §2） | 已闭环 |
| C40 | summarize 压缩的真机复现没有配方 | 配方 | 待决 · 文档 | `verification-notes.md` 新节 |
| C41 | 真机验收前没有供应商预检 | 配方 / 自动化 | 待决 · 文档（+ 可选脚本） | `manual-verification.md` 与 `opencode-go.md` §10 前置一句；可选 `scripts/probe_providers.py` |
| C42 | shell 调用每次重抄 `cd … &&` 与 CDP 环境变量 | 工具经济 | 待决 · 文档 / 工具 | 配方写明 `workdir` 参数；`cdp.mjs` 默认值或 wrapper |
| C43 | 浏览器原始日志含本机路径，入库前要筛 | 证据卫生 | **已闭环（既有覆盖）**（2027-01-03 核实：`verification-notes.md` §6.1 第 5 条已要求未筛证据放 `<scratch>`，入库侧 `check_no_machine_paths` pre-commit/CI 机械兜底，不重复加句） | 已闭环 |
| C44 | 只读评审未实跑的手算数值定为 CRITICAL 硬违规 | 判断规则 | **已落 · 文档**（2027-01-03 `workflow.md` 评审动作清单） | 已闭环（运行期断言需实证 + 实施侧最小复现） |
| C45 | 变异未打对立面、Event/计数器伪锚点与同源 schema 自证 | 判断规则 | **已落 · 文档**（2027-01-03 `workflow.md` 变异反例口径） | 已闭环 |
| C46 | `python -c "..."` 内 Markdown 反引号触发 bash 命令替换 | 规则修正 | **已落 · 用户级**（2027-01-03 OpenCode AGENTS 子代理进程卫生） | 已闭环（含多行/反引号/嵌套引号一律落盘 `.py`） |
| C47 | 单会话授权跑全 workflow 的评审隔离与 delta 复核 | 判断规则 / 配方 | **已落 · 文档**（2027-01-03 `workflow.md` 角色节；skill 侧随 C18 落地） | 已闭环 |
| C48 | `issue-tracker.md` heredoc 推荐与 git-bash 冲突 | 文档一致性 | **已落 · 文档**（2027-01-03 并入 C21） | 已闭环（`issue-tracker.md` Create an issue 行改 `--body-file`） |
| C49 | 全量 pytest 关缓存反复跑、前台超时被动转后台 | 配方 / 工具经济 | **已落 · 文档**（2027-01-03 `verification-notes.md` §5） | 已闭环 |

## 四、分类结论

### 1. 真正该由确定性规则覆盖的（固定形态、可机械判真假）

- **已机械化 2 条**：C23（冒烟清单双址 → `test_smoke_list_parity.py`，pre-commit/CI 接线在册）、C20（`_full_state()` 双向差集断言，`aa28361` 于 2027-01-01 落地；12-31 核对时未回写，本次核实更正）。
- **待机械化 0 条**：机械门欠账已清零（2027-01-03 实跑复核确认）。
- **能机械化但已决定不做 3 条**：C1（PR 标题 / Closes 门，`Refs` 例外复杂、边际价值不成立）、C12（分支保护死检查，需 admin PAT）、C9（dependabot semver-major CI 检查，给一行能防的事造机器）。
- **已失效 1 条**：C4（`_needs_confirm` 守卫随确认闸门退役）。
- 结论：多数候选的根因不是「固定形态的错」，而是判断、信息缺口或工具用法，因此已机械化的仍是少数。

### 2. 必须靠文档的（判断、配方、指针）

- **判断规则（评审 / 流程口径，不可机检）**：已落 C10 / C14 / C18 / C25 / C27 / C29 / C35 / C36 / C37 / C39 / C44 / C45 / C47；待决 C2 / C7 / C9 / C12。
  落点：`workflow.md`、`issue-tracker.md`、`verification-notes.md`、全局 `~/.agents/AGENTS.md`、用户级 `~/.agents/skills/code-review`。
  不机械化理由：字段随 spec 变化、引用是否核过不可机检、行号 / 事实转写是判断题。
- **配方（可复跑步骤、坑、命令）**：已落 C24 / C30 / C32 / C33 / C34 / C49（C6、C21 部分）；待决 C3 / C5 / C8 / C11 / C13 / C19 / C22 / C38 / C40 / C41 / C42（C15 已并入 `issue-tracker.md` `--input` 行、C43 已由既有规则与机械门闭环）。
- **导航指针**：C19（待决）；C24 / C32 已落。

### 3. 工具脚本（非门禁，可选）

- C41 `scripts/probe_providers.py`（读 `models.json` + `key_env`，逐条最小请求，只打印状态）；
- C38 / C42 把 `cdp.mjs`（eval / key / steps / shot / emulate / net / goto）收进仓库 `.agents/tools/` 并带默认值；
- C6 常驻截图 smoke。
这些是「让人跑得更顺」的脚本，不判代码对错，不冒充 lint 门禁；做则文档只留指针。

### 4. 搁置 / 不做（避免重复讨论）

C26 / C28 / C31（用户 2026-11-03 决定复盘线收尾，二批三批不做）；C1 / C4 已关闭。

> 2027-01-03 新增 C44–C49 无新增机械门候选，均为判断规则 / 配方 / 文档一致性项，本批已全部落地；详见[新记录](2027-01-03-langgraph-agent-411.md)。

## 五、建议的下一批（待用户拍板）

1. **已核清不再催办**：C20（`aa28361` 已机械化）、C14 / C39（落 `verification-notes.md` §2）、C15（落 `issue-tracker.md` `--input`）、C43（既有规则 + 机械门覆盖）均于 2027-01-03 闭环；C44–C49 亦已全部落地。
2. **仍待用户拍板的仓库内 docs**：C3 / C5 / C11 / C13 / C22 取证余项、C38 / C40 / C41 特定真机场景配方、C19 导航指针（不批量硬写，按需复现时推进）。
3. **可选脚本（用户 2027-01-03 建议暂不做）**：C41 probe；C38 / C42 `cdp.mjs` 入库；C6 常驻截图 smoke。

## 六、非候选记录

- [`2026-10-26-langgraph-agent-pre-commit-two-gates.md`](2026-10-26-langgraph-agent-pre-commit-two-gates.md)：本机 `.git/hooks` 两个空钩子触发 HIPS 拒 sh、`PRE_COMMIT_HOME` 缓存位置的排查与解除；是机器局部环境记录，不属 C 系列候选。
