import { beforeEach, describe, expect, it } from "vitest";
import { SSEvent, Task } from "../types";
import {
  applyToTask,
  eventRevision,
  mergeSnapshotUnlessStale,
  mergeStatusSnapshot,
  needsStatusRefetch,
  taskRevision,
} from "./reduceTask";
import { useTaskStore } from "./taskStore";

function snapshot(overrides: Partial<Task> = {}): Task {
  return {
    id: "t1",
    title: "任务",
    user_input: "做点事",
    workspace: "E:/work",
    model: "",
    status: "RUNNING",
    mode: "build",
    steps: [{ index: 1, round: 1, thought: "先看一眼", tool_calls: [], status: "running" }],
    plan_version: 0,
    conversation: [{ role: "user", content: "做点事" }],
    final_answer: "",
    error: null,
    created_at: "2026-10-27T00:00:00",
    updated_at: "2026-10-27T00:00:01",
    subtasks: [],
    ...overrides,
  };
}

beforeEach(() => {
  useTaskStore.setState({
    tasks: [],
    currentTaskId: null,
    detail: {},
    eventsByTask: {},
    markers: {},
    historyFilter: "current",
    settingsOpen: false,
    listRevision: 0,
    listError: "",
  });
});

describe("#189 回放不覆盖任务快照", () => {
  it("RUNNING 快照 + 回放 task_created(PENDING) → 仍 RUNNING，标题也不被覆盖", () => {
    useTaskStore.setState({ currentTaskId: "t1", detail: { t1: snapshot() } });

    useTaskStore.getState().applyEvent({
      type: "task_created",
      data: { task_id: "t1", title: "回放里的旧标题", status: "PENDING" },
    });

    const task = useTaskStore.getState().detail["t1"];
    expect(task.status).toBe("RUNNING");
    expect(task.title).toBe("任务");
  });

  it("无快照 + task_created(PENDING) → 写入 PENDING 快照", () => {
    useTaskStore.setState({ currentTaskId: "t2" });

    useTaskStore.getState().applyEvent({
      type: "task_created",
      data: { task_id: "t2", title: "新任务", status: "PENDING" },
    });

    const task = useTaskStore.getState().detail["t2"];
    expect(task.status).toBe("PENDING");
    expect(task.title).toBe("新任务");
  });

  it("列表已有行、detail 无快照时，回放 task_created 不覆写列表行", () => {
    useTaskStore.setState({ tasks: [snapshot()], currentTaskId: "t1" });

    useTaskStore.getState().applyEvent({
      type: "task_created",
      data: { task_id: "t1", title: "回放里的旧标题", status: "PENDING" },
    });

    const state = useTaskStore.getState();
    expect(state.detail["t1"].status).toBe("RUNNING");
    expect(state.detail["t1"].title).toBe("任务");
    expect(state.tasks[0].status).toBe("RUNNING");
  });

  it("重取快照只合并状态字段，不清空 steps / conversation", () => {
    useTaskStore.setState({
      currentTaskId: "t1",
      detail: { t1: snapshot({ status: "PENDING" }) },
    });

    // REST 快照只负责状态字段；steps / conversation 以 SSE 实时数据为准。
    useTaskStore.getState().mergeTaskStatus(
      snapshot({
        status: "RUNNING",
        steps: [],
        conversation: [],
        updated_at: "2026-10-27T00:00:09",
      })
    );

    const task = useTaskStore.getState().detail["t1"];
    expect(task.status).toBe("RUNNING");
    expect(task.updated_at).toBe("2026-10-27T00:00:09");
    expect(task.steps).toHaveLength(1);
    expect(task.conversation).toHaveLength(1);
  });
});

describe("#265 step_start 的轮次归属", () => {
  it("round 落到新建步骤上", () => {
    const next = applyToTask(snapshot({ steps: [] }), "t1", {
      type: "step_start",
      data: { task_id: "t1", index: 1, round: 2, thought: "做点事" },
    });
    expect(next.steps[0]).toMatchObject({ index: 1, round: 2, thought: "做点事" });
  });

  it("缺 round 的 step_start 是坏帧：不建步骤、不伪造轮次", () => {
    const prev = snapshot({ steps: [] });
    const next = applyToTask(prev, "t1", {
      type: "step_start",
      data: { task_id: "t1", index: 1 },
    });
    expect(next).toBe(prev);
    expect(next.steps).toEqual([]);
  });

  it("已有步骤收到带 round 的 step_start 时补上轮次", () => {
    const next = applyToTask(snapshot(), "t1", {
      type: "step_start",
      data: { task_id: "t1", index: 1, round: 1 },
    });
    expect(next.steps[0].round).toBe(1);
  });
});

