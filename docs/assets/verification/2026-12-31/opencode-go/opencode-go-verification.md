# OpenCode Go 真机验收证据

- 日期: 2026-12-31
- 仓库基线: `80a842c` (`master`)
- 验收范围: `docs/opencode-go.md` §10 的 9 项
- 结论: 预设、模型发现、保存/取消、Trace 头、新任务 session 隔离通过；模型测试与成功建任务受上游 403 阻塞记 partial；续说同 session 已验证但停止后续跑 / 中途换模型未运行，记 partial；代理边界（可选）未运行。换模型不可绕过：8 个候选模型逐个探测均 403（账号级订阅结束）。

## 方法与隔离

使用当前 `master` 已构建的 `frontend/dist`，启动独立后端实例（真实模型，非 mock）和无头 Edge，通过 CDP 操作真实页面。后端只监听本机端口 8793，工作区为 `<verify_ws>`，数据、产物、Trace、checkpoint 均写入 `<verify_tmp>`。健康检查返回 `status=ok`、`mock_llm=false`、`auth_enabled=false`。

启动环境只检查 `OPENCODE_API_KEY` 是否存在与长度，不打印、不写入文件；实测存在且长度为 51。表单 API 密钥始终留空，Provider 保存后显示 `Key：已设（环境变量）`。凭据文件只比较 SHA-256 与顶层键名，不读取或输出值。

未运行离线 pytest，未修改仓库文件，未提交。验收开始及最后一次验收检查时 HEAD 为 `80a842c`，`git status --short` 为空；最终清理复查时工作区仍为空，但 HEAD 已被外部推进到 `b0fae95`。本次结果对应验收开始时的 `80a842c`。

## 逐项结果

| # | 项目 | 状态 | 实测证据 |
|---|---|---|---|
| 1 | 预设 | pass | 设置 → 添加模型提供商 → 第三方模型供应商 → OpenCode Go 后，页签切到 `自定义模型 API`。DOM 读到 Provider ID `opencode-go`、显示名称 `OpenCode Go`、协议 `openai-compatible`（显示 `OpenAI Chat Completions`）、API 地址 `https://opencode.ai/inference/go/openai/v1`、环境变量名 `OPENCODE_API_KEY`；密钥输入框长度为 0。截图 `shots/01-preset-filled.png`。 |
| 2 | 获取模型 | pass | 密钥留空，点击对话框内的 `获取可用模型`，真实端点返回 8 个候选，UI 显示 `已选 8 / 8`: `deepseek-v4.1-flash`、`glm-5.3`、`glm-5.3-flash`、`mimo-v2.6-flash`、`kimi-k3.1-pro`、`gemini-4-argon`、`hy4`、`qwen4-max`。截图 `shots/02-discovered-candidates.png`。 |
| 3 | 保存与取消零写入 | pass | 先只选模板并关闭对话框：关闭前后 `models.json` SHA-256 都是 `aeea1e2832ed5ee1ecb46acf603aba6e1c04d272c51b60133484efab5fdbea4b`，凭据文件 SHA-256 都是 `f8780e52e07464dbd0c399057ea78a108877d35d524f4a76875a8d27eeefcc6d`，顶层键名不变。随后取消全选、只勾 `deepseek-v4.1-flash` 并创建：设置页出现 Provider `opencode-go` 与模型条目 `deepseek-v4.1-flash`（显示名 `DeepSeek V4.1 Flash 1214`）；临时 `models.json` 新增 Provider `opencode-go` 和模型条目 `46f98a884487`，其 `provider_id=opencode-go`、`model=deepseek-v4.1-flash`。`GET /api/providers` 返回 `key_set=true`、`key_source=env`。凭据文件哈希未变。截图 `shots/03-saved-provider-model.png`。 |
| 4 | 测试模型 | partial | 点击模型条目的真实 `测试` 按钮，UI 得到 HTTP 403 `permission_error`：该 API Key 所属 OpenCode Go 订阅已结束，需要 owner/admin 重新授权付款方式。没有出现 `MissingSessionID`，但测试未通过。截图 `shots/04-test-result.png`。 |
| 5 | 建任务并成功跑一轮 | partial | 通过浏览器 composer 选择 OpenCode Go 条目 `46f98a884487`，发送 `Reply with exactly one word: pong. Do not call any tools.`。任务 `4296ab36f5034811abb5733b0f0ee902` 被创建并真实请求 `https://opencode.ai/inference/go/openai/v1/chat/completions`，模型为 `deepseek-v4.1-flash`；上游同样返回 403，任务终态为 `FAILED`，没有助手回答，因此未达到成功验收。截图 `shots/05-task-composer-opencode.png`、`shots/06-opencode-task-result.png`。 |
| 6 | Trace 头 | pass | 任务 `4296ab36f5034811abb5733b0f0ee902` 的 Trace 中，完成态 `llm_call` 为 `4c5982512630452a8bf692fed0c1551d`，`user-agent=qianfan/0.1.0`，`x-opencode-session=4296ab36f5034811abb5733b0f0ee902`；请求头中 `authorization` 与 `x-api-key` 均不存在。Trace 页 `模型` 筛选可展开该调用，请求 JSON 显示相同头。截图 `shots/07-trace-model-headers.png`；结构化摘要 `trace-summary-4296ab36f5034811abb5733b0f0ee902.json`。 |
| 7 | 续说同 session | partial | 对任务 `4296ab36f5034811abb5733b0f0ee902` 调 `POST /api/tasks/{id}/messages` 续发 `Reply with exactly one word: again. Do not call any tools.`，服务端返回 200 并进入第 2 轮。第二次完成态 `llm_call` 为 `86fd41201d0c4144acbf7369f16d6f26`，`x-opencode-session` 仍为 `4296ab36f5034811abb5733b0f0ee902`。两次调用均因同一上游 403 失败，故只确认续说后 session 头稳定；停止后续跑、中途换模型未运行（上游 403 阻塞，且该头只对 opencode 主机发送），按清单全部子句口径记 partial |
| 8 | 新任务新 id | pass | 新建任务 `517f49b69b6c4886b9d0c90063133aed`，仍选 OpenCode Go 的 `deepseek-v4.1-flash`。其完成态 `llm_call` 为 `52dda877d84c4a4db56a98bb906040d2`，`x-opencode-session=517f49b69b6c4886b9d0c90063133aed`，与旧任务 `4296ab36f5034811abb5733b0f0ee902` 不同。该调用同样被上游 403 拒绝，但新任务 session 隔离断言通过。截图 `shots/08-second-task-result.png`；摘要 `trace-summary-517f49b69b6c4886b9d0c90063133aed.json`。 |
| 9 | 代理边界（可选） | not_run | 按验收说明跳过；未搭建网关，未验证转发头保留。 |

