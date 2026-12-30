import { cx } from "../../lib/cx";
import { LONG_TEXT } from "../../lib/longContent";

export function UserBubble({ text, skills = [] }: { text: string; skills?: string[] }) {
  return (
    <div className="flex justify-end">
      <div className={cx(LONG_TEXT, "max-w-[85%] whitespace-pre-wrap rounded-sheet bg-surface-hover px-3.5 py-2 text-body text-primary")}>
        {skills.length > 0 && (
          <div role="group" aria-label="本轮技能" className="mb-1.5 flex flex-wrap justify-end gap-1">
            {skills.map((name) => (
              <span key={name} className="max-w-full truncate rounded-control border border-rule-strong px-1.5 py-0.5 text-meta text-secondary" title={name}>
                {name}
              </span>
            ))}
          </div>
        )}
        {text}
      </div>
    </div>
  );
}