describe("#189 step_start 的状态重取判定", () => {
  it("step_start + 仍是 PENDING → 需要重取", () => {
    expect(
      needsStatusRefetch(snapshot({ status: "PENDING" }), {
        type: "step_start",
        data: { task_id: "t1", index: 1 },
      })
    ).toBe(true);
  });

  it("RUNNING 或非 step_start 事件 → 不重取", () => {
    const stepStart: SSEvent = {
      type: "step_start",
      data: { task_id: "t1", index: 1 },
    };
    expect(needsStatusRefetch(snapshot({ status: "RUNNING" }), stepStart)).toBe(false);
    expect(
      needsStatusRefetch(snapshot({ status: "PENDING" }), {
        type: "tool_call",
        data: { task_id: "t1", tool_call_id: "c1" },
      })
    ).toBe(false);
  });
});

describe("子智能体事件只动 subtasks", () => {
  const seed = () =>
    useTaskStore.setState({
      currentTaskId: "t1",
      detail: { t1: snapshot({ subtasks: [] }) },
    });

  it("subtask_start 插入等待→运行态，摘要与产物清空，steps/conversation 不动", () => {
    seed();
    useTaskStore.getState().applyEvent({
      type: "subtask_start",
      data: { task_id: "t1", subtask_id: "s1", name: "写报告", status: "running" },
    });

    const task = useTaskStore.getState().detail["t1"];
    expect(task.subtasks).toEqual([
      {
        subtask_id: "s1",
        name: "写报告",
        status: "running",
        summary: "",
        artifacts: [],
        error: null,
      },
    ]);
    expect(task.steps).toHaveLength(1);
    expect(task.conversation).toHaveLength(1);
  });

  it("subtask_result 更新状态、摘要与产物", () => {
    seed();
    useTaskStore.getState().applyEvent({
      type: "subtask_start",
      data: { task_id: "t1", subtask_id: "s1", name: "写报告", status: "running" },
    });
    useTaskStore.getState().applyEvent({
      type: "subtask_result",
      data: {
        task_id: "t1",
        subtask_id: "s1",
        name: "写报告",
        status: "completed",
        summary: "三段结论",
        artifacts: ["reports/a.md"],
      },
    });

    const sub = useTaskStore.getState().detail["t1"].subtasks?.[0];
    expect(sub?.status).toBe("completed");
    expect(sub?.summary).toBe("三段结论");
    expect(sub?.artifacts).toEqual(["reports/a.md"]);
  });

  it("subtask_failed 置失败并保留原因，不重建 steps", () => {
    seed();
    useTaskStore.getState().applyEvent({
      type: "subtask_failed",
      data: { task_id: "t1", subtask_id: "s2", name: "抓数据", error: "超时" },
    });

    const task = useTaskStore.getState().detail["t1"];
    expect(task.subtasks?.[0]).toMatchObject({
      subtask_id: "s2",
      status: "failed",
      error: "超时",
    });
    expect(task.steps).toHaveLength(1);
    expect(task.conversation).toHaveLength(1);
  });
});

