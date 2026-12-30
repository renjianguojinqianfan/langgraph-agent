# Retro 记录：langgraph-agent #404 手测补完、阶段 2 真机补跑与 OpenCode Go §10（2026-12-31）

> 会话范围：opencode 单会话 `本仓库下一步工作` 的 12-31 00:13–01:20 段（handoff 之后）。
> 输入：会话日志（opencode.db）、`docs/assets/verification/2026-12-31/` 证据、三次 docs 推送
> `80a842c` / `b0fae95` / `34cf216`、子代理报告（OpenCode Go §10）、本地 `data/models.json` 探测。
> 结果：#404 手测清单 8/8 通过；阶段 2 真机补跑 5 项通过、Anthropic 未运行；OpenCode Go §10
> 5 通过 / 3 部分 / 1 未运行；换供应商成功路径 5 项通过；推送密钥扫描 0 命中。
> 本文件只记新候选（编号接续 C38 起）与复现，不记现役测试计数。**观察日志，不是决断。**

## 先记功（本次做对、值得保持的）

1. **证据诚实**：OpenCode Go 上游 403 记 partial、保持未勾；逐模型探测 8/8 都是 403 才写「账号级」；
   换供应商的结果单独成文并注明不冒充 §10 结果。
2. **headless 窗口 + 同连接步骤文件**：不占用户前台，同时拿到可信键盘事件、断网 / 延迟、420px 视口与截图；
   页面 DOM、`tasks.json`、`traces/*.jsonl` 三面互证。
3. **子代理 brief 可执行**：给出端口、临时目录、CDP kit 路径、禁止项与交付物；子代理一次跑完、未改仓库。
4. **提交前密钥扫描**：对三次推送的新增行、已跟踪文件、新增 PNG 原始字节与文本块、提交信息比对
   全部已知密钥值，0 真实命中；原始日志含本机路径的文件不入库。
5. **状态还原**：runtime settings 改回（override=null、strategy=truncate）、`plugins.json` 改回 full、
   本地 `data/models.json` 改前备份、临时后端 / Edge / 临时目录全部清理。

## 新候选（按严重度）

### C38. 浏览器验证配方缺两条「静默假结果」坑：有头被遮挡窗口丢输入、网络仿真随 CDP 会话失效 · Information access / Navigation · P1

- **事实**：
  - 有头但被遮挡的临时 Edge 窗口（dsh-cua 驱动）里 `document.visibilityState === 'hidden'`；
    在页面注册 `keydown` 捕获监听后发 `Input.dispatchKeyEvent`（Enter），监听器收到 `[]`；
    `node cdp.mjs key Enter` 仍打印 `key Enter sent`，只有回读 DOM 才发现值没变。
    换同版本 Edge 159 的 `--headless=new` 后 `visibilityState=visible`，`KeyboardEvent.isTrusted=true`，
    Enter 选中 `/` 菜单项、Shift+Tab 落到移除按钮、Enter 移除 chip 全部可用（`document.hasFocus()`
    仍为 false 不影响送达）。
  - `Network.emulateNetworkConditions`（latency 6000 / offline）绑定当前 CDP 会话：单独一次
    `node cdp.mjs net latency 6000` 返回后 WebSocket 关闭，下一条命令里点击发送 0.3 秒内 chips 已被清，
    第一次「在途保留」实际测成了「响应后」；把 `net` 与后续动作放进同一个 `steps` 文件（一条连接）
    后复现成功（发送后 6 秒内 `sendDisabled=true`、在途 chips 3 个，响应后只剩在途重选与新增）。
  - `docs/agents/verification-notes.md` §6.1 已有纯 CDP 配方（headless Chrome、受控 textarea、
    override 丢失），但没有这两条；§6（2026-11-09）仍以有头 Chrome + playwright-core 为主。
    第一轮走查沿用有头窗口，第二轮重新踩坑并重写 `cdp.mjs`（第一轮临时目录已删）。
