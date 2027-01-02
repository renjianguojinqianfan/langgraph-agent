import type { SSEvent, SSEventType } from "../types";

export const LEDGER_LIMIT = 100;

export function isLedgerType(type: SSEventType): boolean {
  return type !== "heartbeat";
}

export function ledgerEvents(
  events: readonly SSEvent[],
  limit: number = LEDGER_LIMIT
): SSEvent[] {
  const latest = new Map<string, { ev: SSEvent; at: number }>();
  events.forEach((ev, at) => {
    latest.set(`${ev.type}:${JSON.stringify(ev.data)}`, { ev, at });
  });

  return [...latest.values()]
    .filter((entry) => isLedgerType(entry.ev.type))
    .sort((a, b) => a.at - b.at)
    .map((entry) => entry.ev)
    .slice(-limit)
    .reverse();
}