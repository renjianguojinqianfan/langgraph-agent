# 换其他供应商的等价成功路径（2026-12-31，OpenCode Go 403 后补跑）

- 被验代码：本地 `master` `b0fae95`（本轮只改文档与临时/本地数据，无源码改动）。结构化结果：[`phase2-other-provider-results.json`](phase2-other-provider-results.json)。
- **缘由**：`docs/opencode-go.md` §10 真机验收时上游返回 `403 permission_error`（OpenCode Go 订阅结束，账号级；端点返回的 8 个模型逐个探测均 403，见 [`opencode-go/opencode-go-verification.md`](opencode-go/opencode-go-verification.md)）。按「换一个用」的要求，改用其他已配置供应商补跑被 403 阻塞的成功路径：模型测试通过、建任务成功跑一轮、续说、中途换模型、停止后续跑。**这些结果不冒充 OpenCode Go §10 的通过**；§10 的 #4 / #5 / #7 仍按 partial 记。
- **环境**：隔离后端 `start.py --backend-only --port 8792`（真实模型，`mock_llm=false`），`DATA_DIR` 等指向 `<verify_tmp>`（`models.json` 从仓库本地态复制）；临时配置 Edge 159 `--headless=new` + CDP；不占用户前台。真实模型调用，非 MockLLM。

## 供应商探测（最小 chat completion，不发 Key 到文件）

| Provider 条目（本地 `data/models.json`） | 配置的模型 | 探测结果 |
|---|---|---|
| `deepseek`（`deepseek-flash`，默认） | `deepseek-flash` | HTTP 200，可作主用 |
| `step`（`step_plan` 地址） | 原配 `step-5-preview` | HTTP 404 `model_invalid`（该模型不在端点目录）；端点 `/models` 实际提供 `step-5`、`step-3.7-flash`、`deepseek-v4.1-flash` 等；用同一 `STEP_API_KEY` 探测 `step-5` → HTTP 200 `pong`，`step-3.7-flash` → HTTP 200 `pong` |
| `Xiaomi MiMo`（`xiaomi-mimo`） | `mimo-v2.6-flash` | HTTP 401 `invalid_key`（当前 `MIMO_API_KEY` 被拒），本轮不可用 |

设置页点「测试」的结果与探测一致（截图 [`other-provider-deepseek-test.png`](other-provider-deepseek-test.png) 及后续截图）：`deepseek` 条目 → `role=status` 显示 **连接正常**（无 `MissingSessionID`）；`step` 条目（`step-5-preview`）→ `role=alert` 404 `model_invalid`；`Xiaomi MiMo` 条目 → `role=alert` 401 `invalid_key`。

## 浏览器成功路径（deepseek 主用 + step `step-5` 作切换目标）

| 项 | 状态 | 观测证据 |
|---|---|---|
| 测试模型 | **通过（deepseek）** | 设置 → `deepseek` 模型条目「测试」→ `role=status` `连接正常`；截图 [`other-provider-deepseek-test.png`](other-provider-deepseek-test.png) |
| 建任务成功跑一轮 | **通过** | 新任务（默认 deepseek 条目 `33568d4bd39f`）发送 `Reply with exactly one word: pong. Do not call any tools.` → 任务 `f6f73d0f`：1 步、`assistant=pong`、`INTERRUPTED/round_end`；页面显示 `pong` / `已完成` |
| 续说同一任务 | **通过** | 同任务 `f6f73d0f` 续发 `Reply with exactly one word: again. Do not call any tools.` → 第 2 轮 `assistant=again`；`conversation` 4 条（2 轮），任务 id 不变、未新建任务 |
| 中途换模型 | **通过** | 在已停任务 `f6f73d0f` 的 Composer 模型下拉选「目录外模型…」→ Provider `step` + 模型 ID `step-5` →「使用」：状态 `已切换`，下拉显示 `step-5`，`<verify_tmp>/data/models.json` 自动新增条目 `9ca9cda80b72`（provider `step` / model `step-5`）；发送 `Reply with exactly one word: switched. Do not call any tools.` → 回答 `switched`；任务 `model` 由 `33568d4bd39f` 变为 `9ca9cda80b72`，trace `llm_call`：step 1–2 `model=deepseek-flash`、step 3 `model=step-5`。截图 [`other-provider-switch.png`](other-provider-switch.png) |
| 停止后续跑 | **通过** | 新任务（deepseek）发送「调用一次 shell 运行 `Start-Sleep -Seconds 30` 然后回答 done」→ 运行中（工具 `shell` 进行中、页面有「停止」按钮）点「停止」→ 任务 `20a21a9b`：`INTERRUPTED`，首轮 `stop_reason=user_stop`，`tool_result status=failed, error=command stopped: task stop requested`；续发「继续，直接回答 done 即可。」→ trace `task_resumed` → step 2 → `assistant=done`，`round_end`，同一任务 id。截图 [`other-provider-stop-continue.png`](other-provider-stop-continue.png) |

## 本地配置变更（非仓库跟踪）

- 仓库本地态 `data/models.json`（gitignored）：`step` Provider 的模型条目 `06852ac4b962` 的 `model` 由 `step-5-preview` 改为 `step-5`（探测与浏览器切换均证明可用），备份 `data/models.json.bak-20261231-step5`；默认条目仍为 `deepseek`（`33568d4bd39f`）。`Xiaomi MiMo` 的 Key 401 未动，需要时在设置页重填或换 `MIMO_API_KEY`。
- 隔离实例里通过 Composer「目录外模型…」加入的 `step-5` 条目只写入 `<verify_tmp>/data/models.json`；上面的本地修改是另做的等价修复。

## 与 OpenCode Go §10 的关系

- 本文件证明：换其他供应商后，模型测试、建任务成功、续说、中途换模型、停止后续跑这些**应用侧成功路径**可用。
- 它不能替代 §10 中 OpenCode Go 特有的断言（`x-opencode-session` 只对 opencode 主机发送；OpenCode Go 订阅恢复后仍需重跑 #4 / #5 / #7 全量）。
