# AGENTS.md - langgraph-agent

> 项目级 agent 手册：短入口 + 安全边界不变量 + 任务路由 + 验证入口。
> 不重复全局 `~/.agents/AGENTS.md` 的工作循环纪律；事实与细节按指针找权威源。

## 项目定位与适用范围

基于 **LangGraph 1.2.x（StateGraph）** 的自主任务 Agent 平台：自然语言任务 → **一条 loop、计划 / 执行两模式** → 工具调用 → SSE 实时可视化。能力见 [`README.md`](README.md)，日常操作见 [`docs/usage.md`](docs/usage.md)，决策理由见 [`docs/adr/`](docs/adr/) 与 [`docs/agents/domain.md`](docs/agents/domain.md) 文首状态总表。

- 转向决策见 [ADR 0008](docs/adr/0008-single-loop-plan-build-modes.md)；最简 agent 见 [ADR 0009](docs/adr/0009-minimal-agent-chapter.md)；启动目录 / 共享后台 / 模型配置见 [ADR 0010](docs/adr/0010-launch-dir-workspace-and-model-profiles.md)；能力包与预设见 [ADR 0012](docs/adr/0012-plugin-packages-and-presets.md)。
- 本文件面向外部开发 agent。**产品运行时两层注入**只读 home 层 `~/.agents/AGENTS.md` → 任务目录 `AGENTS.md`（`Task.workspace`）；盘根 / 中间层 / 子目录不读，`docs/` 不进注入。实现：`backend/core/agent/inject.py` 与 `backend/core/runtime_context.py`。

## 跨任务安全边界（不变量）