- **影响**：两种坑都不报错，只给「看起来通过 / 看起来功能坏了」的假结果——可导致虚勾或误报 bug。
- **修法**：§6.1「交互坑」补三条：① 要真实键盘 / 鼠标事件必须 `--headless=new`（有头被遮挡时
  `visibilityState=hidden`、Input 事件被丢弃；打印 sent 不等于送达）；② `Network.enable` /
  `Network.emulateNetworkConditions` 是会话级，断开即失效——把仿真与动作写进同一连接（steps 文件）；
  ③ 受控 `<select>` 用原生 value setter + `change` 事件，`execCommand('insertText')` 在 focus 后可用。
  建议把这份 `cdp.mjs`（eval / key / steps / shot / emulate / net / goto）收进仓库
  `.agents/tools/cdp.mjs` 或 `scripts/`，§6.1 指向它并写用法头注（C42 同源）。
- **定级理由**：静默假结果 + 本轮实际两次踩中 + 配方已有但缺这两条。

### C39. 清单条目的「全部子句口径」没写进验证规则，子代理按主路径勾了 pass · Coding standards（验证口径）· P1

- **事实**：OpenCode Go 子代理结果 #7「续说同 session」标 `pass`，note 自写「停止后续跑、中途换模型未执行」；
  清单原文是「同一任务续说 / 停止后续跑 / 中途换模型后，`x-opencode-session` 不变」。主会话回读
  `trace-summary-*.json` 后降为 `partial`，`docs/opencode-go.md` §10 保持未勾。
  `verification-notes.md` §2「四态记录要求」只有两行（四态 + `exit 0` ≠ 全验收），没有「任一子句
  未运行 → 部分、不勾 `[x]`」；本轮只在证据文档头部临时写了「勾选口径」。
- **影响**：合并记录里出现不实勾选；复核靠主会话自觉。
- **修法**：§2 加一句：「清单条目按全部子句口径：任一子句未运行、被上游阻塞或只做了等价替代 →
  记部分（保持 `[ ]`），不因主路径通过而勾 `[x]`；子代理报告同口径，主会话复核时按此降级并写明未运行子句。」
  这是判断口径，不做 lint。
- **定级理由**：本轮实际发生一次（已兜住），且会直接污染验收记录。

### C40. summarize 压缩的真机复现没有配方 · Information access · P1

- **事实**：要触发 `llm_call source=compaction` 与 `context_compressed{strategy:summarize}`，本轮读了
  `nodes.py` / `context.py` 才凑齐条件：`.env` 把 `context_token_budget` 显式设为 8000（env 源），
  必须走 `PUT /api/runtime-settings` 的 file override（file > env）；`context_keep_recent=10` 且
  `_summarize_candidate` 只在 `dropped>0`（约超过 10 条非 system 消息）才调 LLM；系统提示词 + 技能目录
  本身约 3.6k tokens，override 必须高于它。可用配方：override 5000 + `strategy=summarize` → 提示模型
  「每次只调用一个工具并等结果返回后再做下一步」依次 write 5 个小文件 → read 400 行 / 50KB 的 big.txt
  → 第 7 步触发（`dropped=3, band_evicted=1, context_tokens=521`，任务 `9a2a4296`）；测后 `PUT`
  `{"context_compress_strategy":"truncate","context_token_budget_override":null}` 还原（回落 env 8000）。
- **影响**：每次真机验收压缩 / 摘要路径都要重新推导；容易触发不了而空跑，或把「没触发」误当通过。
- **修法**：`verification-notes.md` 增一节「真机触发 summarize 压缩」写上述条件、配方与还原句；
  或放 `docs/specs/context-window-budget.md` 验证节——二选一，不双写。

### C41. 真机验收前没有供应商预检，本轮三家配置里两家不可用 · Information access / Automated checks · P2

- **事实**：OpenCode Go 端点返回的 8 个模型逐个发最小 chat completion 全 403（订阅结束，账号级）；
  本地 `data/models.json` 的 `step` 条目模型 `step-5-preview` 在端点 404（端点实际提供 `step-5` /
  `step-3.7-flash`，同一 Key 探测均 200）；`Xiaomi MiMo` 的 `MIMO_API_KEY` 401；只有 `deepseek` 200。
  设置页「测试」按钮能逐条发现，但要手工点；本地 `step` 的旧模型 id 一直没暴露。已把本地 `step` 条目
  改为 `step-5`（备份 `data/models.json.bak-20261231-step5`，未跟踪）。
