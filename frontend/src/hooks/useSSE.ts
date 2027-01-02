import { useEffect } from "react";
import { eventsUrl } from "../api/client";
import { SSEvent, SSEventType } from "../types";

/** EventSource dispatches only registered event names; kept equal to backend publish types by npm run check:sse and test_sse_publish_ast.py. */
const EVENT_TYPES: SSEventType[] = [
  "task_created",
  "step_start",
  "tool_call",
  "tool_result",
  "context_compressed",
  "final_answer",
  "task_failed",
  "task_interrupted",
  "task_resumed",
  "tool_result_evicted",
  "subtask_start",
  "subtask_result",
  "subtask_failed",
  "llm_call",
  "heartbeat",
];

export function useSSE(taskId: string | null, onEvent: (ev: SSEvent) => void) {
  useEffect(() => {
    if (!taskId) return;
    const es = new EventSource(eventsUrl(taskId));
    const handler = (e: MessageEvent) => {
      try {
        onEvent({
          type: e.type as SSEventType,
          data: JSON.parse(e.data),
          ts: Date.now() / 1000,
        } as SSEvent);
      } catch {
      }
    };
    EVENT_TYPES.forEach((t) => es.addEventListener(t, handler as EventListener));
    es.onerror = () => {
    };
    return () => es.close();
  }, [taskId, onEvent]);
}
