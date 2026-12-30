# #404 显式技能轮首注入浏览器手测（2026-12-31，dsh-cua + Mock LLM）

- 被验代码：本地 `master` `f05d990`（PR #405 合并后；含 #404 实现、评审返工与简化提交）。
- 结构化结果：[`404-results.json`](404-results.json)。本文件与 JSON 不记录本机绝对路径；临时根以 `<verify_tmp>`、夹具工作区以 `<verify_ws>` 代称。
- **模型口径**：隔离后端以 `start.py --backend-only --mock --port 8791` 启动，`USE_MOCK_LLM=true`；MockLLM 脚本驱动真实 agent loop、真实工具调用与真实收尾/持久化。**真实模型未运行**。
- **环境隔离**：`DATA_DIR` / `ARTIFACTS_DIR` / `TRACE_DIR` / `CHECKPOINT_DIR` / `CHANGES_DIR` 全指向 `<verify_tmp>`；夹具工作区 `<verify_ws>` 放 `verify-skill`、`pr`（与 home 同名两层）、`big-skill`（正文 9000+ 字节）。主仓 `data/` 未写入；验证结束已停两个隔离后端（8791 正常实例、8792 `PLUGINS_PRESET=minimal` 实例）并关闭临时配置 Edge 窗口（`edge-verify2` 独立 profile，不触碰用户 Edge 主窗口）。
- **操作方式**：`dsh-cua` 负责启动/观察临时配置 Edge 窗口、截图与可访问性树；由于 Windows 下后台窗口被遮挡时 Chromium 不重绘且模拟点击/键盘对页面内容不可靠，页面内输入/点击改由同一窗口的 CDP 会话完成（`Runtime.evaluate` / `execCommand('insertText')` / 真实 DOM click），证据同时用页面 DOM 文本、请求/落盘记录（`tasks.json`、`traces/*.jsonl`）与 CUA 截图核对。**未占用用户原有前台窗口**；验证中仅在临时配置窗口调用过一次 `activate()` 让截图重绘，之后全程后台。
- **勾选口径**：只有清单一条的全部子句都有直接观测证据才勾 `[x]`；部分子句通过保持 `[ ]`；未运行保持 `[ ]`。

## #404 手测清单结果（3 勾 / 5 未勾）

| 序 | 状态 | 已观测证据 | 未勾原因 |
|---|---|---|---|
| 1 | **通过 [x]** | `/verify` 过滤出 `verify-skill`（workspace）；选中后输入框插入 `使用技能「verify-skill」：` 并出现 chip。再选 `pr`（菜单标 `home + workspace`），chips 顺序 `verify-skill, pr`；重复选 `verify-skill` 不新增 chip（仍 2 个，`移除技能 verify-skill` / `移除技能 pr` 两个按钮）。CUA 截图确认 chips 与引用文本同时可见 | — |
| 2 | 部分通过 [ ] | 点 `移除技能 pr` 按钮后 chips 只剩 `verify-skill`，输入框引用文字保留；重新选 `pr` 恢复顺序；删除输入框全部文字后 chips 仍为 `verify-skill, pr`，发送仍带两技能；移除按钮有 `aria-label=移除技能 <name>`，程序聚焦后 `activeElement` 为移除按钮 | 未用 Tab 导航到 chip / Enter/Space 激活移除；焦点环可见未做像素确认 |
| 3 | 部分通过 [ ] | 新建任务发送 `first skill test`：成功后 chips 清空、输入框清空；`tasks.json` 首轮 `ChatTurn.skills=["verify-skill","pr"]`（顺序保留、重复选择未重复）；续说发送 `second plain`（不带 skills）：chips 为空，第二个 user turn `skills=[]`，Trace 仍只有 1 条 `skills_injected`（下一轮不再注入），模型历史保留首轮注入块。续说成功后 chips 清空 | 未在浏览器走查「新建自动切任务时在途新选的 chip 保留」「主动切任务与 `/new` 清空」「同名移除后重选不被成功回调误清」子句（纯函数 `isCreatedTaskSwitch` / `clearSentSkills` 有单测） |
| 4 | 部分通过 [ ] | 选 `verify-skill` 后临时移走其 `SKILL.md` 再发送：界面显示 `unknown skill: verify-skill`（400），chips 仍为 `verify-skill`、草稿 `fail then retry` 保留；恢复文件后点发送成功，chips 清空、气泡显示标签与正文 | 未测试网络失败（断网）分支；单 chip 场景下「只清已发送项」未用多 chip 复核 |
| 5 | **通过 [x]** | 首轮用户气泡显示技能标签 `verify-skill`、`pr` 与原话；`document.body.innerText` 不含 `<skill name` 或技能正文 marker（`BODY-MARKER-404`）。Trace 回放页（打开完整 Trace）出现「技能注入」事件，摘要 `verify-skill, pr 等 · 3987 字节`，计入「任务事件 8」；trace JSONL 的 3 条 `llm_call` 记录均含 `<skill name=` 注入块 | — |
| 6 | 未运行 [ ] | — | 未做 420px 视口下长技能名 / chips 换行 / 不撑破布局的走查 |
| 7 | **通过 [x]** | Trace `skills_injected.skills` 顺序为 `verify-skill/workspace` → `pr/home` → `pr/workspace`（同名两层 home 先、workspace 后）；`big-skill` 正文 9072 字节，发送后审计 `bytes=8190, truncated=true`，注入块含 `[truncated: 仅保留前 8192 字节]`，内容无 `\ufffd` 替换符；Trace 正文以 `<skill name="big-skill" layer="workspace">` 开头 | — |
| 8 | 部分通过 [ ] | 独立隔离后端（`PLUGINS_PRESET=minimal`，无 `skills` 包）上 `POST /api/tasks {"input":"off test","skills":["missing"]}` 返回 200 并创建任务；`tasks.json` 首轮 `skills=[]`、`skills_injected` 0 条、trace 全文无 `<skill name=` | 未在浏览器设置页关闭 `skills` 包并重启后走查 UI；仅在隔离实例用 API 验证等价行为 |

## 汇总

- **通过 [x]**：3 条（#1、#5、#7）。
- **部分通过 / 未运行（保持 [ ]）**：#2、#3、#4、#8 部分子项通过；#6 未运行。
- **真实模型**：未运行；MockLLM 不能证明真实模型对注入技能的使用效果。
- 后端行为证据（tasks.json / traces JSONL）与页面 DOM/截图一致；无虚勾。
