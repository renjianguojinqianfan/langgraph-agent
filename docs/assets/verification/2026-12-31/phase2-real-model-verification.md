# 阶段 2 真机补跑：未运行项（2026-12-31，真实模型 + headless Edge）

- 被验代码：本地 `master` `80a842c`。结构化结果：[`phase2-results.json`](phase2-results.json)。
- **口径**：`docs/manual-verification.md` 的 10 个场景里，2026-11-09 复跑已通过的项沿用原证据；本轮只补跑当时登记未运行的项（Anthropic 真机、显式 Git Bash、子代理 / 压缩 `llm_call`、关包真机、完整自用链）。**本轮是真实模型**（`start.py --backend-only --port 8792`，`/health` 返回 `mock_llm=false`，默认配置条目），不是 MockLLM。
- **环境隔离**：`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` / `CHANGES_DIR` 全指向 `<verify_tmp>`；`data/models.json` 从仓库复制进 `<verify_tmp>/data/`（不含 Key，Key 走启动环境变量）；工作区 `<verify_ws>`。主仓 `data/` 未写入；结束已停隔离后端与临时配置 Edge 进程。
- **操作方式**：临时配置 Edge 159 `--headless=new` 窗口 + CDP（`Runtime.evaluate` / `execCommand('insertText')` / `Input.dispatchKeyEvent` 真实 Enter），页面 DOM 文本、落盘 `tasks.json` 与 `traces/*.jsonl` 交叉核对；headless 窗口不占用户前台。本文件不记录本机绝对路径；临时根以 `<verify_tmp>`、夹具工作区以 `<verify_ws>` 代称。
- **模型口径**：默认配置（`data/models.json` 的 deepseek provider 条目，模型 `deepseek-flash`）；只证明该配置下的真机行为，不写成 README 的固定型号。

## 结果

| 项 | 状态 | 观测证据 |
|---|---|---|
| 完整自用链（场景 1 / 5 同链：新建 → 工具 → 停下 → 续说） | **通过** | 任务 `885139b7`（执行模式，默认配置）。网页端发送「用 write 创建 hello.txt … 用 shell 运行 git init && git status …」：步骤 1 `write` success（`<verify_ws>/hello.txt` 14 字节，内容 `Hello-404-Real`）；步骤 2 `shell` success（stdout 含 `Initialized empty Git repository`、`Untracked files: hello.txt`）；步骤 3 最终回答说明 hello.txt 为未跟踪。随后同一任务续说创建 `second.txt`（8 字节）：对话 4 条（2 轮），`<verify_ws>` 实有 `.git/`、`hello.txt`、`second.txt`；右侧文件面板列出 `hello.txt 14 B`、`second.txt 8 B`，页面「已停下 / 已完成 / 2 次工具调用」。截图 [`p2-self-use-chain.png`](p2-self-use-chain.png) |
| 子代理 `llm_call`（场景 9 补充） | **通过** | 任务 `255fa785`：网页端要求 `spawn_subagent`；trace 8 条 `llm_call` = main 2 对 + **`source=subagent` 2 对**，`owner_task_id` 全为父任务 `255fa785…`；有 `subtask_start` / `subtask_result`（`spawn:sub:a946e991`，`list-files`，`status=completed`）与 `tool_result spawn_subagent success`；页面显示「子智能体 1 list-files 已完成」。截图 [`p2-subagent.png`](p2-subagent.png) |
| 压缩 `llm_call`（场景 9 补充） | **通过** | 任务 `9a2a4296`：`PUT /api/runtime-settings` 置 `context_compress_strategy=summarize`、`context_token_budget_override=5000`（生效 `budget_source=file`）后新建任务，要求依次 write 5 个小文件再 read `big.txt`（400 行 / 50,292 字节）。8 步、7 次工具调用全 success；trace 含 **`llm_call source=compaction`（step 7）** 与 `context_compressed`：`strategy=summarize, budget=5000, budget_source=file, context_tokens=521, dropped=3, band_evicted=1, converged=true, model=deepseek-flash`；最终回答正确总结。测后 `PUT` 还原：`context_token_budget_override=null`（回落 env 8000）、`context_compress_strategy=truncate`。截图 [`p2-compaction-task.png`](p2-compaction-task.png) |
| 显式 Git Bash（收口补充判据） | **通过** | 任务 `83226858`：真实模型按提示只调一次 `shell`，trace `tool_call` 输入 `{command: "echo gitbash-ok", shell: "bash"}`；`tool_result` `status=success`，输出 `stdout="gitbash-ok\n"`, `stderr=""`, `exit_code=0`, `shell="bash"`, `shell_path=<git-root>/bin/bash.exe`, `timed_out=false`, `stopped=false`。此前（2026-11-18）记为受本机 harness 的 MSYS 初始化限制未跑通；本轮同机可跑通，按实测更新为通过 |
| 关包真机（场景 10） | **通过** | `<verify_tmp>/data/plugins.json` 写 `{"preset":"minimal","overrides":{}}` 并重启隔离后端：`GET /api/plugins` 生效 `packages=["files","shell"]`、`tools=["read","write","edit","ls","glob","grep","shell"]`（2 包 7 工具）、`restart_required=false`。真实任务 `70b6181e`（「用 write 创建 minimal-ok.txt」）：3 步、工具调用仅 `write` + `read`（均 success），`minimal-ok.txt` 10 字节；`/` 菜单技能组显示 `技能能力包已关闭；可在 设置 → 能力 打开`，8 条内置命令照常列出；trace 无 `web_search` / `spawn_subagent` / `load_skill` 调用。恢复 `{"preset":"full","overrides":{}}` 重启：`GET /api/plugins` 生效 6 包 10 工具（`read, write, edit, ls, glob, grep, shell, load_skill, web_search, spawn_subagent`） |
| Anthropic 真机（场景 9 / 收口） | **未运行** | 前置不满足：启动环境无 `ANTHROPIC_API_KEY`，`~/.qianfan/credentials.json` 只有既有三条凭据且 `data/models.json` 无 `protocol=anthropic` 的 Provider 条目；未新建 Anthropic Provider。离线 Anthropic 适配器测试覆盖不变，真机留待有 Key 时补跑 |

## 说明

- 场景 2 / 3 / 4 / 6 / 7 / 8 与场景 9 的 MCP / 联网搜索 / 中途换模型子项、场景 10 的「页面展示与 active 一致」沿用 `docs/manual-verification.md` 结果表 2026-11-09 复跑证据，本轮未重复。
- 真机补跑只说明当前环境与当前 `master` 上上述路径可用；不替代 `docs/manual-verification.md` 发布前整轮 10 场景复跑。
