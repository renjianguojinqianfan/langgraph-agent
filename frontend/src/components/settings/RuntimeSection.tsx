import { useEffect, useId, useRef, useState } from "react";
import {
  MAX_STEPS_MIN,
  parseMaxSteps,
  runtimeSourceLabel,
  shouldAdoptRuntimeSnapshot,
} from "../../lib/runtimeSettings";
import { useRuntimeSettingsStore } from "../../store/runtimeSettingsStore";
import type { RuntimeSettingsData } from "../../types";
import { Button } from "../ui/Button";

/**
 * #364b: global runtime settings. Only max_steps exists in schema v1.
 * The backend owns effective value / source; this section never infers them.
 */
export function RuntimeSection() {
  const data = useRuntimeSettingsStore((s) => s.data);
  const loading = useRuntimeSettingsStore((s) => s.loading);
  const error = useRuntimeSettingsStore((s) => s.error);
  const saving = useRuntimeSettingsStore((s) => s.saving);
  const saveError = useRuntimeSettingsStore((s) => s.saveError);
  const saveNote = useRuntimeSettingsStore((s) => s.saveNote);
  const refresh = useRuntimeSettingsStore((s) => s.refresh);
  const save = useRuntimeSettingsStore((s) => s.save);
  const clearNotes = useRuntimeSettingsStore((s) => s.clearNotes);

  const [draft, setDraft] = useState("");
  const baseId = useId();
  // The value the draft was last seeded from, and the latest raw draft.
  const baseRef = useRef<number | null>(null);
  const draftRef = useRef("");

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  const adopt = (snapshot: RuntimeSettingsData) => {
    baseRef.current = snapshot.max_steps;
    setDraft(String(snapshot.max_steps));
  };

  // A late refresh may only replace a clean draft; unsaved text must survive.
  useEffect(() => {
    if (!data) return;
    if (!shouldAdoptRuntimeSnapshot(baseRef.current, draftRef.current)) return;
    adopt(data);
    // adopt is render-scoped; data is the trigger that matters here.
  }, [data]);

  const parsed = parseMaxSteps(draft);
  const dirty = !!data && parsed.ok && parsed.value !== data.max_steps;

  const submit = async () => {
    if (!parsed.ok || saving) return;
    const ok = await save(parsed.value);
    if (!ok) return;
    // The PUT response is authoritative: re-seed the draft from it.
    const fresh = useRuntimeSettingsStore.getState().data;
    if (fresh) adopt(fresh);
  };

  return (
    <fieldset
      aria-labelledby={`${baseId}-title`}
      className="flex flex-col gap-3 rounded-well border border-rule bg-surface-sheet p-3"
    >
      <legend id={`${baseId}-title`} className="px-1 text-title text-primary">
        运行
      </legend>
      <p className="max-w-[56ch] text-meta text-tertiary">
        每轮最多允许多少次模型调用。保存后下一轮生效，运行中的轮不变；重启后保留。
      </p>

      {loading && !data && (
        <div role="status" className="text-body text-tertiary">
          加载运行设置…
        </div>
      )}
      {error && (
        <div className="flex flex-wrap items-center gap-2 text-meta text-state-danger">
          <span role="alert" className="min-w-0 flex-1">
            {error}
          </span>
          <Button
            size="sm"
            variant="outline"
            onClick={() => void refresh()}
            disabled={loading || saving}
          >
            {loading ? "重试中…" : "重试"}
          </Button>
        </div>
      )}

      {data && (
        <>
          <label htmlFor={`${baseId}-max-steps`} className="text-meta text-secondary">
            每轮步数上限（max_steps）
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <input
              id={`${baseId}-max-steps`}
              type="number"
              min={MAX_STEPS_MIN}
              step={1}
              value={draft}
              disabled={saving}
              aria-invalid={!parsed.ok || undefined}
              aria-describedby={`${baseId}-hint`}
              onChange={(event) => {
                clearNotes();
                setDraft(event.target.value);
              }}
              className="h-8 w-28 rounded-control border border-rule bg-surface-well px-2 font-mono text-meta tabular-nums text-primary disabled:opacity-50"
            />
            <span id={`${baseId}-hint`} className="text-machine text-tertiary">
              当前生效：{data.max_steps} · 来源：{runtimeSourceLabel(data.source)}
            </span>
            <Button
              size="sm"
              variant="primary"
              onClick={() => void submit()}
              disabled={!parsed.ok || !dirty || saving}
            >
              {saving ? "保存中…" : "保存"}
            </Button>
          </div>
          {!parsed.ok && (
            <p role="alert" className="text-meta text-state-danger">
              {parsed.error}
            </p>
          )}
          {saveError && (
            <p role="alert" className="text-meta text-state-danger">
              {saveError}
            </p>
          )}
          {saveNote && (
            <p role="status" className="text-meta text-state-ok">
              {saveNote}
            </p>
          )}
        </>
      )}
    </fieldset>
  );
}
