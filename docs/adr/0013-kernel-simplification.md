---
status: accepted
amends: ["0009", "0010", "0012"]
amended_by: []
---

# 内核简化：兼容断代、共享后台、双 Shell 与调用观测

> 2026-11-18 拍板（spec #326，S0–S12 已合并交付，PR #340 / #349）。本文记四项裁定；现役字段与接口以代码、`AGENTS.md` 与 `docs/architecture.md` 为准。

## 背景

此前结构按「可能有外部用户、需兼容历史」搭建，导致新旧两套数据合同并存、REPL 自建运行时与 Web 互斥、Windows 只走 Bash、模型请求响应不可追溯。当前唯一用户要的是可读、可维护的内核，故做四项断代式简化。

## 决策 1：兼容断代

**当前格式是唯一可接受合同**：旧模型配置、旧任务记录、旧 checkpoint、旧接口明确拒绝且**不改原文件**；不新增迁移程序、兼容别名或双写链。

- 拒绝面：`models.json` v1、扁平 `/api/models` 旧 CRUD；任务记录中的 `COMPLETED`、旧 workspace 回填与读取回填；旧格式 checkpoint（不做旧图迁移）；`data/plugins.json` 旧包 id（如 `bash`）。
- 保留的运行时机制：同步落盘、有限恢复读取重试、损坏处理、停止信号、孤儿对账与启动收尾——这些是现役恢复保障，不是兼容回填。
- **新建任务允许省略目录**（由发起入口 cwd 决定），这是新建默认值而非旧记录回填。
- 拒绝须可读（说明文件、期望与修法），不静默转换或清空。**断代不授权删除真实本地数据或凭据**；本机旧数据是否重置须单独获准。
- **重开条件**：出现真实外部用户兼容要求，或旧格式携带无法恢复的数据——另起 ADR。

## 决策 2：共享后台 + 终端薄客户端

**一个独立服务进程持有运行时与单例锁，客户端只通过现有 REST/SSE 访问同一任务。**

- 后台生命周期归服务：客户端退出或断开**只断连**，运行中任务继续；停止当前任务（`/stop`）与停止后台（`qianfan stop`）是两个操作。`qianfan` 确保服务（复用或 detach 启动），`serve` 前台入口，`start.py` 开发入口不被日常客户端接管。
- `status` 读锁文件 + `/health`；`stop` 调 `POST /api/server/stop` 携带锁文件 `instance`，服务端校验认证与 instance 匹配，**绝不按任意 PID 杀进程**。
- 优雅停止顺序：拒绝新运行 → 停任务并解除可取消阻塞 I/O（命令进程、MCP）→ 等 worker → 记录落盘 → 关剩余资源 → 释放锁；超时如实报未完成（非 0），不把「收到关闭请求」写成「已停止」。
- 终端只走 REST/SSE，不直接访问 `TaskManager` / `Persistence` / `EventBus`，不建复杂 TUI；从目录 B 发起的任务归 B。并发续说由后台准入裁决；`resume` 仅 `INTERRUPTED`，续说允许 `INTERRUPTED` / `FAILED`。
- 断线/认证过期/不可达有明确反馈；重连先同步权威任务快照，**不自动重发**创建/续说等可能已成功的修改请求；认证材料不进 URL、命令行输出或日志。
- **重开条件**：需要多后台并行、远程访问/多用户或终端专用协议——另起 ADR。

## 决策 3：Windows 默认 PowerShell 7，Git Bash 显式选择

**一个命令工具 `shell`，不再有 `bash` 工具名或别名**（参数细节见 `backend/core/tools/shell.py`）。

- 参数 `command`（必填）、`shell`（可选 `pwsh` | `bash`）、`timeout`（可选）；工具名与能力包 id 均为 `shell`。
- Windows 默认 `pwsh` 7，显式 `shell="bash"` 走 Git Bash；POSIX 只有 `bash`。缺少指定 Shell 给可读错误；**不静默退到 Windows PowerShell 5.1，不在执行失败后换 Shell 重跑**；如实返回退出码与实际 Shell。
- 保留共同执行保障：工作目录、环境变量白名单、输出截断、超时、停止绑定、Windows Job/进程树与后台清理；两种 Shell 都不是沙箱。
- PowerShell 启动禁用户 profile、避免交互提示、显式 UTF-8；不复制 `ExecutionPolicy Bypass` 或绕过安全策略（cmdlet 错误与 `$LASTEXITCODE` 行为由测试矩阵覆盖）。
- `shell` 对子代理 `execute` 档结构性不可达，计划模式不可借此绕过只读面；策略规则目标名同步为 `shell`。
- **重开条件**：需要第三种 Shell、Shell 沙箱或跨 Shell 兼容层——另起 ADR。

## 决策 4：模型调用并入现有任务 trace

**扩展现有 `TraceRecorder` / 任务 trace JSONL，不新建平行存储**（字段结构见 `backend/core/llm/trace.py`）。

- 覆盖主任务、子代理与压缩摘要调用（模型连通性测试无任务归属，保持独立结果）。逻辑调用用 `call_id`，HTTP 尝试用 `attempt`；在实际 transport request/response hook 层捕获 SDK 合并后的请求与每次内部尝试，无 HTTP 的 Mock 明确标 `protocol=mock` 不伪造网络尝试。
- 每个 attempt 先写 `pending=true` 的 `aborted` 占位、结束写最终记录（读取以最后一条为准），进程被杀时占位即中断证据，**不补造响应**。模型调用以 log-only `llm_call` 写同一任务 trace 文件、共用句柄与生命周期；SSE 只广播轻量摘要与 `(task_id, call_id)` 读取指针，不广播全量请求/响应。
- 脱敏只作用于 trace 记录副本（Key、认证头、敏感 URL 参数不落盘；大请求超上限截断并标 `truncated`），**绝不改变发给模型的真实请求**；`usage` 只取实际返回、未知即 `null` 不估算。
- 读取复用现有 `/trace` 接口与增量过滤参数（见 `backend/api/routes.py`），不新增平行 call-record 端点。记录失败不拖垮模型任务但要记缺失/告警；任务删除后晚到写入不重建文件。
- **重开条件**：需要 token 级流式 delta 记录、云端追踪或独立 call-record 存储——另起 ADR。

## 被否的选项（核心理由）

- **静默迁移/兼容链**：无外部用户偿还成本，且两套解释源正是要消除的根因。
- **REPL 自建 runtime 或 daemon 线程持锁**：让「退出客户端」变成「停服务」。
- **Shell 失败后回退 PS5.1**：静默降级使退出码与脚本语义不可信。
- **平行调用记录库 / SSE 全量广播 / 改真实请求复用脱敏副本**：分别制造双份事实、扩大密钥暴露面或让观测污染模型输入。