| 触发词 | 核心结论与权威指针 |
|---|---|
| 危险动作拦截 | 设置规则表 + `agent` 中一个钩子：命中即不执行，把 `{block, reason}` 回给模型；**不弹框、不进图重入、不改参数、不 terminate，默认空表不拦**。见 `backend/core/agent/policy.py`、`nodes.py::_handle_tool_calls` 与 [`docs/security.md`](docs/security.md) §5。 |
| 计划 / 执行两模式 | 一个任务 = 同一 `thread_id` 的多轮对话；一条 loop 一个 `agent` 节点；默认执行、显式切计划且开关黏性。计划 = 任务目录 `.qianfan/plans/<task_id>.md`，唯一来源。权威见 `graph.py`、`nodes.py`、`plan_file.py`、`task_manager.py` 与 [ADR 0008](docs/adr/0008-single-loop-plan-build-modes.md)。 |
| 工具挂载与失败回传 | 工具面按能力包 / 预设装配，保存态 `data/plugins.json` 重启生效；关包即不装配。工具每次调用只执行一次，失败原样回模型；无自动重试 / 熔断。见 `capability_packages.py`、`plugins_store.py`、`task_manager.py` 与 [ADR 0012](docs/adr/0012-plugin-packages-and-presets.md)。 |
| 密钥 | Key 只存仓库外 `~/.qianfan/credentials.json` 或环境变量；`.env` 的 `llm_api_key` 留空；不进仓库、日志、trace、SSE，不打印明文。见 `model_store.py`、`.env.example` 与 [`docs/security.md`](docs/security.md) §2。 |
| 质量门禁 | `ruff check backend scripts start.py` 与 `mypy` 必须 0 错；类型错误用真实签名修复，不留 `type: ignore` / override。规则与取舍见 `pyproject.toml`，改配置前先读。 |
| 测试隔离 | 离线测试不受本地 `.env` 影响；隔离靠 [`backend/tests/conftest.py`](backend/tests/conftest.py)（代码即权威）。**跑离线套件时不要同时开后台服务**。 |
| 依赖面 | 新依赖说明理由；抬版走独立 chore + 人工评估（含 Dependabot）；运行期依赖以 [`requirements.txt`](requirements.txt) 为源，注释保持 ASCII。 |
| 真实模型验证 | 发布前 / 换供应商按 [`docs/manual-verification.md`](docs/manual-verification.md) 启服务、网页端手跑；CI 不跑真模型，README 不记跑过的时间与模型。 |
| 提交边界 | 副作用可逆或事先说明；提交只含本次意图内源码与文档；`.env` / `data/` / `frontend/dist` 是本地态；`push --force` 类默认拒绝。 |
| 发布与合并 | 功能 / 依赖 / 代码走 PR + CI 全绿；docs 小修可直推；依赖 PR 先人工评估。见 [`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md)「Release conventions」。 |

## 任务路由

| 任务触发 | 先读（权威源） |
|---|---|
| 新票实施（代码） | [`docs/agents/workflow.md`](docs/agents/workflow.md) |
| 后端改动 | [`pyproject.toml`](pyproject.toml) 与对应代码 / 测试 |
| 前端改动 | [`frontend/package.json`](frontend/package.json)、[`.github/workflows/ci.yml`](.github/workflows/ci.yml) frontend-build job、[`docs/frontend-design.md`](docs/frontend-design.md) |
| stop / resume / checkpoint / durability | `backend/services/task_manager.py`、`backend/tests/test_resume.py`；存储守卫见 `docs/migration-langgraph-1x.md` §2.4，durability 见 §5 |
| 启动对账 / 终态写入 | `backend/services/task_manager.py`、`backend/services/persistence.py`、`backend/tests/test_orphan_reconcile.py`、`backend/tests/conftest.py::assert_no_in_flight` |
| 计划 / 执行两模式 / 状态机 | `backend/core/agent/graph.py`、`nodes.py`、`state.py`、`backend/services/plan_file.py` 与 [ADR 0008](docs/adr/0008-single-loop-plan-build-modes.md) |
| 依赖升级 | [`requirements.txt`](requirements.txt)、`requirements-dev.txt` 与 CI 同口径命令 |
| 开 issue / 定标签 / 领域文档 / 文档归属 | [`docs/agents/`](docs/agents/) 下对应文档（issue-tracker / triage-labels / domain） |
| 语义 / 设计歧义需拍板 | 调研开源 agent 同类处理，GitHub 实码为证；结论落 `docs/`，票面留结论 + 链接，再拍板 |

## 验证入口与完成证据

```bash
# 首次开发环境（Windows；Git Bash 用 source .venv314/Scripts/activate）
uv venv --python 3.14 --seed .venv314
.\.venv314\Scripts\activate
.\.venv314\Scripts\python.exe -m pip install -r requirements-dev.txt
python start.py --install   # 运行期依赖按 CI 同口径 + npm ci
python start.py             # 后端 --reload + Vite 热更新；根目录 .venv 会被拦截

# 离线回归（唯一权威）。解释器一律 .venv314
.\.venv314\Scripts\python.exe -m pytest backend/tests/ -q

# 质量门禁（与 CI backend-test 同命令）
.\.venv314\Scripts\python.exe -m ruff check backend scripts start.py
.\.venv314\Scripts\python.exe -m mypy

# 启动 / 真模型验证（发布前、换模型）
.\.venv314\Scripts\python.exe start.py
```

- **Windows 冒烟清单**以 [`.github/workflows/ci.yml`](.github/workflows/ci.yml) 的 `backend-windows-smoke` job 为准；改 Windows 路径 / 进程面时同步该清单。
- 文档检查对应 `scripts/check_doc_links.py`、`scripts/check_no_machine_paths.py`、`scripts/check_straight_quotes.py`、`scripts/check_design_tokens.py`；pre-commit 与 docs workflow 已接线。改 SSE 事件面跑 `npm run check:sse`。
- 提交前钩子：`.venv314\Scripts\python.exe -m pre_commit install`（每台机器一次，含 commit-msg）；重建 venv / 换 Python / 移动仓库后重跑。手动全量 `pre_commit run --all-files`；跳过 `SKIP=<hook-id>` 或 `--no-verify` 要写清理由。
- **触发词指针**：沙箱 / 预演合并 / 临时 worktree / junction 摘除 / 真机手测取证 / Windows 控制台窗口 → [`docs/agents/verification-notes.md`](docs/agents/verification-notes.md)；bash 假红见 [`docs/harness-bash-false-red.md`](docs/harness-bash-false-red.md)。
- 报告完成时区分四种状态：**通过 / 跳过 / 未运行 / 产物验收**；未执行项写明原因与影响面。`exit 0` ≠ 全验收。
- 既有测试只增不减、不得跳过或放宽；文档不写现役测试计数。
- 改接口 / 配置后同步 `.env.example`、`README.md` 与 `docs/usage.md`。

## Agent skills

> 由 `setup-matt-pocock-skills` 生成；以下四个标题是 mattpocock 工程技能组的读取入口，细节改对应文档。

### Issue tracker

See [`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md).

### Triage labels

See [`docs/agents/triage-labels.md`](docs/agents/triage-labels.md).

### Domain docs

See [`docs/agents/domain.md`](docs/agents/domain.md).

### Implementation workflow

See [`docs/agents/workflow.md`](docs/agents/workflow.md).
