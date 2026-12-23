import { Button } from "../ui/Button";

interface IncompleteNoticeProps {
  message: string;
  pending?: boolean;
  error?: string;
  onResume?: () => void;
  /** Only the current/latest parked round can resume; historical rounds show
   * the persisted closing as explanation without an action. */
  showResume?: boolean;
}

/**
 * #364a / #395: a `step_budget` round's spent-budget face. The body is the
 * persisted system closing (no parsing); "继续" reuses the existing resume
 * endpoint, is offered only for the current/latest parked round, and never
 * starts a round automatically.
 */
export function IncompleteNotice({
  message,
  pending = false,
  error = "",
  onResume,
  showResume = true,
}: IncompleteNoticeProps) {
  return (
    <section
      aria-label="本轮未完成"
      role="status"
      className="border-b border-rule px-1 py-3"
    >
      <p className="text-body text-secondary">{message}</p>
      {showResume && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={pending || !onResume}
            onClick={onResume}
          >
            {pending ? "正在继续…" : "继续"}
          </Button>
          <span className="text-meta text-tertiary">
            从当前进度开新一轮，不会自动执行。
          </span>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-meta text-state-danger">
          {error}
        </p>
      )}
    </section>
  );
}
