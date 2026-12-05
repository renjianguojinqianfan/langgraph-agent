# #377 / 362b 上下文预算 override 手测记录（2026-12-05）

实施分支 `feat/377-context-budget`；隔离运行：`start.py --backend-only --mock --port 8123`，`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` 均指向仓库外临时根；Mock LLM 脚本先写入 `probe*.txt` 再给最终回答。浏览器为 OpenCode 内置浏览器。

## 通过

- **默认来源**：无 `runtime.json` override、未设置 `CONTEXT_TOKEN_BUDGET` 时，GET 返回 `context_token_budget=32000`、`context_token_budget_override=null`、`context_token_budget_source=default`；设置页预算输入框为空，显示「生效 32000（默认）」；保存 `max_steps` 后仍为空、source 仍 default。证据：[截图](377-runtime-default-settings.jpeg)。
- **环境变量来源**：以 `CONTEXT_TOKEN_BUDGET=64000` 重启后，GET 返回生效 64000、override null、source env；设置页输入框为空，显示「生效 64000（环境变量）」，未预填 64000。
- **只保存 max_steps 不写 override**：env 生效时把 `max_steps` 从 15 改成 16 保存，GET 仍为生效 64000 / override null / source env；文件写为 `{"schema_version": 2, "max_steps": 16, "context_token_budget_override": null}`。
- **文件 override**：输入 80000 保存后，输入框显示 80000，显示「生效 80000（文件）」；文件为 `{"schema_version": 2, "max_steps": 16, "context_token_budget_override": 80000}`。
- **清除 override**：清空输入并保存后，输入框为空，显示「生效 64000（环境变量）」；文件 override 变为 null（无 env 的重启下显示「生效 32000（默认）」）。
- **重启保留**：把 override 保存为 1 后重启后台（不带 `CONTEXT_TOKEN_BUDGET`），GET 返回生效 1 / override 1 / source file；设置页输入框显示 1，显示「生效 1（文件）」。
- **非法值**：预算输入 0 时 `aria-invalid=true`、出现 `role=alert` 文案「上下文预算必须 >= 1，或留空。」、保存禁用；清空后恢复。
- **压缩标记**：预算 override=1 的任务产生 `context_compressed` 后，主转录显示「上下文已压缩：… · 预算 1 · 压缩后估算 376 tokens，策略 truncate」，不含「剩余」；旧事件无 budget 的回退由 `lib/markers.test.ts` 覆盖。证据：[截图](377-compress-marker.jpeg)。
- **事件字段**：上述任务的 SSE/trace 事件 `budget=1`、`budget_source=file`；pytest 另覆盖 file/env/default 三种来源。
- **API 状态码**：pytest 覆盖两字段都省略 422、`max_steps:null` 422、`max_steps=0` 422、override=0 → 400、类型错 422、写盘失败 500 且旧文件不变。

## 未在浏览器运行（机械测试覆盖）

- v1 文件读取不写 / 字节与 mtime 不变：`test_v1_file_loads_without_being_rewritten`、`test_api_get_reads_v1_without_rewriting_it`。
- 同一轮冻结、下一轮重算、子代理继承父轮预算与子代理压缩事件：`test_context_budget_freezes_at_round_start`、`test_subagent_inherits_the_parent_round_context_budget`、`test_subagent_compression_event_uses_the_parent_round_budget`。
- 键盘 Tab 顺序与读屏器播报：只验证了 label / `aria-invalid` / `role=alert` / 保存禁用，未运行真实读屏器。