- **影响**：真机验收 / 演示先撞 403 / 404 / 401 再折返；「换一个用」时不知道哪个能用。
- **修法**：① `manual-verification.md` 前置与 `docs/opencode-go.md` §10 前置各加一句：先探测
  （设置页逐条「测试」，或对每个条目发一次最小 chat completion），确认至少一个 Provider 200 再开跑；
  403 订阅 / 额度、404 模型 id 过期、401 Key 无效分别记因，不当作应用回归。②（可选）
  `scripts/probe_providers.py`：读 `data/models.json` + 对应 `key_env`，逐条发最小请求，只打印
  `name/model -> HTTP 状态`（不打印 Key）；做脚本则文档只留指针。

### C42. shell 调用每次重抄 `cd … &&` 与 CDP 环境变量 · Tool economy · P2

- **事实**：00:13–01:18 段 176 次 shell 调用：153 次以 `cd <path> &&` 开头，`workdir` 参数 0 次；
  前导 `cd … &&` 约 6,887 字符；50 次重复 `export CDP_PORT=… CDP_MATCH=…`；90 次 `cd` 进临时
  opencode 目录。`node cdp-kit/cdp.mjs` 几乎每步都带环境变量前缀。
- **影响**：每次调用多 60–120 字符与噪音，端口 / 目标易抄错；整段约万字符级浪费。
- **修法**：① 验证配方写明用 shell 工具的 `workdir` 参数代替 `cd … &&`；② `cdp.mjs` 的端口 /
  目标从同目录 `cdp.json` 或脚本默认值读（或加两行 wrapper），调用简化为 `node cdp.mjs eval "…"`；
  ③ 若按 C38 收进 `.agents/tools/cdp.mjs`，把这两条写进 §6.1 用法头注。

### C43. 浏览器原始日志含本机路径，入库前要筛 · 证据卫生 · P2

- **事实**：子代理产出的 `evidence-*.txt` / `steps-*.json` 含 `<tmp>/verify-ocgo/...` 形式的
  shot 路径（本机绝对路径），直接复制会触 `check_no_machine_paths`；本轮只入库 md + 脱敏 json + 截图，md 的
  「证据文件」节改写为「原始日志留在临时目录」。`scripts/export_task_evidence.py` 只覆盖任务 JSON，
  不覆盖浏览器 raw log。
- **修法**：§6.1 / §5 证据行加一句「steps / evidence 原始文本含本机绝对路径，不入库；入库 md +
  脱敏 json + 截图，门禁 `check_no_machine_paths` 兜底」。可选加 scrub 小工具；先文档。

## 复现记账

- **C10**（子代理结论二次核）→ **生效**：回读 subagent 的 `trace-summary-*.json`、`opencode-go-results.json`
  与截图，发现 #7 口径过宽并降级（→ C39）；未直接采信报告文字。
- **C24**（沙箱验证矩阵 / 临时树配方）→ **未命中**：本轮无沙箱红，隔离后端与离线测试未冲突。
- **C32**（worktree 清理）→ **未命中**：未用 worktree。
- **C33**（沙箱 TMP / pre-commit 配方）→ **未命中**：无 sandbox 场景。
- **C34 / C35 / C36 / C37** → **未命中**：本轮无代码 PR、无评审子代理、无基准。

## 观察项（记录，不建议本轮动）

- 会话模型 12-30 21:51 由 `opencode-go` 切到 `stepfun-step-plan`（model-switched 事件）；
  01:00 前后用户说「我的 opencode go 没额度了，换一个用」时按「验收换供应商」执行（deepseek 主用 +
  step `step-5`），并同时修了本地 `step` 条目模型 id。
- 三次 `git commit` 的 LF→CRLF 警告是噪音，不影响内容。
- 子代理 5 次 `subagent error` 都发生在 12-21 21:40（`Subagent session not found`），与本段无关。
- `dsh-cua` 的 `activate()` 与系统输入审批限制已在上一段记录；本轮全程 headless，未占用户前台。

## 实施建议（待用户拍板）

- **一批（仓库内 docs，直推或 docs PR）**：C38 §6.1 三条交互坑；C39 §2 全部子句口径；C40 summarize
  配方；C41 两处前置探测句；C43 证据行。可选把 `cdp.mjs` 收入 `.agents/tools/`（C38 / C42 共用，
  做则 §6.1 只留指针与用法头注）。
- **二批（可选脚本）**：`scripts/probe_providers.py`（C41）；若做，文档只留指针。
- **已做的本地态修复**：`data/models.json` 的 `step` 条目模型改为 `step-5`（备份
  `data/models.json.bak-20261231-step5`），未跟踪、未推送。
