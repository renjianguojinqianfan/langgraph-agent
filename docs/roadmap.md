# Roadmap（当前发展路线）

> 本文件是**方向与优先级**的入口，不是契约权威：状态机、接口、配置与验收以 ADR、spec、`README.md` 与 `AGENTS.md` 为准。
> 更新规则：某项交付并合入后在状态列标 `已交付`（带 PR 号）；延期项只在触发条件成立时另开票。
> 不在本文件维护：教学线（`lessons/`、`NOTES.md`）按自己的节奏推进。

## 约束

- **目标**：优先提升「每天真用」的闭环质量（`PRODUCT.md` 成功判据）；面试叙事服务于它，不反过来。
- **边界**：仅本机、单用户；不做分发 / 远程 / 沙箱 / TUI；不扩内置工具（新能力优先 MCP）。边界类只在 ADR 0012/0013 或触发条件成立时立项。
- **验收门槛**：每张功能票 = 契约（spec / 权威文档补节）+ 自动化测试 + PR；涉及 UI 或真实模型才做手测，验证四态如实记录（通过 / 跳过 / 未运行 / 产物验收）。
- **交付方式**：小步滚动交付，不设阶段硬门槛；一次一张票或 Tower 并行 mission，最后经 PR + CI + 评审合入 master。

## 阶段 1：日常自用质量（当前）

| 项 | 内容 | 权威 / 参考 | 状态 |
|---|---|---|---|
| A1 | 上下文压缩策略暴露到运行设置与设置页（`truncate \| summarize`，默认仍 `truncate`，下一轮生效） | `docs/specs/context-window-budget.md` §10；[#394](https://github.com/renjianguojinqianfan/langgraph-agent/issues/394) | 已交付（PR #397） |
| A3 | 历史轮停因（每轮 `ChatTurn.stop_reason`） | `docs/specs/step-budget-interrupt-contract.md` §3.1；[#395](https://github.com/renjianguojinqianfan/langgraph-agent/issues/395) | 已交付（PR #397） |
| A2a | 文件预览增强：Markdown 渲染预览与图片预览 | `docs/specs/workspace-files-changes-ui.md:40`；[#396](https://github.com/renjianguojinqianfan/langgraph-agent/issues/396) | 已交付（PR #397） |
| A2b-shell | shell 写入进 Changes（单次调用快照比对 + 忽略集 + 预算降级 + 按磁盘实际结果记失败 shell） | `docs/specs/workspace-files-changes-ui.md` §5.1；[#400](https://github.com/renjianguojinqianfan/langgraph-agent/issues/400) | 已交付（PR #401） |
| A2b-skill | 技能 Phase 2 强制注入（`/` 菜单选中传结构化字段、轮首注入 `SKILL.md`，`skills` 包关闭时不注入） | `docs/specs/workspace-files-changes-ui.md` §6；[#404](https://github.com/renjianguojinqianfan/langgraph-agent/issues/404) | 已交付（PR #405） |
| A4 | Anthropic thinking / reasoning 签名保留 → 流式 → 模型目录发现（各自独立票） | `docs/adr/0011-model-config-two-protocols.md:33-39,64` | 后续（有重开条件） |

## 阶段 2：发布前真机验收

- 按 `docs/manual-verification.md` 的 10 个场景补跑未运行项（Anthropic 真机、显式 Git Bash、子代理 / 压缩 `llm_call`、关包真机、完整自用链）。
- `docs/opencode-go.md` §10 的真机验收清单补齐证据。
- 触发时机：下一轮发布前统一跑；现在只登记缺口，不单独开票。

## 阶段 3：非目标与触发条件（暂不主动做）

| 项 | 触发条件 | 参考 |
|---|---|---|
| 分发 / 远程访问 / 多用户 / 沙箱 | 出现外部用户或远程使用需求（当前无） | `PRODUCT.md` 硬约束；`docs/adr/0013-kernel-simplification.md:41,67` |
| TUI / 第三 Shell / 云端 trace | 专用产品线或外部协议需求出现 | `docs/adr/0013-kernel-simplification.md:87,115,140` |
| 每任务预设 / 第三方插件市场 / 热重载 / `custom` 预设 | G-2 状态矩阵重设计或外部插件需求 | `docs/adr/0012-plugin-packages-and-presets.md:124-136` |
| 任务级上下文 override / Provider 默认窗口 / 严格 token 计量 / 自动发现 / `models.json` v3 | 多项模型需不同预算或出现超窗证据 | `docs/specs/context-window-budget.md` §10 |
| 指令 / skill 消融实验 | 有新 preregistration 与预算授权 | `docs/specs/` 与归档 retro（旧结论 withheld，不用于裁剪） |

## 交付记录

- 2026-12-21：#391 仓库治理门禁（归档 `f3914c0` 恢复）；#392 文档对账与 11-20 retro 规则入库；OpenCode 配置路由与静态检查修复（工作区外）。
- 2026-12-23：阶段 1 第一批 A1 / A3 / A2a 经 PR #397 合入 master（自动关闭 #394 / #395 / #396）；同批合并 PR #393（vite 抬至 8.4.5，修 critical Dependabot 告警）。浏览器手测与真机验收按阶段 2 时机另跑，未虚勾。
- 2026-12-24：阶段 1 A2b-shell（shell 写入进 Changes，#400）经 PR #401 合入 master（自动关闭 #400）；合并前已在内置浏览器 + Mock LLM 下补验纯 shell 出卡/失败 shell/删除/忽略目录不出卡/review 文案（证据见 PR #401 评论），真实模型验证留发布前。A2b 剩余「技能 Phase 2 强制注入」（#404）另列。
- 2026-12-30：阶段 1 A2b-skill（显式技能轮首强制注入，#404）经 PR #405 合入 master（自动关闭 #404）；前后端门禁与 CI 全绿，浏览器手测清单未运行、如实未勾。
- 2026-12-31：#404 手测清单在隔离后端 + Mock LLM + 临时配置 Edge（dsh-cua 窗口 + headless CDP）下补完 8/8，证据 `docs/assets/verification/2026-12-31/404-browser-verification.md`；真实模型未运行（留阶段 2）。
- 2026-12-31（阶段 2 真机补跑）：隔离后端 + 真实模型 + headless Edge 补跑未运行项——完整自用链、子代理 `llm_call`、压缩 `llm_call`、显式 Git Bash、`minimal` 关包真机通过；Anthropic 真机未运行（无 Key）。证据 `docs/assets/verification/2026-12-31/phase2-real-model-verification.md`。
- 2026-12-31（OpenCode Go §10）：真机跑一轮，`docs/opencode-go.md` §10 记 #1/#2/#3/#6/#8 通过、#4/#5/#7 部分（上游 403：OpenCode Go 订阅结束，账号级，8 个模型逐个探测均 403）、#9 未运行；证据 `docs/assets/verification/2026-12-31/opencode-go/`。按「换一个用」改用其他供应商补跑成功路径（deepseek 测试模型 / 建任务 / 续说 / 中途换到 step `step-5` / 停止后续跑全部通过），证据 `docs/assets/verification/2026-12-31/phase2-other-provider-verification.md`；本地 `data/models.json` 的 `step` 条目模型 id 修为 `step-5`（备份 `.bak-20261231-step5`）。
