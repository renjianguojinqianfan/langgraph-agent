import { useEffect, useId, useRef, useState } from "react";
import {
  CONTEXT_BUDGET_MIN,
  MAX_STEPS_MIN,
  budgetOverrideWarning,
  buildRuntimeSettingsPatch,
  compressStrategyLabel,
  effectiveBudgetLabel,
  parseContextBudgetOverride,
  parseMaxSteps,
  runtimeSourceLabel,
  shouldAdoptRuntimeSnapshot,
} from "../../lib/runtimeSettings";
import { useRuntimeSettingsStore } from "../../store/runtimeSettingsStore";
import type { ContextCompressStrategy, RuntimeSettingsData } from "../../types";
import { Button } from "../ui/Button";

/**
 * #364b/#362b: global runtime settings. max_steps and the file-layer context
 * budget override share this section. The backend owns effective values and
 * sources; this section never infers them and never pre-fills an env value into
 * the override input.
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
  const [budgetDraft, setBudgetDraft] = useState("");
  const [strategyDraft, setStrategyDraft] =
    useState<ContextCompressStrategy>("truncate");
  const baseId = useId();
  // The values the drafts were last seeded from, and the latest raw drafts.
  // `null` means "not seeded yet"; the budget base uses "" for a null override
  // so a seeded empty draft is distinguishable from an unseeded one.
  const baseRef = useRef<number | null>(null);
  const budgetBaseRef = useRef<string | null>(null);
  const strategyBaseRef = useRef<string | null>(null);
  const draftRef = useRef("");
  const budgetDraftRef = useRef("");
  const strategyDraftRef = useRef<ContextCompressStrategy>("truncate");

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  useEffect(() => {
    budgetDraftRef.current = budgetDraft;
  }, [budgetDraft]);

  useEffect(() => {
    strategyDraftRef.current = strategyDraft;
  }, [strategyDraft]);

  const adopt = (snapshot: RuntimeSettingsData) => {
    const budgetText =
      snapshot.context_token_budget_override === null
        ? ""
        : String(snapshot.context_token_budget_override);
    baseRef.current = snapshot.max_steps;
    budgetBaseRef.current = budgetText;
    strategyBaseRef.current = snapshot.context_compress_strategy;
    setDraft(String(snapshot.max_steps));
    setBudgetDraft(budgetText);
    setStrategyDraft(snapshot.context_compress_strategy);
  };

  // A late refresh may only replace clean drafts; unsaved text must survive.
  useEffect(() => {
    if (!data) return;
    if (!shouldAdoptRuntimeSnapshot(baseRef.current, draftRef.current)) return;
    if (!shouldAdoptRuntimeSnapshot(budgetBaseRef.current, budgetDraftRef.current)) {
      return;
    }
    if (
      !shouldAdoptRuntimeSnapshot(
        strategyBaseRef.current,
        strategyDraftRef.current
      )
    ) {
      return;
    }
    adopt(data);
    // adopt is render-scoped; data is the trigger that matters here.
  }, [data]);

  const parsedMaxSteps = parseMaxSteps(draft);
  const parsedBudget = parseContextBudgetOverride(budgetDraft);
  const budgetWarning = data ? budgetOverrideWarning(data) : null;
  const build = data
    ? buildRuntimeSettingsPatch(data, draft, budgetDraft, strategyDraft)
    : null;
  const dirty =
    !!build && build.ok && Object.keys(build.patch).length > 0;

  const submit = async () => {
    if (!build || !build.ok || !dirty || saving) return;
    const ok = await save(build.patch);
    if (!ok) return;
    // The PUT response is authoritative: re-seed the drafts from it.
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
        每轮最多允许多少次模型调用、压缩历史前使用的上下文预算，以及压缩策略。保存后下一轮生效，运行中的轮不变；重启后保留。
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
              aria-invalid={!parsedMaxSteps.ok || undefined}
              aria-describedby={`${baseId}-max-hint`}
              onChange={(event) => {
                clearNotes();
                setDraft(event.target.value);
              }}
              className="h-8 w-28 rounded-control border border-rule bg-surface-well px-2 font-mono text-meta tabular-nums text-primary disabled:opacity-50"
            />
            <span id={`${baseId}-max-hint`} className="text-machine text-tertiary">
              当前生效：{data.max_steps} · 来源：{runtimeSourceLabel(data.source)}
            </span>
          </div>
          {!parsedMaxSteps.ok && (
            <p role="alert" className="text-meta text-state-danger">
              {parsedMaxSteps.error}
            </p>
          )}

          <label htmlFor={`${baseId}-budget`} className="text-meta text-secondary">
            上下文预算 override（tokens，留空 = 按当前模型窗口自动）
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <input
              id={`${baseId}-budget`}
              type="number"
              min={CONTEXT_BUDGET_MIN}
              step={1}
              value={budgetDraft}
              placeholder="留空 = 按当前模型窗口自动"
              disabled={saving}
              aria-invalid={!parsedBudget.ok || undefined}
              aria-describedby={`${baseId}-budget-hint`}
              onChange={(event) => {
                clearNotes();
                setBudgetDraft(event.target.value);
              }}
              className="h-8 w-32 rounded-control border border-rule bg-surface-well px-2 font-mono text-meta tabular-nums text-primary disabled:opacity-50"
            />
            <span id={`${baseId}-budget-hint`} className="text-machine text-tertiary">
              {effectiveBudgetLabel(
                data.context_token_budget_source,
                data.context_token_budget
              )}
            </span>
          </div>
          {!parsedBudget.ok && (
            <p role="alert" className="text-meta text-state-danger">
              {parsedBudget.error}
            </p>
          )}
          {budgetWarning && (
            <p role="alert" className="max-w-[56ch] text-meta text-state-danger">
              {budgetWarning}
            </p>
          )}
          {data.context_token_budget_source === "default" &&
            data.context_window == null && (
              <p className="max-w-[56ch] text-meta text-tertiary">
                当前模型窗口未知，使用回退预算；可在模型参数里填写上下文窗口。
              </p>
            )}
          <p className="max-w-[56ch] text-meta text-tertiary">
            这里只写文件 override；未设置时按模型窗口的 80% 自动推导；环境变量优先于自动推导。
            环境变量生效时输入框保持为空，不会预填。清空输入并保存会清除文件 override。
          </p>

          <label htmlFor={`${baseId}-strategy`} className="text-meta text-secondary">
            上下文压缩策略（context_compress_strategy）
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <select
              id={`${baseId}-strategy`}
              value={strategyDraft}
              disabled={saving}
              aria-describedby={`${baseId}-strategy-hint`}
              onChange={(event) => {
                clearNotes();
                setStrategyDraft(event.target.value as ContextCompressStrategy);
              }}
              className="h-8 rounded-control border border-rule bg-surface-well px-2 text-meta text-primary disabled:opacity-50"
            >
              <option value="truncate">{compressStrategyLabel("truncate")}</option>
              <option value="summarize">{compressStrategyLabel("summarize")}</option>
            </select>
            <span id={`${baseId}-strategy-hint`} className="text-machine text-tertiary">
              当前生效：{data.context_compress_strategy} · 来源：
              {runtimeSourceLabel(data.context_compress_strategy_source)}
            </span>
          </div>
          <p className="max-w-[56ch] text-meta text-tertiary">
            默认 truncate（不额外调用模型）；summarize 由当前模型生成摘要，失败时用占位说明替代（不重试 truncate）。
            文件设置优先于环境变量 / 默认值，保存后下一轮生效。
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="primary"
              onClick={() => void submit()}
              disabled={!dirty || saving}
            >
              {saving ? "保存中…" : "保存"}
            </Button>
          </div>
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
