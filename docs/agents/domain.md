# Domain docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root, or
- **`GLOSSARY-MAP.md`** at the repo root if it exists — it points at one `GLOSSARY.md` per context. Read each one relevant to the topic.
- **`docs/adr/`** — read ADRs that touch the area you're about to work in. In multi-context repos, also check `src/<context>/docs/adr/` for context-scoped decisions.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grilling` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

> **Current state (2026-10-23):** root `GLOSSARY.md` exists as a pointer entry (vocabulary
> authority stays in `backend/core/agent/state.py`; follows upstream's `GLOSSARY.md` convention
> since upstream #876). This repo is **single-context** —
> one `GLOSSARY.md` + one `docs/adr/` at the root. No `GLOSSARY-MAP.md`, no per-package context dirs.
>
> **ADR 状态总表（单一日志；只放指针，理由在各 ADR 正文）**：
>
> | ADR | 状态 | 一句话 | 退役 / 替代来源 |
> |---|---|---|---|
> | 0001 | 现役 | 项目定位与原地迁移 langgraph 1.x | 原冻结规则已随 0008 / 0010 失效 |
> | 0002 | 部分退役 | 护城河纪律：不为凑功能挪用深度能力注意力 | 闸门/冻结条款随 0008 失效（部分退役） |
> | 0008 | 现役 | 单 loop + 计划/执行两模式，取代完成验证栈 | 部分退役 0002（关系字段 0008 → 0002） |
> | 0009 | 现役 | 最简 agent：pi 式工具面、计划文件、一条命令启动 | 由 0010 / 0012 / 0013 修订（见 amends） |
> | 0010 | 现役 | 日常形态：启动目录即工作区、共用后台、模型配置 | 修订 0009；由 0011 / 0013 修订 |
> | 0011 | 现役 | 模型配置双协议：Provider 层 + Anthropic 原生适配器 | 修订 0010 协议决策 |
> | 0012 | 现役 | 能力包 + 预设：全局组合与真关 | 修订 0009 不做插件条；`shell` 包名由 0013 修订 |
> | 0013 | 现役 | 内核简化：兼容断代、共享后台、双 Shell 与调用观测 | 修订 0009 / 0010 / 0012 |
>
> 已删除正文的退役 ADR（编号永不复用）：0003 熔断计数、0004 产物账本、0005 `UNVERIFIED` 终态、0006 `expectation` 声明、0007 grader 容错——已随 C2 / C5 / ADR 0008 / 0009 退役，现行结论看 ADR 0008 / 0009。原文从删前 commit `a18c472` 取回，例如 ``git show a18c472:docs/adr/0004-artifact-is-what-the-task-wrote.md``。
>
> Decision / plan / spec docs always live under `docs/` — never in vendor-specific agent
> dirs (`.qoder/`, `.trae/`, `.mimosa/`), which are untracked by design. Full rule table:
> 「文档归属」at the bottom of this file. Memory-type files (`.workbuddy/memory/`,
> `learning-records/`, `MISSION.md` / `NOTES.md`) stay put — they are not migrated.

ADR frontmatter 关系字段：`amends` / `amended_by`（四位编号字符串列表，空关系写 `[]`）记录 ADR 间修订方向，双向互为逆关系并由 `test_doc_governance.py` 机械校验；不在 ADR 正文维护「与 ADR X 的关系」散文节。

## File structure

本仓是单上下文仓库；用 `git ls-files docs/` 查看实时文档清单。

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, either reconsider the invented language or note the gap for `/domain-modeling`. Vocabulary authority lives in `backend/core/agent/state.py` / `graph.py`; hard rules live in `AGENTS.md`「跨任务安全边界」.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-NNNN (原决策主题) — but worth reopening because…_

ADR 状态与退役 / 替代关系以文首状态总表为准。与 `AGENTS.md`「跨任务安全边界」冲突时同样必须明说，不得静默覆盖。

## 文档归属（hard rule）

决策 / 计划 / spec 类文档**一律落 `docs/`**；禁写各家 agent 专用目录（`.qoder/` / `.trae/` / `.mimosa/` 等，整体不入库）。

| 类型 | 去处 | 命名 |
|---|---|---|
| 决策记录（定位 / 选型 / 已定居判断）| `docs/adr/` | `NNNN-英文-kebab-case.md`（4 位递增编号，新篇取历史最大编号 + 1；`0003`–`0007` 保留空号不复用，由 `test_doc_governance.py` 机械拦截）|
| 活 spec / 实施方案（未交付） | `docs/specs/`（只放活 spec） | `英文-kebab-case.md` |
| 调研 / 对标 / 路线图 / 迁移评估 | `docs/` 根（过时后移入 `docs/archive/`）| 英文-kebab-case |
| 设计基线（UI / 交互 / 组件规则） | `docs/` 根 | 英文-kebab-case |
| 使用手册（日常操作与排障） | `docs/` 根 | 英文-kebab-case |
| 安全基线（威胁模型 / 密钥 / 危险规则） | `docs/` 根 | 英文-kebab-case |
| 验证环境笔记（沙箱判据 / 门禁配方） | `docs/agents/` | 英文-kebab-case.md |
| 过时 / 点-时文档 | `docs/archive/` | 原文件名（`git mv` 保历史）|
| 技能组配置 | `docs/agents/` | 由 setup 技能生成 |
| 记忆类（不迁） | 留原地（`.workbuddy/memory/`、teach 文件等）| 各家 agent 自己消费 |

> **spec 生命周期**：`docs/specs/` 只放未交付的活 spec（`test_doc_governance.py` 机械拦截已交付/退役状态头与缺状态头）。spec 交付或退役后删除正文留 git 历史，现役结论写进 README / architecture / ADR；活 spec 可随前置条件更新。

文件名用英文 kebab-case；归档迁移用 `git mv` 保历史并更新引用。整理后跑 `scripts/check_doc_links.py`。
