# #378 / 362c 200k 真机验证（2026-12-05）

环境：隔离 `DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` / `CHANGES_DIR`，
`start.py --backend-only --port 8011`，网页由本机 Chrome + agent-browser 驱动；验证后服务与浏览器会话均已停止。
模型条目：`real-200k` / `deepseek-flash`，Provider 通过 `DEEPSEEK_API_KEY` 环境变量取 Key（未打印、未截图、未入库），
声明 `context_window=200000`。

## 结果

- 设置页：默认模型窗口 `200000`，预算输入框留空，显示 **生效 160000（模型窗口）**；
  `GET /api/runtime-settings` 返回 `context_token_budget=160000`、`context_token_budget_override=null`、
  `context_token_budget_source=model`、`context_window=200000`。
- 任务：`43baea8cb6ef42869e5d6a78b9ba2297`（`real-200k` / `deepseek-flash`），4 步，正常轮末停下。
- 首次压缩：step **3**，`budget=160000`、`budget_source=model`、`context_window=200000`、
  `context_tokens=899`（压缩后估算）、`dropped=1`、`band_evicted=9`、`converged=true`、`strategy=truncate`。
- 压缩前证据：step 2 的 `read` 返回 741,599 字符；按 362c 校准估算器约 **185,400 tokens**，
  超过 160000 自动预算，也远高于旧 32000，说明首次压缩由 160000 触发而不是 32k。
- Provider usage（`llm_call` trace）：step 1–4 的 `prompt_tokens` 分别为 5030 / 7705 / 7112 / 7628，
  最大 7705 < 200000；call_id 与完整数值见 [378-real-200k.json](378-real-200k.json)。
- 压缩标记：页面显示 **「预算 160000（模型窗口） · 压缩后估算 899 tokens」**，来源与 budget 一致。
- 高 override：设置 `context_token_budget_override=500000` 后保存成功，
  显示「生效 500000（文件）」与 **「可能超过安全预算」**，值未被 clamp；验证后已清回 `null`。
- 旧事件回退：无 `budget` 的旧事件只显示压缩后估算，由 `frontend/src/lib/markers.test.ts` 覆盖。

## 证据

- [设置页：模型窗口 200000 + 生效 160000（模型窗口）](378-settings-model-window.png)
- [压缩标记：预算 160000（模型窗口） · 压缩后估算 899 tokens](378-compress-marker.png)
- [高 override 警告：500000 / 文件 / 可能超过安全预算](378-high-override-warning.png)
- [脱敏结果 JSON](378-real-200k.json)

## 边界

- 本验证只声明 `context_window >= 200000` 的模型自动预算为 160000、不再固定 32k；
  **不承诺 200k 真实 token**。严格 provider 计量仍按 spec D11 延期。
- `status=INTERRUPTED` 是正常轮末停下（`stop_reason=round_end`），不是失败。
- 大文件 `read` 在压缩时被换成便签并收敛到 899 tokens；这是现有压缩策略行为，本片未改变策略默认值。