## 阻塞与未覆盖项

上游返回的核心错误为 `403 permission_error`，原因是 OpenCode Go 订阅结束且付款方式需要重新授权。因此模型测试成功、任务助手回答、停止后续跑和途中换模型后的成功调用未完成。没有把 403 当成应用层回归，也没有用 mock 或离线测试替代真机结果。

## 后续探测（2026-12-31，同账号）

对 OpenCode Go 端点 `https://opencode.ai/inference/go/openai/v1/chat/completions` 用同一 `OPENCODE_API_KEY` 逐个探测发现列表里的 8 个模型（`deepseek-v4.1-flash`、`glm-5.3`、`glm-5.3-flash`、`mimo-v2.6-flash`、`kimi-k3.1-pro`、`gemini-4-argon`、`hy4`、`qwen4-max`），每个发一次最小 chat completion：**8/8 均返回 HTTP 403 `permission_error`**（订阅已结束，账号级），换模型不能绕过；需重新授权付款方式或换其他供应商。其他已配置供应商的等价成功路径（模型测试、建任务成功、续说、停止后续跑、中途换模型）见同目录 [`../phase2-real-model-verification.md`](../phase2-real-model-verification.md) 与 [`../phase2-other-provider-verification.md`](../phase2-other-provider-verification.md)（后者为本轮「换一个用」补跑，不冒充 OpenCode Go 的结果）。

## 证据文件（已随仓库提交的部分）

- 本文件: `opencode-go-verification.md`
- 结构化结果: `opencode-go-results.json`
- 截图: `shots/01-preset-filled.png` 至 `shots/08-second-task-result.png`
- 原始页面输出（`evidence-*.txt`）、`steps-*.json`、`providers-after-save.json`、`task-*.json`、`trace-summary-*.json` 留在验收临时目录，含本机绝对路径，未随仓库提交；关键值已摘录在上表与 `opencode-go-results.json`。

所有路径均相对于 `<verify_tmp>`；本文不包含 API Key。