describe("#256 迟到快照不清 SSE 已渲染步骤", () => {
  const live = () =>
    snapshot({
      status: "RUNNING",
      steps: [
        { index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "第二步", tool_calls: [], status: "running" },
      ],
      conversation: [
        { role: "user", content: "做点事" },
        { role: "assistant", content: "好的" },
      ],
      updated_at: "2026-10-27T00:00:05",
    });

  it("快照步骤更少（请求早于流）→ 保留实时 steps / conversation / 状态", () => {
    const stale = snapshot({
      status: "PENDING",
      steps: [{ index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" }],
      conversation: [{ role: "user", content: "做点事" }],
      updated_at: "2026-10-27T00:00:01",
    });

    const merged = mergeSnapshotUnlessStale(live(), stale);

    expect(merged.steps).toHaveLength(2);
    expect(merged.conversation).toHaveLength(2);
    // A stale snapshot's status is stale too (#189): live RUNNING wins over PENDING.
    expect(merged.status).toBe("RUNNING");
    // The snapshot stays authoritative for the fields the stream never owns.
    expect(merged.updated_at).toBe("2026-10-27T00:00:01");
    expect(merged.title).toBe(live().title);
  });

  it("AC4：快照更旧时保留 plan_version（迟到旧快照不把版本退回）", () => {
    // A save synced v5 onto the live task; a snapshot requested before that
    // save still says v1 — walking the version back would make the next save
    // start from the wrong one (评审 AC4)。
    const stale = snapshot({
      status: "PENDING",
      plan_version: 1,
      steps: [{ index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" }],
    });

    const merged = mergeSnapshotUnlessStale({ ...live(), plan_version: 5 }, stale);

    expect(merged.plan_version).toBe(5);
  });

  it("AC4：步数相等但快照版本更旧（跨保存 in-flight GET）→ 取 max 不退回", () => {
    // Same step count, older version: the old tie-break returned the snapshot
    // wholesale and walked the saved version back (复审 AC4 相等步数分支).
    const equal = snapshot({
      status: "PENDING",
      plan_version: 1,
      steps: [
        { index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "第二步", tool_calls: [], status: "running" },
      ],
    });

    const merged = mergeSnapshotUnlessStale({ ...live(), plan_version: 5 }, equal);

    expect(merged.plan_version).toBe(5);
    // Equal steps still means the snapshot's own fields win (REST 权威).
    expect(merged.status).toBe("PENDING");
  });

  it("AC4：快照版本更新（服务器领先）→ 取快照的版本", () => {
    const ahead = snapshot({
      status: "INTERRUPTED",
      plan_version: 7,
      steps: [
        { index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "第二步", tool_calls: [], status: "running" },
      ],
    });

    const merged = mergeSnapshotUnlessStale({ ...live(), plan_version: 5 }, ahead);

    expect(merged.plan_version).toBe(7);
  });

  it("快照步骤不少于实时（新鲜）→ 快照整体胜出", () => {
    const fresh = snapshot({
      status: "INTERRUPTED",
      steps: [
        { index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "第二步", tool_calls: [], status: "done" },
        { index: 3, round: 1, thought: "第三步", tool_calls: [], status: "done" },
      ],
      conversation: [
        { role: "user", content: "做点事" },
        { role: "assistant", content: "做完了" },
      ],
      updated_at: "2026-10-27T00:00:09",
    });

    const merged = mergeSnapshotUnlessStale(live(), fresh);

    // Field-for-field the snapshot wins (a spread copy now, not identity —
    // the plan version goes through max()).
    expect(merged).toEqual(fresh);
    expect(merged.steps).toHaveLength(3);
    expect(merged.status).toBe("INTERRUPTED");
  });

  it("步骤数相等 → 快照胜出（REST 权威，含同数的内容差异）", () => {
    const tie = snapshot({
      status: "FAILED",
      steps: [
        { index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "第二步（带结果）", tool_calls: [], status: "failed" },
      ],
      error: "炸了",
    });

    const merged = mergeSnapshotUnlessStale(live(), tie);

    expect(merged.status).toBe("FAILED");
    expect(merged.error).toBe("炸了");
    expect(merged.steps[1].thought).toBe("第二步（带结果）");
  });

  it("store 层：SSE 渲染两步后迟到的 getTask 快照（一步）不清步骤", () => {
    useTaskStore.setState({ currentTaskId: "t1", detail: { t1: live() } });

    // The snapshot requested on selection resolves after the stream caught up.
    useTaskStore.getState().upsertTask(
      snapshot({
        status: "PENDING",
        steps: [{ index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" }],
        conversation: [{ role: "user", content: "做点事" }],
        updated_at: "2026-10-27T00:00:01",
      })
    );

    const task = useTaskStore.getState().detail["t1"];
    expect(task.steps).toHaveLength(2);
    expect(task.steps[1].thought).toBe("第二步");
    expect(task.status).toBe("RUNNING");
  });

  it("AC4 接线：保存同步 v5 后，迟到旧快照（v1、步骤更少）不退回版本", () => {
    // The exact #256-AC4 wiring bug: save → setPlanVersion(5) → a snapshot
    // requested before the save lands with plan_version 1.
    useTaskStore.setState({
      currentTaskId: "t1",
      detail: { t1: { ...live(), plan_version: 5 } },
    });
    useTaskStore.getState().upsertTask(
      snapshot({
        status: "PENDING",
        plan_version: 1,
        steps: [{ index: 1, round: 1, thought: "第一步", tool_calls: [], status: "done" }],
      })
    );

    const task = useTaskStore.getState().detail["t1"];
    expect(task.plan_version).toBe(5);
    // PlanAnchor reads the task's version, so it stays on v5.
    expect(task.steps).toHaveLength(2);
  });
});

describe("压缩标记按回放去重", () => {
  it("同一 context_compressed 帧重放两次，只留一条标记", () => {
    useTaskStore.setState({ currentTaskId: "t1", detail: { t1: snapshot() } });
    const ev: SSEvent = {
      type: "context_compressed",
      data: {
        task_id: "t1",
        step_index: 1,
        dropped: 0,
        band_evicted: 2,
        context_tokens: 1000,
        strategy: "summary",
      },
    };

    useTaskStore.getState().applyEvent(ev);
    useTaskStore.getState().applyEvent(ev);

    expect(useTaskStore.getState().markers["t1"]).toHaveLength(1);
  });
});

describe("D-38/D-40: final_answer reasoning 落到步骤", () => {
  it("带 reasoning 的事件把思考挂到刚产出回答的最后一步", () => {
    const prev = {
      ...snapshot({
        steps: [
          { index: 1, round: 1, thought: "先看", tool_calls: [], status: "done" },
          { index: 2, round: 1, thought: "答", tool_calls: [], status: "done" },
        ],
      }),
      final_answer: "",
    };
    const next = applyToTask(prev, "t1", {
      type: "final_answer",
      data: { answer: "最终回答", reasoning: "先读文件，再总结" },
    });
    expect(next.final_answer).toBe("最终回答");
    expect(next.steps[0].reasoning).toBeUndefined();
    expect(next.steps[1].reasoning).toBe("先读文件，再总结");
  });

  it("无 reasoning 的事件不给任何步骤加空块", () => {
    const next = applyToTask(snapshot(), "t1", {
      type: "final_answer",
      data: { answer: "普通回答" },
    });
    expect(next.final_answer).toBe("普通回答");
    expect(next.steps.every((step) => step.reasoning === undefined)).toBe(true);
  });

  it("#300 MEDIUM-1：第 2 轮已开新步时回放第 1 轮 final_answer，不把旧思考挂到新步", () => {
    const roundOne = {
      ...snapshot({
        final_answer: "第一轮答案",
        steps: [
          {
            index: 1,
            round: 1,
            thought: "第一轮",
            tool_calls: [],
            status: "done" as const,
            reasoning: "第一轮思考",
          },
          { index: 2, round: 2, thought: "", tool_calls: [], status: "running" as const },
        ],
      }),
    };
    const next = applyToTask(roundOne, "t1", {
      type: "final_answer",
      data: { answer: "第一轮答案", reasoning: "第一轮思考" },
    });
    expect(next.steps[1].reasoning).toBeUndefined();
    expect(next.steps[0].reasoning).toBe("第一轮思考");
    expect(next.final_answer).toBe("第一轮答案");
  });

  it("#300 MEDIUM-1：回放不覆盖末步已有的另一段思考", () => {
    const prev = snapshot({
      final_answer: "第二轮答案",
      steps: [
        { index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" },
        {
          index: 2,
          round: 1,
          thought: "第二轮",
          tool_calls: [],
          status: "done",
          reasoning: "第二轮思考",
        },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "final_answer",
      data: { answer: "第一轮答案", reasoning: "第一轮思考" },
    });
    expect(next.steps[1].reasoning).toBe("第二轮思考");
  });

  it("任务还没有任何步骤时带 reasoning 的 final_answer 不炸、不造步骤", () => {
    const next = applyToTask(snapshot({ steps: [] }), "t1", {
      type: "final_answer",
      data: { answer: "答", reasoning: "想一想" },
    });
    expect(next.final_answer).toBe("答");
    expect(next.steps).toEqual([]);
  });

  it("回放同一事件幂等（重连不产生重复思考块）", () => {
    const event = {
      type: "final_answer" as const,
      data: { answer: "答", reasoning: "想一想" },
    };
    const once = applyToTask(snapshot(), "t1", event);
    const twice = applyToTask(once, "t1", event);
    expect(twice.steps[twice.steps.length - 1].reasoning).toBe("想一想");
    expect(twice.steps.length).toBe(once.steps.length);
  });
});

describe("step_start 回放不降级已收尾步骤", () => {
  it("不回退 snapshot 里 done 步骤的 status/thought", () => {
    const prev = snapshot({
      final_answer: "最终回答正文",
      steps: [
        {
          index: 1,
          round: 1,
          thought: "最终回答正文",
          tool_calls: [],
          status: "done",
        },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "step_start",
      data: { index: 1, round: 1, thought: "Step 1: planning." },
    });
    expect(next.steps[0].status).toBe("done");
    expect(next.steps[0].thought).toBe("最终回答正文");
  });

  it("新步骤仍按 step_start 置 running 并写入 thought", () => {
    const prev = snapshot({
      steps: [
        { index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "step_start",
      data: { index: 2, round: 2, thought: "Step 2: acting." },
    });
    expect(next.steps[1].status).toBe("running");
    expect(next.steps[1].thought).toBe("Step 2: acting.");
  });
});

describe("tool_call 回放归属与幂等", () => {
  const settled = () =>
    snapshot({
      status: "INTERRUPTED",
      steps: [
        {
          index: 1,
          round: 1,
          thought: "第一步",
          status: "done",
          tool_calls: [
            {
              id: "c1",
              tool_name: "write",
              input: { path: "a.txt" },
              output: "ok",
              status: "success",
            },
          ],
        },
        {
          index: 2,
          round: 1,
          thought: "第二步",
          status: "done",
          tool_calls: [
            {
              id: "c2",
              tool_name: "shell",
              input: { command: "ls" },
              output: "a.txt",
              status: "success",
            },
          ],
        },
      ],
    });

  const buffer = (): SSEvent[] => [
    {
      type: "step_start",
      data: { task_id: "t1", index: 1, round: 1, thought: "Step 1: planning." },
    },
    {
      type: "tool_call",
      data: {
        id: "c1",
        tool_name: "write",
        input: { path: "a.txt" },
        output: null,
        status: "pending",
      },
    },
    {
      type: "tool_result",
      data: {
        id: "c1",
        tool_name: "write",
        input: { path: "a.txt" },
        output: "ok",
        status: "success",
      },
    },
    {
      type: "step_start",
      data: { task_id: "t1", index: 2, round: 1, thought: "Step 2: acting." },
    },
    {
      type: "tool_call",
      data: {
        id: "c2",
        tool_name: "shell",
        input: { command: "ls" },
        output: null,
        status: "pending",
      },
    },
    {
      type: "tool_result",
      data: {
        id: "c2",
        tool_name: "shell",
        input: { command: "ls" },
        output: "a.txt",
        status: "success",
      },
    },
    { type: "final_answer", data: { task_id: "t1", answer: "做完了" } },
    { type: "task_interrupted", data: { task_id: "t1" } },
  ];

  it("没有任何步骤时，未归类的 tool_call 不造桩、不改任务", () => {
    const prev = snapshot({ steps: [] });
    const next = applyToTask(prev, "t1", {
      type: "tool_call",
      data: {
        id: "c9",
        tool_name: "write",
        input: {},
        output: null,
        status: "pending",
      },
    });
    expect(next).toBe(prev);
    expect(next.steps).toEqual([]);
  });

  it("回放已快照的调用落在原步骤，不追加到末步、不把收尾步骤翻回 running", () => {
    const next = applyToTask(settled(), "t1", {
      type: "tool_call",
      data: {
        id: "c1",
        tool_name: "write",
        input: { path: "a.txt" },
        output: null,
        status: "pending",
      },
    });

    expect(next.steps[0].tool_calls).toHaveLength(1);
    expect(next.steps[0].tool_calls[0].status).toBe("success");
    expect(next.steps[0].status).toBe("done");
    expect(next.steps[1].tool_calls).toHaveLength(1);
    expect(next.steps[1].status).toBe("done");
  });

  it("快照未见过、但末步已收尾的调用：追加到末步且不翻回 running", () => {
    const next = applyToTask(settled(), "t1", {
      type: "tool_call",
      data: {
        id: "c9",
        tool_name: "shell",
        input: { command: "pwd" },
        output: null,
        status: "pending",
      },
    });

    expect(next.steps[1].tool_calls).toHaveLength(2);
    expect(next.steps[1].status).toBe("done");
  });

  it("回放的 tool_result 不覆盖快照里已收尾的调用", () => {
    const next = applyToTask(settled(), "t1", {
      type: "tool_result",
      data: {
        id: "c1",
        tool_name: "write",
        input: { path: "a.txt" },
        output: "stale",
        status: "failed",
        error: "old frame",
      },
    });

    expect(next.steps[0].tool_calls[0]).toMatchObject({
      output: "ok",
      status: "success",
    });
  });

  it("pending 调用接受 tool_result", () => {
    const prev = snapshot({
      steps: [
        {
          index: 1,
          round: 1,
          thought: "跑一下",
          status: "running",
          tool_calls: [
            {
              id: "c1",
              tool_name: "shell",
              input: { command: "ls" },
              output: null,
              status: "pending",
            },
          ],
        },
      ],
    });

    const next = applyToTask(prev, "t1", {
      type: "tool_result",
      data: {
        id: "c1",
        tool_name: "shell",
        input: { command: "ls" },
        output: "a.txt",
        status: "success",
      },
    });

    expect(next.steps[0].tool_calls[0]).toMatchObject({
      output: "a.txt",
      status: "success",
    });
  });

  it("同一事件缓冲区回放两遍，快照逐字段不变（重连不翻倍、不复活）", () => {
    const once = buffer().reduce((task, ev) => applyToTask(task, "t1", ev), settled());
    const twice = buffer().reduce((task, ev) => applyToTask(task, "t1", ev), once);

    expect(twice).toEqual(once);
    expect(twice.steps.map((s) => s.tool_calls.length)).toEqual([1, 1]);
    expect(twice.steps.map((s) => s.status)).toEqual(["done", "done"]);
    expect(twice.status).toBe("INTERRUPTED");
    expect(twice.final_answer).toBe("做完了");
  });

  it("store 层：重开已停下任务回放缓冲区，末步不显示运行中", () => {
    useTaskStore.setState({ currentTaskId: "t1", detail: { t1: settled() } });

    for (const ev of buffer()) useTaskStore.getState().applyEvent(ev);
    for (const ev of buffer()) useTaskStore.getState().applyEvent(ev);

    const task = useTaskStore.getState().detail["t1"];
    expect(task.steps[1].status).toBe("done");
    expect(task.steps[1].tool_calls).toHaveLength(1);
    expect(task.status).toBe("INTERRUPTED");
  });
});

describe("S8 显式修订：快照 / SSE / 续说合并", () => {
  const round2 = () =>
    snapshot({
      status: "RUNNING",
      final_answer: "第二轮答案",
      steps: [
        { index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" },
        { index: 2, round: 2, thought: "第二轮", tool_calls: [], status: "running" },
      ],
    });

  it("taskRevision 取最大 round / step.index，不读数组长度", () => {
    const rev = taskRevision(
      snapshot({
        steps: [
          { index: 7, round: 2, thought: "", tool_calls: [], status: "done" },
          { index: 3, round: 1, thought: "", tool_calls: [], status: "done" },
        ],
      })
    );
    expect(rev).toEqual({ round: 2, step: 7, plan_version: 0 });
  });

  it("eventRevision 缺元数据时返回 null（旧帧走原规则）", () => {
    expect(eventRevision({ type: "task_interrupted", data: {} })).toBeNull();
    expect(
      eventRevision({
        type: "task_interrupted",
        data: { round: 2, plan_version: 3 },
      })
    ).toEqual({ round: 2, step: null, plan_version: 3 });
  });

  it("快照数组更长但最大步号更旧 → 仍判旧，不覆盖实时步骤", () => {
    const live = snapshot({
      steps: [{ index: 5, round: 2, thought: "现在", tool_calls: [], status: "running" }],
    });
    const longerButOlder = snapshot({
      steps: [
        { index: 1, round: 1, thought: "旧一", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "旧二", tool_calls: [], status: "done" },
        { index: 3, round: 1, thought: "旧三", tool_calls: [], status: "done" },
      ],
    });

    const merged = mergeSnapshotUnlessStale(live, longerButOlder);

    expect(merged.steps).toEqual(live.steps);
    expect(merged.status).toBe("RUNNING");
  });

  it("迟到状态响应（旧轮次）不把 RUNNING/INTERRUPTED 走回去", () => {
    const prev = round2();
    expect(
      mergeStatusSnapshot(
        prev,
        snapshot({
          status: "INTERRUPTED",
          steps: [{ index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" }],
        })
      )
    ).toBe(prev);
  });

  it("同轮但步号更旧的迟到状态响应也不覆盖", () => {
    const prev = snapshot({
      status: "INTERRUPTED",
      steps: [
        { index: 1, round: 1, thought: "一", tool_calls: [], status: "done" },
        { index: 2, round: 1, thought: "二", tool_calls: [], status: "done" },
      ],
    });
    expect(
      mergeStatusSnapshot(
        prev,
        snapshot({
          status: "RUNNING",
          steps: [{ index: 1, round: 1, thought: "一", tool_calls: [], status: "done" }],
        })
      )
    ).toBe(prev);
  });

  it("PENDING 壳仍可被一份旧快照的 RUNNING 状态点亮", () => {
    const prev = snapshot({
      status: "PENDING",
      steps: [{ index: 2, round: 1, thought: "二", tool_calls: [], status: "running" }],
    });
    const merged = mergeStatusSnapshot(
      prev,
      snapshot({
        status: "RUNNING",
        steps: [{ index: 1, round: 1, thought: "一", tool_calls: [], status: "done" }],
      })
    );
    expect(merged.status).toBe("RUNNING");
    expect(merged.steps).toEqual(prev.steps);
  });

  it("回放旧轮 task_interrupted 不停止已经开跑的新轮", () => {
    const prev = round2();
    const next = applyToTask(prev, "t1", {
      type: "task_interrupted",
      data: { task_id: "t1", round: 1, plan_version: 0 },
    });
    expect(next).toBe(prev);
    expect(next.status).toBe("RUNNING");
  });

  it("回放旧轮 task_resumed 不把已停下的新轮翻回运行中", () => {
    const prev = snapshot({
      status: "INTERRUPTED",
      steps: [
        { index: 1, round: 1, thought: "一", tool_calls: [], status: "done" },
        { index: 2, round: 2, thought: "二", tool_calls: [], status: "done" },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "task_resumed",
      data: { task_id: "t1", round: 1 },
    });
    expect(next).toBe(prev);
  });

  it("相同文本多轮：旧轮 final_answer 不覆盖新轮回答与思考", () => {
    const prev = {
      ...round2(),
      final_answer: "同样的话",
      steps: [
        { index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" as const, reasoning: "旧思考" },
        { index: 2, round: 2, thought: "第二轮", tool_calls: [], status: "running" as const },
      ],
    };
    const next = applyToTask(prev, "t1", {
      type: "final_answer",
      data: {
        task_id: "t1",
        answer: "同样的话",
        reasoning: "旧思考",
        round: 1,
        step: 1,
        plan_version: 0,
      },
    });
    expect(next).toBe(prev);
    expect(next.final_answer).toBe("同样的话");
    expect(next.steps[1].reasoning).toBeUndefined();
  });

  it("当前轮带修订的 final_answer 正常落到最后一步", () => {
    const next = applyToTask(round2(), "t1", {
      type: "final_answer",
      data: {
        task_id: "t1",
        answer: "第二轮答案",
        reasoning: "第二轮思考",
        round: 2,
        step: 2,
        plan_version: 3,
      },
    });
    expect(next.steps[1].reasoning).toBe("第二轮思考");
    expect(next.final_answer).toBe("第二轮答案");
  });

  it("旧轮 tool_result 回放不动当前轮的 pending 调用", () => {
    const prev = snapshot({
      steps: [
        {
          index: 4,
          round: 2,
          thought: "",
          tool_calls: [
            {
              id: "c4",
              tool_name: "write",
              input: {},
              output: null,
              status: "pending",
            },
          ],
          status: "running",
        },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "tool_result",
      data: {
        id: "c4",
        tool_name: "write",
        input: {},
        output: "stale",
        status: "failed",
        round: 1,
        step: 2,
      },
    });
    expect(next).toBe(prev);
    expect(next.steps[0].tool_calls[0].status).toBe("pending");
  });

  it("store 层：续说迟到快照不覆盖新轮步骤，计划版本只增不减", () => {
    useTaskStore.setState({
      currentTaskId: "t1",
      detail: { t1: { ...round2(), plan_version: 5 } },
    });
    useTaskStore.getState().upsertTask(
      snapshot({
        status: "PENDING",
        plan_version: 4,
        steps: [{ index: 1, round: 1, thought: "第一轮", tool_calls: [], status: "done" }],
        conversation: [{ role: "user", content: "旧" }],
      })
    );
    const task = useTaskStore.getState().detail["t1"];
    expect(task.steps).toHaveLength(2);
    expect(task.status).toBe("RUNNING");
    expect(task.plan_version).toBe(5);
  });
});

describe("S8 并发子任务事件按任务隔离", () => {
  it("两个任务交错回放 subtask_* 只更新各自 subtasks", () => {
    useTaskStore.setState({
      currentTaskId: "t1",
      detail: { t1: snapshot({ id: "t1" }), t2: snapshot({ id: "t2" }) },
    });
    const apply = useTaskStore.getState().applyEvent;
    apply({
      type: "subtask_start",
      data: { task_id: "t1", subtask_id: "s1", name: "甲", status: "running" },
    });
    apply({
      type: "subtask_start",
      data: { task_id: "t2", subtask_id: "s2", name: "乙", status: "running" },
    });
    apply({
      type: "subtask_result",
      data: {
        task_id: "t2",
        subtask_id: "s2",
        name: "乙",
        status: "completed",
        summary: "完成",
        artifacts: [],
      },
    });

    const state = useTaskStore.getState();
    expect(state.detail.t1.subtasks?.map((s) => s.subtask_id)).toEqual(["s1"]);
    expect(state.detail.t1.subtasks?.[0].status).toBe("running");
    expect(state.detail.t2.subtasks?.map((s) => s.subtask_id)).toEqual(["s2"]);
    expect(state.detail.t2.subtasks?.[0].status).toBe("completed");
  });
});

describe("S8 当前轮的任务级事件仍然落地", () => {
  it("同一轮、无 step 的 task_interrupted 正常停下", () => {
    const prev = snapshot({
      status: "RUNNING",
      steps: [
        { index: 1, round: 1, thought: "一", tool_calls: [], status: "done" },
        { index: 2, round: 2, thought: "二", tool_calls: [], status: "running" },
      ],
    });
    const next = applyToTask(prev, "t1", {
      type: "task_interrupted",
      data: { task_id: "t1", round: 2, plan_version: 0 },
    });
    expect(next.status).toBe("INTERRUPTED");
  });
});

describe("#364 停因随任务级事件落地", () => {
  it("task_interrupted 带 stop_reason 时写入，旧事件不覆盖已有原因", () => {
    const running = snapshot({ status: "RUNNING" });
    const parked = applyToTask(running, "t1", {
      type: "task_interrupted",
      data: { task_id: "t1", round: 1, plan_version: 0, stop_reason: "step_budget" },
    });
    expect(parked.stop_reason).toBe("step_budget");

    const oldEvent = applyToTask(parked, "t1", {
      type: "task_interrupted",
      data: { task_id: "t1", round: 1, plan_version: 0 },
    });
    expect(oldEvent.stop_reason).toBe("step_budget");
  });

  it("task_resumed 清空上一轮原因，task_failed 也不保留它", () => {
    const parked = snapshot({ status: "INTERRUPTED", stop_reason: "step_budget" });
    const resumed = applyToTask(parked, "t1", {
      type: "task_resumed",
      data: { task_id: "t1", round: 1, plan_version: 0 },
    });
    expect(resumed.stop_reason).toBe("");

    const failed = applyToTask(parked, "t1", {
      type: "task_failed",
      data: { task_id: "t1", round: 1, plan_version: 0, error: "boom" },
    });
    expect(failed.stop_reason).toBe("");
  });
});

describe("#395 逐轮停因（REST 快照权威，SSE 不反写会话）", () => {
  const conversation: Task["conversation"] = [
    { role: "user", content: "旧问", stop_reason: "step_budget" },
    {
      role: "assistant",
      content: "未完成：旧收尾",
      stop_reason: "step_budget",
    },
    { role: "user", content: "新问", stop_reason: "round_end" },
    { role: "assistant", content: "新答", stop_reason: "round_end" },
  ];

  it("SSE task_interrupted 带/不带原因都不改会话轮的结构化字段", () => {
    const prev = snapshot({ status: "RUNNING", conversation });
    const parked = applyToTask(prev, "t1", {
      type: "task_interrupted",
      data: {
        task_id: "t1",
        round: 1,
        plan_version: 0,
        stop_reason: "user_stop",
      },
    });
    expect(parked.stop_reason).toBe("user_stop");
    expect(parked.conversation).toBe(conversation);

    const oldEvent = applyToTask(parked, "t1", {
      type: "task_interrupted",
      data: { task_id: "t1", round: 1, plan_version: 0 },
    });
    expect(oldEvent.stop_reason).toBe("user_stop");
    expect(oldEvent.conversation).toBe(conversation);
  });

  it("task_resumed 清空任务级停因，但保留历史轮元数据", () => {
    const parked = snapshot({
      status: "INTERRUPTED",
      stop_reason: "step_budget",
      conversation,
    });
    const resumed = applyToTask(parked, "t1", {
      type: "task_resumed",
      data: { task_id: "t1", round: 2, plan_version: 0 },
    });
    expect(resumed.stop_reason).toBe("");
    expect(resumed.conversation).toBe(conversation);
  });

  it("REST 新快照带逐轮字段时整体采纳（权威）", () => {
    const prev = snapshot({
      status: "RUNNING",
      steps: [],
      conversation: [{ role: "user", content: "新问" }],
    });
    const rest = snapshot({
      status: "INTERRUPTED",
      stop_reason: "step_budget",
      steps: [{ index: 1, round: 1, thought: "", tool_calls: [], status: "done" }],
      conversation: [
        { role: "user", content: "新问", stop_reason: "step_budget" },
        {
          role: "assistant",
          content: "未完成：本轮已达到 2 步上限。",
          stop_reason: "step_budget",
        },
      ],
    });
    const merged = mergeSnapshotUnlessStale(prev, rest);
    expect(merged.conversation).toEqual(rest.conversation);
    expect(merged.conversation[0].stop_reason).toBe("step_budget");
    expect(merged.stop_reason).toBe("step_budget");
  });

  it("迟到的旧快照保留实时会话的逐轮字段，不回退", () => {
    const prev = snapshot({
      status: "INTERRUPTED",
      stop_reason: "step_budget",
      conversation,
    });
    const stale = snapshot({
      status: "RUNNING",
      stop_reason: "",
      steps: [],
      conversation: [{ role: "user", content: "旧问" }],
    });
    const merged = mergeSnapshotUnlessStale(prev, stale);
    expect(merged.conversation).toBe(conversation);
    expect(merged.stop_reason).toBe("step_budget");
  });

  it("状态快照合并只动状态字段，逐轮字段仍在", () => {
    const prev = snapshot({
      status: "INTERRUPTED",
      stop_reason: "step_budget",
      conversation,
    });
    const merged = mergeStatusSnapshot(
      prev,
      snapshot({ status: "INTERRUPTED", stop_reason: "round_end", conversation: [] })
    );
    expect(merged.conversation).toBe(conversation);
    expect(merged.stop_reason).toBe("round_end");
  });
});
