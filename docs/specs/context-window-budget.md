# 上下文窗口与预算（#362）

> 状态：**草案（2026-12-04），等待评审；未实施**。本文件是 #362 的活设计权威；父票只留结论与链接，不重复正文。
> 票：[#362](https://github.com/renjianguojinqianfan/langgraph-agent/issues/362)。
> 基线：`master` `8dc775e`（2026-12-04）。本轮只提交规格/票面，不改产品代码、测试、现役架构文档或 README/usage。
> 关系：#364b 已交付 `data/runtime.json` + `max_steps`；本 spec 在同一 store 上扩展上下文预算。#364a 已交付停因；#363 负责转录展示；#371 是同一 store 的双前缀 follow-up。
> 边界：不新建 ADR；不改变 [ADR 0008](../adr/0008-single-loop-plan-build-modes.md) 的状态机、不新增“完成”终态；不改变压缩策略默认值。

## 1. 背景与现状

### 1.1 触发

真机研究任务在 step 31 触发压缩：`context_token_budget=32000`、`dropped=31`、`context_tokens=2934`；任务随后继续 7 步并在 15 步上限处停下。用户预期至少 200k 窗口的模型能跑长任务，并且能在产品里看到/修改预算，而不是只改 `.env` 重启。

### 1.2 当前代码路径（静态核验）

| 观测 | 证据 |
|---|---|
| 预算默认固定 32000，且明确用 `chars/4` 估算 | `backend/config.py:77`；`backend/config.py:78-81` 的 keep_recent / max_messages / strategy |
| 估算器就是 `chars/4` | `backend/core/agent/context.py:49-77` 的 `estimate_tokens` |
| 每轮构建消息时直接读进程级 `Settings` | `backend/core/agent/nodes.py:284`（`settings = self.tm.settings`）与 `:321`（`budget=settings.context_token_budget`） |
| 压缩事件没有“预算”字段 | `backend/core/agent/nodes.py:342-352` 的 `context_compressed` 载荷只有 `context_tokens` / `strategy` 等 |
| 前端压缩 marker 把压缩后估算写成“剩余” | `frontend/src/components/center/CompressMarker.tsx:9` |
| 模型条目没有上下文窗口 | `backend/services/model_store.py:178-191` 的 `ModelEntry`；`backend/api/schemas.py:236-244` 的条目更新请求；`frontend/src/types/index.ts:264-269`。全仓 `grep "context_window" backend frontend/src` 零命中 |
| 运行时设置是严格 v1，只放 `max_steps` | `backend/services/runtime_settings.py:32`（`SCHEMA_VERSION = 1`）、`:81`（只写 max_steps）、`:141-150`（版本不等即拒绝） |
| 子代理只继承 `max_steps`，没有预算入参 | `backend/core/agent/subagent.py:401-420`；主任务轮首冻结见 `backend/services/task_manager.py:1509-1530` |
| 压缩阈值是否随模型变化仍未定 | `docs/specs/qianfan-daily-form-plan.md:179` 的 R9：“压缩阈值是否要随模型变，实测后定” |
| 现有 32k 是刻意保守值 | `docs/specs/t1-4-tool-result-eviction.md:16`：`chars/4` 对中文低估 2–3 倍；32k 估算在 128k 窗口下纯中文真实约 64–96k |

### 1.3 根因

1. **预算没有“模型窗口”这个输入**。`Settings.context_token_budget` 是进程级绝对值，模型条目没有 `context_window`，所以无法按模型推导。
2. **预算不能在产品内修改**。设置页“运行”区只有 `max_steps`；`data/runtime.json` 是严格 v1，`context_*` 没有入口。
3. **事件与文案把“压缩后估算”说成“剩余”**。这会误导用户以为窗口只剩 2934 tokens。
4. **不能直接把 32000 改成 200000**。现有估算器对中文低估 2–3 倍；把“估算预算”设成 200k 可能让真实 token 到 400–600k，超窗。必须先定义安全口径与估算器。

## 2. 目标与非目标

### 2.1 目标

- **G1**：模型条目可选手填 `context_window`（真实窗口 tokens）；未知时不阻塞。
- **G2**：用户可在产品内设置全局上下文预算 override，不编辑 `.env`、不重启；保存后下一轮生效，运行中的轮不变。
- **G3**：没有 override 时，按当前轮模型窗口自动推导安全预算；窗口未知时回退到 env / 默认 32000。
- **G4**：预算随轮冻结；子代理继承父轮预算，不在轮中重新读全局值。
- **G5**：`context_compressed` 事件与 UI 同时显示“本轮预算”和“压缩后估算”；不再写“剩余”。
- **G6**：安全支持声明 `context_window >= 200000` 的模型：自动预算不再固定 32k，真机长任务不再在 32k 估算处触发 truncate。
- **G7**：不引入未经评估的 tokenizer 依赖；先做无依赖 CJK 校准评估。

### 2.2 非目标

- **不做任务级 override**（明确延期，见 §6 D10）。
- **不做 Provider 级 `context_window` 默认值**（模型条目优先；Provider 默认留后续）。
- **不自动发现所有 Provider 的窗口**；发现接口没有该字段时先手填。
- **不改变压缩策略默认值**（`truncate` vs `summarize` 另票）。
- **不改变 `context_keep_recent` / `context_max_messages` / eviction 阈值**；本 spec 只改预算来源与展示。
- **不承诺 200k 真实 token 的精确计量**；严格口径见 §5.3 的延期门槛。
- **不新增 SSE 事件类型**；只给 `context_compressed` 增加载荷字段。

## 3. 术语与口径

| 术语 | 定义 |
|---|---|
| `context_window` | 模型条目上可选手填的正整数，单位是模型真实 token；空/缺省 = 未知。 |
| `estimate_tokens` | 压缩器当前使用的估算函数；历史语义是 `chars/4`。它不是 provider 的真实 token 计数。 |
| 校准估算器 | 3c 评估/实现的、无第三方依赖的保守估算器；最低要求见 §5.3。 |
| `effective budget` | 某一轮实际传给 `compress_messages` 的预算值，单位是**当前估算器单位**，不是模型真实 token。 |
| override | 用户在运行时设置里显式填写的全局预算；按 `effective budget` 的单位解释。 |
| 自动预算 | 没有 override / env 显式值时，由 `context_window` 和安全比例推导出的预算。 |
| 预算来源 | `file`（运行时文件 override）> `env`（`Settings.context_token_budget` 显式设置）> `model`（按窗口自动推导）> `default`（回退 32000）。 |

**重要口径**：只有 3c 的校准估算器通过评估后，才允许把“自动预算”与“真实 token”建立保守关系。3b 及之前不得用 `chars/4` 直接许诺 200k 真实 token。

## 4. 已拍板决策

> 状态说明：**用户拍板** = 本轮用户已授权；**授权默认** = 用户授权按此默认推进，失效条件写在本行；**明确延期** = 不在 #362 实现，留触发条件。

| ID | 决策点 | 结论 | 状态 |
|---|---|---|---|
| D1 | 预算作用域 | **全局可选 override + 按当前轮模型窗口派生**；不做任务级 override | 用户拍板 |
| D2 | 模型窗口来源 | `context_window` 挂在模型条目，手填可选；默认未知；不做 Provider 级默认/自动发现 | 用户拍板 |
| D3 | 生效优先级 | `file` > `env`（`Settings.context_token_budget` 显式设置）> `model`（自动）> `default`（32000） | 用户拍板 |
| D4 | 生效时间 | 轮首冻结；当前轮不变；下一轮重算；子代理继承父轮值，不读 live 值 | 用户拍板 |
| D5 | 安全目标 | **不超窗优先**；自动预算 = `floor(window * 0.8)`（校准估算器单位）；显式 override 可以高于安全值，但 UI 必须警告，不静默放行 | 用户拍板 |
| D6 | 估算器 | 先评估/实现无依赖 CJK 校准；**不直接引入 tokenizer**。校准不通过则 3c 不得宣称 200k 支持 | 用户拍板 |
| D7 | 运行时文件 schema | 优先 **v1 加性可选字段**；旧文件缺字段 = 未设置；不静默迁移。若实现证明 v1 无法保持兼容，才退回 v2 读 v1 | 授权默认；失效条件：旧 build 无法安全读取新文件 / 评审要求严格版本化 |
| D8 | 配置保存语义 | PUT 省略字段 = 不改；显式 `null` = 清除 override；保存不得丢其他已存字段 | 用户拍板 |
| D9 | API 形状 | 扩展现有 `GET/PUT /api/runtime-settings`，不新增路由；字段见 §5.2 | 授权默认；失效条件：评审认定应拆独立资源 |
| D10 | 任务级 override | 不做；触发条件：同一模型下用户需要不同任务不同预算，另开票 | 明确延期 |
| D11 | 严格 200k 真实 token 计量 | 不做；触发条件：产品要求契约级“200k 真实 token”保证，或真机观察到超窗；届时评估 tokenizer / provider usage 反馈 | 明确延期 |
| D12 | Provider 级窗口 / 自动发现 | 不做；触发条件：多个模型共享窗口默认值，或发现接口稳定返回窗口字段 | 明确延期 |

## 5. 切片

### 5.1 362a：模型窗口数据面（行为中立）

**目标**：让模型条目能存、读、改 `context_window`；不改变压缩行为。

**范围**：

- `ModelEntry` / `ResolvedModel` 增加可选 `context_window: Optional[int]`；`model_public` 返回该字段。
- `data/models.json` v2 加性可选字段：旧文件缺字段 = `None`；新文件写入该键；不升 schema 版本（旧 build 忽略未知键，新 build 缺省为 `None`）。
- `backend/api/schemas.py` 的 `ProviderModelCreateRequest` / `ProviderModelUpdateRequest` 增加 `context_window: Optional[int] = None`；`backend/api/routes.py` 透传。
- `backend/services/model_store.py` 的 `_load_v2` / `_save` / `add_model` / `update_model_entry` / 校验：正整数；显式 `None` 清除；省略不改。
- 前端 `frontend/src/types/index.ts` 的 `ModelEntry` / `ModelParamsUpdate`；`frontend/src/lib/modelParams.ts` 的 draft / diff / 校验；`frontend/src/components/settings/ModelParamsForm.tsx` 增加“上下文窗口（tokens）”输入。
- 文案：留空 = 未知；本片不影响压缩；3c 才按窗口推导。

**不做**：预算读取/推导、`runtime.json`、`context_compressed`、压缩行为、Provider 默认、模型发现。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362a-AC1 | 旧 v2 `models.json` 缺 `context_window` → `ModelStore.resolve(id).context_window is None`，加载成功 |
| 362a-AC2 | 创建/更新 `context_window=200000` → 重新加载后仍为 200000；`update(..., context_window=None)` → None |
| 362a-AC3 | 0 / 负数 → 写面拒绝（400 或既有 ValueError 路径）；非整数类型 → 422；旧文件字节不被改写 |
| 362a-AC4 | `GET /providers/{id}/models` 返回该字段；前端参数表单空值提交 `null`，有值提交整数，未改字段不出现在 PUT body |
| 362a-AC5 | 现有压缩测试不改断言即通过；本片 `git diff` 不包含 `nodes.py` / `context.py` / `runtime_settings.py` |

**验证入口**：

```bash
.\.venv314\Scripts\python.exe -m pytest backend/tests/test_models.py -q
.\.venv314\Scripts\python.exe -m ruff check backend scripts start.py
.\.venv314\Scripts\python.exe -m mypy
cd frontend
npm run typecheck
npm test
npm run build
```

**依赖**：无。#371 若尚未合并，3a 仍可独立做；但 3b 前应先落 #371（同一 store 的文案 bug）。

### 5.2 362b：预算生效链（先做手动 override）

**目标**：不编辑 `.env`、不重启即可保存/清除全局预算 override；预算进入本轮运行时、事件与 UI；此片不做模型自动推导。

**范围**：

- `data/runtime.json` 增加可选 `context_token_budget: int|null`；schema 仍为 v1（D7）。旧文件缺字段 = 未设置；不创建空文件；不静默迁移。
- `RuntimeSettingsStore` / `RuntimeSettingsSnapshot` 增加预算字段与来源；`save` 支持部分更新：省略字段不改、显式 null 清除、正整数设置；保存 `max_steps` 必须保留已存 `context_token_budget`，反之亦然。
- `GET/PUT /api/runtime-settings` 扩展（D9）：

```text
GET data:
{
  "max_steps": 15,
  "source": "file" | "env" | "default",          // 既有：max_steps 来源
  "context_token_budget": 64000 | null,           // 运行时文件 override
  "context_token_budget_source": "file" | "env" | "unset"
}

PUT body:
{
  "max_steps": 15,                                // 可选；省略 = 不改
  "context_token_budget": 64000 | null            // 可选；省略 = 不改；null = 清除
}
```

PUT 至少提交一个字段；两个字段都省略 → 422。现有只提交 `max_steps` 的客户端保持可用。

- `AgentRuntime` 增加 `context_budget`；`_build_runtime` 轮首解析 effective budget（file > env > default；本片不接 model）并冻结；`_build_messages` 改读 runtime 值，不再直接读 `settings.context_token_budget`。
- 子代理构造 `AgentRuntime` 时继承父轮 `context_budget`；同一轮新增子代理不读 live 设置。
- `context_compressed` 事件增加：

```text
"budget": <effective budget int>,
"budget_source": "file" | "env" | "default"
```

- `CompressMarker`：改为“预算 X · 压缩后估算 Y”；旧事件无 `budget` 时只显示“压缩后估算 Y”；删除“剩余”措辞。
- 设置页“运行”区增加预算输入与来源提示；留空 = 使用 env / 默认 32000（3b 语义；3c 再改为按模型自动）。
- 显式 override 高于已知安全值时的警告由 3c 接上；3b 先展示来源与值。

**不做**：从 `context_window` 自动推导、校准估算器、200k 支持声明、任务级 override、Provider 默认。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362b-AC1 | 仅含 `{"schema_version":1,"max_steps":N}` 的旧文件可加载；`context_token_budget` 为 null/unset，不报错、不改写文件 |
| 362b-AC2 | PUT 设置预算 → 重启 store 后仍生效；PUT 省略预算 → 旧值保留；PUT `null` → 清除；PUT 只改 `max_steps` 不得丢失已存预算 |
| 362b-AC3 | 保存后下一轮使用新预算；同一轮运行中保存不改变该轮（用 fake LLM/事件断言） |
| 362b-AC4 | 子代理压缩事件与本轮主任务使用同一个 `budget`；父轮冻结后修改全局设置不影响子代理 |
| 362b-AC5 | `context_compressed` 新事件含 `budget` 与 `budget_source`；旧事件回放不出现 `undefined` / “剩余”，只显示压缩后估算 |
| 362b-AC6 | 设置页留空提交 → 清除 override；有值提交 → 正整数；非法 0/负数 → 422/400 且旧文件不变 |
| 362b-AC7 | `npm run check:sse` 仍通过；事件类型集合未变（只加载荷字段） |

**验证入口**：

```bash
.\.venv314\Scripts\python.exe -m pytest backend/tests/test_runtime_settings.py backend/tests/test_context.py backend/tests/test_models.py -q
.\.venv314\Scripts\python.exe -m ruff check backend scripts start.py
.\.venv314\Scripts\python.exe -m mypy
cd frontend
npm run typecheck
npm test
npm run build
npm run check:sse
```

手工：设置页保存 → 下一轮触发压缩 → 读取 SSE/trace 的 `context_compressed`，确认 `budget` 与 UI 一致；刷新/重启后值还在；旧 trace 回放无“剩余”。

**依赖**：3a（字段存在，便于后续 UI 关联）；#371（同一 store 的双前缀先清）。与 #363 的 `CompressMarker` / `Conversation` 有软冲突；建议 #363 先合或本片 rebase 后再动 marker。

### 5.3 362c：自动推导、校准估算器与 ≥200k

**目标**：没有 override / env 显式值时，按当前轮 `context_window` 自动推导安全预算；用无依赖校准估算器替代/包住 `chars/4`；安全支持 ≥200k 窗口模型。

**范围**：

- 纯函数 `derive_context_budget(window, override, env_value, default) -> (budget, source)`：
  - override（file）存在 → 用它，source=`file`；
  - 否则 `Settings.context_token_budget` 显式设置（env）→ 用它，source=`env`；
  - 否则 window 已知 → `max(1, floor(window * 0.8))`，source=`model`；
  - 否则 → `default`（32000），source=`default`。
- 校准估算器（无第三方依赖）：
  - 最低要求：CJK 字符按不少于 1 token/字计；ASCII/代码不优于 4 chars/token；tool_calls JSON / role 开销保留；
  - 或在评估报告中证明对支持模型 `estimate >= provider-reported prompt_tokens`；不满足则加安全系数；
  - `context_tokens` 继续是当前估算器对返回列表的估算；`budget` 与它同单位。
- 自动预算与 `context_window` 的关系：
  - 窗口 200000 → 自动 160000（>32000），source=`model`；
  - 窗口未知 → 32000（或 env），source=`default`/`env`；
  - 窗口很小 → 自动可能低于 32000（更安全），不得反向抬高。
- 显式 override 高于 `floor(window*0.8)` 时：UI 显示“可能超过安全预算”；仍按用户值执行（显式选择，不静默 clamp）。
- `context_compressed` 的 `budget_source` 增加 `"model"`。
- 设置页在 3c 后把留空提示改为“按当前模型窗口自动”；任务 marker 显示实际 `budget` / `budget_source`。

**≥200k 的准确表述（避免内部矛盾）**：

- **承诺**：`context_window >= 200000` 的模型，自动预算 > 32000，且真机长任务不再在 32k 估算处触发 truncate。
- **不承诺**：不承诺“可安全使用 200k 真实 token”。按 0.8 安全比例，200k 窗口的目标是约 160k 的真实/保守估算上限；校准估算器必须保证估算不低于真实 token，才可宣称“安全”。
- **严格 200k 真实 token**：明确延期（D11）。若产品需要契约级保证，必须另开票评估 tokenizer 或 provider usage 反馈；本 spec 不把 `chars/4` 换成“200k 真实 token”的承诺。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362c-AC1 | `derive_context_budget(200000, None, None, 32000) == (160000, "model")`；`derive_context_budget(None, None, None, 32000) == (32000, "default")` |
| 362c-AC2 | override 优先：`derive_context_budget(200000, 64000, None, 32000) == (64000, "file")`；显式 env 优先于 model：`(200000, None, 80000, 32000) == (80000, "env")` |
| 362c-AC3 | CJK 校准：1000 个 CJK 字符的估算 ≥ 1000；ASCII 4000 字符的估算 ≥ 1000；无新增第三方依赖 |
| 362c-AC4 | 200k 窗口模型、无 override/env：轮首 `context_budget=160000`，`context_compressed.budget=160000`、`budget_source="model"`；不得出现 32000 |
| 362c-AC5 | 同一轮中途保存设置不改变已冻结预算；下一轮重算；子代理继承父轮 |
| 362c-AC6 | 真实模型：选一个 `context_window >= 200000` 的模型跑长任务，记录任务 id、模型、首次压缩 step、`budget`、`context_tokens`；若 provider 返回 usage，记录 prompt tokens 并确认 < 窗口。无 200k 模型时记“未运行”并说明影响，但 **#362 不得以未运行关闭**；需换模型或明确延期 |
| 362c-AC7 | 旧事件/旧 trace 无 `budget` 时 UI 回退正常；新事件 `budget_source` 四值（file/env/model/default）均有测试或手测覆盖 |

**验证入口**：

```bash
.\.venv314\Scripts\python.exe -m pytest backend/tests/test_context.py backend/tests/test_context_injection.py backend/tests/test_qa_context.py backend/tests/test_models.py backend/tests/test_runtime_settings.py -q
.\.venv314\Scripts\python.exe -m ruff check backend scripts start.py
.\.venv314\Scripts\python.exe -m mypy
cd frontend
npm run typecheck
npm test
npm run build
npm run check:sse
```

真机：按 `docs/manual-verification.md` 的网页流程启服务；至少覆盖 200k 窗口长任务与一次压缩 marker 走查；证据落 PR 评论或 `docs/assets/verification/<日期>/`。

**依赖**：3a + 3b。与 #363 的 marker/Transcript 改动串行，避免同一组件双改。

## 6. 兼容与失败语义

- **旧 `models.json`**：v2 缺 `context_window` = `None`；不迁移、不重写、不拒绝加载。旧 build 读取新文件时忽略未知键。
- **旧 `runtime.json`**：v1 缺 `context_token_budget` = 未设置；不创建空文件；不静默补字段；保存时保留已有字段。若 3b 实现证明 v1 无法兼容，则改用 v2 读 v1，仍不静默迁移。
- **旧 `context_compressed` 事件 / trace**：缺 `budget` / `budget_source` 时 UI 只显示“压缩后估算”，不显示“剩余”，不显示 `undefined`。
- **非法值**：模型 `context_window` 非正整数拒绝；运行时预算 0/负数拒绝；请求体类型错误 422；写盘失败 500 且旧文件不变。
- **窗口未知**：不伪造窗口；回退 env / 默认 32000；UI 明示“窗口未知，使用回退预算”。
- **显式 override 高于安全值**：允许执行但在设置页/任务面警告；不静默 clamp，不偷偷改用户值。
- **下界**：自动预算最低 1；窗口极小时可能低于 32000，这是有意的安全行为。

## 7. 风险

| 风险 | 级别 | 证据 | 应对 |
|---|---|---|---|
| 把“预算”误当真实 token，200k 承诺超窗 | 高 | `backend/config.py:77`；`docs/specs/t1-4-tool-result-eviction.md:16` | 3b 不接自动推导；3c 先校准再声明；严格 200k 延后 |
| 运行时文件保存丢预算 | 高 | `backend/services/runtime_settings.py:81` 只写 max_steps | 部分更新 + 保留字段 + 兼容测试 |
| 子代理预算与主任务不一致 | 中高 | `backend/core/agent/subagent.py:401-420` 无预算入参 | 轮首冻结 + 父转子；测试 |
| 模型切换导致预算漂移 | 中 | `docs/specs/qianfan-daily-form-plan.md:179` R9 未决 | 轮首快照；下一轮重算 |
| 改 `estimate_tokens` 波及大量压缩测试 | 中高 | `backend/tests/test_context.py:297` 等精确估算值 | 校准估算器独立纯函数/独立片；先加测试再改 |
| 运行时 v1 加性字段被旧 build 拒绝 | 中 | `backend/services/runtime_settings.py:142` 严格版本检查 | 旧 build 只认 version=1 且忽略额外键；保存保留字段；必要时才 v2 读 v1 |
| 与 #363 的 marker/Conversation 冲突 | 中 | `frontend/src/components/center/CompressMarker.tsx`、`Conversation.tsx` | 先 #363 或先 3b，不并行改同一组件 |

## 8. 验证与交付

- 本轮（spec PR）：`check_doc_links.py`、`check_no_machine_paths.py`；`git diff --name-only origin/master...HEAD` 只应包含 `docs/specs/context-window-budget.md`。
- 3a/3b/3c：按各片“验证入口”跑；每个代码 PR 仍按实施/评审分离、CI 全绿、文档收尾同步。
- 发布前：按 `docs/manual-verification.md` 走真实模型网页验收；200k 场景证据落 PR 评论或 `docs/assets/verification/<日期>/`。
- 本次不修改 `docs/architecture.md` / `README.md` / `docs/usage.md`；实现片落地时再按 `neat-freak` 同步。

## 9. 与其它票的边界

| 票 | 本 spec 负责 | 不负责 |
|---|---|---|
| #371 | 无 | 双前缀修复；3b 前先落，避免同一 store 文案冲突 |
| #363 | 无；仅在 3b/3c 改 `CompressMarker` 文案 | 轮级转录、工具聚合、Step N、`StepRecord.reasoning` 展示 |
| #364a | 复用 `stop_reason` / `Interrupted` 语义，不改 | 停因、继续入口、`max_steps` |
| #364b | 复用 `data/runtime.json` 与 `max_steps` 的轮首冻结模式 | `max_steps` 语义、设置页“运行”区的上限逻辑 |
| #362 | 窗口字段、预算 override/推导、事件/文案、兼容 | 任务级 override、Provider 默认、自动发现、tokenizer 依赖、压缩策略默认值 |

## 10. 明确延期与后续门槛

| 项 | 触发条件 | 后续动作 |
|---|---|---|
| 任务级 override | 同一模型下需要不同任务不同预算 | 另开票，评估 `Task` 字段 / API / UI |
| 严格 200k 真实 token 计量 | 产品要求契约级保证，或真机观察到超窗 | 另开票评估 tokenizer / provider usage 反馈；不在 #362 偷加依赖 |
| Provider 级 `context_window` 默认 | 多个模型共享窗口默认值 | 另开票，按 D-36 的 Provider/条目继承模式评估 |
| 自动发现窗口 | 发现接口稳定返回窗口字段 | 另开票；当前手填 |
| 压缩策略默认值调整 | 需要 summarize / 其他策略 | 另票，不与本 spec 混合 |

## 11. 变更记录

- 2026-12-04：创建草案；按用户授权默认落 D1–D12；三片 362a/362b/362c；明确“不超窗优先、不承诺 200k 真实 token、严格计量延期”。
