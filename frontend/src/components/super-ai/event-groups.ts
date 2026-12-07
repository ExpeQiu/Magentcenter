export interface SuperEvent {
  id: string;
  at: number;
  request: string;
  reply: string;
  source?: string;
  sessionId?: string;
  service?: string;
  href?: string;
  taskId?: string;
  taskStatus?: string;
  followup?: string;
}

/** 同一会话内，相邻两轮不超过这段时间才算同一个事件。 */
export const EVENT_CLUSTER_GAP_MS = 15 * 60 * 1000;

export interface EventGroup {
  id: string;
  at: number;
  startedAt: number;
  turns: SuperEvent[];
}

function sessionKey(ev: SuperEvent): string {
  return (ev.sessionId || "").trim();
}

export function groupEvents(events: SuperEvent[], gapMs = EVENT_CLUSTER_GAP_MS): EventGroup[] {
  const sorted = [...events].sort((a, b) => a.at - b.at || a.id.localeCompare(b.id));
  const groups: EventGroup[] = [];
  for (const ev of sorted) {
    const key = sessionKey(ev);
    let target: EventGroup | undefined;
    if (key) {
      for (let i = groups.length - 1; i >= 0; i -= 1) {
        const group = groups[i];
        if (sessionKey(group.turns[0]) !== key) continue;
        if (ev.at - group.at <= gapMs) target = group;
        break;
      }
    }
    if (target) {
      target.turns.push(ev);
      target.at = ev.at;
      target.id = ev.id;
    } else {
      groups.push({ id: ev.id, at: ev.at, startedAt: ev.at, turns: [ev] });
    }
  }
  groups.sort((a, b) => a.at - b.at || a.id.localeCompare(b.id));
  return groups;
}
