---
status: accepted
amends: []
amended_by: ["0010", "0012", "0013"]
---

# 最简 agent：pi 式工具面、计划文件、一条命令启动

> 2026-10-18 – 10-19 拍板（2027-01 按现役代码收敛正文，含后续插件包与 `shell` 更名结果）。决策过程索引见 `docs/archive/capability-registry-rescope.md`；现役事实以代码与 `AGENTS.md` 为准。

## 背景

单 loop 立住后，外围仍挂着 21 个专用工具、产物账本、回滚快照、辅助模型、工具重试/熔断和「重新规划」。目标是「心脏小」（内核不点名具体功能、耦合小）的日常可用 agent。

## 决策（现役口径）

1. **工具面精简**：内置 `read` / `write` / `edit` / `shell` / `ls` / `glob` / `grep` / `load_skill` / `web_search` / `spawn_subagent` 与 MCP（实际挂载面由能力包决定，见 [ADR 0012](0012-plugin-packages-and-presets.md)）。删除 `code_exec`、`http_request`、专用 git 工具、知识库工具、OpenAPI 工具与插件目录自动加载。保留 `ls`/`glob`/`grep`/`load_skill` 是因为计划模式与只读子代理拿不到 `shell` 这类非只读工具。
2. **只读面与档位**：`explore` 档为纯只读工具集；子代理 `execute` 档为只读面 + `write`/`edit`，结构性不带 `shell`；具体名单以 `backend/core/agent/subagent.py` 的 `TOOL_TIERS` 为准，不新增第三档。
3. **Shell 与工具安全口径**：命令工具只有一个 `shell`（Windows 默认 PowerShell 7、显式 `shell="bash"` 走 Git Bash、POSIX 默认 bash，见 [ADR 0013](0013-kernel-simplification.md)）。危险规则默认空表不附黑名单；工具拿运行账号权限，工作目录**不是安全边界**，要隔离用容器或虚拟机。子进程只继承环境变量白名单，但粘贴到 `~/.qianfan/credentials.json` 的 Key 同账号进程可读——如实告知风险。
4. **只让本机访问**：默认绑定 `127.0.0.1`，启动期拒绝非回环 host；跨域/Host 只放行自身回环。远程访问整块不做（见 `docs/security.md`）。
5. **交付 = 当前任务工作区文件**：「产物」面改为当前任务目录（`Task.workspace`）的文件列表（跳过 `.git` 与被 `.gitignore` 忽略项），可预览下载；撤销改动靠 git，无回滚或产物账本。
6. **计划 = 一份 Markdown 文件**：
   - 路径 `<任务目录>/.qianfan/plans/<task_id>.md`（首次创建在目录内写只含 `*` 的 `.gitignore`），用任务 id 不用标题。
   - 计划模式严格只读：模型用约定标记把 Markdown 放在回复里由系统提取落盘；计划也可由人整份编辑或外部编辑器修改（计划文件被删算无计划；`build` 中模型写该文件算计划更新，不拦）。
   - 整份重写，不追踪逐步「待办/进行中/完成」状态；计划区渲染 Markdown 带标题目录并可整份编辑。
7. **计划交给执行的方式**：以**一条用户消息**进入对话并提示以当前计划文件为准；**每轮开始前与每次压缩后**核对一次，删旧补新保持对话里恰一份最新计划，界面记一行「计划已更新到第 N 版」。运行中改文件下一条消息生效。
8. **保留的运行时部件**：checkpoint、停下/续说/续跑（含悬空调用清扫与孤儿对账）、两层 `AGENTS.md` 与技能注入、大工具结果驱逐与历史压缩、危险规则钩子、每轮步数上限、trace 文件、计划/执行两模式、登录（默认关）。删除辅助模型、工具自动重试与熔断、「重新规划」。
9. **一条命令启动与同源托管**：`qianfan` Python 入口（`[project.scripts]`），后端同源托管打包好的 `frontend/dist`；第二次启动交接给同一共享后台（进程模型见 [ADR 0013](0013-kernel-simplification.md)）。本章不分发 PyPI/exe 安装包。
10. **轻量观测界面**：对话步骤视图为主；完整模型请求/响应脱敏后写入现有任务 trace 供按需查看（见 [ADR 0013](0013-kernel-simplification.md) 决策 4），SSE 只发摘要。

## 三笔账（明说的代价）

- `shell` 等于把账号权限交给模型，规则表默认不拦，没有沙箱；隔离靠外部容器/VM。
- 失去回滚、产物账本、逐步计划状态、专用 git/知识库/OpenAPI 工具、辅助模型与远程访问。
- 计划放在对话里而非系统提示尾部，需靠「轮首 + 压缩后核对、删旧补新」维持一致；「文件改了重发进对话」是本仓自加的规则。

## 重开条件

- 恢复产物账本、回滚快照、辅助模型、专用 git/知识库/OpenAPI 工具、工具自动重试/熔断或「重新规划」。
- 计划模式放开写权限（包括「只放行写计划文件」）。
- 支持远程访问或对外分发安装包（另起 ADR）。能力包组合粒度调整见 [ADR 0012](0012-plugin-packages-and-presets.md) 重开条件。
