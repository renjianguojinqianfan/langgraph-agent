# P3 增量架构：断点续跑（LangGraph Checkpointer）

> 状态：**已完成（2026-08-27）**；§4 确认闸门已随 ADR 0008 退役。§1 / §2 / §5 的续跑机制说明可作参考；§2.2 / §3 / §6 的守卫与控制位清单、终端语义以现役代码 + `AGENTS.md` 为准。测试基线数字为当时记录，不更新。

> Spec：[Issue #4](https://github.com/renjianguojinqianfan/langgraph-agent/issues/4) · 实施日期：2026-08-27 · 测试基线：351 passed（331 既有 + 20 新增）

## 1. 目标与范围

任务执行内核从「内存态」升级为「可恢复态」：

| 之前 | 之后 |
|---|---|
| 停止 = 永久残废（INTERRUPTED 终态） | 停止后可 `POST /tasks/{id}/resume` 从断点续跑 |
| 进程崩溃 → RUNNING 僵尸卡死 | 启动对账自动转为 INTERRUPTED（可恢复） |
| 状态全靠 `_active_states` 内存字典 | SqliteSaver 落盘，重启后 checkpoint 链仍在 |

不做什么（Out of Scope）：运行中暂停按钮、前端改动、time-travel/rewind、子代理图 checkpointer。

## 2. 核心机制

### 2.1 挂载链路（三绑定原子改动）

```
config.checkpoint_enabled/dir ──► TaskManager.__init__
                                    │ sqlite3.connect(checkpoints.sqlite, timeout=10)
                                    ▼
                              SqliteSaver(conn)
                                    │ build_graph(runtime, mode, checkpointer=...)
                                    ▼
                        graph.invoke(state, _thread_config(task_id))
                              thread_id == task_id          (D3 约定)
```

`_thread_config` 同时注入 `recursion_limit = max_steps*8 + 20`。**为什么 ×8**：P1 主拓扑每 agent 循环消耗 7 个 superstep（planner→risk_scan→subagent_split→executor→[human_confirm]→tool→reflect），旧版 langgraph 默认 25 的上限意味着 `max_steps>6` 从未真正生效：这是挂接测试时由 GraphRecursionError 揭示的存量缺陷。子代理图独立注入 `×4+10`（subtask 拓扑 4 superstep/轮）。**#56 之后**：`subagent_split` 节点删除，主循环降到 6 个 superstep；`×8` 是上限不是预算，故不动。

### 2.2 resume 编排（与 spec D4 的实现级偏离）

spec 设想 `invoke(None, config)` 官方续跑语义。实测不可行：本项目 stop 走 finish 节点优雅退出，图已到达 END，None-resume 无事可做。实际实现：

```
resume(task_id):
  ① join 原 worker（≤5s）            # stop 发布 INTERRUPTED 后 worker 仍在收尾写最后帧
  ② _has_checkpoint 双探测           # 0.3s grace 重试一次，规避首帧未落盘窗口
  ③ 锁内 CAS claim                   # status==INTERRUPTED 才翻转 RUNNING（并发双跑拦截）
  ④ 锁内 trace attach → publish task_resumed（append 同一 JSONL；先挂载才能把边界事件写入，
     订阅快照仍丢弃，避免重放上一代）
  ⑤ 后台 _resume_run:
       get_state() 取回快照
       仅重置控制位（status/stop_requested/pending_confirm/_needs_confirm/_current_tool_calls）
       plan / steps / messages / _confirmed_ids / step_index 全部存活
       invoke(restored, config) —— 同 thread_id 续写检查点历史
```

### 2.3 孤儿对账（D5）

TaskManager 构造器尾部单次执行：持久化里 status ∈ {RUNNING, PENDING} 的记录全部转 INTERRUPTED，停因视为未知（任务级 `stop_reason` 置空、当前轮最后一个 user turn 起的残留逐轮 `stop_reason` 清空，更早历史轮不改）。构造时无 worker 线程，PENDING 覆盖「create_task 落盘 ↔ 线程置 RUNNING」之间的崩溃窗。逐条 try，单条失败不阻断清扫。P0 死循环修复代码零触碰。

同一趟清扫还收尾死进程留下的在途状态：仍停在 `running` 的步骤收为 `failed`，仍挂 `pending` 的工具调用收为 `skipped`（死亡进程的 `finish` 不会再跑，不收尾的话已停下的一轮会一直显示「执行中」）。这项收尾对已是 INTERRUPTED / FAILED 的旧记录同样生效：旧启动逻辑只翻状态、不动步骤；**任务状态本身不重写**。`_finalize_terminal` 写记录前也走同一收尾：resume 会原样恢复 checkpoint 里的 steps，而 `finish` 只收本轮最后一步，否则下一次续说/续跑会把死轮留下的 `running` 又写回记录。

## 3. FATAL 发现与修复：stop 在 checkpointer 下失效

实施中段的黑盒测试暴露了一个致命交互（若非本特性带出，生产一旦启用即全线故障）：

**根因**：langgraph 每个 superstep 向节点传递 state 的**副本**（serde 还原值）。旧 stop 机制通过 `stop()` 改 `_active_states[task_id]["stop_requested"]=True`，那是一个**不再被任何节点引用的孤儿字典**。结果：stop 后 human_confirm 的 wait 循环永远等不到停止信号（实测挂死 15s+ 直至脚本耗尽）；checkpoint 帧序列探针显示 13 帧全程 `stop_req=False`。

**修复**（nodes.py + task_manager.py）：

1. TaskManager 新增权威信号 `self._stop_flags[task_id]`（`stop()` 置位，`is_stop_flagged()` peek）。
2. AgentRuntime 新增 `_stopped(state)` helper：state 字段 OR manager flag；命中则把 True **写回本次 run 的副本**，下游条件边立即可见。
3. planner / risk_scan / executor / tool_node 四处守卫统一换用 helper（`subagent_split` 曾在此列，随 #56 删除）。
4. 两处确认等待循环（human_confirm 节点、risk pause 计划级确认）改为轮询 flag。
5. run/_resume_run teardown pop flag；shutdown 前 join 全部 worker 再关 sqlite 连接（防 WAL 写中关闭引发 native crash，开发中真实发生过 access violation）。
6. **子任务 id 的第二条生命周期（[#71](https://github.com/renjianguojinqianfan/langgraph-agent/issues/71) 追加）**：`run_subtask` 超时时会置 `spec.subtask_id` **自己**的旗标（`_stop_watch_ids` 首位就是它），让正在跑的池线程在下一个节点入口协作式退出，而不是跑到 `max_steps`。子任务从不注册进 `_active_states`，故 run/_resume_run 的 teardown 永远不会 pop 它。清旗改挂在子任务 future 的 done callback 上（回调在 `_exec_one` 返回后、同一池线程取下一件工作之前触发，故「旗标消失」可用于判定池位归还）。**别把它搬回 `_exec_one` 的 finally**：那个 finally 在内层 try 上，盖不住内层 try 之前的出口（`_subtask_tools` 抛 `TierError`、`manifest.attach_subtask`，再往外还有外层 try 之前的 `set_current_task_id`），会重新引入进程级字典的键泄漏。

红线遵守：`_needs_confirm` 重算块一字未动，仅添加警示注释。

## 4. 安全默认（确认闸门 × 续跑）

> **已退役（2026-10-14，[ADR 0008](../adr/0008-single-loop-plan-build-modes.md)）**：确认闸门、
> `COMPLETED` 终态与「停在确认闸口」409 已删除。现役 stop / resume 只剩两类 409（非
> INTERRUPTED、无 checkpoint），见 ADR 0008 决策 5 与 `backend/services/task_manager.py`。
> 本节保留为 P3 当时的形态，不再作为现行契约。

**三类硬拒绝（不可放松的契约）**：**非 INTERRUPTED**（含 COMPLETED / FAILED 终态）、**无 checkpoint**（双探测不到）、**停在确认闸口**（`pending_confirm` 标记 / 未决 require_confirm 调用），一律 409 同步拒绝，闸门永不被静默绕过。

| 场景 | 行为 |
|---|---|
| 任务停在人工确认闸口被 stop | human_confirm_node 用 manager 权威 flag 判定 stop-forced，将 `pending_confirm` 标记写入 state 并随快照落盘 |
| 闸口等到 `confirm_timeout_sec` 仍无人判决（#57 AC5 追加） | 记 `timed_out`（不再是 `denied` 的影子），但**不写** `pending_confirm`：那一格已进 `_rejected_ids`、运行继续往下走，闸口不再等人。而该标记的语义正是「仍停在闸口」：写上就等于让一次没人答把任务永久锁成不可续跑，且拒绝文案会假称「被 stop 打断」。三档里只有 `aborted` 真停在闸口，只有它写标记；`denied` 是人给的真判决，同样不写 |
| resume 读取到该标记 / 未决 require_confirm 调用 | **同步拒绝**（409）："awaiting human confirmation"，闸门永不被静默绕过 |
| 已决确认历史（_confirmed_ids/_rejected_ids） | 随快照保留；续跑后的新高危调用因 id 新鲜必然重新触发闸门（story #13 契约验证） |
| COMPLETED / FAILED 终态 resume | 409 幂等拒绝 |

## 5. 持久化加固（review 产出）

resilience 层零改动的前提下，Persistence 补齐续跑承诺的地基：

- `_lock`：多线程 save/load/list 全部串行化（daemon 线程并发落盘原先无锁）
- `_dump` 原子写（tmp + `os.replace`）+ Windows PermissionError 短退避重试
- `_load` 失败不再 "starting fresh" 毁史：损坏文件归档为 `tasks.json.corrupt-<ts>`
- 新增 `list_all()`（对账需要全量遍历，替代魔法数字 limit）

## 6. 测试策略回顾

三层接缝按 spec 执行，双验证员交叉 review 各一轮：

1. **定点抽查**（test_checkpointer.py）：saver round-trip、thread 隔离、invoke(None) 语义钉档、空 state、AgentState serde 哨兵、**langgraph serde 对不可序列化对象静默丢弃的行为钉档**（未来字段演进哨兵）
2. **黑盒主缝**（test_resume.py + test_orphan_reconcile.py）：完整生命周期 create→stop→rebuild→resume→COMPLETED、trace append 连续性、拒绝分支、并发 resume CAS、confirm-gate 契约、孤儿对账、persistence 损坏防护
3. **live_e2e 场景 2**：真模型两步→杀停→重建→resume→完成（需 API Key 时执行）

工程边界备忘：
- conftest 顶部追加 `CHECKPOINT_ENABLED=false` setdefault；#252 起隔离段又追加 `CHECKPOINT_DIR` 赋值、pytest 临时根钉根与会话级 `data/` 守卫（权威以 AGENTS.md「测试隔离」行为准）；checkpoint 用例经 `make_settings(checkpoint_enabled=True)` 显式 opt-in，且 make_manager 自动注册 shutdown finalizer
- 子代理（subtask 图）不接入 checkpointer：子图 invoke 不带 config 的 recursion_limit 缺口已单独修复

## 7. 配置面

```ini
checkpoint_enabled=true     # 关闭 = 回到无检查点旧行为，/resume 不可用
checkpoint_dir=             # 空 = <data_dir>/checkpoints（已被 .gitignore 覆盖）
```

## 8. 已知限制

- 子图（SubAgentExecutor）无断点能力：父任务 resume 不还原子任务进行中的执行（子任务摘要/产物仍安全折叠回父状态）
- event_bus 内存缓冲跨重启不保留（trace JSONL 已承担审计连续性职责）
- 多 manager 进程内共享同一 checkpoint 文件依赖 sqlite WAL 锁；跨进程部署建议后续切 PostgresSaver（接口已收窄，替换不动服务层）
