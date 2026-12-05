import { refreshSessionBrief } from '@/store/session-brief'
import { restoreSessionTodosFromSnapshot } from '@/store/todos'

interface ResumedProjections {
  todo_state?: unknown
  turn_started_at?: number | null
}

/** The cached activation and cold resume restore the same backend-owned sidebar projections. */
export function restoreSessionProjections(
  runtimeId: string,
  storedSessionId: string,
  snapshot: ResumedProjections,
  running: boolean
): null | number {
  restoreSessionTodosFromSnapshot(runtimeId, snapshot.todo_state, running)
  void refreshSessionBrief(runtimeId, storedSessionId)

  return typeof snapshot.turn_started_at === 'number' && snapshot.turn_started_at > 0
    ? snapshot.turn_started_at * 1000
    : null
}
