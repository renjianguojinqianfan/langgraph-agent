# 上下文窗口与预算（#362）

> 状态：**已交付（2026-12-05；362a #376/PR #380、362b #377/PR #381、362c #378/PR #383）**。
> 交付对账（2026-12-21）：三片均已合并，父票 #362 已关；真机证据见 [378-verification.md](../assets/verification/2026-12-05/378-verification.md) 与 [377-verification.md](../assets/verification/2026-12-05/377-verification.md)。正文保留设计快照，「362b 只… / 362c 起…」等表述指各片交付边界，不是待办。本文件是 #362 的设计权威；父票只留结论与链接，不重复正文。
> 票：[#362](https://github.com/renjianguojinqianfan/langgraph-agent/issues/362)。
> 基线：`master` `8dc775e`（2026-12-04）。原 spec 轮（2026-12-04）只修订本 spec 与票面，并按评审要求给两个冻结 spec 加取代注；不改产品代码、测试、现役架构文档或 README/usage。
> 评审修订：MiMo 双轴评审后统一 GET/PUT 词汇、runtime schema v2、错误口径、D5 措辞、切片命名与 PR 关闭语义；详见 §11。
> 关系：#364b 已交付 `data/runtime.json` + `max_steps`；本 spec 在同一 store 上扩展上下文预算。#364a 已交付停因；#363 负责转录展示；#371 是同一 store 的双前缀 follow-up。
> 边界：不新建 ADR；不改变 [ADR 0008](../adr/0008-single-loop-plan-build-modes.md) 的状态机、不新增"完成"终态；不改变压缩策略默认值。
> 〔2026-12-06 措辞修订：弯引号改直引号，契约语义不变。〕

## 1. 背景与现状

### 1.1 触发

真机研究任务在 step 31 触发压缩：`context_token_budget=32000`、`dropped=31`、`context_tokens=2934`；任务随后继续 7 步并在 15 步上限处停下。用户预期至少 200k 窗口的模型能跑长任务，并且能在产品里看到/修改预算，而不是只改 `.env` 重启。

### 1.2 当前代码路径（静态核验）

| 观测 | 证据 |
|---|---|
| 预算默认固定 32000，且明确用 `chars/4` 估算 | `backend/config.py:77`；`backend/config.py:78-81` 的 keep_recent / max_messages / strategy |
| 估算器就是 `chars/4` | `backend/core/agent/context.py:49-77` 的 `estimate_tokens` |
| 每轮构建消息时直接读进程级 `Settings` | `backend/core/agent/nodes.py:284`（`settings = self.tm.settings`）与 `:321`（`budget=settings.context_token_budget`） |
| 压缩事件没有"预算"字段 | `backend/core/agent/nodes.py:342-352` 的 `context_compressed` 载荷只有 `context_tokens` / `strategy` 等 |
| 前端压缩 marker 把压缩后估算写成"剩余" | `frontend/src/components/center/CompressMarker.tsx:9` |
| 模型条目没有上下文窗口 | `backend/services/model_store.py:178-191` 的 `ModelEntry`；`backend/api/schemas.py:236-244` 的条目更新请求；`frontend/src/types/index.ts:264-269`。全仓 `grep "context_window" backend frontend/src` 零命中 |
| 运行时设置当前是严格 v1，只放 `max_steps` | `backend/services/runtime_settings.py:32`（`SCHEMA_VERSION = 1`）、`:81`（只写 max_steps）、`:141-150`（版本不等即拒绝） |
| 子代理只继承 `max_steps`，没有预算入参 | `backend/core/agent/subagent.py:401-420`；主任务轮首冻结见 `backend/services/task_manager.py:1509-1530` |
| 压缩阈值是否随模型变化仍未定 | `docs/specs/qianfan-daily-form-plan.md:179` 的 R9："压缩阈值是否要随模型变，实测后定" |
| 现有 32k 是刻意保守值 | `docs/specs/t1-4-tool-result-eviction.md:16`：`chars/4` 对中文低估 2–3 倍；32k 估算在 128k 窗口下纯中文真实约 64–96k |

### 1.3 根因

1. **预算没有"模型窗口"这个输入**。`Settings.context_token_budget` 是进程级绝对值，模型条目没有 `context_window`，所以无法按模型推导。
2. **预算不能在产品内修改**。设置页"运行"区只有 `max_steps`；`data/runtime.json` 是严格 v1，`context_*` 没有入口。
3. **事件与文案把"压缩后估算"说成"剩余"**。这会误导用户以为窗口只剩 2934 tokens。
4. **不能直接把 32000 改成 200000**。现有估算器对中文低估 2–3 倍；把"估算预算"设成 200k 可能让真实 token 到 400–600k，超窗。必须先定义安全口径与估算器。

## 2. 目标与非目标

### 2.1 目标

- **G1**：模型条目可选手填 `context_window`（真实窗口 tokens）；未知时不阻塞。
- **G2**：用户可在产品内设置全局上下文预算 override，不编辑 `.env`、不重启；保存后下一轮生效，运行中的轮不变。
- **G3**：没有 override 时，按当前轮模型窗口自动推导安全预算；窗口未知时回退到 env / 默认 32000。
- **G4**：预算随轮冻结；子代理继承父轮预算，不在轮中重新读全局值。
- **G5**：`context_compressed` 事件与 UI 同时显示"本轮生效预算"和"压缩后估算"；不再写"剩余"。
- **G6**：安全支持声明 `context_window >= 200000` 的模型：自动预算不再固定 32k，真机长任务不再在 32k 估算处触发 truncate。
- **G7**：不引入未经评估的 tokenizer 依赖；先做无依赖 CJK 校准评估。

### 2.2 非目标

- **不做任务级 override**（明确延期，见 §4 D10）。
- **不做 Provider 级 `context_window` 默认值**（模型条目优先；Provider 默认留后续）。
- **不自动发现所有 Provider 的窗口**；发现接口没有该字段时先手填。
- **不改变压缩策略默认值**（`truncate` vs `summarize` 另票）。
- **不改变 `context_keep_recent` / `context_max_messages` / eviction 阈值**；本 spec 只改预算来源与展示。
- **不承诺 200k 真实 token 的精确计量**；严格口径见 §5.3 的延期门槛。
- **不新增 SSE 事件类型**；只给 `context_compressed` 增加载荷字段。

## 3. 术语与契约词汇

| 术语 | 定义 |
|---|---|
| `context_window` | 模型条目上可选手填的正整数，单位是模型真实 token；空/缺省 = 未知。 |
| `estimate_tokens` | 压缩器当前使用的估算函数；历史语义是 `chars/4`。它不是 provider 的真实 token 计数。 |
| 校准估算器 | 362c 评估/实现的、无第三方依赖的保守估算器；最低要求见 §5.3。 |
| `context_token_budget` | **GET 返回的生效预算整数**；也是事件里的 `budget`。单位是当前估算器单位，不是模型真实 token。 |
| `context_token_budget_override` | **运行时文件里的显式 override**，整数或 `null`；`null` = 未设置。它只表示 file 层，不代表 env/default 的生效值。 |
| `context_token_budget_source` | GET 返回的生效来源，统一枚举 `file | env | model | default`。362b 交付时只发 `file/env/default`；362c 加入 `model`。 |
| `budget_source` | `context_compressed` 事件的来源字段，枚举与 `context_token_budget_source` **完全相同**。 |
| `effective budget` | 与 `context_token_budget` / 事件 `budget` 同义的生效整数。 |
| override | 本文只指 `context_token_budget_override`；不是泛指所有来源。 |
| 预算来源优先级 | `file`（runtime override）> `env`（`Settings.context_token_budget` 显式设置）> `model`（按窗口自动）> `default`（回退 32000）。 |

**统一枚举**：`file | env | model | default`。不存在"未设置"这一来源值；未设置 file override 用 `context_token_budget_override: null` 表示，生效来源仍由 env/model/default 决定。

**重要口径**：只有 362c 的校准估算器通过评估后，才允许把"自动预算"与"真实 token"建立保守关系。362b 及之前不得用 `chars/4` 直接许诺 200k 真实 token。

## 4. 已拍板决策

> 状态说明：**用户拍板** = 本轮用户已授权；**授权默认** = 用户授权按此默认推进，失效条件写在本行；**明确延期** = 不在 #362 实现，留触发条件。

| ID | 决策点 | 结论 | 状态 |
|---|---|---|---|
| D1 | 预算作用域 | **全局可选 override + 按当前轮模型窗口派生**；不做任务级 override | 用户拍板 |
| D2 | 模型窗口来源 | `context_window` 挂在模型条目，手填可选；默认未知；不做 Provider 级默认/自动发现 | 用户拍板 |
| D3 | 生效优先级 | `file` > `env`（`Settings.context_token_budget` 显式设置）> `model`（自动）> `default`（32000） | 用户拍板 |
| D4 | 生效时间 | 轮首冻结；当前轮不变；下一轮重算；子代理继承父轮值，不读 live 值 | 用户拍板 |
| D5 | 安全目标 | **不超窗优先**；自动预算 = `floor(window * 0.8)`（校准估算器单位）；显式 override 高于安全值时**不静默 clamp**：原值生效，GET/事件 source=`file`，UI 显示"可能超过安全预算"警告 | 用户拍板（评审后措辞修订） |
| D6 | 估算器 | 先评估/实现无依赖 CJK 校准；**不直接引入 tokenizer**。校准不通过则 362c 不得宣称 200k 支持 | 用户拍板 |
| D7 | 运行时文件 schema | **schema v2**：新 build 读 v1 + v2；读取 v1 不写文件；首次显式保存写 v2 并保留所有字段；旧 build 遇 v2 按既有 fail-fast 拒绝。**不承诺旧 build 写入兼容**，避免静默剥字段 | 用户拍板（评审后修订） |
| D8 | 配置保存语义 | PUT 写 `context_token_budget_override`：省略 = 不改；显式 `null` = 清除；`max_steps` 省略 = 不改、`null` 非法；保存不得丢其他已存字段 | 用户拍板 |
| D9 | API 形状 | 扩展现有 `GET/PUT /api/runtime-settings`，不新增路由；GET 同时返回生效值、file override、生效来源；PUT 只写 file override / max_steps | 授权默认；失效条件：评审认定应拆独立资源 |
| D10 | 任务级 override | 不做；触发条件：同一模型下用户需要不同任务不同预算，另开票 | 明确延期 |
| D11 | 严格 200k 真实 token 计量 | 不做；触发条件：产品要求契约级"200k 真实 token"保证，或真机观察到超窗；届时评估 tokenizer / provider usage 反馈 | 明确延期 |
| D12 | Provider 级窗口 / 自动发现 | 不做；触发条件：多个模型共享窗口默认值，或发现接口稳定返回窗口字段 | 明确延期 |
| D13 | PUT 错误口径 | 请求 schema 非法 = 422；进入 store 后的校验失败 = 400；写盘失败 = 500 且旧文件不变。`max_steps < 1` 保持既有 422（`Field(ge=1)`）；`context_token_budget_override < 1` 由 store 校验返回 400 | 用户拍板（评审后明确） |

## 5. 切片

### 5.0 公共门禁（三片共用）

- **命名**：全篇只用 `362a` / `362b` / `362c`；不得使用无前缀简称。
- **PR 关闭语义**：`362a`、`362b` 的 PR body 用 `Part of #362`，不关闭父票；只有 `362c` 满足本 spec 全部 AC 且完成 200k 真机验收后，才用 `Closes #362`。
- **后端门禁**：每个代码 PR 合并前跑 `ruff check backend scripts start.py`、`mypy` 与 `pytest backend/tests/ -q`（不要同时开后台服务）。
- **前端门禁**：`npm run typecheck`、`npm test`、`npm run build`；改 SSE 事件面/注册表/§3.4 表时加 `npm run check:sse`。
- **文档门禁**：改任何 tracked Markdown 后跑 `check_doc_links.py` 与 `check_no_machine_paths.py`；改设计 token 才跑 `check_design_tokens.py`。
- **验证声明**：报告区分通过 / 跳过 / 未运行 / 产物验收；spec-only PR 不冒充产品测试通过。

### 5.1 362a：模型窗口数据面（行为中立）

**目标**：让模型条目能存、读、改 `context_window`；不改变压缩行为。

**范围**：

- `ModelEntry` / `ResolvedModel` 增加可选 `context_window: Optional[int]`；`model_public` 返回该字段。
- `data/models.json` v2 加性可选字段：旧文件缺字段 = `None`；新文件写入该键；不升 models schema 版本（旧 build 读取时忽略未知键）。
- `backend/api/schemas.py` 的 `ProviderModelCreateRequest` / `ProviderModelUpdateRequest` 增加 `context_window: Optional[int] = None`；`backend/api/routes.py` 透传。
- `backend/services/model_store.py` 的 `_load_v2` / `_save` / `add_model` / `update_model_entry` / 校验：正整数；显式 `None` 清除；省略不改。
- 前端 `frontend/src/types/index.ts` 的 `ModelEntry` / `ModelParamsUpdate`；`frontend/src/lib/modelParams.ts` 的 draft / diff / 校验；`frontend/src/components/settings/ModelParamsForm.tsx` 增加"上下文窗口（tokens）"输入。
- 文案：留空 = 未知；本片不影响压缩；362c 起按窗口推导。

**不做**：预算读取/推导、`runtime.json`、`context_compressed`、压缩行为、Provider 默认、模型发现。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362a-AC1 | 旧 v2 `models.json` 缺 `context_window` → `ModelStore.resolve(id).context_window is None`，加载成功 |
| 362a-AC2 | 创建/更新 `context_window=200000` → 重新加载后仍为 200000；`update(..., context_window=None)` → None |
| 362a-AC3 | `0` / 负数 → 400（store 的正整数校验，沿用 `ValueError` → 400 路径）；非整数类型 → 422；旧文件字节不被改写 |
| 362a-AC4 | `GET /providers/{id}/models` 返回该字段；前端参数表单空值提交 `null`，有值提交整数，未改字段不出现在 PUT body |
| 362a-AC5 | 现有压缩测试不改断言即通过；本片 `git diff` 不包含 `nodes.py` / `context.py` / `runtime_settings.py` |

**362a 手测清单**：

- [x] 设置 → 模型目录 → 参数：上下文窗口输入可见，留空显示"未知"。（证据：PR #380 body 浏览器手测：初始「上下文窗口（tokens）」输入可见、值空、占位「留空 = 未知」；[378-verification.md](../assets/verification/2026-12-05/378-verification.md) 截图显示参数表单含该输入。）
- [x] 填 `200000` 保存 → 刷新设置 / 重新选中任务后仍在。（证据：PR #380 body 浏览器手测：PUT body 含 `context_window: 200000`，刷新页面重开参数仍显示 `200000`；378-verification.md 模型条目声明 `context_window=200000`。）
- [x] 清空保存 → 请求体该字段为 `null`，刷新后显示未知。（证据：PR #380 body 浏览器手测：清空保存 PUT body 为 `context_window: null`、GET 返回 `null`；值空显示「留空 = 未知」见同手测初始态与 `frontend/src/components/settings/ModelParamsForm.tsx:204` 占位文案。）
- [x] 填 `0` / 负数 → 可读错误，不发请求或服务端 400；旧值不被改。（证据：PR #380 body 浏览器手测：前端填 `0` / `-1` 显示字段错误且 0 个新 PUT；直发 `0` / `-5` 返回 400、非整数类型 422，旧值保持 `128000`。）
- [ ] 跑一个普通任务 → 压缩行为与改造前一致（本片不接预算）。（未单独运行：PR #380 body 仅跑通 3 步普通 mock 任务到 `round_end`，未触发压缩；压缩行为由既有压缩测试覆盖、断言未改。）

**验证入口**：`.\.venv314\Scripts\python.exe -m pytest backend/tests/test_models.py -q`；前端 `npm test`；其余见 §5.0 公共门禁。

**依赖**：无。362a 可独立实施；362b 前建议先落 #371（同一 runtime store 的文案 bug）。

### 5.2 362b：预算生效链（先做手动 override）

**目标**：不编辑 `.env`、不重启即可保存/清除全局预算 override；预算进入本轮运行时、事件与 UI；此片不做模型自动推导。

**存储（评审后修订为 v2）**：

- `data/runtime.json` 升级到 **schema v2**：

```json
{"schema_version": 2, "max_steps": 15, "context_token_budget_override": 64000}
```

`context_token_budget_override` 可省略或为 `null`（= 未设置 file override）。

- 新 build 的 loader **接受 v1 和 v2**：
  - v1（只有 `max_steps`）→ `context_token_budget_override = null`；**读取 v1 不写文件**；
  - v2 → 读取 `max_steps` 与可选 override；
  - 首次**显式保存**（PUT）才写 v2；写入时保留 `max_steps` 与 override 两者，不丢字段；
  - 版本 > 2 / JSON 坏 / 字段非法 → 既有 fail-fast，不静默重置或改写。
- **旧 build 遇 v2 按既有版本检查 fail-fast 拒绝**（`SCHEMA_VERSION=1` 的旧 build 不认 2），因此不会读取后写回并剥掉新字段。**不承诺旧 build 写入兼容**。
- 不静默迁移：读取 v1 不产生 v2 文件；只有用户/API 显式保存才写 v2。

**API（GET/PUT 同一词汇）**：

```text
GET /api/runtime-settings data:
{
  "max_steps": 15,
  "source": "file" | "env" | "default",              // 既有：max_steps 来源
  "context_token_budget": 64000,                       // 生效整数；始终是 int
  "context_token_budget_override": 64000 | null,       // 仅 file 层 override
  "context_token_budget_source": "file" | "env" | "model" | "default"
}

PUT /api/runtime-settings body:
{
  "max_steps": 15,                                     // 可选；省略 = 不改；null 非法
  "context_token_budget_override": 64000 | null        // 可选；省略 = 不改；null = 清除
}
```

- GET 的 `context_token_budget` 是**生效值**：file override 存在则用它；否则 env 显式值；否则默认 32000。362b 交付时 `context_token_budget_source` 只可能是 `file` / `env` / `default`；362c 加入 `model`。
- GET 的 `context_token_budget_override` **只表示 file 层**：env 生效时为 `null`，不得把 env 值填成 override；默认生效时也为 `null`。
- PUT 只写 `context_token_budget_override`；不写生效值。省略 = 不改；`null` = 清除 file override。`max_steps` 可选，省略 = 不改。
- 两个字段都省略 → 422；`max_steps: null` → 422。
- 错误口径见 §5.2.1。

**362b 运行时与事件**：

- `RuntimeSettingsStore` / `RuntimeSettingsSnapshot` 增加 `max_steps`、`context_token_budget_override`、`context_token_budget`、`context_token_budget_source`。
- `save` 支持部分更新：省略字段不改、显式 null 清除 override、正整数设置；保存 `max_steps` 必须保留已存 override，反之亦然。
- `AgentRuntime` 增加 `context_budget`；`_build_runtime` 轮首解析 effective budget（file > env > default；本片不接 model）并冻结；`_build_messages` 改读 runtime 值，不再直接读 `settings.context_token_budget`。
- 子代理构造 `AgentRuntime` 时继承父轮 `context_budget`；同一轮新增子代理不读 live 设置。
- `context_compressed` 事件增加：

```text
"budget": <生效整数>,
"budget_source": "file" | "env" | "model" | "default"
```

362b 交付时事件实际只发 `file/env/default`；362c 加入 `"model"`。事件与 GET 共用同一枚举，不允许另造来源值。
- `CompressMarker`：改为"预算 X · 压缩后估算 Y"；旧事件无 `budget` 时只显示"压缩后估算 Y"；删除"剩余"措辞。
- 设置页"运行"区增加 override 输入 + 生效值/来源展示：
  - 输入框代表 `context_token_budget_override`，留空 = 不设置 file override；
  - env 生效时输入框留空，旁边显示"生效 64000（环境变量）"，**不得预填 64000 到输入框**；
  - 默认生效时显示"生效 32000（默认）"；
  - 362c 把"未设置"提示改为"按当前模型窗口自动"。

**362b 不做**：从 `context_window` 自动推导、校准估算器、200k 支持声明、任务级 override、Provider 默认。

#### 5.2.1 PUT 状态码（精确口径）

| 输入 | 结果 | 说明 |
|---|---|---|
| body 不是对象 / 字段类型错 / 两个字段都省略 | 422 | 请求 schema 非法 |
| `max_steps: null` | 422 | 可选字段只允许省略，不允许显式 null |
| `max_steps < 1` | 422 | 保持 #364b 既有 `Field(ge=1)` 口径，不改已有契约 |
| `context_token_budget_override` 类型错（字符串等） | 422 | 请求 schema 非法 |
| `context_token_budget_override < 1` | 400 | schema 只校验 int，正整数由 store 校验；store 失败走 400 |
| 运行时文件版本/JSON/字段非法（启动读） | fail-fast | 既有可读错误，不静默重置/改写 |
| 写盘失败 | 500 | 旧文件不变，detail 含修法 |

`max_steps` 的 422 与 override 的 400 是**刻意的字段差异**：保留 #364b 已交付的 max_steps 校验路径；新字段在 store 层校验，避免改变旧契约。若评审要求统一为全 422，需单独改 #364b 契约并列出旧断言→新断言。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362b-AC1 | 构造 v1 文件 `{"schema_version":1,"max_steps":7}`：load 成功；GET `max_steps=7`、`context_token_budget_override=null`、`context_token_budget_source` 为 env/default；文件字节与 mtime 不变 |
| 362b-AC2 | 无文件、无 env：GET `context_token_budget=32000`、override null、source `default`；有 env=`Settings.context_token_budget=64000` 时 GET 生效 64000、override null、source `env` |
| 362b-AC3 | 有 file override=80000：GET 生效 80000、override 80000、source `file`；PUT `context_token_budget_override:null` 后回到 env/default，override null |
| 362b-AC4 | 仅 PUT `max_steps`（env 生效场景）：GET 生效仍为 env 值、override 仍为 null、source 仍为 `env`；文件里不得出现把 env 值写成 override 的字段 |
| 362b-AC5 | PUT override 后重启 store 仍生效；PUT 省略 override 保留旧值；PUT 只改 `max_steps` 不丢 override；PUT 只改 override 不丢 `max_steps` |
| 362b-AC6 | 首次显式保存写 `schema_version=2`，且同时保留 `max_steps` 与 override；v2 重新加载 roundtrip；v1 读取不写文件 |
| 362b-AC7 | 模拟旧 build（只接受 v1）：读取 v2 文件按既有 fail-fast 拒绝，不重写、不剥字段 |
| 362b-AC8 | PUT 错误口径逐条符合 §5.2.1：两字段都省略 422、`max_steps:null` 422、`max_steps=0` 422、override=0 → 400、类型错 422、写盘失败 500 且旧文件不变 |
| 362b-AC9 | 保存后下一轮使用新预算；同一轮运行中保存不改变该轮（fake LLM/事件断言）；子代理压缩事件与本轮主任务 `budget` 相同 |
| 362b-AC10 | `context_compressed` 新事件 `budget` 为生效整数、`budget_source` ∈ `file/env/default`；旧事件回放不出现 `undefined` / "剩余" |
| 362b-AC11 | 设置页：env 生效时输入框为空，显示"生效 64000（环境变量）"；保存 `max_steps` 后输入框仍为空、source 仍 `env`；file override 时输入框显示 override；默认时为空、source `default` |
| 362b-AC12 | `npm run check:sse` 通过；事件类型集合未变（只加载荷字段） |

**验证入口**：`.\.venv314\Scripts\python.exe -m pytest backend/tests/test_runtime_settings.py backend/tests/test_context.py backend/tests/test_models.py -q`；前端 `npm test`；其余见 §5.0。

**依赖**：362a（字段存在，便于后续 UI 关联）；#371（同一 runtime store 的双前缀先清）。与 #363 的 `CompressMarker` / `Conversation` 有软冲突；建议 #363 先合或本片 rebase 后再动 marker。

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
  - 窗口很小 → 自动可能低于 32000（更安全），不得反向抬高；下限为 1。
- 显式 override 高于 `floor(window*0.8)` 时：**不静默 clamp**；override 原值生效，GET/事件 source=`file`，设置页/任务面显示"可能超过安全预算"警告。
- `context_compressed` 的 `budget_source` 已包含 `"model"`；GET 的 `context_token_budget_source` 同步可出现 `model`。
- 设置页在 362c 起把留空提示改为"按当前模型窗口自动"；任务 marker 显示实际 `budget` / `budget_source`。

**≥200k 的准确表述（避免内部矛盾）**：

- **承诺**：`context_window >= 200000` 的模型，自动预算 > 32000，且真机长任务不再在 32k 估算处触发 truncate。
- **不承诺**：不承诺"可安全使用 200k 真实 token"。按 0.8 安全比例，200k 窗口的目标是约 160k 的真实/保守估算上限；校准估算器必须保证估算不低于真实 token，才可宣称"安全"。
- **严格 200k 真实 token**：明确延期（D11）。若产品需要契约级保证，必须另开票评估 tokenizer 或 provider usage 反馈；本 spec 不把 `chars/4` 换成"200k 真实 token"的承诺。

**AC（可机械判定）**：

| ID | 判据 |
|---|---|
| 362c-AC1 | `derive_context_budget(200000, None, None, 32000) == (160000, "model")`；`derive_context_budget(None, None, None, 32000) == (32000, "default")` |
| 362c-AC2 | override 优先：`derive_context_budget(200000, 64000, None, 32000) == (64000, "file")`；显式 env 优先于 model：`derive_context_budget(200000, None, 80000, 32000) == (80000, "env")` |
| 362c-AC3 | CJK 校准：1000 个 CJK 字符的估算 ≥ 1000；ASCII 4000 字符的估算 ≥ 1000；无新增第三方依赖 |
| 362c-AC4 | 200k 窗口模型、无 override/env：GET `context_token_budget=160000`、override null、source `model`；事件 `budget=160000`、`budget_source="model"`；不得出现 32000 |
| 362c-AC5 | 同一轮中途保存设置不改变已冻结预算；下一轮重算；子代理继承父轮 |
| 362c-AC6 | 真实模型：选一个 `context_window >= 200000` 的模型跑长任务，记录任务 id、模型、首次压缩 step、`budget`、`context_tokens`；若 provider 返回 usage，记录 prompt tokens 并确认 < 窗口。无 200k 模型时记"未运行"并说明影响，但 **#362 不得以未运行关闭**；需换模型或明确延期 |
| 362c-AC7 | 旧事件/旧 trace 无 `budget` 时 UI 回退正常；新事件 `budget_source` 四值（file/env/model/default）均有测试或手测覆盖 |
| 362c-AC8 | 显式 override 高于安全值时不被 clamp：GET/事件 `context_token_budget` 等于 override、source `file`；设置页显示警告 |

**验证入口**：`.\.venv314\Scripts\python.exe -m pytest backend/tests/test_context.py backend/tests/test_context_injection.py backend/tests/test_qa_context.py backend/tests/test_models.py backend/tests/test_runtime_settings.py -q`；前端 `npm test`；其余见 §5.0。真机按 `docs/manual-verification.md` 网页流程；200k 证据落 PR 评论或 `docs/assets/verification/<日期>/`。

**依赖**：362a + 362b。与 #363 的 marker/Transcript 改动串行，避免同一组件双改。

## 6. 兼容与失败语义

- **旧 `models.json`**：v2 缺 `context_window` = `None`；新 build 不迁移、不重写、不拒绝加载。旧 build 读取新文件时忽略未知键；若旧 build 再次保存 `models.json`，可能丢弃 `context_window`——这是模型目录既有版本策略的已知边界，不在本 spec 升 v3；362a 不以旧 build 写回为兼容目标。若需跨版本写回不丢，另票评估 models v3。
- **旧 `runtime.json`（v1）**：新 build 读取并映射为 `context_token_budget_override=null`；**读取不写文件**。首次显式保存写 v2；v2 保留 `max_steps` 与 override 两者。旧 build 遇 v2 按既有 fail-fast 拒绝，不静默剥字段。不承诺旧 build 写入兼容。
- **旧 `context_compressed` 事件 / trace**：缺 `budget` / `budget_source` 时 UI 只显示"压缩后估算"，不显示"剩余"，不显示 `undefined`。
- **非法值**：模型 `context_window` 0/负数走 store 400、类型错走 422；运行时 `max_steps<1` 422、override<1 400；请求体类型错误 422；写盘失败 500 且旧文件不变。
- **窗口未知**：不伪造窗口；回退 env / 默认 32000；UI 明示"窗口未知，使用回退预算"。
- **显式 override 高于安全值**：不静默 clamp；原值生效，显示警告，source 保持 `file`。
- **下界**：自动预算最低 1；窗口极小时可能低于 32000，这是有意的安全行为。

## 7. 风险

| 风险 | 级别 | 证据 | 应对 |
|---|---|---|---|
| 把"预算"误当真实 token，200k 承诺超窗 | 高 | `backend/config.py:77`；`docs/specs/t1-4-tool-result-eviction.md:16` | 362b 不接自动推导；362c 先校准再声明；严格 200k 延后 |
| 运行时 v2 导致旧 build 无法读取（降级不可用） | 中高 | `backend/services/runtime_settings.py:142` 严格版本检查 | 接受 fail-fast，避免旧 build 静默剥字段；文档写明不承诺旧 build 写入兼容 |
| 运行时文件保存丢预算/字段 | 高 | `backend/services/runtime_settings.py:81` 只写 max_steps | v2 保留所有字段；部分更新 + 兼容测试 |
| 子代理预算与主任务不一致 | 中高 | `backend/core/agent/subagent.py:401-420` 无预算入参 | 轮首冻结 + 父转子；测试 |
| 模型切换导致预算漂移 | 中 | `docs/specs/qianfan-daily-form-plan.md:179` R9 未决 | 轮首快照；下一轮重算 |
| 改 `estimate_tokens` 波及大量压缩测试 | 中高 | `backend/tests/test_context.py:297` 等精确估算值 | 校准估算器独立纯函数/独立片；先加测试再改 |
| models.json 旧 build 写回可能丢 `context_window` | 中 | `backend/services/model_store.py:323-396` | 本 spec 不升 models v3；另票评估；362a 不承诺旧 build 写回 |
| 与 #363 的 marker/Conversation 冲突 | 中 | `frontend/src/components/center/CompressMarker.tsx`、`Conversation.tsx` | 先 #363 或先 362b，不并行改同一组件 |

## 8. 验证与交付

- 原 spec PR（2026-12-04）：`check_doc_links.py`、`check_no_machine_paths.py`；`git diff --name-only origin/master...HEAD` 只应包含 `docs/specs/context-window-budget.md`、`docs/specs/step-budget-interrupt-contract.md`、`docs/specs/t1-4-tool-result-eviction.md` 三个文件，且后两者只含取代注。
- 362a/362b/362c：目标测试见各片；公共门禁见 §5.0。每个代码 PR 仍按实施/评审分离、CI 全绿、文档收尾同步。
- PR 关闭语义：362a/362b 用 `Part of #362`；362c 在全部 AC + 200k 真机证据齐备后才 `Closes #362`。
- 发布前：按 `docs/manual-verification.md` 走真实模型网页验收；200k 场景证据落 PR 评论或 `docs/assets/verification/<日期>/`。
- 本次不修改 `docs/architecture.md` / `README.md` / `docs/usage.md`；实现片落地时再按 `neat-freak` 同步。

## 9. 与其它票的边界

| 票 | 本 spec 负责 | 不负责 |
|---|---|---|
| #371 | 无 | 双前缀修复；362b 前先落，避免同一 store 文案冲突 |
| #363 | 无；仅在 362b/362c 改 `CompressMarker` 文案 | 轮级转录、工具聚合、Step N、`StepRecord.reasoning` 展示 |
| #364a | 复用 `stop_reason` / `Interrupted` 语义，不改 | 停因、继续入口、`max_steps` |
| #364b | 复用 `data/runtime.json` 与 `max_steps` 的轮首冻结模式；按 §3.6 取代注扩展 PUT | `max_steps` 语义、设置页"运行"区的上限逻辑 |
| #362 | 窗口字段、预算 override/推导、事件/文案、兼容 | 任务级 override、Provider 默认、自动发现、tokenizer 依赖、压缩策略默认值 |

## 10. 明确延期与后续门槛

| 项 | 触发条件 | 后续动作 |
|---|---|---|
| 任务级 override | 同一模型下需要不同任务不同预算 | 另开票，评估 `Task` 字段 / API / UI |
| 严格 200k 真实 token 计量 | 产品要求契约级保证，或真机观察到超窗 | 另开票评估 tokenizer / provider usage 反馈；不在 #362 偷加依赖 |
| Provider 级 `context_window` 默认 | 多个模型共享窗口默认值 | 另开票，按 D-36 的 Provider/条目继承模式评估 |
| 自动发现窗口 | 发现接口稳定返回窗口字段 | 另开票；当前手填 |
| 压缩策略默认值调整 | 需要 summarize / 其他策略 | 另票，不与本 spec 混合 |
| models.json v3 | 需要旧 build 写回不丢 `context_window` | 另票评估版本升级与迁移；本 spec 不扩 |

### 10.1 压缩策略运行设置扩展（A1 / #394，2026-12-21）

`context_compress_strategy`（`truncate` | `summarize`）进入同一 `data/runtime.json` 与
`GET/PUT /api/runtime-settings`：默认仍 `truncate`（另一张票才评估改默认），生效优先级
file > env（`Settings.context_compress_strategy` 显式设置）> default，保存后下一轮
（轮首快照）生效，运行中的轮及其子代理不变，重启保留。`runtime.json` schema 升到 **v3**
（`max_steps` + `context_token_budget_override` + `context_compress_strategy`）；v1 / v2
文件仍可读且读取不改写，首次显式保存写 v3；旧的 v2 build 遇 v3 按既有 fail-fast 拒绝。
`GET` 同时返回 `context_compress_strategy` 与 `context_compress_strategy_source`
（`file` | `env` | `default`），`PUT` 对非法值 / `null` 返回可读 422 且不改旧文件。
上下文压缩算法、估算器与默认值不在本扩展内调整。

## 11. 变更记录

- 2026-12-04：创建草案；按用户授权默认落 D1–D12；三片 362a/362b/362c；明确"不超窗优先、不承诺 200k 真实 token、严格计量延期"。
- 2026-12-04（评审后修订）：统一 GET/PUT 词汇（`context_token_budget` 生效整数 / `context_token_budget_override` file override / `context_token_budget_source` 统一枚举）；runtime schema 改为 **v2 读 v1+v2、读 v1 不写、首次保存写 v2、旧 build 遇 v2 fail-fast**；D5 改为"不静默 clamp"；补精确状态码、GET env/default/file 与"env 不被预填/保存 max_steps 不写 file"的 AC；统一 362a/362b/362c 命名；抽 §5.0 公共门禁；补 362a 手测与 PR `Part of`/`Closes` 语义。
- 2026-12-05：三片交付（362a PR #380、362b PR #381、362c PR #383），父票 #362 关闭；证据见 `docs/assets/verification/2026-12-05/`。
- 2026-12-21：状态头更新为已交付；362a 手测清单按 PR #380 手测与 378-verification 证据勾选 1–4，第 5 项标未单独运行；正文未来时措辞按交付边界标注。
- 2026-12-21（#394 / A1）：补 §10.1 `context_compress_strategy` 运行设置扩展（默认仍 `truncate`、轮首冻结、v3 文件读 v1/v2 兼容）；压缩算法与默认值不变。
