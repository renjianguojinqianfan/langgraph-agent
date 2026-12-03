# #364b 合并后浏览器手测与真实模型验证（2026-12-03）

- 票 / 代码 PR：[#364](https://github.com/renjianguojinqianfan/langgraph-agent/issues/364) / [#369](https://github.com/renjianguojinqianfan/langgraph-agent/pull/369)
- 被验代码：merge commit `26036cb`（本地 `master` 已 fast-forward 到 `origin/master`）
- 运行面：主仓 + 合并后重建的 `frontend/dist`；default 来源用无 `.env` 的实施 worktree `ecb1015`（tree 等于 `26036cb`）
- 启动：`backend.cli main(['serve'])`（qianfan 启动 / 锁守卫）；`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` 全部隔离
- 预算路径：仓库支持的 `USE_MOCK_LLM=true` + `MOCK_LLM_SCRIPT_PATH` + `MAX_STEPS`；**mock 不冒充真实模型**
- 结构化结果：[`364b-results.json`](364b-results.json)；任务导出见同目录 `364b-task-<id>.json`

## 手测逐项

| # | 检查项 | 结果 | 证据 |
|---|---|---|---|
| 1 | 来源 default / env / file；文件 > env | **通过**：default 15/默认值且不建空文件；env 15/环境变量；保存 9 后 file；重启仍 9/file，覆盖 env 15 | [default](364b-source-default.jpeg) / [env+非法值](364b-source-env-invalid.jpeg) / [file](364b-source-file.jpeg) / [restart](364b-restart-file.jpeg) |
| 2 | 非法值可读、不发 PUT、不写文件；大正整数可保存、无无限模式 | **通过**：空/0/−1/1.5/非数字均 `aria-invalid` 且保存禁用，0 次 PUT；API 0/−1/1.5/字符串/缺失字段均 422 且文件 hash 不变；100000 可保存 | [结果 JSON](364b-results.json) |
| 3 | 保存成功 / 失败 / 重试；一次点击一次 PUT | **通过**：成功提示“下一轮生效”；独占句柄诱发真实 500，旧生效值 8、草稿 9、按钮可重试；释放后重试成功 9 | 日志/结果 JSON |
| 4 | 编辑中刷新 / 迟到 GET 不覆盖草稿；保存成功采用服务端快照 | **通过**：延迟 4.5s 的 GET 返回后草稿仍 20（生效值 7）；保存 20 后 input/生效值/来源同步为 20/file | 结果 JSON |
| 5 | 下一轮生效；运行中父轮不变 | **通过**：父轮 3 步上限运行中保存 1，收尾仍“3 步”、`task_interrupted.limit=3`；点继续 1 次 resume，下一轮收尾“1 步”、`limit=1` | [freeze-parent](364b-freeze-parent-3.jpeg) / [next-round](364b-next-round-1.jpeg) |
| 6 | 同轮后派子代理仍用父轮冻结值；下一轮才新值 | **通过**：父轮冻结 3、运行中保存 1，子代理 `freeze-sub` 摘要仍“本轮已达到 3 步上限”，3 个产物；事件 limit 3 | [subagent](364b-subagent-freeze.jpeg) |
| 7 | 重启保留 | **通过**：保存 9 后重启，API/页面仍 9/file；运行中任务硬中断对账未在本轮单独触发 | [restart](364b-restart-file.jpeg) |
| 8 | 坏 runtime.json 启动 fail-fast、日志可读、不静默改写 | **通过**：坏 JSON / 缺 `schema_version` / `max_steps=0` 三种均 exit 3、文件 hash 不变；日志含路径与修法；改回合法 v1 后可启动 | [startup log](364b-bad-runtime-startup.txt) / [结果 JSON](364b-results.json) |
| 9 | 键盘 / aria | **通过**：输入框有 label；dirty 时 Tab 到「保存」、Shift+Tab 回输入；非法值 `aria-invalid=true` + `role=alert`，不抢焦点；成功 `role=status`；焦点环 2px；输入 112×32、保存 40×28；来源为文本而非仅颜色 | 结果 JSON |
| 10 | #364a 正常轮末 / 用户停止 / 继续不回归 | **通过**：正常轮末「已完成」；`user_stop` 无专用未完成块；继续 1 次 resume、下一轮新上限 | [round-end](364b-round-end.jpeg) / [user-stop](364b-user-stop.jpeg) |

## 真实模型

| 场景 | 任务 / 模型 | 结果 |
|---|---|---|
| 设置页调小 → 真实 `step_budget` → 调大/继续 | `58fab20b5491407f9a6c475e15908cac`；`default`，`deepseek-v4.1-flash`，Key 来源 env | **通过**：limit 1 时真实 `write:success` 后截停；设置页调到 4 后点一次继续，下一轮用 2 步完成、`round_end`；`runtime.json` 为 4 | [real-step-budget](364b-real-step-budget.jpeg) / [real-after-continue](364b-real-after-continue.jpeg) |

真实模型 **user_stop 未运行**；该项仅 mock 覆盖。

## 限制与已知问题

- `latest-only` 与既有 stop 过渡行为不变：用户停止阻塞 shell 时，任务头先变「已停下」，轮过程行在工具返回 / 刷新前可能短暂显示「执行中」。
- 保存失败由独占文件句柄诱发（真实 500），不是磁盘满。
- 子代理下一轮派发未再单独触发；同轮冻结与下一轮父轮新值已验。
- 保存失败文案有重复前缀：「保存失败：保存失败：…」；功能与重试正常，未在验收分支修改，记录待后续处理。
- `export_task_evidence.py` 的字段白名单不含 `stop_reason`；场景级停因 / limit 以 `364b-results.json` 与 trace 为准。
- 本文件只记录验收结果，不勾选 `docs/frontend-design.md` 的 #364b 清单；交付状态对账留后续步骤。
