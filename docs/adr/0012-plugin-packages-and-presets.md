---
status: accepted
amends: ["0009"]
amended_by: ["0013"]
---

# 能力包 + 预设：全局组合与真关

> 2026-11-08 拍板并交付（2027-01 按现役代码收敛正文，`bash` 包 id 已改为 `shell`）。现役声明以 `backend/core/capability_packages.py` 与 `backend/services/plugins_store.py` 为准，装配与测试为准绳。

## 背景

最简 agent 之后需要可开关的工具/注入组合（用于同一道题换全局组合对比），要求「关」是真关，且只装本仓自己的静态代码、不当第三方插件沙箱。旧的四节点语义核/件清单/冻结区概念不复活。

## 决策

1. **全局组合、重启生效**：一个后台进程只有一套能力包组合，启动时解析、改完重启后台生效；**不做每任务预设**（避免「任务 × 组合 × checkpoint 续跑」状态矩阵膨胀），也不做热重载。
2. **承载与优先级**：`data/plugins.json` 存 `{preset, overrides}`；`overrides` 叠在 preset 上。解析优先级高到低：`--preset` CLI 一次性覆盖（经内部环境变量传给服务进程、不写文件）> `data/plugins.json`（文件存在即权威）> `PLUGINS_PRESET` env（仅文件缺失时生效）> 默认 `full`。旧 `bash` 包 id 属非法配置，fail-fast 报错并给修法，不静默映射不改文件。
3. **能力包与预设**：静态包 id 集合与 `minimal` / `research` / `full` 预设成员以 `capability_packages.py` 的 `PACKAGES` 与 `PRESETS` 为唯一声明（不在文档复制成员表）；默认 `full` 等价于全量挂载。
4. **真关定义**：包关闭后不实例化对应工具、不进工具 schema、不进 dispatch 面、不加对应注入片段、不连接 MCP（MCP 关闭发生在 spawn/连接前，而非连上再摘）；不承诺模块不被 Python `import`。子代理实际面 = 固定 tier ∩ 已启用包 ∩ 父任务已挂载工具；`TOOL_TIERS` 档位常量本身不变。未知 preset 或包 id 一律启动即错（可读错误指向文件与修法），不降级为警告。
5. **装配与附加门**：`TaskManager` 按启用包装配工具与注入片段，`assembled_tool_names` 就是实际已挂载工具集合（`active.tools` 同源）；legacy `subagent_enabled` / `mcp_enabled` 仍作附加门（包开关与附加门都开才挂载）。AGENTS.md 与环境事实注入块不受 `skills` 包影响；`skills` 包关闭时目录卡、`load_skill` 与显式技能注入同时缺席。
6. **边界写死**：不做第三方插件包/市场、不做插件沙箱、不扩图节点、不做危险钩子或 EventBus 插件。插件不是安全边界——`shell` 和文件工具直接改真实项目文件，撤销靠 git。
7. **保存与查询语义**：写文件校验失败 4xx 不落盘，IO 写入失败 500 保旧文件、原子替换并清理临时文件（并发 PUT 不共用固定临时名）。`GET /api/plugins` 的 `saved` / `active` / `restart_required` 语义见 `plugins_store.py`（`restart_required` 仅在 saved 文件存在且 preset/overrides 与运行中配置不同时为真）；**CLI `--preset` 不豁免坏文件**。

## 被否决的选项

| 题 | 选定 | 被否及理由 |
|---|---|---|
| 组合粒度 | 全局后台级 | 每任务预设把持久化与续跑组合爆炸；换组合重启已满足对比实验 |
| 生效方式 | 启动解析、重启生效 | 热重载会让同一任务的工具 schema 与上下文快照中途不一致 |
| 插件来源 | 本仓静态代码 | 第三方插件无信任、签名与沙箱故事，不等于安全隔离 |
| 关闭方式 | 实例化与接线前真关 | 只从 schema 隐藏会把工具、上下文、MCP 或子代理留后门 |
| MCP 关闭 | 装配期不连接 | 先连接再摘工具已经产生子进程与网络副作用 |
| 覆盖方式 | 预设 + overrides | 只支持命名预设会让「research 关 mcp」这种微调逼出大量新预设 |

## 重开条件

- **每任务预设**：同一任务内确需对比多组合，且持久化/checkpoint/续说语义单独设计后另起 ADR。
- **热重载**：工具面与注入块改为可热切换结构且明确中途切换语义后另开票。
- **自定义 `custom` 命名预设**：先定 schema 与设置页交互（`preset` 字段与 `overrides` 关系）再实施；扩展内置三预设成员则改 `PRESETS` 代码并通过面快照测试。
- **第三方插件 / 未知配置降级警告**：不重开（分别违反边界与启动即错原则）。
