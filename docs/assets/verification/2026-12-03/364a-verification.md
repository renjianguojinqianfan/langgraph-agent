# #364a 合并后浏览器手测与真实模型验证（2026-12-03）

- 票 / PR：[#364](https://github.com/renjianguojinqianfan/langgraph-agent/issues/364) / [#366](https://github.com/renjianguojinqianfan/langgraph-agent/pull/366)
- 被验代码：merge commit `7f1eb0f`（本地 `master` 由 `14e47cd` fast-forward；`origin/master` 同点）
- 运行面：主仓 `<repo-root>`；`frontend/dist` 由合并后源码重新构建
- 启动方式：`backend.cli main(['serve'])`（qianfan 启动 / 单后台锁守卫），未手工 `uvicorn`
- 状态隔离：`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` 全部指向临时隔离目录
- 预算路径：仓库支持的 `USE_MOCK_LLM=true` + `MOCK_LLM_SCRIPT_PATH` + `MAX_STEPS`；**mock 不当真实模型**
- 结构化结果：[`364a-results.json`](364a-results.json)；任务导出见同目录 `task-<task_id>.json`

## 手测逐项

| # | 检查项 | 任务 | 结果 | 证据 |
|---|---|---|---|---|
| 1 | `step_budget` 当前轮显示「未完成」、上限与「继续」，不再显示「已完成」；系统收尾不重复 | `bae296ef8ed448728b17877f4301fb47`（mock，limit 3） | **通过**：轮头「未完成」；`role=status` 名称「本轮未完成」；收尾文本只出现 1 次；按钮「继续」 | [step-budget](364a-step-budget.jpeg) |
| 2 | 刷新 / 重新选中仍停着的任务，未完成块仍在 | 同上 | **通过**：刷新后重选，块与「继续」仍在；收尾仍只 1 次 | [reload-reselect](364a-reload-reselect.jpeg) |
| 3 | 「继续」只发一次 resume、开新一轮、不自动重跑、历史轮不反推 | 同上；历史轮用 `d282e869c5684bb68fdab9a945ffca40` | **通过**：Network 只有 1 次 `POST /resume`；步骤 3 → 6（新增 4/5/6，不重跑 1–3）；续跑后 `stop_reason=round_end`、未完成块消失、收尾保留为 assistant 文本；续说后旧轮「已完成」且无结构化块 | [after-resume](364a-after-resume.jpeg) / [history-round](364a-history-round.jpeg) |
| 4 | 用户主动停止无专用通知 | `143e06be23e744dea7841947017a531e`（mock） | **通过**：`stop_reason=user_stop`；无未完成块 / 继续按钮；稳定后轮头「已完成」，`final_answer` 为空 | [user-stop](364a-user-stop.jpeg) |
| 5 | 正常轮末仍是「已完成」，回答原样显示 | `3381e9acf34d47ab8b762cfa2774524a`（mock） | **通过**：`stop_reason=round_end`；回答显示 1 次；无系统收尾 | [round-end](364a-round-end.jpeg) |
| 6 | 旧任务无 `stop_reason` / 无 `final_answer` 回退 | `364a0000000000000000000000000001` / `...0002`（合成旧记录，真实后端加载） | **通过**：末步 `done` → 「已停下」；末步 `failed` → 「处理失败」；均无未完成块 / 继续 | [legacy-done](364a-legacy-done.jpeg) / [legacy-failed](364a-legacy-failed.jpeg) |
| 7 | resume 409 可读、不自动重试、任务与停因不变 | `7939576101874e5bac9dca7a8f35f309`（mock，删掉隔离 checkpoint 后重启） | **通过**：可见 `role=alert` 的 "no checkpoint found…"；只有 1 次 resume 请求；仍 `INTERRUPTED`、`stop_reason=step_budget` | [resume-409](364a-resume-409.jpeg) |
| 8 | 键盘 / 读屏：继续可达、有名称、焦点可见、不抢焦点 | `bae296ef8ed448728b17877f4301fb47` | **通过**：Tab 6 步到达「继续」；原生 button、可访问名「继续」；`:focus-visible` 2px 实线环；42×28；加载时焦点在 BODY，未被通知抢走 | [keyboard-focus](364a-keyboard-focus.jpeg) |

## 真实模型

| 场景 | 任务 / 模型 | 结果 | 证据 |
|---|---|---|---|
| `step_budget` + 继续 | `6a2c8a28c8d34834b9ea2e43452b87c3`；profile `default`，`deepseek-v4.1-flash`，limit 1，Key 来源 env | **通过（预算与继续入口）**：真实 `write:success` 后 1 步上限截停；系统收尾 +「继续」；点击后仅 1 次 resume，新轮从 checkpoint 继续并再次因 limit 1 截停（真实 `read:success`） | [real-step-budget](364a-real-step-budget.jpeg) / [real-after-continue](364a-real-after-continue.jpeg) |
| 正常轮末 | `88d57c7e50af4fe085ab2af76901026d`；同上模型，limit 1，0 次工具 | **通过**：真实回答保留；轮头「已完成」；无未完成块 | [real-round-end](364a-real-round-end.jpeg) |

真实模型未覆盖：`user_stop`（该项只用 mock 验证）；MCP（本次外部解释器桥缺少 `pywintypes`，MCP 工具未挂载；#364a 不使用 MCP）。

## 已知限制与说明

- **latest-only**：resume / send_message 会清空 `Task.stop_reason`；旧 UI 轮只保留 assistant 收尾文本，不反推结构化原因。mock resume 仍属同一对话轮，因此其 `TurnProcess` 会把两段执行合并显示（3 → 6 步），不表示重跑。
- **用户停止的短暂过渡**：停止一个正在阻塞的 shell 时，任务头先变「已停下」，轮过程行在工具返回 / 刷新前仍可能显示「执行中」；这是既有 stop 行为，不是 #364a 的新面孔。
- 409 用「删掉隔离 checkpoint」触发，未覆盖「工作区失效」分支。
- 任务导出 JSON 由现有 `scripts/export_task_evidence.py` 生成，其字段白名单尚未包含 `stop_reason`；每个场景的 `stop_reason` / `limit` 以 `364a-results.json` 与同轮 API / trace 记录为准。
- 本目录只放验证证据；未修改功能代码，未开始 #364b。
